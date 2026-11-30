"""Діагностичний звіт для всіх трьох ОС на штучних даних."""
import plistlib
import sys
import types

import pytest

import diskid.diagnostics as diag
from diskid.backend_macos import MacBackend
from diskid.diagnostics import ERROR_MARK, PRIVACY_NOTE, collect, hexdump, save_report


def test_hexdump():
    text = hexdump(b"Kingston\x00\x01" + bytes(range(16)))
    assert text.splitlines()[0].startswith("000000  4b 69 6e 67 73 74 6f 6e 00 01")
    assert "Kingston" in text.splitlines()[0]
    assert "ще 10 байт" in hexdump(bytes(20), limit=10)


def test_report_structure_and_file(tmp_path):
    from diskid.backends import DemoBackend
    path = save_report(DemoBackend(step_seconds=0.0), str(tmp_path / "r.txt"))
    raw = open(path, "rb").read()
    assert raw.startswith(b"\xef\xbb\xbf")  # BOM для старих версій Блокнота
    text = raw.decode("utf-8-sig")
    assert PRIVACY_NOTE in text and "===== 2. Розпізнані носії =====" in text
    assert "60A44C3FACC9E3B1B9C70B5D" in text and ERROR_MARK not in text


def test_section_crash_is_reported_not_raised():
    class Broken:
        name = "broken"

        def scan(self):
            raise RuntimeError("boom")

    text = collect(Broken())
    assert ERROR_MARK in text and "boom" in text and "Загальні відомості" in text


@pytest.mark.skipif(sys.platform.startswith("win"), reason="потрібна POSIX-файлова система")
def test_linux_report(tmp_path):
    from diskid.backend_linux import LinuxBackend
    import tests.test_linux as tl
    root = tl.build_tree(str(tmp_path))
    text = collect(LinuxBackend(root))
    assert ERROR_MARK not in text
    for part in ("Linux: блочні пристрої", "Linux: точки монтування", "/dev/disk/by-id",
                 '"idVendor": "0951"', "WD-WX61A174JK1J", "пропущено (тестовий корінь"):
        assert part in text, part


def test_windows_report(monkeypatch):
    from tests.test_windows_flow import make_backend

    def fake_run(args, **kw):
        return types.SimpleNamespace(returncode=0, stderr=b"", stdout=(
            '{"Win32_DiskDrive":[{"Index":1,"SerialNumber":"60A44C3FACC9E3B1B9C70B5D"}],'
            '"MSFT_PhysicalDisk":[],"PnP":[{"PNPDeviceID":"USB\\\\VID_0951&PID_1666\\\\X"}]}'
        ).encode())

    monkeypatch.setattr(diag.subprocess, "run", fake_run)
    text = collect(make_backend())
    assert ERROR_MARK not in text
    assert "--- \\\\.\\PhysicalDrive1" in text
    assert "STORAGE_DEVICE_DESCRIPTOR (розібрано)" in text
    assert "4b 69 6e 67 73 74 6f 6e" in text           # «Kingston» у сирому буфері
    assert "NVMe Identify (PropertyId 49)" in text
    assert "код помилки" in text                        # порожній кардрідер
    assert '"номер диска": 1' in text and '"мітка": "KINGSTON"' in text
    assert "E0D55E6CE785199A0F2B1C3D" in text           # розпізнаний номер — з дерева PnP
    assert '"Win32_DiskDrive": [' in text               # JSON відформатовано
    assert "Windows: дерево PnP дисків (CfgMgr32)" in text
    assert "USB\\\\VID_0951&PID_1666\\\\E0D55E6CE785199A0F2B1C3D" in text  # ланцюжок предків


def test_macos_report(monkeypatch):
    import tests.test_macos as tm

    outputs = {
        "IOBlockStorageDevice": plistlib.dumps(tm.BLOCK),
        "IOUSBHostDevice": plistlib.dumps(tm.USB),
        "list": tm.DISKUTIL,
        "info": plistlib.dumps({"MediaName": "x", "TotalSize": 1}),
        "sw_vers": b"ProductName: macOS\nProductVersion: 15.1\n",
        "system_profiler": b'{"SPUSBHostDataType": []}',
    }

    def fake(self, args, timeout=20):
        for key, value in outputs.items():
            if key in args or key in args[0]:
                return 0, value, b""
        return 1, b"", b"unexpected"

    monkeypatch.setattr(MacBackend, "_run_full", fake)
    text = collect(MacBackend())
    assert ERROR_MARK not in text
    assert "60A44C3FACC9E3B1B9C70B5D" in text and "ProductVersion: 15.1" in text
    assert "diskutil info -plist disk4" in text
