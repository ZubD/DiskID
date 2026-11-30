"""Розбір структур Windows на штучних буферах (запускається на будь-якій ОС)."""
import struct

from diskid.backend_windows import (build_device, build_nvme_identify_query, looks_like_eui,
                                    parse_cim_json, parse_device_descriptor, parse_disk_size,
                                    parse_device_number, parse_nvme_identify, serial_from_pnp_id)


def make_desc(vendor=None, product=None, rev=None, serial=None, bus=7, removable=1):
    strings, offsets = b"", []
    for s in (vendor, product, rev, serial):
        if s is None:
            offsets.append(0)
            continue
        offsets.append(36 + len(strings))
        strings += s.encode("ascii") + b"\x00"
    total = 36 + len(strings)
    head = struct.pack("<IIBBBBIIIIII", 40, total, 0, 0, removable, 0, *offsets, bus, 0)
    return head + strings + b"\x00" * 64  # хвіст як у реальному буфері 4096 байт


def test_descriptor_usb_flash():
    d = parse_device_descriptor(make_desc("Kingston", "DataTraveler 3.0", "PMAP",
                                          "60A44C3FACC9E3B1B9C70B5D"))
    assert d == {"vendor": "Kingston", "product": "DataTraveler 3.0", "revision": "PMAP",
                 "serial": "60A44C3FACC9E3B1B9C70B5D", "bus": 7, "removable": True}


def test_descriptor_sata_without_vendor():
    raw = make_desc(None, "WDC WD10EZEX-08WN4A0", "01.01A01", "     WD-WCC6Y0ABCDEF", 11, 0)
    d = parse_device_descriptor(raw)
    assert d["vendor"] == "" and d["serial"] == "WD-WCC6Y0ABCDEF" and d["bus"] == 11
    dev = build_device(0, d, 1000204886016, ["C: «Система»"])
    assert dev.brand == "Western Digital" and dev.bus == "SATA" and not dev.external


def test_build_usb_and_fallback_to_pnp():
    d = parse_device_descriptor(make_desc("General", "USB Flash Disk", "1100", None))
    cim = {"Index": 2, "Model": "General USB Flash Disk USB Device", "SerialNumber": "",
           "PNPDeviceID": r"USBSTOR\DISK&VEN_GENERAL&PROD_USB_FLASH_DISK&REV_1100\0401396ECA4ADF63&0",
           "InterfaceType": "USB", "Size": 7811891200}
    dev = build_device(2, d, 7816478720, ["G:"], cim)
    assert dev.serial == "0401396ECA4ADF63" and dev.bus == "USB" and dev.external
    assert dev.path == r"\\.\PhysicalDrive2"


def test_windows_generated_pnp_serial():
    assert serial_from_pnp_id(r"USBSTOR\DISK&VEN_&PROD_&REV_\7&2A8E6F1&0") == ("", True)
    assert serial_from_pnp_id(r"SCSI\DISK&VEN_WD&PROD_X\7&1C8D&0&000000") == ("", False)
    d = parse_device_descriptor(make_desc("", "Flash Disk", "", None))
    dev = build_device(3, d, 4 * 10 ** 9, [], {"PNPDeviceID": r"USBSTOR\DISK&VEN_\6&1F&0"})
    assert dev.serial == "" and "тимчасовий" in dev.serial_note


def test_cim_only_device():
    rows = parse_cim_json('{"Index":4,"Model":"Kingston DataTraveler 3.0 USB Device",'
                          '"SerialNumber":"ABCDEF123","InterfaceType":"USB",'
                          '"MediaType":"Removable Media","Size":31000000000}')
    dev = build_device(4, None, 0, [], rows[4])
    assert (dev.brand, dev.model, dev.serial) == ("Kingston", "Kingston DataTraveler 3.0",
                                                  "ABCDEF123")
    assert dev.size == 31000000000 and dev.external


def test_geometry_and_number():
    geom = struct.pack("<qIIII", 121601, 12, 255, 63, 512) + struct.pack("<q", 1000204886016)
    assert parse_disk_size(geom) == 1000204886016
    assert parse_device_number(struct.pack("<III", 7, 2, 1)) == (7, 2)


def test_nvme_identify_roundtrip():
    q = build_nvme_identify_query(49)
    assert len(q) == 8 + 40 + 4096
    assert struct.unpack_from("<II", q, 0) == (49, 0)
    ident = bytearray(4096)
    ident[4:24] = b"S4EWNX0N123456      "
    ident[24:64] = b"Samsung SSD 970 EVO Plus 1TB".ljust(40)
    ident[64:72] = b"2B2QEXM7"
    resp = struct.pack("<II", 48, 48) + struct.pack("<10I", 3, 1, 1, 0, 40, 4096, 0, 0, 0, 0)
    resp += bytes(ident)
    assert parse_nvme_identify(resp) == ("S4EWNX0N123456", "Samsung SSD 970 EVO Plus 1TB",
                                         "2B2QEXM7")
    assert looks_like_eui("0025_3885_9130_7A3B.")
    assert not looks_like_eui("S4EWNX0N123456")
    desc = parse_device_descriptor(make_desc("NVMe", "Samsung SSD 970 EVO Plus 1TB", "2B2QEXM7",
                                             "0025_3885_9130_7A3B.", 17, 0))
    dev = build_device(0, desc, 10 ** 12, [], nvme=parse_nvme_identify(resp))
    assert dev.serial == "S4EWNX0N123456" and dev.brand == "Samsung"
    assert ("Ідентифікатор EUI-64", "0025_3885_9130_7A3B.") in dev.extra


