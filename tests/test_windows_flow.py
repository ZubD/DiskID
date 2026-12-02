"""Повний цикл WindowsBackend.scan() з імітацією kernel32 і cfgmgr32 (будь-яка ОС).

Перевіряє також, що диски відкриваються лише з нульовими правами доступу,
тобто програма не читає і не змінює вміст носіїв.
"""
import ctypes
import struct
import types

import diskid.backend_windows as bw
import diskid.diagnostics as diag
from diskid.model import TEMPLATE_SERIAL_NOTE
from tests.test_windows import make_desc

INVALID = ctypes.c_void_p(-1).value
GUID_SUFFIX = "#{53f56307-b6bf-11d0-94f2-00a0c91efb8b}"


def geom(size):
    return struct.pack("<qIIII", 1, 12, 255, 63, 512) + struct.pack("<q", size)


def nvme_resp():
    ident = bytearray(4096)
    ident[4:24] = b"S4EWNX0N123456".ljust(20)
    ident[24:64] = b"Samsung SSD 970 EVO Plus 1TB".ljust(40)
    ident[64:72] = b"2B2QEXM7"
    return (struct.pack("<II", 48, 48) + struct.pack("<10I", 3, 1, 1, 0, 40, 4096, 0, 0, 0, 0)
            + bytes(ident))


# Дерево PnP: інтерфейс диска → екземпляр диска → предки
PNP = {
    0: (r"\\?\scsi#disk&ven_nvme&prod_samsung_ssd_970#4&1&0&000000" + GUID_SUFFIX,
        [r"SCSI\DISK&VEN_NVME&PROD_SAMSUNG_SSD_970\4&1&0&000000",
         r"PCI\VEN_144D&DEV_A808&SUBSYS_A801144D&REV_00\4&2B3C&0&00E8",
         r"ACPI\PNP0A08\0"]),
    1: (r"\\?\usbstor#disk&ven_kingston&prod_datatraveler_3.0&rev_pmap"
        r"#e0d55e6ce785199a0f2b1c3d&0" + GUID_SUFFIX,
        [r"USBSTOR\DISK&VEN_KINGSTON&PROD_DATATRAVELER_3.0&REV_PMAP\E0D55E6CE785199A0F2B1C3D&0",
         r"USB\VID_0951&PID_1666\E0D55E6CE785199A0F2B1C3D",
         r"USB\ROOT_HUB30\4&1A2B3C&0&0",
         r"PCI\VEN_8086&DEV_A36D&SUBSYS_00000000&REV_10\3&11583659&0&A0"]),
    2: (r"\\?\usbstor#disk&ven_generic-&prod_sd#mmc&rev_1.00#20120501030900000&0" + GUID_SUFFIX,
        [r"USBSTOR\DISK&VEN_GENERIC-&PROD_SD/MMC&REV_1.00\20120501030900000&0",
         r"USB\VID_0BDA&PID_0129\20120501030900000",
         r"USB\ROOT_HUB30\4&1A2B3C&0&0"]),
    4: (r"\\?\usbstor#disk&ven_general&prod_usb_flash_disk&rev_1100#7&2a8e6f1&0" + GUID_SUFFIX,
        [r"USBSTOR\DISK&VEN_GENERAL&PROD_USB_FLASH_DISK&REV_1100\7&2A8E6F1&0",
         r"USB\VID_090C&PID_1000&MI_00\6&1F2E3D&0&0000",
         r"USB\VID_090C&PID_1000\5&2A1B3C&0&3",
         r"USB\ROOT_HUB30\4&1A2B3C&0&0"]),
    5: (r"\\?\scsi#disk&ven_wd&prod_elements_2621#7&1c8d&0&000000" + GUID_SUFFIX,
        [r"SCSI\DISK&VEN_WD&PROD_ELEMENTS_2621\7&1C8D&0&000000",
         r"USB\VID_1058&PID_2621\575836314137344A4B314A35",
         r"USB\ROOT_HUB30\4&1A2B3C&0&0"]),
}


