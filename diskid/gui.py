"""Графічний інтерфейс (Tkinter): картки носіїв з автоматичним оновленням."""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox
from tkinter import font as tkfont
from tkinter import ttk
from typing import Dict, List, Optional

from . import __version__
from .model import Device, device_as_text, human_size, sort_devices

POLL_SECONDS = 1.5      # як часто перевіряти, чи змінився перелік носіїв
RECHECK_SECONDS = 3.0   # повторне опитування після зміни (дані з'являються не одразу)

C = {
    "bg": "#eef1f4", "card": "#ffffff", "border": "#cfd6dd", "text": "#1b1f24",
    "muted": "#5f6b76", "new": "#2e7d32", "warn": "#9a5b00", "serial": "#0d3c75",
}


class Scanner(threading.Thread):
    """Фоновий потік: опитує ОС і передає результати в чергу для інтерфейсу."""

    def __init__(self, backend, out: "queue.Queue"):
        super().__init__(daemon=True)
        self.backend = backend
        self.out = out
        self.wake = threading.Event()
        self._last_sig = object()
        self._recheck_at = 0.0
        self._force = False

    def refresh(self):
        self._force = True
        self.wake.set()

    def run(self):
        while True:
            self.wake.clear()
            try:
                sig = self.backend.signature()
                due = bool(self._recheck_at) and time.monotonic() >= self._recheck_at
                forced, self._force = self._force, False
                if sig != self._last_sig or due or forced:
                    changed = sig != self._last_sig
                    self.out.put(("busy", None))
                    devices = self.backend.scan()
                    self._last_sig = sig
                    self._recheck_at = time.monotonic() + RECHECK_SECONDS if changed else 0.0
                    self.out.put(("devices", devices))
            except Exception as exc:  # не зупиняємо опитування через одну помилку
                self.out.put(("error", "%s: %s" % (type(exc).__name__, exc)))
            self.wake.wait(POLL_SECONDS)


