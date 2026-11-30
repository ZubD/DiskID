r"""Windows 10/11: запити до драйвера накопичувача через DeviceIoControl.

Диск відкривається з нульовими правами доступу (лише запит властивостей),
тому права адміністратора не потрібні і вміст носія не читається.

Серійний номер USB-носія береться з ідентифікатора батьківського USB-пристрою
в дереві PnP (CfgMgr32: USB\VID_xxxx&PID_xxxx\<серійний номер>) — так само,
як у USBDeview і в Linux/macOS. Відповідь драйвера накопичувача
(STORAGE_DEVICE_DESCRIPTOR) для USB-флешок часто містить інший, внутрішній
номер контролера (наприклад, «0000000005»).
Резервне джерело — WMI (клас Win32_DiskDrive) через PowerShell.

Функції розбору буферів (parse_*) не залежать від ОС і покриті тестами.
"""
from __future__ import annotations

import ctypes
import json
import re
import struct
import uuid
from typing import Dict, List, Optional, Tuple

from .model import Device, clean, first, resolve_brand, serial_note_for

IOCTL_STORAGE_QUERY_PROPERTY = 0x002D1400
IOCTL_DISK_GET_DRIVE_GEOMETRY_EX = 0x000700A0
IOCTL_STORAGE_GET_DEVICE_NUMBER = 0x002D1080
FILE_DEVICE_DISK = 0x07
MAX_DRIVES = 64

BUS_TYPES = {
    1: "SCSI", 2: "ATAPI", 3: "ATA", 4: "IEEE 1394", 5: "SSA", 6: "Fibre Channel",
    7: "USB", 8: "RAID", 9: "iSCSI", 10: "SAS", 11: "SATA", 12: "SD", 13: "MMC",
    14: "Віртуальний", 15: "Віртуальний (файл)", 16: "Storage Spaces", 17: "NVMe",
    18: "SCM", 19: "UFS",
}
BUS_USB = 7
BUS_NVME = 17
EXTERNAL_BUSES = {4, 7, 12, 13}


# ---------------------------------------------------------------------------
# Розбір структур (без залежності від Windows)
# ---------------------------------------------------------------------------

def _cstr(buf: bytes, off: int, limit: int) -> str:
    if off == 0 or off == 0xFFFFFFFF or off >= limit:
        return ""
    end = buf.find(b"\x00", off, limit)
    if end < 0:
        end = limit
    return clean(buf[off:end].decode("latin-1", "replace"))


def parse_device_descriptor(buf: bytes) -> Optional[dict]:
    """Розбирає STORAGE_DEVICE_DESCRIPTOR."""
    if len(buf) < 36:
        return None
    (_version, size, _dtype, _dmod, removable, _cq, v_off, p_off, r_off, s_off,
     bus) = struct.unpack_from("<IIBBBBIIIII", buf, 0)
    if size < 36:
        return None
    limit = min(size, len(buf))
    return {
        "vendor": _cstr(buf, v_off, limit),
        "product": _cstr(buf, p_off, limit),
        "revision": _cstr(buf, r_off, limit),
        "serial": _cstr(buf, s_off, limit),
        "bus": bus,
        "removable": bool(removable),
    }


def parse_disk_size(buf: bytes) -> int:
    """DISK_GEOMETRY_EX: DiskSize іде одразу після DISK_GEOMETRY (24 байти)."""
    if len(buf) < 32:
        return 0
    return struct.unpack_from("<q", buf, 24)[0]


def parse_device_number(buf: bytes) -> Optional[Tuple[int, int]]:
    """STORAGE_DEVICE_NUMBER → (тип пристрою, номер диска)."""
    if len(buf) < 12:
        return None
    dtype, number, _part = struct.unpack_from("<III", buf, 0)
    return dtype, number


NVME_QUERY_HEADER = 8          # FIELD_OFFSET(STORAGE_PROPERTY_QUERY, AdditionalParameters)
NVME_PSD_SIZE = 40             # sizeof(STORAGE_PROTOCOL_SPECIFIC_DATA)
NVME_DATA_SIZE = 4096