class FakeKernel32:
    def __init__(self):
        self.drives = {
            0: dict(desc=make_desc("NVMe", "Samsung SSD 970 EVO Plus 1TB", "2B2QEXM7",
                                   "0025_3885_9130_7A3B.", 17, 0), geom=geom(10 ** 12)),
            # реальна поведінка: драйвер віддає внутрішній номер контролера
            1: dict(desc=make_desc("Kingston", "DataTraveler 3.0", "PMAP", "0000000005", 7, 1),
                    geom=geom(62008590336)),
            2: dict(desc=make_desc("Generic-", "SD/MMC", "1.00", "20120501030900000", 7, 1),
                    geom=None),  # порожній кардрідер
            4: dict(desc=make_desc("General", "USB Flash Disk", "1100", None, 7, 1),
                    geom=geom(7816478720)),
            5: dict(desc=make_desc("WD", "Elements 2621", "1026", "WD-WX61A174JK1J", 7, 0),
                    geom=geom(2000365289472)),
        }
        self.letters = {"C": (0, "Система", 3), "D": (1, "KINGSTON", 2), "G": (4, "", 2),
                        "F": (5, "WD Elements", 3), "Z": (None, "Мережа", 4)}
        self.interfaces = {path.lower(): n for n, (path, _) in PNP.items()}
        self.handles = {}
        self.access = set()
        self.closed = 0

    def CreateFileW(self, path, access, share, sa, disp, flags, tmpl):
        self.access.add(access)
        target = None
        if path.startswith("\\\\.\\PhysicalDrive"):
            n = int(path[len("\\\\.\\PhysicalDrive"):])
            if n in self.drives:
                target = ("disk", n)
        elif path.startswith("\\\\?\\"):
            if path.lower() in self.interfaces:
                target = ("iface", self.interfaces[path.lower()])
        elif len(path) == 6 and path.endswith(":"):
            if path[4] in self.letters and self.letters[path[4]][0] is not None:
                target = ("vol", self.letters[path[4]][0])
        if target is None:
            return INVALID
        h = 1000 + len(self.handles)
        self.handles[h] = target
        return h

    def CloseHandle(self, h):
        self.closed += 1
        return 1

    def DeviceIoControl(self, h, code, in_buf, in_len, out_buf, out_size, pret, ov):
        kind, key = self.handles[h]
        data = None
        if kind == "disk":
            d = self.drives[key]
            if code == bw.IOCTL_STORAGE_QUERY_PROPERTY:
                prop = struct.unpack_from("<I", bytes(in_buf.raw[:4]))[0]
                if prop == 0:
                    data = d["desc"]
                elif prop == 49 and key == 0:
                    data = nvme_resp()
            elif code == bw.IOCTL_DISK_GET_DRIVE_GEOMETRY_EX:
                data = d["geom"]
        elif kind in ("vol", "iface") and code == bw.IOCTL_STORAGE_GET_DEVICE_NUMBER:
            data = struct.pack("<III", 7, key, 1 if kind == "vol" else 0)
        if data is None:
            return 0
        data = data[:out_size]
        ctypes.memmove(out_buf, data, len(data))
        pret._obj.value = len(data)
        return 1

    def GetLogicalDrives(self):
        return sum(1 << (ord(l) - 65) for l in self.letters)

    def GetDriveTypeW(self, root):
        return self.letters[root[0]][2]

    def GetVolumeInformationW(self, root, buf, size, *rest):
        buf.value = self.letters[root[0]][1]
        return 1


class FakeCfgMgr32:
    """Імітація CfgMgr32: ті самі сигнатури і робота з буферами, що й у Windows."""

    def __init__(self):
        self.iface_instance = {path: chain[0] for path, chain in PNP.values()}
        self.parent = {}
        for _path, chain in PNP.values():
            for child, par in zip(chain, chain[1:]):
                self.parent[child.upper()] = par
        ids = sorted({i for _p, chain in PNP.values() for i in chain})
        self.handle = {i.upper(): n + 1 for n, i in enumerate(ids)}
        self.ident = {n + 1: i for n, i in enumerate(ids)}
        self.disk_guid = bytes(bw.make_guid(bw.GUID_DEVINTERFACE_DISK))

    def _multi_sz(self):
        return "\x00".join(self.iface_instance) + "\x00\x00"

    def CM_Get_Device_Interface_List_SizeW(self, psize, pguid, dev, flags):
        assert bytes(pguid._obj) == self.disk_guid and dev is None
        psize._obj.value = len(self._multi_sz())
        return bw.CR_SUCCESS

    def CM_Get_Device_Interface_ListW(self, pguid, dev, buf, size, flags):
        s = self._multi_sz()
        if size < len(s):
            return bw.CR_BUFFER_SMALL
        buf[:len(s)] = s
        return bw.CR_SUCCESS

    def CM_Get_Device_Interface_PropertyW(self, path, pkey, ptype, buf, psize, flags):
        key = pkey._obj
        assert key.pid == 256
        assert bytes(key.fmtid) == bytes(bw.make_guid(bw.DEVPKEY_DEVICE_INSTANCEID[0]))
        data = (self.iface_instance[path] + "\x00").encode("utf-16-le")
        if psize._obj.value < len(data):
            psize._obj.value = len(data)
            return bw.CR_BUFFER_SMALL
        ctypes.memmove(buf, data, len(data))
        psize._obj.value = len(data)
        ptype._obj.value = 0x12  # DEVPROP_TYPE_STRING
        return bw.CR_SUCCESS

    def CM_Locate_DevNodeW(self, pnode, instance, flags):
        h = self.handle.get(instance.upper())
        if h is None:
            return 0x0D  # CR_NO_SUCH_DEVNODE
        pnode._obj.value = h
        return bw.CR_SUCCESS

    def CM_Get_Parent(self, pparent, node, flags):
        par = self.parent.get(self.ident[node].upper())
        if par is None:
            return 0x0D
        pparent._obj.value = self.handle[par.upper()]
        return bw.CR_SUCCESS

    def CM_Get_Device_IDW(self, node, buf, size, flags):
        buf.value = self.ident[node]
        return bw.CR_SUCCESS