class App:
    def __init__(self, root: tk.Tk, backend):
        self.root = root
        self.backend = backend
        self.devices: List[Device] = []
        self.prev: Optional[Dict[str, tuple]] = None
        self.new_paths: set = set()
        self.show_internal = tk.BooleanVar(value=False)
        self._diag_running = False

        root.title("Ідентифікатор носіїв — марка, модель, серійний номер")
        root.geometry("780x660")
        root.minsize(580, 420)
        root.configure(bg=C["bg"])
        self._setup_fonts()
        self._setup_style()
        self._build()

        self.q: "queue.Queue" = queue.Queue()
        self.scanner = Scanner(backend, self.q)
        self.scanner.start()
        root.after(100, self._drain)

    # -- оформлення -------------------------------------------------------
    def _setup_fonts(self):
        base = tkfont.nametofont("TkDefaultFont").actual("family")
        mono = tkfont.nametofont("TkFixedFont").actual("family")
        if sys.platform.startswith("win"):
            base, mono = "Segoe UI", "Consolas"
        b = 13 if sys.platform == "darwin" else 11
        self.f_h1 = tkfont.Font(family=base, size=b + 4, weight="bold")
        self.f_title = tkfont.Font(family=base, size=b + 2, weight="bold")
        self.f_body = tkfont.Font(family=base, size=b)
        self.f_small = tkfont.Font(family=base, size=b - 1)
        self.f_badge = tkfont.Font(family=base, size=b - 2, weight="bold")
        self.f_link = tkfont.Font(family=base, size=b - 1, underline=True)
        self.f_mono = tkfont.Font(family=mono, size=b + 2, weight="bold")

    def _setup_style(self):
        style = ttk.Style(self.root)
        if sys.platform.startswith("linux") and "clam" in style.theme_names():
            style.theme_use("clam")
        style.configure("TCheckbutton", background=C["bg"], font=self.f_body)
        style.configure("TButton", font=self.f_body, padding=(10, 4))
        style.configure("Copy.TButton", font=self.f_small, padding=(8, 2))

    def _build(self):
        hdr = tk.Frame(self.root, bg=C["bg"])
        hdr.pack(fill="x", padx=18, pady=(14, 4))
        tk.Label(hdr, text="Під'єднайте флеш-накопичувач або диск", font=self.f_h1,
                 bg=C["bg"], fg=C["text"], anchor="w").pack(fill="x")
        tk.Label(hdr, text="Марка, модель і серійний номер з'являться тут автоматично.",
                 font=self.f_body, bg=C["bg"], fg=C["muted"], anchor="w").pack(fill="x")

        foot = tk.Frame(self.root, bg=C["bg"])
        foot.pack(side="bottom", fill="x", padx=18, pady=(4, 6))
        status_row = tk.Frame(foot, bg=C["bg"])
        status_row.pack(side="bottom", fill="x", pady=(6, 0))
        self.diag_link = tk.Label(status_row, text="Зберегти діагностику…", font=self.f_link,
                                  bg=C["bg"], fg=C["serial"], cursor="hand2")
        self.diag_link.pack(side="right")
        self.diag_link.bind("<Button-1>", self._diag)
        self.status = tk.Label(status_row, text="Пошук носіїв…", font=self.f_small, bg=C["bg"],
                               fg=C["muted"], anchor="w")
        self.status.pack(side="left", fill="x", expand=True)
        ttk.Checkbutton(foot, text="Показувати внутрішні диски", variable=self.show_internal,
                        command=self._render).pack(side="left")
        ttk.Button(foot, text="Оновити", command=self._refresh).pack(side="right")
        self.copy_all_btn = ttk.Button(foot, text="Копіювати все", command=self._copy_all)
        self.copy_all_btn.pack(side="right", padx=(0, 8))

        wrap = tk.Frame(self.root, bg=C["bg"])
        wrap.pack(fill="both", expand=True, padx=(18, 6), pady=(6, 0))
        self.canvas = tk.Canvas(wrap, bg=C["bg"], highlightthickness=0, bd=0)
        sb = ttk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.canvas, bg=C["bg"])
        self.win = self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(
            scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", lambda e: self.canvas.itemconfigure(
            self.win, width=e.width - 12))
        self.root.bind_all("<MouseWheel>", self._wheel)
        self.root.bind_all("<Button-4>", lambda e: self._scroll(-3))
        self.root.bind_all("<Button-5>", lambda e: self._scroll(3))
        self.root.bind("<F5>", lambda e: self._refresh())
        self.root.bind("<Control-d>", self._diag)

    # -- прокручування ----------------------------------------------------
    def _scroll(self, units: int):
        if self.inner.winfo_height() > self.canvas.winfo_height():
            self.canvas.yview_scroll(units, "units")

    def _wheel(self, e):
        if sys.platform == "darwin":
            self._scroll(-e.delta)
        else:
            self._scroll(-3 if e.delta > 0 else 3)

    # -- дані -------------------------------------------------------------
    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "devices":
                    self._on_devices(payload)
                elif kind == "busy":
                    self.status.configure(text="Зчитування даних про носії…", fg=C["muted"])
                elif kind == "error":
                    self.status.configure(text="Помилка опитування: " + payload, fg=C["warn"])
                elif kind in ("diag_done", "diag_error"):
                    self._diag_finished(kind, payload)
        except queue.Empty:
            pass
        self.root.after(150, self._drain)

    def _on_devices(self, devices: List[Device]):
        current = {d.path: d.key for d in devices}
        arrived = set()
        if self.prev is not None:
            for path, key in current.items():
                old = self.prev.get(path)
                if old is None or old[3] != key[3] or (old[1] and key[1] and old[1] != key[1]):
                    arrived.add(path)
        self.prev = current
        if arrived:
            self.new_paths = arrived
        else:
            self.new_paths &= set(current)
        self.devices = devices
        self._render()
        visible_new = [d for d in devices if d.path in arrived and
                       (d.external or self.show_internal.get())]
        if visible_new:
            self._notify()

    def _visible(self) -> List[Device]:
        show_all = self.show_internal.get()
        items = [d for d in self.devices if d.external or show_all]
        items = sort_devices(items)
        return sorted(items, key=lambda d: d.path not in self.new_paths)

    def _notify(self):
        self.canvas.yview_moveto(0)
        try:
            self.root.bell()
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.after(800, lambda: self.root.attributes("-topmost", False))
        except tk.TclError:
            pass

    def _refresh(self):
        self.status.configure(text="Оновлення…", fg=C["muted"])
        self.scanner.refresh()

    # -- відображення -----------------------------------------------------
    def _render(self):
        for w in self.inner.winfo_children():
            w.destroy()
        items = self._visible()
        hidden = sum(1 for d in self.devices if not d.external) if not self.show_internal.get() else 0
        if not items:
            tk.Label(self.inner, text="Зовнішніх носіїв не виявлено.\n"
                                      "Під'єднайте флеш-накопичувач або диск до USB-порту.",
                     font=self.f_body, bg=C["bg"], fg=C["muted"], justify="center").pack(
                pady=(50, 8), fill="x")
            if hidden:
                tk.Label(self.inner, text="Внутрішні диски приховано (%d) — щоб побачити їх, "
                                          "позначте «Показувати внутрішні диски»." % hidden,
                         font=self.f_small, bg=C["bg"], fg=C["muted"], wraplength=520,
                         justify="center").pack(fill="x")
        labels = ["Серійний номер"] + [k for d in items for k, _ in d.extra]
        label_w = max(self.f_body.measure(t + ":") for t in labels) + 16
        for d in items:
            self._card(d, d.path in self.new_paths, label_w)
        stamp = time.strftime("%H:%M:%S")
        text = "Оновлено о %s · показано носіїв: %d" % (stamp, len(items))
        if hidden:
            text += " · внутрішніх приховано: %d" % hidden
        self.status.configure(text=text + " · v" + __version__, fg=C["muted"])

    def _card(self, d: Device, is_new: bool, label_w: int):
        edge = tk.Frame(self.inner, bg=C["new"] if is_new else C["border"],
                        padx=2 if is_new else 1, pady=2 if is_new else 1)
        edge.pack(fill="x", pady=6)
        card = tk.Frame(edge, bg=C["card"], padx=16, pady=12)
        card.pack(fill="x")

        top = tk.Frame(card, bg=C["card"])
        top.pack(fill="x")
        if is_new:
            tk.Label(top, text="  ЩОЙНО ПІД'ЄДНАНО  ", font=self.f_badge, bg=C["new"],
                     fg="white").pack(side="right", anchor="n")
        tk.Label(top, text=d.title, font=self.f_title, bg=C["card"], fg=C["text"],
                 anchor="w", justify="left").pack(side="left", fill="x", expand=True)

        parts = [d.bus, human_size(d.size)] + list(d.volumes)
        if not d.external:
            parts.append("внутрішній")
        tk.Label(card, text="  ·  ".join(p for p in parts if p and p != "—"), font=self.f_small,
                 bg=C["card"], fg=C["muted"], anchor="w", justify="left",
                 wraplength=640).pack(fill="x", pady=(2, 8))

        grid = tk.Frame(card, bg=C["card"])
        grid.pack(fill="x")
        grid.columnconfigure(0, minsize=label_w)
        grid.columnconfigure(1, weight=1)
        rows = [
            ("Марка", d.brand or "не вказана виробником", False, self.f_body,
             C["text"] if d.brand else C["muted"]),
            ("Модель", d.model or "—", False, self.f_body, C["text"]),
            ("Серійний номер", d.serial or "відсутній", bool(d.serial),
             self.f_mono if d.serial else self.f_body, C["serial"] if d.serial else C["warn"]),
        ]
        for label, value in d.extra:
            rows.append((label, value, True, self.f_mono, C["serial"]))
        for r, (label, value, copyable, fnt, fg) in enumerate(rows):
            tk.Label(grid, text=label + ":", font=self.f_body, bg=C["card"], fg=C["muted"],
                     anchor="w").grid(row=r, column=0, sticky="w", pady=3)
            self._value(grid, value, fnt, fg).grid(row=r, column=1, sticky="we", pady=3)
            if copyable:
                btn = ttk.Button(grid, text="Копіювати", style="Copy.TButton")
                btn.configure(command=lambda v=value, b=btn: self._copy(v, b))
                btn.grid(row=r, column=2, sticky="e", padx=(8, 0))
        if d.serial_note:
            tk.Label(card, text=d.serial_note, font=self.f_small, bg=C["card"], fg=C["warn"],
                     anchor="w", justify="left", wraplength=640).pack(fill="x", pady=(6, 0))

    def _value(self, parent, text: str, fnt, fg):
        """Поле лише для читання: виглядає як текст, але його можна виділити."""
        var = tk.StringVar(value=text)
        e = tk.Entry(parent, textvariable=var, font=fnt, fg=fg, relief="flat", bd=0,
                     highlightthickness=0, state="readonly", readonlybackground=C["card"],
                     width=max(8, len(text) + 1))
        e._var = var  # утримуємо посилання на змінну
        return e

    # -- діагностика ------------------------------------------------------
    def _diag(self, event=None):
        if self._diag_running:
            return
        from .diagnostics import default_filename
        path = filedialog.asksaveasfilename(
            parent=self.root, title="Зберегти діагностичний звіт",
            initialdir=_default_dir(), initialfile=default_filename(),
            defaultextension=".txt",
            filetypes=[("Текстові файли", "*.txt"), ("Усі файли", "*.*")])
        if path:
            self._start_diag(path)

    def _start_diag(self, path: str):
        from .diagnostics import save_report
        self._diag_running = True
        self.diag_link.configure(text="Збирання діагностики…", cursor="watch")
        backend_cls = type(self.backend)

        def work():
            try:
                # окремий екземпляр, щоб не заважати фоновому опитуванню
                self.q.put(("diag_done", save_report(backend_cls(), path)))
            except Exception as exc:
                self.q.put(("diag_error", "%s: %s" % (type(exc).__name__, exc)))

        threading.Thread(target=work, daemon=True).start()

    def _diag_finished(self, kind: str, payload: str):
        self._diag_running = False
        self.diag_link.configure(text="Зберегти діагностику…", cursor="hand2")
        if kind == "diag_done":
            messagebox.showinfo(
                "Діагностика", "Звіт збережено:\n%s\n\nФайл містить серійні номери всіх "
                "дисків цього комп'ютера. Передавайте його відповідно до встановлених "
                "правил." % payload, parent=self.root)
        else:
            messagebox.showerror("Діагностика", "Не вдалося зберегти звіт:\n" + payload,
                                 parent=self.root)

    # -- буфер обміну -----------------------------------------------------
    def _to_clipboard(self, text: str):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update_idletasks()

    def _flash(self, btn, text: str, original: str):
        try:
            btn.configure(text=text)
            self.root.after(1500, lambda: btn.winfo_exists() and btn.configure(text=original))
        except tk.TclError:
            pass

    def _copy(self, value: str, btn):
        self._to_clipboard(value)
        self._flash(btn, "Скопійовано ✓", "Копіювати")

    def _copy_all(self):
        items = self._visible()
        if not items:
            return
        self._to_clipboard("\n\n".join(device_as_text(d) for d in items))
        self._flash(self.copy_all_btn, "Скопійовано ✓", "Копіювати все")


def _default_dir() -> str:
    home = os.path.expanduser("~")
    for name in ("Desktop", "Стільниця", "Робочий стіл"):
        d = os.path.join(home, name)
        if os.path.isdir(d):
            return d
    return home


def run(backend) -> None:
    root = tk.Tk()
    try:
        from .icon import ICON_PNG
        root._icon = tk.PhotoImage(data=ICON_PNG)
        root.iconphoto(True, root._icon)
    except Exception:
        pass
    App(root, backend)
    root.mainloop()
