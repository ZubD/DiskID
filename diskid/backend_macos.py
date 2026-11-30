"""macOS: дані реєстру IOKit (утиліта ioreg) та diskutil.

Обидві утиліти входять до складу системи і не потребують прав адміністратора.
Функції розбору (parse_*) не залежать від ОС і покриті тестами.
"""
from __future__ import annotations

import os
import plistlib
import re
from typing import Dict, List, Optional

from .model import Device, clean, first, format_volume, resolve_brand, serial_note_for

IOREG = "/usr/sbin/ioreg"
DISKUTIL = "/usr/sbin/diskutil"

INTERCONNECTS = {
    "USB": "USB", "SATA": "SATA", "PCI-EXPRESS": "PCIe (NVMe)", "PCI": "PCIe",
    "APPLE FABRIC": "Вбудований (Apple)", "THUNDERBOLT": "Thunderbolt",
    "SECURE DIGITAL": "SD", "SD": "SD", "FIREWIRE": "FireWire", "SAS": "SAS",
    "ATA": "ATA", "ATAPI": "ATAPI", "FIBRE CHANNEL INTERFACE": "Fibre Channel",
}


def _load_plist(data: bytes):
    data = (data or b"").strip()
    if not data:
        return []
    obj = plistlib.loads(data)
    if isinstance(obj, dict):
        return [obj]
    return list(obj or [])


def _children(node: dict) -> List[dict]:
    return node.get("IORegistryEntryChildren") or []


def _is_whole_media(node: dict) -> bool:
    return bool(node.get("BSD Name")) and bool(node.get("Whole")) and "Size" in node


def parse_block_devices(roots: List[dict]) -> Dict[str, dict]:
    """IOBlockStorageDevice → {bsd: {size, removable, ejectable, dc, pc}}.

    Береться перше «ціле» IOMedia на кожній гілці; глибше (розділи, APFS-контейнери)
    не спускаємося.
    """
    result: Dict[str, dict] = {}

    def walk(node: dict, dc: dict, pc: dict):
        if node.get("Device Characteristics"):
            dc = node["Device Characteristics"]
        if node.get("Protocol Characteristics"):
            pc = node["Protocol Characteristics"]
        if _is_whole_media(node):
            bsd = node["BSD Name"]
            result.setdefault(bsd, {
                "size": int(node.get("Size") or 0),
                "removable": bool(node.get("Removable")),
                "ejectable": bool(node.get("Ejectable")),
                "media_name": clean(node.get("IORegistryEntryName")),
                "dc": dc or {}, "pc": pc or {},
            })
            return
        for ch in _children(node):
            walk(ch, dc, pc)

    for r in roots:
        walk(r, {}, {})
    return result


def parse_usb_devices(roots: List[dict]) -> Dict[str, dict]:
    """IOUSBHostDevice → {bsd: властивості найближчого USB-пристрою}."""
    result: Dict[str, dict] = {}

    def walk(node: dict, usb: Optional[dict]):
        if "idVendor" in node:
            usb = node
        if _is_whole_media(node):
            if usb is not None:
                result.setdefault(node["BSD Name"], {
                    "serial": first(usb.get("USB Serial Number"),
                                    usb.get("kUSBSerialNumberString")),
                    "vendor": first(usb.get("USB Vendor Name"), usb.get("kUSBVendorString")),
                    "product": first(usb.get("USB Product Name"), usb.get("kUSBProductString")),
                    "vid": usb.get("idVendor"),
                })
            return
        for ch in _children(node):
            walk(ch, usb)

    for r in roots:
        walk(r, None)
    return result


def parse_diskutil_list(data: bytes):
    """diskutil list -plist → (фізичні цілі диски, {диск: [томи]})."""
    try:
        info = plistlib.loads(data) if data else {}
    except Exception:
        info = {}
    entries = info.get("AllDisksAndPartitions") or []
    synthesized = {}
    physical = []
    volumes: Dict[str, List[str]] = {}

    def add(disk, part):
        mount = part.get("MountPoint", "")
        if not mount:  # системний том macOS змонтовано зі знімка (snapshot)
            for snap in part.get("MountedSnapshots") or []:
                mount = snap.get("SnapshotMountPoint", "")
                if mount:
                    break
        text = format_volume(part.get("VolumeName", ""), mount)
        if text:
            volumes.setdefault(disk, []).append(text)

    for e in entries:
        ident = e.get("DeviceIdentifier", "")
        stores = e.get("APFSPhysicalStores") or []
        if stores:
            synthesized[ident] = [s.get("DeviceIdentifier", "") for s in stores]
            continue
        physical.append(ident)
        for p in e.get("Partitions") or []:
            add(ident, p)
        if e.get("MountPoint") or e.get("VolumeName"):
            add(ident, e)
    for e in entries:
        ident = e.get("DeviceIdentifier", "")
        if ident not in synthesized:
            continue
        for store in synthesized[ident]:
            m = re.match(r"(disk\d+)", store or "")
            if not m:
                continue
            for v in e.get("APFSVolumes") or []:
                add(m.group(1), v)
    return physical, volumes


