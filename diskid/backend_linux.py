"""Linux: дані з sysfs (/sys), бази udev (/run/udev/data) та, за потреби, lsblk.

Права адміністратора не потрібні: усі використані файли доступні
звичайному користувачу на сучасних дистрибутивах.
"""
from __future__ import annotations

import json
import os
import re
import shutil
from typing import Dict, List, Optional, Tuple

from .model import (Device, clean, first, format_volume, resolve_brand,
                    serial_note_for, unescape_udev)

SKIP_PREFIXES = ("loop", "ram", "zram", "dm-", "md", "sr", "fd", "nbd", "zd",
                 "drbd", "rbd", "mtdblock")

# Виробники SD/MMC-карт (поле manfid реєстру CID); лише достовірно відомі.
MMC_MANFID = {0x02: "Toshiba", 0x03: "SanDisk", 0x1B: "Samsung", 0x41: "Kingston",
              0x74: "Transcend"}


class LinuxBackend:
    name = "linux"

    def __init__(self, root: str = "/"):
        self.root = root

    # -- службові ---------------------------------------------------------
    def _p(self, path: str) -> str:
        if self.root == "/":
            return path
        return os.path.join(self.root, path.lstrip("/"))

    def _read(self, path: str) -> str:
        try:
            with open(self._p(path), "rb") as f:
                return clean(f.read().decode("utf-8", "replace"))
        except OSError:
            return ""

    def _read_bytes(self, path: str) -> bytes:
        try:
            with open(self._p(path), "rb") as f:
                return f.read()
        except OSError:
            return b""

    def _listdir(self, path: str) -> List[str]:
        try:
            return sorted(os.listdir(self._p(path)))
        except OSError:
            return []

    def _realpath(self, path: str) -> str:
        return os.path.realpath(self._p(path))

    # -- інтерфейс бекенда ------------------------------------------------
    def signature(self):
        disks = []
        for name in self._listdir("/sys/block"):
            if name.startswith(SKIP_PREFIXES):
                continue
            disks.append((name, self._read("/sys/block/%s/size" % name)))
        mounts = tuple(line for line in self._read_text("/proc/self/mounts").splitlines()
                       if line.startswith("/dev/"))
        labels = tuple(self._listdir("/dev/disk/by-label"))
        return (tuple(disks), mounts, labels)

    def scan(self) -> List[Device]:
        volumes = self._volumes()
        devices = []
        for name in self._listdir("/sys/block"):
            if name.startswith(SKIP_PREFIXES) or re.match(r"mmcblk\d+(boot|rpmb)", name):
                continue
            dev = self._device(name, volumes.get(name, []))
            if dev is not None:
                devices.append(dev)
        self._fill_from_lsblk(devices)
        return devices

    # -- окремий диск -----------------------------------------------------
    def _device(self, name: str, vols: List[str]) -> Optional[Device]:
        base = "/sys/block/" + name
        try:
            size = int(self._read(base + "/size") or 0) * 512
        except ValueError:
            size = 0
        if size == 0:
            return None  # порожній кардрідер або від'єднаний носій

        real = self._realpath(base)
        removable = self._read(base + "/removable") == "1"
        udev = self._udev(name)
        usb = self._usb_parent(real)

        scsi_vendor = self._read(base + "/device/vendor")
        sysfs_model = self._read(base + "/device/model")
        revision = first(self._read(base + "/device/rev"),
                         self._read(base + "/device/firmware_rev"), udev.get("ID_REVISION"))
        udev_model = unescape_udev(udev.get("ID_MODEL_ENC", "")) or clean(
            udev.get("ID_MODEL", "").replace("_", " "))
        udev_vendor = unescape_udev(udev.get("ID_VENDOR_ENC", "")) or clean(
            udev.get("ID_VENDOR", "").replace("_", " "))
        udev_bus = udev.get("ID_BUS", "")
        udev_serial = clean(udev.get("ID_SERIAL_SHORT", ""))

        d = Device(path="/dev/" + name, size=size, revision=revision, volumes=vols)
        vid = None

        if usb is not None:
            d.bus = "USB"
            d.external = True
            vid = _hex(usb.get("idVendor"))
            d.model = first(sysfs_model, udev.get("ID_USB_MODEL", "").replace("_", " "),
                            usb.get("product"))
            d.brand = resolve_brand(
                [scsi_vendor, usb.get("manufacturer"), udev_vendor],
                [d.model, usb.get("product")], vid)
            usb_serial = first(usb.get("serial"), udev.get("ID_USB_SERIAL_SHORT"))
            ata_serial = udev_serial if udev_bus == "ata" else ""
            if usb_serial:
                d.serial = usb_serial
                if ata_serial and ata_serial != usb_serial:
                    d.extra.append(("С/н диска всередині адаптера", ata_serial))
                    if udev_model:
                        d.extra.append(("Модель диска всередині адаптера", udev_model))
            elif ata_serial:
                d.serial = ata_serial
                if udev_model:
                    d.model = udev_model
                    d.brand = resolve_brand([], [udev_model], None) or d.brand
            else:
                d.serial = udev_serial if udev_bus == "usb" else ""
        elif name.startswith("nvme"):
            d.bus = "NVMe"
            d.model = first(self._read(base + "/device/model"), udev_model)
            d.serial = first(self._read(base + "/device/serial"), udev_serial)
            d.revision = first(self._read(base + "/device/firmware_rev"), revision)
            d.brand = resolve_brand([udev_vendor], [d.model])
        elif name.startswith("mmcblk"):
            d.bus = "SD/MMC"
            d.external = True
            d.model = first(self._read(base + "/device/name"), udev_model)
            d.serial = first(self._read(base + "/device/serial"), udev_serial)
            manfid = _hex(self._read(base + "/device/manfid"))
            d.brand = MMC_MANFID.get(manfid or -1, "")
            card_type = self._read(base + "/device/type")
            if card_type:
                d.bus = card_type
        else:
            is_ata = udev_bus == "ata" or "/ata" in real or _norm_vendor(scsi_vendor) == "ATA"
            if name.startswith("vd") or "/virtio" in real:
                d.bus = "Virtio"
            elif is_ata:
                d.bus = "SATA"
            elif "/mmc" in real:
                d.bus = "SD/MMC"
            else:
                d.bus = {"scsi": "SCSI/SAS", "ieee1394": "IEEE 1394"}.get(udev_bus, udev_bus.upper())
            d.external = removable or udev_bus == "ieee1394"
            d.model = first(udev_model if is_ata else "", sysfs_model, udev_model)
            d.serial = first(udev_serial, self._read(base + "/serial"), self._vpd80(base))
            d.brand = resolve_brand([scsi_vendor, udev_vendor], [d.model])

        if removable:
            d.external = True
        d.serial_note = serial_note_for(d.serial)
        return d

    def _usb_parent(self, real: str) -> Optional[Dict[str, str]]:
        """Шукає в батьківських каталогах sysfs USB-пристрій (там, де є idVendor)."""
        stop = self._realpath("/sys/devices")
        d = real
        while d and d.startswith(stop) and d != stop:
            if os.path.isfile(os.path.join(d, "idVendor")) and os.path.isfile(
                    os.path.join(d, "idProduct")):
                info = {}
                for attr in ("idVendor", "idProduct", "manufacturer", "product", "serial"):
                    try:
                        with open(os.path.join(d, attr), "rb") as f:
                            info[attr] = clean(f.read().decode("utf-8", "replace"))
                    except OSError:
                        info[attr] = ""
                return info
            d = os.path.dirname(d)
        return None

    def _udev(self, name: str) -> Dict[str, str]:
        devnum = self._read("/sys/block/%s/dev" % name)
        result: Dict[str, str] = {}
        if not devnum:
            return result
        text = self._read_text("/run/udev/data/b" + devnum)
        for line in text.splitlines():
            if line.startswith("E:") and "=" in line:
                k, v = line[2:].split("=", 1)
                result[k] = v
        return result

    def _vpd80(self, base: str) -> str:
        """SCSI VPD-сторінка 0x80 (Unit Serial Number), якщо ядро її експортує."""
        raw = self._read_bytes(base + "/device/vpd_pg80")
        if len(raw) < 4 or raw[1] != 0x80:
            return ""
        length = raw[3]
        return clean(raw[4:4 + length].decode("latin-1", "replace"))

    def _read_text(self, path: str) -> str:
        try:
            with open(self._p(path), "r", encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    # -- томи -------------------------------------------------------------
    def _kname(self, devpath: str) -> str:
        p = self._p(devpath)
        if os.path.islink(p):
            return os.path.basename(os.path.realpath(p))
        return os.path.basename(devpath)

    def _parent_disk(self, kname: str, depth: int = 0) -> str:
        if depth > 4:
            return kname
        if kname.startswith("dm-") or kname.startswith("md"):
            slaves = self._listdir("/sys/block/%s/slaves" % kname)
            if slaves:
                return self._parent_disk(slaves[0], depth + 1)
            return kname
        cls = "/sys/class/block/" + kname
        if os.path.exists(self._p(cls + "/partition")):
            return os.path.basename(os.path.dirname(self._realpath(cls)))
        return kname

    def _mount_entries(self) -> List[Tuple[str, str]]:
        """(ім'я блочного пристрою, точка монтування).

        Основне джерело — /proc/self/mountinfo: номер пристрою major:minor
        визначає диск навіть тоді, коли джерело записане як /dev/root.
        """
        entries: List[Tuple[str, str]] = []
        text = self._read_text("/proc/self/mountinfo")
        if text:
            for line in text.splitlines():
                left, _, right = line.partition(" - ")
                lf, rf = left.split(), right.split()
                if len(lf) < 5:
                    continue
                majmin, mp = lf[2], _unoctal(lf[4])
                source = rf[1] if len(rf) > 1 else ""
                kname = ""
                if not majmin.startswith("0:"):
                    link = "/sys/dev/block/" + majmin
                    if os.path.exists(self._p(link)):
                        kname = os.path.basename(self._realpath(link))
                if not kname and source.startswith("/dev/"):
                    kname = self._kname(source)
                if kname:
                    entries.append((kname, mp))
            return entries
        for line in self._read_text("/proc/self/mounts").splitlines():
            parts = line.split()
            if len(parts) >= 2 and parts[0].startswith("/dev/"):
                entries.append((self._kname(parts[0]), _unoctal(parts[1])))
        return entries

    def _volumes(self) -> Dict[str, List[str]]:
        labels: Dict[str, str] = {}
        for entry in self._listdir("/dev/disk/by-label"):
            target = os.path.basename(os.path.realpath(self._p("/dev/disk/by-label/" + entry)))
            labels[target] = unescape_udev(entry)

        mounts: Dict[str, List[str]] = {}
        for kname, mp in self._mount_entries():
            mounts.setdefault(kname, []).append(mp)

        result: Dict[str, List[str]] = {}
        seen = set()
        for kname in sorted(set(labels) | set(mounts)):
            disk = self._parent_disk(kname)
            mps = mounts.get(kname) or [""]
            for mp in mps[:1]:  # для тому достатньо першої точки монтування
                text = format_volume(labels.get(kname, ""), mp)
                if text and (disk, text) not in seen:
                    seen.add((disk, text))
                    result.setdefault(disk, []).append(text)
        return result

    # -- резервне джерело ---------------------------------------------------
    def _fill_from_lsblk(self, devices: List[Device]) -> None:
        missing = [d for d in devices if not d.serial]
        if not missing or self.root != "/" or not shutil.which("lsblk"):
            return
        from .diagnostics import run_command
        _rc, out, _err = run_command(["lsblk", "-J", "-d", "-o", "NAME,SERIAL,VENDOR,MODEL"],
                                     timeout=10)
        try:
            rows = json.loads(out.decode("utf-8", "replace")).get("blockdevices", [])
        except (ValueError, AttributeError):
            return
        by_name = {"/dev/" + r.get("name", ""): r for r in rows}
        for d in missing:
            r = by_name.get(d.path)
            if r and clean(r.get("serial")):
                d.serial = clean(r.get("serial"))
                d.serial_note = serial_note_for(d.serial)

    # -- діагностика ------------------------------------------------------
    def raw_diagnostics(self):
        return [
            ("Linux: дистрибутив і ядро", self._diag_os),
            ("Linux: блочні пристрої (sysfs, udev)", self._diag_block),
            ("Linux: точки монтування (/proc/self/mountinfo)", self._diag_mounts),
            ("Linux: /dev/disk/by-id, by-label", self._diag_links),
            ("Linux: lsblk", self._diag_lsblk),
        ]

    def _diag_os(self):
        return {"os-release": self._read_text("/etc/os-release").strip(),
                "kernel": self._read_text("/proc/version").strip()}

    def _attrs(self, directory: str, names) -> Dict[str, str]:
        result = {}
        for n in names:
            v = self._read(directory + "/" + n)
            if v:
                result[n] = v
        return result

    def _diag_block(self):
        from .diagnostics import hexdump
        result = {}
        sys_root = self._realpath("/")
        for name in self._listdir("/sys/block"):
            base = "/sys/block/" + name
            if name.startswith(SKIP_PREFIXES):
                result[name] = "пропущено (службовий пристрій)"
                continue
            real = self._realpath(base)
            entry = {
                "realpath": "/" + os.path.relpath(real, sys_root),
                "block": self._attrs(base, ["dev", "size", "removable", "ro", "serial",
                                            "queue/rotational"]),
                "device": self._attrs(base + "/device", [
                    "vendor", "model", "rev", "serial", "firmware_rev", "transport", "wwid",
                    "name", "manfid", "oemid", "type", "cid", "state"]),
            }
            usb = self._usb_parent(real)
            if usb is not None:
                entry["usb"] = usb
            devnum = entry["block"].get("dev", "")
            entry["udev"] = self._read_text("/run/udev/data/b" + devnum).splitlines() \
                if devnum else []
            vpd = self._read_bytes(base + "/device/vpd_pg80")
            if vpd:
                entry["vpd_pg80"] = hexdump(vpd, 256).splitlines()
            result[name] = entry
        return result

    def _diag_mounts(self) -> str:
        lines = [ln for ln in self._read_text("/proc/self/mountinfo").splitlines()
                 if not ln.split()[2:3] or not ln.split()[2].startswith("0:")]
        mapping = ["%s -> %s" % (k, mp) for k, mp in self._mount_entries()]
        return "\n".join(lines + ["", "Відповідність (пристрій -> точка монтування):"] + mapping)

    def _diag_links(self):
        result = {}
        for sub in ("by-id", "by-label", "by-path"):
            d = "/dev/disk/" + sub
            result[sub] = {e: os.path.basename(os.path.realpath(self._p(d + "/" + e)))
                           for e in self._listdir(d)}
        return result

    def _diag_lsblk(self) -> str:
        if self.root != "/":
            return "пропущено (тестовий корінь файлової системи)"
        from .diagnostics import format_command, run_command
        args = ["lsblk", "-J", "-b", "-o",
                "NAME,KNAME,PKNAME,TYPE,SIZE,RM,HOTPLUG,TRAN,VENDOR,MODEL,SERIAL,REV,"
                "LABEL,MOUNTPOINT"]
        return format_command(args, run_command(args, timeout=15))


def _unoctal(value: str) -> str:
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), value)


def _hex(value: Optional[str]) -> Optional[int]:
    try:
        return int(str(value), 16)
    except (TypeError, ValueError):
        return None


def _norm_vendor(value: str) -> str:
    return clean(value).upper()
