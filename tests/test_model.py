from diskid.model import (Device, NO_SERIAL_NOTE, TEMPLATE_SERIAL_NOTE, device_as_text,
                          human_size, resolve_brand, serial_note_for, unescape_udev,
                          vendor_display)


def test_brand_from_vendor_and_aliases():
    assert resolve_brand(["Kingston"], ["DataTraveler 3.0"]) == "Kingston"
    assert resolve_brand(["JetFlash"], ["Transcend 32GB"]) == "Transcend"
    assert resolve_brand(["WD"], ["Elements 2621"]) == "Western Digital"
    assert vendor_display("Kingston Technology Co., Ltd") == "Kingston"


def test_brand_from_model_when_vendor_generic():
    assert resolve_brand(["USB"], ["SanDisk 3.2Gen1"]) == "SanDisk"
    assert resolve_brand(["ATA"], ["WDC WD10EZEX-08WN4A0"]) == "Western Digital"
    assert resolve_brand([""], ["ST1000DM003-1CH162"]) == "Seagate"
    assert resolve_brand(["NVMe"], ["Samsung SSD 970 EVO Plus 1TB"]) == "Samsung"
    assert resolve_brand(["ATA"], ["CT500MX500SSD1"]) == "Crucial"
    assert resolve_brand(["0x1af4"], [""]) == ""


def test_brand_from_usb_vid_last():
    assert resolve_brand(["General"], ["USB Flash Disk"], 0x0951) == "Kingston"
    assert resolve_brand(["General"], ["USB Flash Disk"], 0x090C) == ""  # контролер SMI


def test_generic_vendors():
    for v in ("General", "Generic", "USB2.0", "USB 3.0", "SMI Corporation", "  ", "Mass"):
        assert vendor_display(v) == "", v


def test_serial_notes():
    assert serial_note_for("") == NO_SERIAL_NOTE
    assert serial_note_for("0000000000000000") == TEMPLATE_SERIAL_NOTE
    assert serial_note_for("123456789ABCDEF") == TEMPLATE_SERIAL_NOTE
    assert serial_note_for("60A44C3FACC9E3B1B9C70B5D") == ""


def test_helpers():
    assert human_size(31004295168) == "31,0 ГБ"
    assert human_size(2000398934016) == "2,00 ТБ"
    assert human_size(500107862016) == "500 ГБ"
    assert human_size(0) == "—"
    assert unescape_udev(r"WDC\x20WD20SPZX-22UA7T0\x20\x20") == "WDC WD20SPZX-22UA7T0"


def test_text_export():
    d = Device(path="/dev/sdb", brand="Kingston", model="DataTraveler 3.0",
               serial="ABC123", size=31 * 10 ** 9, bus="USB", volumes=["E:"])
    text = device_as_text(d)
    assert "Марка: Kingston" in text and "Серійний номер: ABC123" in text
    assert d.title == "Kingston DataTraveler 3.0"
    assert Device(path="x", brand="Samsung", model="Samsung SSD 870").title == "Samsung SSD 870"
