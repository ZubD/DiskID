"""Перевірки на справжній ОС (реальні виклики DeviceIoControl / sysfs).

Вмикаються змінною середовища DISKID_REAL_TESTS=1 — її встановлює CI
на віртуальних машинах Windows і Linux. Локально:
    DISKID_REAL_TESTS=1 python -m pytest tests/test_real_system.py -v
"""
import os
import sys

import pytest

from diskid.backends import get_backend
from diskid.diagnostics import ERROR_MARK, collect

pytestmark = [
    pytest.mark.skipif(os.environ.get("DISKID_REAL_TESTS") != "1",
                       reason="перевірки на справжній ОС вимкнено"),
    pytest.mark.skipif(not (sys.platform.startswith("win") or sys.platform.startswith("linux")),
                       reason="підтримуються лише Windows і Linux"),
]


@pytest.fixture(scope="module")
def devices():
    return get_backend().scan()


def test_disks_found(devices):
    assert devices, "не знайдено жодного диска"
    for d in devices:
        assert d.size > 0, d
        assert d.path, d
    assert any(d.model or d.serial or d.brand for d in devices), devices


def test_signature_is_stable():
    b = get_backend()
    assert b.signature() == b.signature()


def test_system_volume_mapped(devices):
    vols = [v for d in devices for v in d.volumes]
    if sys.platform.startswith("win"):
        system_drive = os.environ.get("SystemDrive", "C:").upper()
        assert any(v.upper().startswith(system_drive) for v in vols), vols
    else:
        assert any(v == "/" or v.startswith("/ ") for v in vols), vols


def test_diagnostics_without_program_errors():
    text = collect(get_backend())
    assert ERROR_MARK not in text, text[:20000]
    assert "Розпізнані носії" in text