def build_nvme_identify_query(property_id: int) -> bytes:
    """Запит NVMe Identify Controller (CNS=1) через IOCTL_STORAGE_QUERY_PROPERTY."""
    header = struct.pack("<II", property_id, 0)  # PropertyStandardQuery
    psd = struct.pack("<10I", 3, 1, 1, 0, NVME_PSD_SIZE, NVME_DATA_SIZE, 0, 0, 0, 0)
    return header + psd + b"\x00" * NVME_DATA_SIZE


def parse_nvme_identify(buf: bytes) -> Optional[Tuple[str, str, str]]:
    """Повертає (серійний номер, модель, прошивка) з відповіді NVMe Identify."""
    if len(buf) < 8 + NVME_PSD_SIZE:
        return None
    data_off, data_len = struct.unpack_from("<II", buf, 8 + 16)
    base = 8 + data_off
    if data_len < 72 or base + 72 > len(buf):
        return None
    sn = clean(buf[base + 4:base + 24].decode("latin-1", "replace"))
    mn = clean(buf[base + 24:base + 64].decode("latin-1", "replace"))
    fr = clean(buf[base + 64:base + 72].decode("latin-1", "replace"))
    if not sn:
        return None
    return sn, mn, fr


def looks_like_eui(serial: str) -> bool:
    """Windows для NVMe інколи віддає EUI-64 («0025_3885_...») замість серійного номера."""
    return bool(re.fullmatch(r"([0-9A-Fa-f]{4}_){3,}[0-9A-Fa-f]{4}\.?", clean(serial)))


def same_serial(a: str, b: str) -> bool:
    """Чи це той самий номер (з урахуванням регістру і HEX-кодування рядка)."""
    a, b = clean(a).upper(), clean(b).upper()
    if not a or not b:
        return False
    if a == b:
        return True
    for x, y in ((a, b), (b, a)):
        if len(x) % 2 == 0 and re.fullmatch(r"[0-9A-F]+", x):
            try:
                if clean(bytes.fromhex(x).decode("ascii")).upper() == y:
                    return True
            except ValueError:
                pass
    return False


def serial_from_pnp_id(pnp_id: str) -> Tuple[str, bool]:
    """Серійний номер з PNPDeviceID носія USBSTOR.

    Повертає (номер, згенеровано_Windows). Якщо другий символ останнього
    фрагмента — «&», ідентифікатор створила сама Windows, бо пристрій
    не має власного серійного номера.
    """
    pnp_id = clean(pnp_id)
    if not pnp_id.upper().startswith("USBSTOR\\"):
        return "", False
    last = pnp_id.split("\\")[-1]
    if len(last) > 1 and last[1] == "&":
        return "", True
    return re.sub(r"&\d+$", "", last), False


GUID_DEVINTERFACE_DISK = "{53F56307-B6BF-11D0-94F2-00A0C91EFB8B}"
DEVPKEY_DEVICE_INSTANCEID = ("{78C34FC8-104A-4ACA-9EA4-524D52996E57}", 256)
CR_SUCCESS = 0x00
CR_BUFFER_SMALL = 0x1A


class GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


class DEVPROPKEY(ctypes.Structure):
    _fields_ = [("fmtid", GUID), ("pid", ctypes.c_uint32)]


def make_guid(text: str) -> GUID:
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


_USB_INSTANCE = re.compile(r"^USB\\VID_([0-9A-F]{4})&PID_([0-9A-F]{4})(&[^\\]*)?\\(.+)$", re.I)


