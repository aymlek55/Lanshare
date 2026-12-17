"""Main window: header with tabs, the two pages, and the queue that carries results from threads."""

import json
import os
import queue
import shutil
import tkinter as tk
from tkinter import messagebox

from . import kit
from .download_page import DownloadPage
from .kit import C
from .share_page import SharePage


class Settings(dict):
    """Remembered choices, kept in %APPDATA%\\LanShare\\settings.json."""

    def __init__(self):
        dict.__init__(self)
        self.folder = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "LanShare")
        self.path = os.path.join(self.folder, "settings.json")
        try:
            with open(self.path, encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict):
                self.update(loaded)
        except (OSError, ValueError):
            pass

    def save(self):
        try:
            os.makedirs(self.folder, exist_ok=True)
            temporary = self.path + ".tmp"
            with open(temporary, "w", encoding="utf-8") as handle:
                json.dump(self, handle, ensure_ascii=False, indent=1)
            os.replace(temporary, self.path)
        except OSError:
            pass  # remembering things is a convenience, never a reason to complain


def find_wget(base_dir):
    for candidate in (os.path.join(base_dir, "..", "bin", "wget.exe"), os.path.join(base_dir, "bin", "wget.exe")):
        if os.path.isfile(candidate):
            return os.path.abspath(candidate)
    return shutil.which("wget") or ""


class App:
    def __init__(self, base_dir):
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("LanShare")
        self.ui = ui = kit.UI(self.root)
        P = ui.px
        self.settings = Settings()
        self.wget = find_wget(base_dir)
        self.events = queue.Queue()
        self.root.report_callback_exception = self._crash
        try:
            self.root.iconphoto(True, ui.image("app"))
        except tk.TclError:
            pass

        header = tk.Frame(self.root, bg=C["card"])
        header.pack(fill="x")
        brand = tk.Frame(header, bg=C["card"])
        brand.pack(side="left", padx=(P(22), 0))
        tk.Label(brand, image=ui.image("logo"), bg=C["card"]).pack(side="left")
        tk.Label(brand, text="LanShare", font=ui.h2, bg=C["card"], fg=C["text"]).pack(side="left", padx=(P(10), 0))
        self.tabs = kit.Tabs(header, ui, [("share", "Share"), ("download", "Download")], self.show)
        self.tabs.pack(side="right", padx=(0, P(12)))
        tk.Frame(self.root, height=1, bg=C["line"]).pack(fill="x")

        body = tk.Frame(self.root, bg=C["bg"])
        body.pack(fill="both", expand=True, padx=P(26), pady=(P(20), P(18)))
        self.pages = {"share": SharePage(body, self), "download": DownloadPage(body, self)}
        self.handlers = {"server": self.pages["share"].on_server, "browse": self.pages["download"].on_browse,
                         "dl": self.pages["download"].on_dl, "scan": self.pages["download"].on_scan,
                         "firewall": self.pages["share"].on_firewall}
        self.show("share")

        width, height = P(830), P(790)
        screen_w, screen_h = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        width, height = min(width, screen_w - 40), min(height, screen_h - 100)
        self.root.geometry(f"{width}x{height}+{(screen_w - width) // 2}+{max(8, (screen_h - height) // 3)}")
        self.root.minsize(min(P(720), width), min(P(620), height))
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.root.after(100, self._pump)
        self.root.deiconify()

    def show(self, key):
        for name, page in self.pages.items():
            if name != key:
                page.pack_forget()
                if hasattr(page, "on_hide"):
                    page.on_hide()
        self.pages[key].pack(fill="both", expand=True)
        self.tabs.select(key)
        if hasattr(self.pages[key], "on_show"):
            self.pages[key].on_show()

    def post(self, kind, payload):
        """Called from any thread; the window picks it up on its own thread."""
        self.events.put((kind, payload))

    def _pump(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self.handlers[kind](payload)
        except queue.Empty:
            pass
        self.root.after(100, self._pump)

    def _crash(self, kind, value, trace):
        import traceback
        text = "".join(traceback.format_exception(kind, value, trace))
        try:
            os.makedirs(self.settings.folder, exist_ok=True)
            with open(os.path.join(self.settings.folder, "error.log"), "a", encoding="utf-8") as handle:
                handle.write(text + "\n")
        except OSError:
            pass
        messagebox.showerror("LanShare", f"Something unexpected happened:\n\n{value}\n\nDetails were saved to "
                             f"{os.path.join(self.settings.folder, 'error.log')}")

    def close(self):
        for page in self.pages.values():
            page.shutdown()
        self.root.destroy()

    def run(self):
        self.root.mainloop()
