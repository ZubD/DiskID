"""Спільна модель даних і нормалізація назв виробників.

Модуль не залежить від операційної системи, тому його логіку можна
перевіряти автоматичними тестами на будь-якій платформі.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Tuple


@dataclass
class Device:
    """Один фізичний носій (флеш-накопичувач, жорсткий диск, SSD, карта)."""

    path: str                      # системне ім'я: \\.\PhysicalDrive2, /dev/sdb, disk4
    brand: str = ""                # марка (виробник)
    model: str = ""                # модель
    serial: str = ""               # серійний номер
    serial_note: str = ""          # пояснення щодо серійного номера (якщо потрібне)
    size: int = 0                  # ємність, байт
    bus: str = ""                  # тип підключення: USB, SATA, NVMe, SD ...
    external: bool = False         # зовнішній / знімний носій
    revision: str = ""             # версія мікропрограми
    volumes: List[str] = field(default_factory=list)            # томи / точки монтування
    extra: List[Tuple[str, str]] = field(default_factory=list)  # додаткові ідентифікатори

    @property
    def key(self) -> Tuple[str, str, str, int]:
        return (self.path, self.serial, self.model, self.size)

    @property
    def title(self) -> str:
        brand = self.brand or ""
        model = self.model or ""
        if brand and model.lower().startswith(brand.lower()):
            return model
        text = (brand + " " + model).strip()
        return text or "Невідомий носій"


# ---------------------------------------------------------------------------
# Очищення рядків
# ---------------------------------------------------------------------------

_CTRL = re.compile(r"[\x00-\x1f\x7f]")


def clean(value: Optional[str]) -> str:
    """Прибирає керівні символи, зайві пробіли та обрамлення."""
    if value is None:
        return ""
    if isinstance(value, bytes):
        value = value.decode("latin-1", "replace")
    value = _CTRL.sub("", str(value))
    return re.sub(r"\s{2,}", " ", value).strip()


_HEX_ESC = re.compile(r"\\x([0-9a-fA-F]{2})")


def unescape_udev(value: str) -> str:
    """Декодує екрановані udev-послідовності на зразок ``\\x20``."""
    if not value:
        return ""
    raw = _HEX_ESC.sub(lambda m: chr(int(m.group(1), 16)), value)
    return clean(raw)


# ---------------------------------------------------------------------------
# Виробники
# ---------------------------------------------------------------------------

def _norm(value: str) -> str:
    return re.sub(r"[^A-Z0-9 ]", "", clean(value).upper()).strip()


# Рядки, які повідомляють контролери «безіменних» носіїв замість марки.
GENERIC_VENDORS = {
    "", "ATA", "USB", "USB DISK", "USBDISK", "UDISK", "DISK", "GENERIC", "GENERAL",
    "MASS", "MASS STORAGE", "STORAGE", "FLASH", "FLASH DISK", "FLASHDISK",
    "VENDOR", "VENDORCO", "SMI", "SMI CORPORATION", "ALCOR", "ALCORMICRO",
    "ALCOR MICRO", "ALCOR MICRO CORP", "CHIPSBNK", "CHIPSBANK", "INNOSTOR",
    "JMICRON", "ASMEDIA", "ASMT", "REALTEK", "GENESYS", "GENESYS LOGIC",
    "INITIO", "NVME", "STANDARD DISK DRIVES", "NONAME", "NO NAME", "UNKNOWN",
    "SCSI", "LINUX", "QEMU", "VIRTIO", "MSFT", "IS917", "IS903", "SILICON MOTION",
    "PHISON", "USB 20", "USB20", "USB 30", "USB30", "USB 31", "USB31", "USB 32",
    "MASS STORAGE DEVICE", "USB MASS STORAGE", "USB STORAGE", "GENERIC FLASH DISK",
}

# Відомі «сирі» назви виробників → охайна назва марки.
VENDOR_ALIASES = {
    "WDC": "Western Digital", "WD": "Western Digital", "WESTERN DIGITAL": "Western Digital",
    "SEAGATE": "Seagate", "TOSHIBA": "Toshiba", "KIOXIA": "Kioxia",
    "KINGSTON": "Kingston", "KINGSTON TECHNOLOGY": "Kingston",
    "SANDISK": "SanDisk", "SAMSUNG": "Samsung", "JETFLASH": "Transcend",
    "TRANSCEND": "Transcend", "ADATA": "ADATA", "XPG": "ADATA", "HGST": "HGST",
    "HITACHI": "Hitachi", "HP": "HP", "HPE": "HPE", "DELL": "Dell", "LENOVO": "Lenovo",
    "IBM": "IBM", "LEXAR": "Lexar", "PNY": "PNY", "VERBATIM": "Verbatim",
    "APACER": "Apacer", "NETAC": "Netac", "GOODRAM": "Goodram", "PATRIOT": "Patriot",
    "INTENSO": "Intenso", "CORSAIR": "Corsair", "CRUCIAL": "Crucial", "MICRON": "Micron",
    "INTEL": "Intel", "MAXTOR": "Maxtor", "FUJITSU": "Fujitsu", "LACIE": "LaCie",
    "BUFFALO": "Buffalo", "SONY": "Sony", "PHILIPS": "Philips", "EMTEC": "Emtec",
    "HIKVISION": "Hikvision", "HIKSEMI": "Hiksemi", "KINGMAX": "Kingmax",
    "APPLE": "Apple", "IMATION": "Imation", "MUSHKIN": "Mushkin", "OCZ": "OCZ",
    "PLEXTOR": "Plextor", "LITEON": "Lite-On", "SK HYNIX": "SK hynix",
    "SKHYNIX": "SK hynix", "HYNIX": "SK hynix", "SILICON POWER": "Silicon Power",
    "SILICONPOWER": "Silicon Power", "TEAMGROUP": "Team Group", "TEAM GROUP": "Team Group",
    "GIGABYTE": "Gigabyte", "KINGSPEC": "KingSpec", "MSI": "MSI", "ASUS": "ASUS",
    "SAMSUNG ELECTRONICS": "Samsung", "WESTERN DIGITAL TECHNOLOGIES": "Western Digital",
    "TOSHIBA CORPORATION": "Toshiba", "SANDISK CORP": "SanDisk",
}

# Марка за префіксом моделі (для дисків SATA/NVMe, які не повідомляють виробника).
MODEL_PREFIXES = [
    (r"^WDC\b|^WD\s|^WD\d", "Western Digital"),
    (r"^ST\d", "Seagate"),
    (r"^SEAGATE\b", "Seagate"),
    (r"^SAMSUNG\b|^MZ[-_ ]?[0-9A-Z]{2}", "Samsung"),
    (r"^TOSHIBA\b", "Toshiba"),
    (r"^KIOXIA\b", "Kioxia"),
    (r"^HGST\b", "HGST"),
    (r"^HITACHI\b|^HTS\d|^HDS\d|^HDT\d", "Hitachi"),
    (r"^KINGSTON\b|^SA400|^SKC\d|^SUV\d|^SNV\d|^SNVS", "Kingston"),
    (r"^CRUCIAL\b|^CT\d+[A-Z]", "Crucial"),
    (r"^MICRON\b|^MTFD", "Micron"),
    (r"^INTEL\b|^SSDSC", "Intel"),
    (r"^SANDISK\b", "SanDisk"),
    (r"^ADATA\b|^XPG\b", "ADATA"),
    (r"^TRANSCEND\b|^TS\d+G", "Transcend"),
    (r"^APACER\b", "Apacer"),
    (r"^PATRIOT\b", "Patriot"),
    (r"^LEXAR\b", "Lexar"),
    (r"^PNY\b", "PNY"),
    (r"^VERBATIM\b", "Verbatim"),
    (r"^GOODRAM\b|^IR[-_ ]SSD", "Goodram"),
    (r"^NETAC\b", "Netac"),
    (r"^MAXTOR\b", "Maxtor"),
    (r"^FUJITSU\b", "Fujitsu"),
    (r"^HIKVISION\b|^HS-SSD", "Hikvision"),
    (r"^APPLE\b", "Apple"),
    (r"^SK ?HYNIX\b|^HFS\d|^HFM\d", "SK hynix"),
    (r"^LITE-?ON\b", "Lite-On"),
    (r"^PLEXTOR\b", "Plextor"),
    (r"^OCZ\b", "OCZ"),
    (r"^SILICON POWER\b|^SPCC\b", "Silicon Power"),
    (r"^TEAM\b|^T-FORCE\b", "Team Group"),
    (r"^CORSAIR\b", "Corsair"),
    (r"^KINGSPEC\b", "KingSpec"),
    (r"^GIGABYTE\b", "Gigabyte"),
    (r"^HP\b", "HP"),
    (r"^LENOVO\b", "Lenovo"),
    (r"^DELL\b", "Dell"),
]
_MODEL_PREFIXES = [(re.compile(p, re.IGNORECASE), b) for p, b in MODEL_PREFIXES]

# Ідентифікатори виробника USB (VID) — лише марки готових носіїв, не контролерів.
USB_VENDOR_IDS = {
    0x0951: "Kingston", 0x13FE: "Kingston", 0x0781: "SanDisk", 0x8564: "Transcend",
    0x125F: "ADATA", 0x1058: "Western Digital", 0x0BC2: "Seagate", 0x0480: "Toshiba",
    0x0930: "Toshiba", 0x04E8: "Samsung", 0x154B: "PNY", 0x18A5: "Verbatim",
    0x05DC: "Lexar", 0x1B1C: "Corsair", 0x0DD8: "Netac", 0x1005: "Apacer",
    0x0411: "Buffalo", 0x059F: "LaCie", 0x0718: "Imation", 0x054C: "Sony",
    0x03F0: "HP", 0x17EF: "Lenovo", 0x413C: "Dell", 0x05AC: "Apple",
}


def is_generic_vendor(value: str) -> bool:
    n = _norm(value)
    if n in GENERIC_VENDORS:
        return True
    # «USB2.0», «USB 3.0», а також шістнадцяткові коди на кшталт «0x1af4» (virtio)
    return bool(re.fullmatch(r"USB ?\d*( ?\d)?|0X[0-9A-F]+", n))


def vendor_display(value: str) -> str:
    """Повертає охайну назву марки або порожній рядок для «безіменних» значень."""
    value = clean(value)
    if not value or is_generic_vendor(value):
        return ""
    n = _norm(value)
    if n in VENDOR_ALIASES:
        return VENDOR_ALIASES[n]
    # «Kingston Technology Co., Ltd» → Kingston тощо
    for alias, brand in VENDOR_ALIASES.items():
        if len(alias) >= 4 and n.startswith(alias + " "):
            return brand
    return value


def brand_from_model(model: str) -> str:
    model = clean(model)
    for rx, brand in _MODEL_PREFIXES:
        if rx.search(model):
            return brand
    return ""


def resolve_brand(vendors: Iterable[Optional[str]], models: Iterable[Optional[str]] = (),
                  usb_vid: Optional[int] = None) -> str:
    """Визначає марку: спершу за повідомленим виробником, далі за моделлю, далі за VID."""
    for v in vendors:
        b = vendor_display(v or "")
        if b:
            return b
    for m in models:
        b = brand_from_model(m or "")
        if b:
            return b
    if usb_vid is not None and usb_vid in USB_VENDOR_IDS:
        return USB_VENDOR_IDS[usb_vid]
    return ""


def first(*values: Optional[str]) -> str:
    for v in values:
        v = clean(v)
        if v:
            return v
    return ""


# ---------------------------------------------------------------------------
# Серійні номери
# ---------------------------------------------------------------------------

NO_SERIAL_NOTE = ("Носій не повідомляє заводський серійний номер — звіртеся "
                  "з маркуванням на корпусі.")
TEMPLATE_SERIAL_NOTE = ("Номер схожий на шаблонний — такий самий може бути "
                        "в інших носіїв цієї моделі.")


def serial_note_for(serial: str) -> str:
    s = clean(serial)
    if not s:
        return NO_SERIAL_NOTE
    compact = re.sub(r"[\s_\-.]", "", s).upper()
    if not compact:
        return NO_SERIAL_NOTE
    if len(set(compact)) == 1:
        return TEMPLATE_SERIAL_NOTE
    if len(compact) >= 6 and len(compact.lstrip("0")) <= 2:  # «0000000005», «000000000001»
        return TEMPLATE_SERIAL_NOTE
    if compact.startswith(("0123456789", "123456789")) or compact in ("ABCDEF", "ABCDEF0123456789"):
        return TEMPLATE_SERIAL_NOTE
    return ""


# ---------------------------------------------------------------------------
# Форматування
# ---------------------------------------------------------------------------

def human_size(n: int) -> str:
    """Ємність у десяткових одиницях, як її вказують виробники на корпусі."""
    if not n or n <= 0:
        return "—"
    for name, factor in (("ТБ", 10 ** 12), ("ГБ", 10 ** 9), ("МБ", 10 ** 6), ("КБ", 10 ** 3)):
        if n >= factor:
            v = n / factor
            if v < 10:
                s = "%.2f" % v
            elif v < 100:
                s = "%.1f" % v
            else:
                s = "%.0f" % v
            return s.replace(".", ",") + " " + name
    return "%d байт" % n


def format_volume(label: str = "", mount: str = "") -> str:
    label, mount = clean(label), clean(mount)
    if mount and label and label not in mount:
        return "%s «%s»" % (mount, label)
    if mount:
        return mount
    if label:
        return "«%s»" % label
    return ""


def device_as_text(d: Device) -> str:
    lines = [
        "Марка: %s" % (d.brand or "не вказана виробником"),
        "Модель: %s" % (d.model or "—"),
        "Серійний номер: %s" % (d.serial or "відсутній"),
    ]
    for k, v in d.extra:
        lines.append("%s: %s" % (k, v))
    lines.append("Ємність: %s" % human_size(d.size))
    if d.bus:
        lines.append("Підключення: %s" % d.bus)
    if d.volumes:
        lines.append("Томи: %s" % ", ".join(d.volumes))
    return "\n".join(lines)


def sort_devices(devices: List[Device]) -> List[Device]:
    return sorted(devices, key=lambda d: (not d.external, _natural(d.path)))


def _natural(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]
