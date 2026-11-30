"""Діагностичний звіт: «сирі» дані ОС про носії та результат їх розпізнавання.

Звіт потрібен, коли носій визначився неправильно: користувач зберігає файл
і передає його розробнику, а той бачить, що саме повідомила ОС.

Позначка «ПОМИЛКА» у звіті означає збій коду самої програми (виняток Python).
Відмови ОС (немає доступу, команда недоступна тощо) записуються як дані.
"""
from __future__ import annotations

import dataclasses
import datetime
import json
import os
import platform
import subprocess
import sys
import traceback
from typing import Callable, List, Sequence, Tuple

from . import __version__
from .model import device_as_text, sort_devices

SECTION_LIMIT = 3 * 1024 * 1024  # не більше 3 МБ тексту на розділ
ERROR_MARK = "ПОМИЛКА"
PRIVACY_NOTE = ("Увага: файл містить серійні номери та інші ідентифікатори ВСІХ дисків "
                "цього комп'ютера, мітки томів і шляхи монтування. Поводьтеся з ним "
                "відповідно до встановлених правил.")


def hexdump(data: bytes, limit: int = 4096) -> str:
    """Класичний шістнадцятковий дамп: зміщення, байти, ASCII."""
    if data is None:
        return "(немає даних)"
    chunk = bytes(data[:limit])
    lines = []
    for off in range(0, len(chunk), 16):
        row = chunk[off:off + 16]
        hx = " ".join("%02x" % b for b in row)
        asc = "".join(chr(b) if 32 <= b < 127 else "." for b in row)
        lines.append("%06x  %-47s  %s" % (off, hx, asc))
    if len(data) > limit:
        lines.append("… ще %d байт не показано" % (len(data) - limit))
    return "\n".join(lines) if lines else "(0 байт)"


def run_command(args: Sequence[str], timeout: int = 30, **kwargs) -> Tuple[int, bytes, bytes]:
    """Запускає службову команду; ніколи не кидає винятків."""
    try:
        p = subprocess.run(list(args), stdin=subprocess.DEVNULL, capture_output=True,
                           timeout=timeout, **kwargs)
        return p.returncode, p.stdout or b"", p.stderr or b""
    except FileNotFoundError:
        return -1, b"", b"command not found"
    except subprocess.TimeoutExpired:
        return -2, b"", ("timeout after %d s" % timeout).encode()
    except OSError as exc:
        return -3, b"", str(exc).encode("utf-8", "replace")


def format_command(args: Sequence[str], result: Tuple[int, bytes, bytes]) -> str:
    rc, out, err = result
    text = ["$ " + " ".join(args), "код завершення: %d" % rc]
    if err.strip():
        text.append("[stderr]\n" + err.decode("utf-8", "replace").strip()[:4000])
    text.append(out.decode("utf-8", "replace").strip() or "(порожній вивід)")
    return "\n".join(text)


def is_admin():
    try:
        if sys.platform.startswith("win"):
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())
        return os.geteuid() == 0
    except Exception:
        return None


def environment(backend) -> dict:
    info = {
        "DiskID": __version__,
        "час": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
        "джерело даних": getattr(backend, "name", type(backend).__name__),
        "ОС": platform.platform(),
        "архітектура": platform.machine(),
        "python": sys.version.replace("\n", " "),
        "зібрано PyInstaller": bool(getattr(sys, "frozen", False)),
        "виконуваний файл": sys.executable,
        "права адміністратора": is_admin(),
    }
    try:
        import tkinter
        info["Tk"] = str(tkinter.TkVersion)
    except Exception as exc:
        info["Tk"] = "недоступний (%s)" % exc
    return info


def _devices_text(backend) -> str:
    devices = sort_devices(backend.scan())
    if not devices:
        return "Носіїв не виявлено."
    parts = []
    for i, d in enumerate(devices, 1):
        head = "[%d] %s — %s, %s" % (i, d.title, "зовнішній" if d.external else "внутрішній",
                                     d.path)
        details = json.dumps(dataclasses.asdict(d), ensure_ascii=False, indent=2)
        parts.append("\n".join([head, device_as_text(d),
                                "Примітка: " + (d.serial_note or "—"), details]))
    return "\n\n".join(parts)


def _as_text(value) -> str:
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def collect(backend) -> str:
    sections: List[Tuple[str, Callable[[], object]]] = [
        ("Загальні відомості", lambda: environment(backend)),
        ("Розпізнані носії", lambda: _devices_text(backend)),
    ]
    raw = getattr(backend, "raw_diagnostics", None)
    if raw is not None:
        try:
            sections.extend(raw())
        except Exception:
            tb = traceback.format_exc()

            def _fail(tb=tb):
                raise RuntimeError(tb)
            sections.append(("Сирі дані ОС", _fail))

    out = ["DiskID — діагностичний звіт", "=" * 60, PRIVACY_NOTE, ""]
    for i, (title, func) in enumerate(sections, 1):
        try:
            body = _as_text(func())
        except Exception:
            body = "%s (збій програми):\n%s" % (ERROR_MARK, traceback.format_exc())
        if len(body) > SECTION_LIMIT:
            body = body[:SECTION_LIMIT] + "\n… розділ обрізано (%d символів)" % len(body)
        out += ["", "===== %d. %s =====" % (i, title), body]
    out.append("")
    return "\n".join(out)


def default_filename() -> str:
    return datetime.datetime.now().strftime("diskid-diag-%Y%m%d-%H%M%S.txt")


def save_report(backend, path: str) -> str:
    text = collect(backend)
    # utf-8-sig: щоб кирилиця коректно відкривалася і в старих версіях Блокнота
    with open(path, "w", encoding="utf-8-sig", newline="\r\n" if os.name == "nt" else "\n") as f:
        f.write(text)
    return os.path.abspath(path)