def parse_usb_instance_id(instance_id: str) -> Optional[dict]:
    """USB\\VID_0951&PID_1666\\E0D55E6CE785… → VID, PID і серійний номер.

    Інтерфейси складених пристроїв (…&MI_00\\…) пропускаються. Якщо другий
    символ останнього фрагмента — «&», ідентифікатор згенерувала Windows,
    бо пристрій не має власного серійного номера.
    """
    m = _USB_INSTANCE.match(clean(instance_id))
    if not m or m.group(3):
        return None
    tail = m.group(4)
    generated = len(tail) > 1 and tail[1] == "&"
    return {"vid": int(m.group(1), 16), "pid": int(m.group(2), 16),
            "serial": "" if generated else tail, "generated": generated,
            "instance": clean(instance_id)}


def usb_from_chain(parents: List[str]) -> Optional[dict]:
    """Найближчий USB-пристрій серед предків диска в дереві PnP."""
    for inst in parents:
        info = parse_usb_instance_id(inst)
        if info:
            return info
    return None


def instance_from_interface_path(path: str) -> str:
    """\\\\?\\usbstor#disk&ven_x#123&0#{guid} → USBSTOR\\DISK&VEN_X\\123&0 (резервний спосіб)."""
    p = path[4:] if path.startswith("\\\\?\\") else path
    p = re.sub(r"#\{[0-9A-Fa-f-]+\}$", "", p)
    return p.replace("#", "\\")


def parse_cim_json(text: str) -> Dict[int, dict]:
    text = (text or "").strip().lstrip("\ufeff")
    if not text:
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        return {}
    if isinstance(data, dict):
        data = [data]
    result = {}
    for row in data or []:
        try:
            result[int(row.get("Index"))] = row
        except (TypeError, ValueError, AttributeError):
            continue
    return result


CIM_COMMAND = (
    "$ErrorActionPreference='SilentlyContinue';"
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "Get-CimInstance -ClassName Win32_DiskDrive | "
    "Select-Object Index,Model,SerialNumber,PNPDeviceID,InterfaceType,MediaType,Size | "
    "ConvertTo-Json -Compress"
)

# Розширений запит для діагностики: три незалежні джерела для звірки номерів.
DIAG_COMMAND = (
    "$ErrorActionPreference='SilentlyContinue';"
    "[Console]::OutputEncoding=[Text.Encoding]::UTF8;"
    "$r=[ordered]@{};"
    "$r.Win32_DiskDrive=@(Get-CimInstance -ClassName Win32_DiskDrive | Select-Object "
    "Index,Model,SerialNumber,PNPDeviceID,InterfaceType,MediaType,Size,FirmwareRevision);"
    "$r.MSFT_PhysicalDisk=@(Get-CimInstance -Namespace root/Microsoft/Windows/Storage "
    "-ClassName MSFT_PhysicalDisk | Select-Object "
    "DeviceId,FriendlyName,Manufacturer,Model,SerialNumber,BusType,MediaType,Size);"
    "$r.PnP=@(Get-CimInstance -ClassName Win32_PnPEntity | Where-Object "
    "{ $_.PNPClass -in @('DiskDrive','USB','SCSIAdapter') } | Select-Object "
    "Name,PNPClass,PNPDeviceID,Manufacturer,Status);"
    "$r | ConvertTo-Json -Depth 4 -Compress"
)


