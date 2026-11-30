"""Перевірка графічного інтерфейсу на справжньому Tk (демонстраційні дані).

Вмикається змінною DISKID_GUI_TESTS=1 (потрібен дисплей; у Linux без дисплея —
через xvfb-run). У CI запускається на Windows, Linux і macOS.
"""
import os
import time

import pytest

pytestmark = pytest.mark.skipif(os.environ.get("DISKID_GUI_TESTS") != "1",
                                reason="перевірки інтерфейсу вимкнено")


def pump(root, seconds, until=None):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        root.update()
        if until is not None and until():
            return True
        time.sleep(0.02)
    return until() if until is not None else True


def test_gui_flow(tmp_path, monkeypatch):
    import tkinter as tk

    from diskid import gui
    from diskid.backends import DemoBackend

    shown = []
    monkeypatch.setattr(gui.messagebox, "showinfo", lambda *a, **k: shown.append(a))
    monkeypatch.setattr(gui.messagebox, "showerror", lambda *a, **k: shown.append(("ERR",) + a))

    root = tk.Tk()
    try:
        app = gui.App(root, DemoBackend(step_seconds=0.7))

        # 1. Перший результат: зовнішня флешка видима, внутрішній диск приховано
        assert pump(root, 10, lambda: len(app.devices) >= 2), "немає даних від фонового потоку"
        assert len(app.inner.winfo_children()) == len(app._visible()) >= 1

        # 2. «Під'єднання» нових носіїв: підсвічування і всі чотири пристрої
        assert pump(root, 15, lambda: len(app.devices) == 4)
        pump(root, 0.5)
        assert app.new_paths, "щойно під'єднаний носій не підсвічено"
        visible = app._visible()
        assert len(visible) == 3 and all(d.external for d in visible)
        assert visible[0].path in app.new_paths  # новий — угорі

        # 3. Внутрішні диски
        app.show_internal.set(True)
        app._render()
        assert len(app._visible()) == 4

        # 4. Буфер обміну
        app._copy_all()
        clip = root.clipboard_get()
        assert "60A44C3FACC9E3B1B9C70B5D" in clip and "Серійний номер:" in clip

        # 5. Діагностика у фоновому потоці
        path = str(tmp_path / "gui-diag.txt")
        app._start_diag(path)
        assert pump(root, 30, lambda: bool(shown)), "діагностика не завершилася"
        assert shown[0][0] != "ERR", shown
        with open(path, encoding="utf-8-sig") as f:
            assert "Розпізнані носії" in f.read()
        assert app.diag_link.cget("text") == "Зберегти діагностику…"
    finally:
        root.destroy()