def build_devices(block: Dict[str, dict], usb: Dict[str, dict], physical: List[str],
                  volumes: Dict[str, List[str]]) -> List[Device]:
    devices = []
    wanted = physical or sorted(block)
    for bsd in wanted:
        b = block.get(bsd)
        if not b:
            continue
        dc, pc = b["dc"], b["pc"]
        interconnect = clean(pc.get("Physical Interconnect"))
        location = clean(pc.get("Physical Interconnect Location")).lower()
        if "virtual" in interconnect.lower() or location == "file":
            continue  # образи дисків (.dmg) тощо
        if not b["size"]:
            continue
        u = usb.get(bsd)
        d = Device(path="/dev/" + bsd, size=b["size"], volumes=volumes.get(bsd, []))
        d.bus = "USB" if u else INTERCONNECTS.get(interconnect.upper(), interconnect)
        d.external = bool(u) or location == "external" or b["removable"] or b["ejectable"]
        d.revision = clean(dc.get("Product Revision Level"))
        dc_serial = clean(dc.get("Serial Number"))
        media_name = re.sub(r"\s+Media$", "", b.get("media_name", ""))
        if u:
            d.model = first(dc.get("Product Name"), u.get("product"), media_name)
            d.brand = resolve_brand([dc.get("Vendor Name"), u.get("vendor")],
                                    [d.model, u.get("product"), media_name], u.get("vid"))
            # Номер від накопичувача (SCSI) показуємо лише для дисків у USB-адаптерах:
            # у флешок (знімний носій) це зазвичай внутрішній номер контролера.
            inner = dc_serial if (dc_serial and not b["removable"]
                                  and not serial_note_for(dc_serial)) else ""
            d.serial = first(u.get("serial"), inner)
            if inner and d.serial and inner.upper() != d.serial.upper():
                d.extra.append(("С/н диска всередині адаптера", inner))
        else:
            d.model = first(dc.get("Product Name"), media_name)
            d.brand = resolve_brand([dc.get("Vendor Name")], [d.model, media_name])
            d.serial = dc_serial
        d.serial_note = serial_note_for(d.serial)
        devices.append(d)
    return devices


class MacBackend:
    name = "macos"

    def _run_full(self, args: List[str], timeout: int = 20):
        from .diagnostics import run_command
        return run_command(args, timeout=timeout)

    def _run(self, args: List[str], timeout: int = 20) -> bytes:
        return self._run_full(args, timeout)[1]

    def _ioreg_args(self, cls: str) -> List[str]:
        return [IOREG, "-a", "-r", "-l", "-w0", "-c", cls]

    def _ioreg(self, cls: str) -> List[dict]:
        try:
            return _load_plist(self._run(self._ioreg_args(cls)))
        except Exception:
            return []

    # -- діагностика ------------------------------------------------------
    def raw_diagnostics(self):
        def cmd(args, timeout=30):
            from .diagnostics import format_command
            return lambda: format_command(args, self._run_full(args, timeout))
        return [
            ("macOS: версія", cmd(["/usr/bin/sw_vers"])),
            ("macOS: ioreg IOBlockStorageDevice", cmd(self._ioreg_args("IOBlockStorageDevice"))),
            ("macOS: ioreg IOUSBHostDevice", cmd(self._ioreg_args("IOUSBHostDevice"))),
            ("macOS: diskutil list -plist", cmd([DISKUTIL, "list", "-plist"])),
            ("macOS: diskutil info (фізичні диски)", self._diag_diskutil_info),
            ("macOS: system_profiler (USB, накопичувачі)",
             cmd(["/usr/sbin/system_profiler", "-json", "SPUSBDataType", "SPUSBHostDataType",
                  "SPStorageDataType", "SPNVMeDataType", "SPSerialATADataType"], 120)),
        ]

    def _diag_diskutil_info(self) -> str:
        from .diagnostics import format_command
        physical, _ = parse_diskutil_list(self._run([DISKUTIL, "list", "-plist"]))
        parts = []
        for bsd in physical:
            args = [DISKUTIL, "info", "-plist", bsd]
            parts.append(format_command(args, self._run_full(args)))
        return "\n\n".join(parts) or "diskutil не повідомив жодного диска"

    def signature(self):
        try:
            disks = tuple(sorted(n for n in os.listdir("/dev") if re.fullmatch(r"disk\d+", n)))
        except OSError:
            disks = ()
        try:
            vols = tuple(sorted(os.listdir("/Volumes")))
        except OSError:
            vols = ()
        return (disks, vols)

    def scan(self) -> List[Device]:
        block = parse_block_devices(self._ioreg("IOBlockStorageDevice"))
        usb = parse_usb_devices(self._ioreg("IOUSBHostDevice"))
        physical, volumes = parse_diskutil_list(self._run([DISKUTIL, "list", "-plist"]))
        devices = build_devices(block, usb, physical, volumes)
        known = {d.path for d in devices}
        # Резерв: якщо ioreg не дав даних про диск — хоча б назва і ємність з diskutil.
        for bsd in physical:
            if "/dev/" + bsd in known or bsd in block:
                continue
            d = self._from_diskutil(bsd, volumes.get(bsd, []))
            if d:
                devices.append(d)
        return devices

    def _from_diskutil(self, bsd: str, vols: List[str]) -> Optional[Device]:
        try:
            info = plistlib.loads(self._run([DISKUTIL, "info", "-plist", bsd]))
        except Exception:
            return None
        if info.get("VirtualOrPhysical") == "Virtual":
            return None
        size = int(info.get("TotalSize") or info.get("Size") or 0)
        if not size:
            return None
        model = clean(info.get("MediaName"))
        d = Device(path="/dev/" + bsd, model=model, size=size, volumes=vols,
                   bus=clean(info.get("BusProtocol")),
                   external=not info.get("Internal", True) or bool(
                       info.get("RemovableMediaOrExternalDevice")))
        d.brand = resolve_brand([], [model])
        d.serial_note = serial_note_for("")
        return d