def build_device(number: int, desc: Optional[dict], size: int, volumes: List[str],
                 cim: Optional[dict] = None,
                 nvme: Optional[Tuple[str, str, str]] = None,
                 usb: Optional[dict] = None) -> Device:
    """Збирає Device з результатів IOCTL, дерева PnP і (необов'язково) WMI."""
    desc = desc or {}
    cim = cim or {}
    bus_code = desc.get("bus", 0)
    iface = clean(cim.get("InterfaceType")).upper()
    if not bus_code and iface == "USB":
        bus_code = BUS_USB

    d = Device(path=r"\\.\PhysicalDrive%d" % number, size=size or int(cim.get("Size") or 0),
               volumes=list(volumes))
    d.bus = BUS_TYPES.get(bus_code, iface or "")
    media = clean(cim.get("MediaType")).lower()
    d.external = (bus_code in EXTERNAL_BUSES or bool(desc.get("removable"))
                  or "removable" in media or "external" in media)
    d.revision = desc.get("revision", "")

    vendor = desc.get("vendor", "")
    product = desc.get("product", "")
    cim_model = re.sub(r"\s+(USB|SCSI|ATA)\s+Device$", "", clean(cim.get("Model")), flags=re.I)
    d.model = first(product, cim_model)

    desc_serial = clean(desc.get("serial"))
    generated = False
    if usb is not None:
        # USB-носій: основний номер — з USB-дескриптора (як у USBDeview, Linux, macOS)
        d.bus = "USB"
        d.external = True
        serial = usb.get("serial", "")
        generated = bool(usb.get("generated"))
        # Номер від накопичувача показуємо окремо лише для дисків у USB-адаптерах:
        # у флешок (знімний носій) там зазвичай внутрішній номер контролера.
        inner = desc_serial if (desc_serial and not same_serial(desc_serial, serial)
                                and not desc.get("removable")
                                and not serial_note_for(desc_serial)) else ""
        if inner and serial:
            d.extra.append(("С/н диска всередині адаптера", inner))
        elif inner:
            serial, generated = inner, False
    else:
        serial = desc_serial
        if not serial:
            serial = clean(cim.get("SerialNumber"))
        if not serial:
            serial, generated = serial_from_pnp_id(cim.get("PNPDeviceID", ""))

    if nvme and (not serial or looks_like_eui(serial)):
        if serial:
            d.extra.append(("Ідентифікатор EUI-64", serial))
        serial = nvme[0]
        d.model = first(nvme[1], d.model)
        d.revision = first(nvme[2], d.revision)

    d.serial = serial
    d.serial_note = serial_note_for(serial)
    if not serial and generated:
        d.serial_note = ("Носій не має заводського серійного номера "
                         "(Windows призначила йому тимчасовий ідентифікатор).")
    d.brand = resolve_brand([vendor], [d.model, cim_model], (usb or {}).get("vid"))
    return d


# ---------------------------------------------------------------------------
# Взаємодія з Windows
# ---------------------------------------------------------------------------