def make_backend(with_cfgmgr=True):
    b = bw.WindowsBackend.__new__(bw.WindowsBackend)
    b.ct = ctypes
    b.wt = types.SimpleNamespace(DWORD=ctypes.c_uint32)
    b.k32 = FakeKernel32()
    b.cm = FakeCfgMgr32() if with_cfgmgr else None
    b.invalid = INVALID
    b._cim_cache = {}
    return b


def fake_powershell(calls):
    """Підміна diskid.diagnostics.run_command (лише запуски PowerShell програмою)."""
    def fake_run_command(args, timeout=30, **kw):
        calls.append(args)
        out = ('\ufeff[{"Index":4,"Model":"General USB Flash Disk USB Device","SerialNumber":"",'
               '"PNPDeviceID":"USBSTOR\\\\DISK&VEN_GENERAL&PROD_USB_FLASH_DISK&REV_1100\\\\'
               '0401396ECA4ADF63&0","InterfaceType":"USB","Size":7811891200}]')
        return 0, out.encode("utf-8"), b""
    return fake_run_command


def test_scan_flow_with_pnp_tree(monkeypatch):
    calls = []
    monkeypatch.setattr(diag, "run_command", fake_powershell(calls))
    b = make_backend()
    devs = {d.path: d for d in b.scan()}

    assert b.k32.access == {0}, "диски мають відкриватися лише для запиту властивостей"
    assert b.k32.closed == len(b.k32.handles)
    assert set(devs) == {r"\\.\PhysicalDrive%d" % n for n in (0, 1, 4, 5)}

    nv = devs[r"\\.\PhysicalDrive0"]
    assert (nv.serial, nv.bus, nv.external) == ("S4EWNX0N123456", "NVMe", False)
    assert nv.volumes == ["C: «Система»"]

    k = devs[r"\\.\PhysicalDrive1"]  # номер як у USBDeview, а не «0000000005»
    assert (k.brand, k.model, k.serial) == ("Kingston", "DataTraveler 3.0",
                                            "E0D55E6CE785199A0F2B1C3D")
    assert k.extra == [] and k.external and k.volumes == ["D: «KINGSTON»"]

    g = devs[r"\\.\PhysicalDrive4"]  # складений пристрій без серійного номера
    assert g.serial == "" and "тимчасовий" in g.serial_note and g.volumes == ["G:"]

    wd = devs[r"\\.\PhysicalDrive5"]  # UAS-бокс: номер адаптера + номер диска
    assert wd.serial == "575836314137344A4B314A35" and wd.bus == "USB"
    assert wd.extra == [("С/н диска всередині адаптера", "WD-WX61A174JK1J")]
    assert wd.brand == "Western Digital"

    assert calls == [], "PowerShell не потрібен, коли дерево PnP дало номери"
    assert b.signature()[1] == ((0, 10 ** 12), (1, 62008590336), (2, 0), (4, 7816478720),
                                (5, 2000365289472))


def test_scan_flow_without_cfgmgr_falls_back(monkeypatch):
    calls = []
    monkeypatch.setattr(diag, "run_command", fake_powershell(calls))
    b = make_backend(with_cfgmgr=False)
    devs = {d.path: d for d in b.scan()}
    k = devs[r"\\.\PhysicalDrive1"]
    assert k.serial == "0000000005" and k.serial_note == TEMPLATE_SERIAL_NOTE
    g = devs[r"\\.\PhysicalDrive4"]
    assert g.serial == "0401396ECA4ADF63"  # з WMI (PNPDeviceID)
    assert len(calls) == 1 and "-ExecutionPolicy" not in calls[0]
    b.scan()
    assert len(calls) == 1  # той самий набір дисків — PowerShell не запускається вдруге
