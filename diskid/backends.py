"""Вибір джерела даних для поточної ОС, а також демонстраційне джерело."""
from __future__ import annotations

import sys
import time
from typing import List

from .model import Device, serial_note_for


def get_backend():
    if sys.platform.startswith("win"):
        from .backend_windows import WindowsBackend
        return WindowsBackend()
    if sys.platform.startswith("linux"):
        from .backend_linux import LinuxBackend
        return LinuxBackend()
    raise RuntimeError("DiskID підтримує лише Windows 10/11 і Linux (поточна ОС: %s)."
                       % sys.platform)


def _demo_devices() -> List[Device]:
    gb = 10 ** 9
    return [
        Device(path=r"\\.\PhysicalDrive1", brand="Kingston", model="DataTraveler 3.0",
               serial="60A44C3FACC9E3B1B9C70B5D", size=int(30.9 * gb), bus="USB",
               external=True, volumes=["E: «KINGSTON»"]),
        Device(path=r"\\.\PhysicalDrive2", brand="Western Digital", model="Elements 2621",
               serial="575836314137344A4B314A35", size=int(2000.4 * gb), bus="USB",
               external=True, volumes=["F: «WD Elements»"],
               extra=[("С/н диска всередині адаптера", "WX61A174JK1J5")]),
        Device(path=r"\\.\PhysicalDrive3", brand="", model="USB Flash Disk", serial="",
               serial_note=serial_note_for(""), size=int(7.8 * gb), bus="USB", external=True,
               volumes=["G:"]),
        Device(path=r"\\.\PhysicalDrive0", brand="Samsung", model="Samsung SSD 870 EVO 500GB",
               serial="S62ANJ0R123456A", size=int(500.1 * gb), bus="SATA", external=False,
               volumes=["C: «Система»"]),
    ]


class DemoBackend:
    """Імітує під'єднання носіїв — для перегляду інтерфейсу без реальних пристроїв."""

    name = "demo"

    def __init__(self, step_seconds: float = 4.0):
        self.t0 = time.monotonic()
        self.step = step_seconds
        self.all = _demo_devices()

    def _count(self) -> int:
        # спочатку внутрішній диск і флешка, далі «під'єднуються» ще два носії
        if self.step <= 0:
            return len(self.all)
        return min(len(self.all), 2 + int((time.monotonic() - self.t0) // self.step))

    def signature(self):
        return self._count()

    def scan(self) -> List[Device]:
        order = [3, 0, 1, 2]
        return [self.all[i] for i in order[:self._count()]]
