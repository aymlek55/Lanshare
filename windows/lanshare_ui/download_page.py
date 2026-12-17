"""The Download tab: browse another device and fetch from it with wget."""

import os
import threading
import tkinter as tk
from tkinter import filedialog, ttk

import client
import discovery
import server
from .kit import C, Button, Card, Combo, Field, Filter, ItemList, heading


def default_destination():
    return os.path.join(os.path.expanduser("~"), "Downloads", "LanShare")


def shorten(text, limit):
    """Cut the middle out of long text so the start and the end stay readable."""
    if len(text) <= limit:
        return text
    keep = limit - 1
    return text[: keep // 2] + "…" + text[len(text) - (keep - keep // 2):]


class DownloadPage(tk.Frame):
    def __init__(self, parent, app):
        tk.Frame.__init__(self, parent, bg=C["bg"])
        self.app, self.ui = app, app.ui
        self.client = None
        self.server_name = ""
        self.path = ""
        self.entries = []
        self.shown = []          # indexes into self.entries of the rows the list shows (the filter hides the others)
        self.ticked = set()      # paths ticked in this folder, also while the filter hides them
        self.filter_text = ""
        self.token = 0
        self.loading = False
        self.cancel = None  # a threading.Event while a download is running
        self.dest = app.settings.get("dest") or default_destination()
        # finding devices on the network
        self.visible = False    # the Download tab is showing
        self.scan_token = 0     # results of an older sweep are ignored
        self.scan_round = 0
        self.scanning = False
        self.scan_cancel = None
        self.timer = None
        self.empty_rounds = 0
        self.found = {}         # address -> device, as of the last sweep
        self.tried = set()      # addresses already connected to automatically once
        self.typed = False      # the person chose or typed an address: from then on they decide
        self.no_network = False
        self.keep_looking = False   # sweep again and again until a device is connected
        self._build()
        self.render()

    # ---- layout ---------------------------------------------------------------------
    def _build(self):
        ui, P = self.ui, self.ui.px
        heading(self, ui, "Download from another device",
                "On the other device open LanShare, choose Share and press Start sharing. "
                "This computer finds it by itself and connects.").pack(fill="x")

        connect = Card(self, ui)
        connect.pack(fill="x", pady=(P(14), 0))
        finder = tk.Frame(connect.inner, bg=C["card"])
        finder.pack(fill="x")
        self.finder_text = tk.Label(finder, text="", font=ui.bold, bg=C["card"], fg=C["text"], anchor="w")
        self.finder_text.pack(side="left")
        self.rescan_button = Button(finder, ui, "Scan again", self.rescan, "link")
        self.rescan_button.pack(side="right")
        self.devices = tk.Frame(connect.inner, bg=C["card"])
        self.devices.pack(fill="x")
        self.finder_hint = tk.Label(connect.inner, text="", font=ui.small, fg=C["muted"], bg=C["card"],
                                    anchor="w", justify="left")
        connect.inner.bind("<Configure>", lambda event: self.finder_hint.configure(wraplength=max(200, event.width - 8)))
        self.separator = tk.Frame(connect.inner, height=1, bg=C["line"])
        self.separator.pack(fill="x", pady=(P(12), P(12)))
        row = tk.Frame(connect.inner, bg=C["card"])
        row.pack(fill="x")
        self.address = Combo(row, ui, "Or type an address, for example 192.168.1.20:8000", width=28)
        self.address.pack(side="left", fill="x", expand=True)
        recent = self.app.settings.get("recent", [])
        self.address.choices(recent)
        if recent:
            self.address.set(recent[0])
        self.pin = Field(row, ui, "PIN (if needed)", width=12, show="•")
        self.pin.pack(side="left", padx=(P(12), 0))
        self.connect_button = Button(row, ui, "Connect", self.connect, pady=9)
        self.connect_button.pack(side="left", padx=(P(12), 0), anchor="s")
        self.status = tk.Label(connect.inner, text="", font=ui.small, fg=C["muted"], bg=C["card"],
                               anchor="w", justify="left", width=10)
        self.status.pack(fill="x", pady=(P(8), 0))
        self.address.entry.bind("<Return>", lambda event: self.connect())
        self.pin.entry.bind("<Return>", lambda event: self.connect())
        for field in (self.address, self.pin):
            field.entry.bind("<Key>", self._typing, add="+")

        files = Card(self, ui)     # packed below, after the foot: when the window is short, the list shrinks, not the buttons
        bar = tk.Frame(files.inner, bg=C["card"])
        bar.pack(fill="x", pady=(0, P(8)))
        self.all_button = Button(bar, ui, "Select all", self.toggle_all, "secondary")
        self.all_button.pack(side="right")
        self.filter = Filter(bar, ui, "Filter", self.set_filter)    # shown only when the list is long (see render)
        self.up_button = Button(bar, ui, "↑  Up", self.go_up, "secondary")
        self.up_button.pack(side="left")
        self.crumbs = tk.Label(bar, text="", font=ui.bold, bg=C["card"], fg=C["text"], anchor="w")
        self.crumbs.pack(side="left", padx=(P(12), 0))
        box = tk.Frame(files.inner, bg=C["line"])
        box.pack(fill="both", expand=True)
        self.list = ItemList(box, ui, "check", "Connect to another device to see its files here.",
                             height=4, on_toggle=self.toggle, on_open=self.open_row)
        self.list.pack(fill="both", expand=True, padx=1, pady=1)
        tk.Label(files.inner, text="Click to tick. Double-click a folder to open it.", font=ui.small,
                 bg=C["card"], fg=C["muted"]).pack(anchor="w", pady=(P(6), 0))

        foot = tk.Frame(self, bg=C["bg"])
        foot.pack(side="bottom", fill="x", pady=(P(12), 0))
        files.pack(fill="both", expand=True, pady=(P(14), 0))
        where = tk.Frame(foot, bg=C["bg"])
        where.pack(fill="x")
        tk.Label(where, text="Save to", font=ui.small, bg=C["bg"], fg=C["muted"]).pack(side="left")
        self.dest_label = tk.Label(where, text="", font=ui.font, bg=C["bg"], fg=C["text"])
        self.dest_label.pack(side="left", padx=(P(8), P(4)))
        Button(where, ui, "Change", self.change_folder, "link").pack(side="left")
        Button(where, ui, "Open folder", self.open_folder, "link").pack(side="left")
        self._show_destination()

        run = tk.Frame(foot, bg=C["bg"])
        run.pack(fill="x", pady=(P(8), 0))
        side = tk.Frame(run, bg=C["bg"])
        side.pack(side="left", fill="x", expand=True)
        self.info = tk.Label(side, text="", font=ui.font, bg=C["bg"], fg=C["muted"], anchor="w",
                             justify="left", width=10)
        self.info.pack(fill="x")
        self.bar = ttk.Progressbar(side, style="Bar.Horizontal.TProgressbar", maximum=100, mode="determinate")
        self.go = Button(run, ui, "Download", self.go_clicked)
        self.go.pack(side="right", padx=(P(12), 0))

    def _show_destination(self):
        self.dest_label.configure(text=shorten(self.dest, 58))

    def _say(self, text, tone="info"):
        color = {"info": C["muted"], "ok": C["ok"], "error": C["danger"]}[tone]
        self.status.configure(text=text, fg=color)

    # ---- state ------------------------------------------------------------------------
    def update_buttons(self):
        running = self.cancel is not None
        idle = not self.loading and not running
        checked = len(self.ticked)
        every_shown = bool(self.list.rows) and all(row.get("checked") for row in self.list.rows)
        self.connect_button.enable(idle)
        self.up_button.enable(idle and self.client is not None and bool(self.path))
        self.rescan_button.enable(not running)
        self.all_button.enable(bool(self.list.rows) and not running)
        self.all_button.configure(text="Clear" if every_shown else "Select all")
        if running:
            self.go.configure(text="Cancel")
            self.go.restyle("danger")
            self.go.enable(True)
        else:
            self.go.restyle("primary")
            if not self.entries:
                self.go.configure(text="Download")
            elif checked:
                self.go.configure(text=f"Download {checked} selected")
            elif self.filter_text.strip():
                self.go.configure(text=f"Download {len(self.shown)} shown" if self.shown else "Download")
            else:
                self.go.configure(text="Download everything here")
            self.go.enable((bool(checked) or bool(self.shown)) and not self.loading)

    def render(self):
        wanted = self.filter_text.lower().split()
        self.shown = [i for i, e in enumerate(self.entries) if all(word in e["name"].lower() for word in wanted)]
        rows = [{"name": self.entries[i]["name"], "dir": self.entries[i]["dir"],
                 "checked": self.entries[i]["path"] in self.ticked,
                 "note": "" if self.entries[i]["dir"] else server.human_size(self.entries[i]["size"])} for i in self.shown]
        self.list.empty.configure(text="No matches." if self.entries else "Nothing is shared here." if self.client
                                  else "Connect to another device to see its files here.")
        self.list.set_rows(rows)
        if len(self.entries) > 7 or self.filter_text:   # only a long list needs searching
            self.filter.pack(side="right", padx=(0, self.ui.px(10)), after=self.all_button)
        else:
            self.filter.pack_forget()
        names = ["Shared"] + [part for part in self.path.split("/") if part]
        self.crumbs.configure(text="  ›  ".join(shorten(name, 22) for name in names[-4:]) if self.client else "")
        self.update_buttons()

    # ---- talking to the other device -----------------------------------------------------
    def connect(self):
        """The Connect button or Enter: from here on the person decides which device to use."""
        self.typed = True
        self._connect_now()

    def _connect_now(self):
        if self.cancel is None and not self.loading:
            self._request("", connect=True)

    def _request(self, path, connect=False):
        self.token += 1
        token = self.token
        address, pin = self.address.get(), self.pin.get()
        known = None if connect else self.client
        self.loading = True
        self._say("Connecting…" if connect else "Loading…")
        self.update_buttons()

        def work():
            try:
                session = known or client.Client(address, pin)
                name = session.info().get("name", "") if connect else ""
                result = {"ok": True, "client": session, "name": name, "entries": session.listdir(path)}
            except client.ClientError as error:
                result = {"ok": False, "error": str(error)}
            except Exception as error:  # a surprise must never leave the page stuck on "Loading"
                result = {"ok": False, "error": f"Something went wrong: {error}"}
            result.update(token=token, path=path, connect=connect)
            self.app.post("browse", result)

        threading.Thread(target=work, daemon=True).start()

    def on_browse(self, result):
        if result["token"] != self.token:
            return
        self.loading = False
        if not result["ok"]:
            self._say(result["error"], "error")
            self.update_buttons()
            if self.keep_looking:
                self._schedule_scan(2000)
            return
        self.client = result["client"]
        self.path, self.entries = result["path"], result["entries"]
        self.ticked.clear()
        self.filter_text = ""
        self.filter.set("")             # a new folder starts unfiltered (set_filter sees nothing changed)
        if result["connect"]:
            self.server_name = result["name"] or self.client.base[len("http://"):]
            self._remember(self.client.base[len("http://"):])
            self.keep_looking = False   # found what we were looking for
            self._stop_scan()
            self._show_devices()
        self._say(f"Connected to {self.server_name}" + ("" if self.entries else ". Nothing is shared here."), "ok")
        self.render()

    def _remember(self, address):
        recent = [a for a in self.app.settings.get("recent", []) if a != address]
        self.app.settings["recent"] = ([address] + recent)[:6]
        self.app.settings.save()
        self.address.choices(self.app.settings["recent"])

    # ---- finding devices on the network -----------------------------------------------------
    def _typing(self, event):
        if event.keysym in ("Return", "KP_Enter", "Tab", "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return
        if event.char or event.keysym in ("BackSpace", "Delete"):
            self.typed = True

    def on_show(self):
        self.visible = True
        if self.client is None:
            self.keep_looking = True
        self._finder_text()
        if self.keep_looking:
            self._schedule_scan(50)

    def on_hide(self):
        self.visible = False
        self._stop_scan()

    def rescan(self):
        """Look again now. This also lets the computer connect by itself again."""
        self.typed = False
        self.tried.clear()
        self.empty_rounds = 0
        self.scan_round = 0
        self.keep_looking = self.client is None
        self._stop_scan()
        self._finder_text()
        self._schedule_scan(50)

    def _schedule_scan(self, delay):
        if self.timer is None and self.visible:
            self.timer = self.after(delay, self._scan_tick)

    def _stop_scan(self):
        self.scan_token += 1
        if self.scan_cancel is not None:
            self.scan_cancel.set()
            self.scan_cancel = None
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.scanning = False

    def _scan_tick(self):
        self.timer = None
        if not self.visible or self.scanning:
            return
        if self.loading or self.cancel is not None:
            self._schedule_scan(1500)
            return
        self.scanning = True
        self.scan_token += 1
        token = self.scan_token
        deep = self.scan_round % 5 == 1   # now and then also try the ports a busy computer moves its share to
        self.scan_round += 1
        cancel = self.scan_cancel = threading.Event()
        post = self.app.post

        def work():
            try:
                networks = discovery.scan_networks()
                own = [item["ip"] for item in discovery.local_networks()]
                ports = discovery.PORTS if deep else (discovery.DEFAULT_PORT,)
                devices = discovery.scan(networks, ports, cancel, lambda device: post("scan", {"token": token, "device": device}), own)
                result = {"devices": devices, "networks": len(networks)}
            except Exception:  # whatever went wrong, the page must carry on and try again
                result = {"devices": [], "networks": 1}
            post("scan", dict(result, token=token, done=True, deep=deep, cancelled=cancel.is_set()))

        threading.Thread(target=work, daemon=True).start()

    def on_scan(self, result):
        if result["token"] != self.scan_token:
            return
        if "device" in result:  # one turned up while the sweep is still running
            self.found[result["device"]["address"]] = result["device"]
            self._show_devices()
            return
        self.scanning = False
        self.scan_cancel = None
        if not result["cancelled"]:
            seen = {device["address"] for device in result["devices"]}
            for address in list(self.found):
                gone = address not in seen and (result["deep"] or self.found[address]["port"] == discovery.DEFAULT_PORT)
                if gone:
                    del self.found[address]
            for device in result["devices"]:
                self.found[device["address"]] = device
            self.no_network = result["networks"] == 0
            self.empty_rounds = 0 if self.found else self.empty_rounds + 1
        self.tried &= set(self.found)  # a device that went away and came back may be tried again
        self._show_devices()
        self._auto_connect()
        if self.visible and self.keep_looking and self.client is None:
            self._schedule_scan(2500 if self.empty_rounds < 8 else 6000)

    def _auto_connect(self):
        if self.typed or self.client is not None or self.loading or self.cancel is not None:
            return
        if len(self.found) != 1:  # none yet, or several: the person picks
            return
        device = next(iter(self.found.values()))
        if device["address"] in self.tried:
            return
        self.tried.add(device["address"])
        self.address.set(device["address"])
        self.pin.set("")
        if device["pin"]:
            self._say(f"Found {device['name'] or device['address']}. It needs a PIN: type it, then press Connect.")
            self.pin.entry.focus_set()
        else:
            self._connect_now()

    def pick(self, device):
        self.typed = True
        self.address.set(device["address"])
        self.pin.set("")
        if device["pin"]:
            self._say(f"{device['name'] or device['address']} needs a PIN. Type it, then press Connect.")
            self.pin.entry.focus_set()
        else:
            self._connect_now()

    def _others(self):
        """The devices found, except the one this page is connected to."""
        current = self.client.base[len("http://"):] if self.client is not None else None
        shown = [d for d in self.found.values() if d["address"] != current]
        return sorted(shown, key=lambda d: (d["name"].lower(), d["address"]))

    def _finder_text(self):
        hint = ""
        others = len(self._others())
        if self.client is not None:
            text = "Connected" + (f". {others} other device{'s' if others != 1 else ''} found" if others else "")
        elif self.no_network:
            text = "No network found"
            hint = "This computer does not seem to be connected to a network. Join the same Wi-Fi as the other device."
        elif self.found:
            count = len(self.found)
            text = f"Found {count} device{'s' if count != 1 else ''} on your network"
        elif self.empty_rounds >= 3:
            text = "No device found yet. Still looking…"
            hint = ("On the other device open LanShare, choose Share and press Start sharing. Both devices must be on "
                    "the same Wi-Fi or network. If it is a Windows PC, LanShare there has to be allowed through "
                    "Windows Firewall: it offers to do that when sharing starts.")
        else:
            text = "Looking for devices on your network…"
        self.finder_text.configure(text=text)
        if hint:
            self.finder_hint.configure(text=hint)
            self.finder_hint.pack(fill="x", pady=(self.ui.px(8), 0), before=self.separator)
        else:
            self.finder_hint.pack_forget()

    def _show_devices(self):
        ui, P = self.ui, self.ui.px
        for child in self.devices.winfo_children():
            child.destroy()
        self.devices.configure(height=1)  # an emptied frame would otherwise keep the height of its old rows
        for device in self._others()[:5]:
            line = tk.Frame(self.devices, bg=C["soft"])
            line.pack(fill="x", pady=(P(8), 0))
            tk.Label(line, text=device["name"] or "LanShare device", font=ui.bold, bg=C["soft"], fg=C["text"],
                     padx=P(12), pady=P(8)).pack(side="left")
            note = device["address"] + ("    needs a PIN" if device["pin"] else "")
            tk.Label(line, text=note, font=ui.small, bg=C["soft"], fg=C["muted"]).pack(side="left")
            Button(line, ui, "Connect", lambda found=device: self.pick(found), "secondary").pack(
                side="right", padx=P(6), pady=P(4))
        self._finder_text()

    # ---- list actions ----------------------------------------------------------------------
    def set_filter(self, text):
        if text != self.filter_text:
            self.filter_text = text
            self.render()

    def _tick(self, index, on):
        path = self.entries[self.shown[index]]["path"]
        row = self.list.rows[index]
        row["checked"] = on
        (self.ticked.add if on else self.ticked.discard)(path)
        self.list.refresh_row(index)

    def toggle(self, index):
        if self.cancel is not None:
            return
        self._tick(index, not self.list.rows[index].get("checked"))
        self.update_buttons()

    def toggle_all(self):
        rows = self.list.rows
        target = not all(row.get("checked") for row in rows)
        for index in range(len(rows)):
            self._tick(index, target)
        self.update_buttons()

    def open_row(self, index):
        entry = self.entries[self.shown[index]]
        if entry["dir"] and self.cancel is None and not self.loading:
            self._request(entry["path"])

    def go_up(self):
        if self.path and self.cancel is None and not self.loading:
            self._request(self.path.rpartition("/")[0])

    # ---- downloading --------------------------------------------------------------------------
    def go_clicked(self):
        if self.cancel is not None:
            self.cancel.set()
            self.go.enable(False)
            self.info.configure(text="Cancelling…", fg=C["muted"])
        elif (self.ticked or self.shown) and not self.loading:
            self.start_download()

    def start_download(self):
        if not self.app.wget:
            self._say("wget.exe was not found next to the program, so downloading is not possible.", "error")
            return
        picked = [e for e in self.entries if e["path"] in self.ticked] or [self.entries[i] for i in self.shown]
        self.cancel = threading.Event()
        downloader = client.Downloader(self.client, self.app.wget, self.dest,
                                       lambda event: self.app.post("dl", event), self.cancel)

        def work():
            try:
                downloader.run(picked)
            except Exception as error:
                self.app.post("dl", {"event": "error", "message": f"Something went wrong: {error}"})

        self.bar["value"] = 0
        self.bar.pack(fill="x", pady=(self.ui.px(6), 0))
        self.info.configure(text="Starting…", fg=C["muted"])
        self.update_buttons()
        threading.Thread(target=work, daemon=True).start()

    def on_dl(self, event):
        if self.cancel is None:
            return
        kind = event.get("event")
        if kind == "progress":
            total, done = event["total"], event["done"]
            self.bar["value"] = 100.0 * done / total if total else 0
            speed = f"   {server.human_size(event['speed'])}/s" if event.get("speed") else ""
            self.info.configure(fg=C["muted"], text=(
                f"File {event['index']} of {event['count']}:  {shorten(event['name'], 34)}   "
                f"{server.human_size(done)} of {server.human_size(total)}{speed}"))
            return
        self.cancel = None
        self.bar.pack_forget()
        if kind == "error":
            self.info.configure(text=event["message"], fg=C["danger"])
        else:
            saved, skipped, failed = event["saved"], event["skipped"], event["failed_count"]
            parts = []
            if saved:
                parts.append(f"{saved} file{'s' if saved != 1 else ''} saved")
            if skipped:
                parts.append(f"{skipped} already there")
            if failed:
                parts.append(f"{failed} failed")
            text = ("Cancelled. " if event["cancelled"] else "") + (", ".join(parts) or "Nothing to download") + "."
            if failed:
                first = event["failed"][0]
                text += f"\n{shorten(first['name'], 40)}: {first['error']}"
            self.info.configure(text=text, fg=C["danger"] if failed else C["ok"] if saved or skipped else C["muted"])
        self.update_buttons()

    # ---- destination -------------------------------------------------------------------------------
    def change_folder(self):
        start = self.dest if os.path.isdir(self.dest) else os.path.expanduser("~")
        path = filedialog.askdirectory(parent=self.app.root, initialdir=start, title="Save downloads in")
        if path:
            self.dest = os.path.normpath(path)
            self.app.settings["dest"] = self.dest
            self.app.settings.save()
            self._show_destination()

    def open_folder(self):
        try:
            os.makedirs(self.dest, exist_ok=True)
            opener = getattr(os, "startfile", None)
            if opener:
                opener(self.dest)
        except OSError as error:
            self._say(f"Could not open the folder: {error}", "error")

    def shutdown(self):
        self.visible = False
        self._stop_scan()
        if self.cancel is not None:
            self.cancel.set()
