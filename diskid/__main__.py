"""Точка входу: ``python -m diskid`` (графічний режим) або ``python -m diskid --text``."""
from __future__ import annotations

import argparse
import os
import sys

from . import __version__


def _windows_console():
    """У зібраному .exe без консолі під'єднуємося до консолі, з якої його запустили."""
    if not sys.platform.startswith("win") or sys.stdout is not None:
        return
    try:
        import ctypes
        if ctypes.windll.kernel32.AttachConsole(-1):
            sys.stdout = open("CONOUT$", "w", encoding="utf-8")
            sys.stderr = sys.stdout
    except Exception:
        pass


def _prepare_stdout():
    """Кирилиця в консолі: при перенаправленні у файл/конвеєр — завжди UTF-8."""
    if sys.stdout is None:
        return
    try:
        if sys.stdout.isatty():
            sys.stdout.reconfigure(errors="replace")
        else:
            sys.stdout.reconfigure(encoding="utf-8")
    except (AttributeError, ValueError, OSError):
        pass


def _windows_dpi():
    if not sys.platform.startswith("win"):
        return
    try:
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def print_text(backend) -> int:
    from .model import device_as_text, sort_devices
    devices = sort_devices(backend.scan())
    if not devices:
        print("Носіїв не виявлено.")
        return 1
    for i, d in enumerate(devices, 1):
        kind = "зовнішній" if d.external else "внутрішній"
        print("[%d] %s (%s, %s)" % (i, d.title, kind, d.path))
        print(device_as_text(d))
        if d.serial_note:
            print("Примітка: " + d.serial_note)
        print()
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="diskid",
        description="Показує марку, модель і серійний номер підключених носіїв інформації.")
    parser.add_argument("--text", action="store_true",
                        help="вивести дані в консоль (усі диски) і завершити роботу")
    parser.add_argument("--diag", nargs="?", const="", metavar="ФАЙЛ",
                        help="зберегти діагностичний звіт (без ФАЙЛ — у поточну теку; "
                             "«-» — вивести в консоль) і завершити роботу")
    parser.add_argument("--demo", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--version", action="version", version="%(prog)s " + __version__)
    args, _unknown = parser.parse_known_args(argv)

    from .backends import DemoBackend, get_backend
    try:
        backend = DemoBackend() if args.demo else get_backend()
    except RuntimeError as exc:
        print(exc, file=sys.stderr)
        return 2

    if args.diag is not None:
        from .diagnostics import collect, default_filename, save_report
        if args.diag == "-":
            _windows_console()
            _prepare_stdout()
            print(collect(backend))
            return 0
        path = save_report(backend, args.diag or default_filename())
        if sys.stdout is not None:
            _prepare_stdout()
            print("Діагностичний звіт збережено: " + path)
        return 0

    if args.text:
        _windows_console()
        _prepare_stdout()
        try:
            return print_text(backend)
        except BrokenPipeError:  # вивід обірвано (наприклад, `| head`)
            return 0

    _windows_dpi()
    try:
        from .gui import run
    except ImportError as exc:
        print("Не вдалося завантажити графічну бібліотеку Tkinter (%s).\n"
              "Linux: встановіть пакет python3-tk (Debian/Ubuntu/Mint) або python3-tkinter "
              "(Fedora), або скористайтеся режимом --text." % exc, file=sys.stderr)
        return 2
    run(backend)
    return 0


if __name__ == "__main__":
    sys.exit(main())