class WindowsBackend:
    name = "windows"

    def __init__(self):
        import ctypes
        from ctypes import wintypes as wt

        self.ct = ctypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32 = k32
        k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, wt.LPVOID,
                                    wt.DWORD, wt.DWORD, wt.HANDLE]
        k32.CreateFileW.restype = wt.HANDLE
        k32.DeviceIoControl.argtypes = [wt.HANDLE, wt.DWORD, wt.LPVOID, wt.DWORD,
                                        wt.LPVOID, wt.DWORD, ctypes.POINTER(wt.DWORD),
                                        wt.LPVOID]
        k32.DeviceIoControl.restype = wt.BOOL
        k32.CloseHandle.argtypes = [wt.HANDLE]
        k32.CloseHandle.restype = wt.BOOL
        k32.GetLogicalDrives.restype = wt.DWORD
        k32.GetDriveTypeW.argtypes = [wt.LPCWSTR]
        k32.GetDriveTypeW.restype = wt.UINT
        k32.GetVolumeInformationW.argtypes = [wt.LPCWSTR, wt.LPWSTR, wt.DWORD,
                                              ctypes.POINTER(wt.DWORD), ctypes.POINTER(wt.DWORD),
                                              ctypes.POINTER(wt.DWORD), wt.LPWSTR, wt.DWORD]
        k32.GetVolumeInformationW.restype = wt.BOOL
        k32.SetErrorMode.argtypes = [wt.UINT]
        k32.SetErrorMode.restype = wt.UINT
        # Не показувати системні вікна «Вставте диск» для порожніх кардрідерів.
        k32.SetErrorMode(0x0001 | 0x8000)  # SEM_FAILCRITICALERRORS | SEM_NOOPENFILEERRORBOX
        self.wt = wt
        self.invalid = ctypes.c_void_p(-1).value
        self.cm = self._load_cfgmgr32()
        self._cim_cache: Dict[object, Dict[int, dict]] = {}

    def _load_cfgmgr32(self):
        ct = self.ct
        try:
            cm = ct.WinDLL("cfgmgr32")
        except OSError:
            return None
        u32, pu32 = ct.c_uint32, ct.POINTER(ct.c_uint32)
        cm.CM_Get_Device_Interface_List_SizeW.argtypes = [pu32, ct.POINTER(GUID),
                                                          ct.c_wchar_p, u32]
        cm.CM_Get_Device_Interface_ListW.argtypes = [ct.POINTER(GUID), ct.c_wchar_p,
                                                     ct.c_void_p, u32, u32]
        cm.CM_Get_Device_Interface_PropertyW.argtypes = [ct.c_wchar_p, ct.POINTER(DEVPROPKEY),
                                                         pu32, ct.c_void_p, pu32, u32]
        cm.CM_Locate_DevNodeW.argtypes = [pu32, ct.c_wchar_p, u32]
        cm.CM_Get_Parent.argtypes = [pu32, u32, u32]
        cm.CM_Get_Device_IDW.argtypes = [u32, ct.c_void_p, u32, u32]
        for fn in ("CM_Get_Device_Interface_List_SizeW", "CM_Get_Device_Interface_ListW",
                   "CM_Get_Device_Interface_PropertyW", "CM_Locate_DevNodeW", "CM_Get_Parent",
                   "CM_Get_Device_IDW"):
            getattr(cm, fn).restype = u32
        return cm

    # -- дерево PnP (CfgMgr32) ---------------------------------------------
    def _disk_interfaces(self) -> List[str]:
        """Шляхи всіх присутніх інтерфейсів класу «диск»."""
        ct = self.ct
        guid = make_guid(GUID_DEVINTERFACE_DISK)
        for _attempt in range(3):
            size = ct.c_uint32(0)
            if self.cm.CM_Get_Device_Interface_List_SizeW(ct.byref(size), ct.byref(guid),
                                                          None, 0) != CR_SUCCESS:
                return []
            if size.value <= 1:
                return []
            buf = ct.create_unicode_buffer(size.value)
            rc = self.cm.CM_Get_Device_Interface_ListW(ct.byref(guid), None, buf, size.value, 0)
            if rc == CR_SUCCESS:
                return [p for p in buf[:size.value].split("\x00") if p]
            if rc != CR_BUFFER_SMALL:
                return []
        return []

    def _instance_id(self, interface_path: str) -> str:
        ct = self.ct
        key = DEVPROPKEY(make_guid(DEVPKEY_DEVICE_INSTANCEID[0]), DEVPKEY_DEVICE_INSTANCEID[1])
        prop_type = ct.c_uint32(0)
        size = ct.c_uint32(1024)
        buf = ct.create_string_buffer(size.value)
        rc = self.cm.CM_Get_Device_Interface_PropertyW(interface_path, ct.byref(key),
                                                       ct.byref(prop_type), buf,
                                                       ct.byref(size), 0)
        if rc == CR_SUCCESS and size.value >= 2:
            return buf.raw[:size.value].decode("utf-16-le", "replace").split("\x00")[0]
        return instance_from_interface_path(interface_path)

    def _parents(self, instance_id: str, depth: int = 4) -> List[str]:
        """Ідентифікатори предків вузла PnP: батько, дід, …"""
        ct = self.ct
        node = ct.c_uint32(0)
        if self.cm.CM_Locate_DevNodeW(ct.byref(node), instance_id, 0) != CR_SUCCESS:
            return []
        chain = []
        for _level in range(depth):
            parent = ct.c_uint32(0)
            if self.cm.CM_Get_Parent(ct.byref(parent), node.value, 0) != CR_SUCCESS:
                break
            buf = ct.create_unicode_buffer(512)
            if self.cm.CM_Get_Device_IDW(parent.value, buf, 512, 0) != CR_SUCCESS:
                break
            chain.append(buf.value)
            node = parent
        return chain

    def _pnp_disks(self) -> Dict[int, dict]:
        """Номер диска → {інтерфейс, ідентифікатор PnP, предки, дані USB}."""
        result: Dict[int, dict] = {}
        if self.cm is None:
            return result
        for path in self._disk_interfaces():
            h = self._open(path)
            if not h:
                continue
            try:
                raw = self._ioctl(h, IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 64)
            finally:
                self.k32.CloseHandle(h)
            num = parse_device_number(raw) if raw else None
            if not num or num[0] != FILE_DEVICE_DISK:
                continue
            inst = self._instance_id(path)
            parents = self._parents(inst) if inst else []
            result[num[1]] = {"interface": path, "instance": inst, "parents": parents,
                              "usb": usb_from_chain(parents)}
        return result

    # -- низький рівень ---------------------------------------------------
    def _last_error(self) -> int:
        try:
            return self.ct.get_last_error()
        except AttributeError:  # не Windows (тести)
            return 0

    def _open_ex(self, path: str):
        """Відкриває пристрій з нульовими правами доступу: лише запит властивостей."""
        h = self.k32.CreateFileW(path, 0, 0x1 | 0x2, None, 3, 0, None)  # OPEN_EXISTING
        if not h or h == self.invalid:
            return None, self._last_error()
        return h, 0

    def _open(self, path: str):
        return self._open_ex(path)[0]

    def _ioctl_ex(self, h, code: int, in_bytes: bytes = b"", out_size: int = 4096):
        ct = self.ct
        in_buf = ct.create_string_buffer(in_bytes, len(in_bytes)) if in_bytes else None
        out_buf = ct.create_string_buffer(out_size)
        returned = self.wt.DWORD(0)
        ok = self.k32.DeviceIoControl(h, code, in_buf, len(in_bytes), out_buf, out_size,
                                      ct.byref(returned), None)
        if not ok:
            return None, self._last_error()
        return (out_buf.raw[:returned.value] if returned.value else out_buf.raw), 0

    def _ioctl(self, h, code: int, in_bytes: bytes = b"", out_size: int = 4096) -> Optional[bytes]:
        return self._ioctl_ex(h, code, in_bytes, out_size)[0]

    def _descriptor_raw(self, h):
        query = struct.pack("<IIB3x", 0, 0, 0)  # StorageDeviceProperty, PropertyStandardQuery
        return self._ioctl_ex(h, IOCTL_STORAGE_QUERY_PROPERTY, query, 4096)

    def _descriptor(self, h) -> Optional[dict]:
        raw = self._descriptor_raw(h)[0]
        return parse_device_descriptor(raw) if raw else None

    def _size(self, h) -> int:
        raw = self._ioctl(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, b"", 256)
        return parse_disk_size(raw) if raw else 0

    def _nvme(self, h) -> Optional[Tuple[str, str, str]]:
        for prop in (49, 50):  # StorageAdapter/DeviceProtocolSpecificProperty
            q = build_nvme_identify_query(prop)
            raw = self._ioctl(h, IOCTL_STORAGE_QUERY_PROPERTY, q, len(q))
            if raw:
                res = parse_nvme_identify(raw)
                if res:
                    return res
        return None

    def _letters(self) -> List[str]:
        mask = self.k32.GetLogicalDrives()
        return [chr(ord("A") + i) for i in range(26) if (mask >> i) & 1]

    def _volume_info(self, letter: str) -> dict:
        info = {"тип": self.k32.GetDriveTypeW(letter + ":\\")}
        if info["тип"] not in (2, 3):  # лише REMOVABLE і FIXED
            return info
        h, err = self._open_ex("\\\\.\\%s:" % letter)
        if not h:
            info["помилка відкриття"] = err
            return info
        try:
            raw, err = self._ioctl_ex(h, IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 64)
        finally:
            self.k32.CloseHandle(h)
        num = parse_device_number(raw) if raw else None
        if num is None:
            info["помилка IOCTL_STORAGE_GET_DEVICE_NUMBER"] = err
            return info
        info["тип пристрою"], info["номер диска"] = num
        label_buf = self.ct.create_unicode_buffer(261)
        ok = self.k32.GetVolumeInformationW(letter + ":\\", label_buf, 261,
                                            None, None, None, None, 0)
        info["мітка"] = clean(label_buf.value) if ok else ""
        return info

    def _volumes(self) -> Dict[int, List[str]]:
        result: Dict[int, List[str]] = {}
        for letter in self._letters():
            info = self._volume_info(letter)
            if info.get("тип пристрою") != FILE_DEVICE_DISK:
                continue
            label = info.get("мітка", "")
            result.setdefault(info["номер диска"], []).append(
                "%s: «%s»" % (letter, label) if label else "%s:" % letter)
        return result

    def _powershell(self, command: str, timeout: int = 25):
        from .diagnostics import run_command
        args = ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command]
        return args, run_command(args, timeout=timeout, creationflags=0x08000000)  # без вікна

    def _cim(self, key) -> Dict[int, dict]:
        if key in self._cim_cache:
            return self._cim_cache[key]
        _args, (_rc, out, _err) = self._powershell(CIM_COMMAND)
        rows = parse_cim_json(out.decode("utf-8", "replace"))
        self._cim_cache = {key: rows}
        return rows

    # -- діагностика ------------------------------------------------------
    def raw_diagnostics(self):
        return [
            ("Windows: версія", self._diag_version),
            ("Windows: фізичні диски (DeviceIoControl)", self._diag_drives),
            ("Windows: томи і літери дисків", self._diag_volumes),
            ("Windows: дерево PnP дисків (CfgMgr32)", self._diag_pnp),
            ("Windows: WMI — Win32_DiskDrive, MSFT_PhysicalDisk, PnP (PowerShell)",
             self._diag_wmi),
        ]

    def _diag_version(self):
        import platform
        import sys
        info = {"win32_ver": platform.win32_ver()}
        if hasattr(platform, "win32_edition"):
            info["edition"] = platform.win32_edition()
        if hasattr(sys, "getwindowsversion"):
            info["getwindowsversion"] = str(sys.getwindowsversion())
        return info

    def _diag_drives(self) -> str:
        from .diagnostics import hexdump
        out = []
        for n in range(MAX_DRIVES):
            path = r"\\.\PhysicalDrive%d" % n
            h, err = self._open_ex(path)
            if not h:
                if err not in (0, 2, 3):  # «не знайдено» — нормально для вільних номерів
                    out.append("%s: CreateFile — код помилки %d" % (path, err))
                continue
            try:
                out.append("--- %s" % path)
                raw, err = self._descriptor_raw(h)
                desc = parse_device_descriptor(raw) if raw else None
                if raw:
                    size = struct.unpack_from("<I", raw, 4)[0] if len(raw) >= 8 else len(raw)
                    out.append("STORAGE_DEVICE_DESCRIPTOR (розібрано): %s" % json.dumps(
                        desc, ensure_ascii=False))
                    out.append(hexdump(raw[:max(36, min(size, len(raw)))]))
                else:
                    out.append("STORAGE_DEVICE_DESCRIPTOR: код помилки %d" % err)
                raw, err = self._ioctl_ex(h, IOCTL_DISK_GET_DRIVE_GEOMETRY_EX, b"", 256)
                if raw:
                    out.append("DISK_GEOMETRY_EX: розмір %d байт" % parse_disk_size(raw))
                    out.append(hexdump(raw[:32]))
                else:
                    out.append("DISK_GEOMETRY_EX: код помилки %d "
                               "(21 — немає носія в пристрої)" % err)
                if desc and desc.get("bus") == BUS_NVME:
                    for prop in (49, 50):
                        q = build_nvme_identify_query(prop)
                        raw, err = self._ioctl_ex(h, IOCTL_STORAGE_QUERY_PROPERTY, q, len(q))
                        if raw:
                            out.append("NVMe Identify (PropertyId %d): %s" % (
                                prop, parse_nvme_identify(raw)))
                            out.append(hexdump(raw[:8 + 40 + 80]))
                        else:
                            out.append("NVMe Identify (PropertyId %d): код помилки %d" % (
                                prop, err))
            finally:
                self.k32.CloseHandle(h)
        return "\n".join(out) or "Жодного фізичного диска не вдалося відкрити."

    def _diag_volumes(self):
        types = {0: "невідомий", 1: "немає кореня", 2: "знімний", 3: "фіксований",
                 4: "мережевий", 5: "CD/DVD", 6: "RAM-диск"}
        result = {}
        for letter in self._letters():
            info = self._volume_info(letter)
            info["тип"] = "%s (%s)" % (info["тип"], types.get(info["тип"], "?"))
            result[letter + ":"] = info
        return result

    def _diag_pnp(self):
        if self.cm is None:
            return "cfgmgr32.dll недоступна"
        return {"PhysicalDrive%d" % n: info for n, info in sorted(self._pnp_disks().items())}

    def _diag_wmi(self) -> str:
        from .diagnostics import format_command
        args, result = self._powershell(DIAG_COMMAND, timeout=60)
        rc, out, err = result
        try:  # гарне форматування JSON, якщо вдасться
            parsed = json.loads(out.decode("utf-8", "replace").strip().lstrip("\ufeff"))
            out = json.dumps(parsed, ensure_ascii=False, indent=2).encode("utf-8")
        except ValueError:
            pass
        return format_command(args[:-1] + ["<запит WMI>"], (rc, out, err))

    # -- інтерфейс бекенда ------------------------------------------------
    def signature(self):
        present = []
        for n in range(MAX_DRIVES):
            h = self._open(r"\\.\PhysicalDrive%d" % n)
            if h:
                try:
                    present.append((n, self._size(h)))
                finally:
                    self.k32.CloseHandle(h)
        return (self.k32.GetLogicalDrives(), tuple(present))

    def scan(self) -> List[Device]:
        volumes = self._volumes()
        found = []
        for n in range(MAX_DRIVES):
            h = self._open(r"\\.\PhysicalDrive%d" % n)
            if not h:
                continue
            try:
                desc = self._descriptor(h)
                size = self._size(h)
                nvme = None
                if desc and desc.get("bus") == BUS_NVME and (
                        not desc.get("serial") or looks_like_eui(desc.get("serial", ""))):
                    nvme = self._nvme(h)
            finally:
                self.k32.CloseHandle(h)
            found.append((n, desc, size, nvme))

        try:
            pnp = self._pnp_disks()
        except Exception:  # без дерева PnP працюємо за даними драйвера і WMI
            pnp = {}

        def usb_of(n):
            return (pnp.get(n) or {}).get("usb")

        # WMI — лише якщо чогось не вистачає (запуск PowerShell триває ~1 с).
        need_cim = not found or any(size and not usb_of(n) and not (desc or {}).get("serial")
                                    for n, desc, size, _ in found)
        cim = self._cim(tuple((n, s) for n, _, s, _ in found)) if need_cim else {}

        devices = []
        for n, desc, size, nvme in found:
            row = cim.get(n)
            if not size and not int((row or {}).get("Size") or 0):
                continue  # порожній кардрідер або носій без даних
            devices.append(build_device(n, desc, size, volumes.get(n, []), row, nvme,
                                        usb_of(n)))
        # Диски, яких не вдалося відкрити (наприклад, через політики), — за даними WMI.
        seen = {n for n, _, _, _ in found}
        for n, row in sorted(cim.items()):
            if n not in seen and int(row.get("Size") or 0):
                devices.append(build_device(n, None, 0, volumes.get(n, []), row))
        return devices