# --- дерево PnP: серійний номер USB-пристрою -------------------------------

from diskid.backend_windows import (instance_from_interface_path, parse_usb_instance_id,  # noqa: E402
                                    same_serial, usb_from_chain)
from diskid.model import TEMPLATE_SERIAL_NOTE  # noqa: E402


def test_parse_usb_instance_id():
    info = parse_usb_instance_id(r"USB\VID_0951&PID_1666\E0D55E6CE785199A0F2B1C3D")
    assert (info["vid"], info["pid"], info["serial"], info["generated"]) == (
        0x0951, 0x1666, "E0D55E6CE785199A0F2B1C3D", False)
    gen = parse_usb_instance_id(r"USB\VID_090C&PID_1000\5&2A1B3C&0&3")
    assert gen["serial"] == "" and gen["generated"]
    assert parse_usb_instance_id(r"USB\VID_090C&PID_1000&MI_00\6&1F&0&0000") is None
    assert parse_usb_instance_id(r"USB\ROOT_HUB30\4&1A2B3C&0&0") is None
    assert parse_usb_instance_id(r"PCI\VEN_8086&DEV_A36D\3&11583659&0&A0") is None


def test_usb_from_chain_skips_interfaces_and_hubs():
    chain = [r"USB\VID_090C&PID_1000&MI_00\6&1F&0&0000",
             r"USB\VID_090C&PID_1000\AA00000000011234",
             r"USB\VID_05E3&PID_0610\5&1&0&1", r"USB\ROOT_HUB30\4&1A2B3C&0&0"]
    assert usb_from_chain(chain)["serial"] == "AA00000000011234"
    assert usb_from_chain([r"PCI\VEN_144D&DEV_A808\4&1&0&0"]) is None


def test_instance_from_interface_path():
    p = (r"\\?\usbstor#disk&ven_kingston&prod_datatraveler_3.0&rev_pmap"
         r"#e0d55e6ce785199a0f2b1c3d&0#{53f56307-b6bf-11d0-94f2-00a0c91efb8b}")
    assert instance_from_interface_path(p) == (
        r"usbstor\disk&ven_kingston&prod_datatraveler_3.0&rev_pmap\e0d55e6ce785199a0f2b1c3d&0")


def test_same_serial():
    assert same_serial("abc123", "ABC123")
    assert same_serial("575836314137344A4B314A35", "WX61A74JK1J5")  # HEX-рядок
    assert not same_serial("0000000005", "E0D55E6CE785199A")
    assert not same_serial("", "")


def test_kingston_controller_serial_replaced_by_usb_serial():
    """Випадок з реальної перевірки: драйвер віддає «0000000005», USBDeview — E0D55…"""
    desc = parse_device_descriptor(make_desc("Kingston", "DataTraveler 3.0", "PMAP",
                                             "0000000005", 7, 1))
    usb = parse_usb_instance_id(r"USB\VID_0951&PID_1666\E0D55E6CE785199A0F2B1C3D")
    dev = build_device(1, desc, 62 * 10 ** 9, ["D: «KINGSTON»"], usb=usb)
    assert dev.serial == "E0D55E6CE785199A0F2B1C3D"
    assert dev.extra == [] and dev.serial_note == ""
    assert (dev.brand, dev.model, dev.bus) == ("Kingston", "DataTraveler 3.0", "USB")


def test_enclosure_shows_inner_disk_serial():
    desc = parse_device_descriptor(make_desc("WD", "Elements 2621", "1026",
                                             "WD-WX61A174JK1J", 7, 0))
    usb = parse_usb_instance_id(r"USB\VID_1058&PID_2621\575836314137344A4B314A35")
    dev = build_device(5, desc, 2 * 10 ** 12, [], usb=usb)
    assert dev.serial == "575836314137344A4B314A35"
    assert dev.extra == [("С/н диска всередині адаптера", "WD-WX61A174JK1J")]


def test_usb_without_serial():
    desc = parse_device_descriptor(make_desc("General", "USB Flash Disk", "1100",
                                             "0000000005", 7, 1))
    usb = parse_usb_instance_id(r"USB\VID_090C&PID_1000\5&2A1B3C&0&3")
    dev = build_device(4, desc, 8 * 10 ** 9, [], usb=usb)
    assert dev.serial == "" and "тимчасовий" in dev.serial_note


def test_controller_serial_is_template():
    from diskid.model import serial_note_for
    assert serial_note_for("0000000005") == TEMPLATE_SERIAL_NOTE
    assert serial_note_for("000000000123") == ""
