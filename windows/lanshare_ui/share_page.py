"""The Share tab: pick folders or files on this computer and serve them."""

import os
import socket
import threading
import time
import tkinter as tk
from tkinter import filedialog, messagebox

import discovery
import server
from . import firewall
from .kit import C, Button, Card, Field, ItemList, heading

ASK_TITLE = "Let other devices connect?"
ASK_TEXT = ("Windows Firewall normally blocks other devices from reaching programs on this computer, so your "
            "phone or another PC could not connect to LanShare.\n\n"
            "LanShare can add a firewall rule that lets devices on your own network, and nothing from the "
            "internet, connect to it. Windows will ask you to confirm once.\n\n"
            "Add the rule now?")


def _key(path):
    return os.path.normcase(os.path.abspath(path))


def _row(path):
    is_dir = os.path.isdir(path)
    name = os.path.basename(path.rstrip("\\/")) or path
    note = "Folder"
    if not is_dir:
        try:
            note = server.human_size(os.path.getsize(path))
        except OSError:
            note = ""
    return {"name": name, "dir": is_dir, "note": note}


class SharePage(tk.Frame):
    def __init__(self, parent, app):
        tk.Frame.__init__(self, parent, bg=C["bg"])
        self.app, self.ui = app, app.ui
        self.items = [p for p in app.settings.get("share", []) if isinstance(p, str) and os.path.exists(p)]
        self.server = None
        self.checking = False        # true while Windows Firewall is being looked at or changed
        self.fw_state = "unknown"    # ok | unknown | declined | failed
        self.fw_message = ""
        self._build_idle()
        self._build_running()
        self.refresh()
        self._show("idle")

    # ---- building the two states ------------------------------------------------
    def _build_idle(self):
        ui, P = self.ui, self.ui.px
        self.idle = tk.Frame(self, bg=C["bg"])
        heading(self.idle, ui, "Share from this computer",
                "Pick folders or files. Another phone or PC running LanShare finds this computer by itself and "
                "can download them. Any web browser on your network works too.").pack(fill="x")

        card = Card(self.idle, ui)
        card.pack(fill="both", expand=True, pady=(P(14), 0))
        top = tk.Frame(card.inner, bg=C["card"])
        top.pack(fill="x", pady=(0, P(10)))
        tk.Label(top, text="What to share", font=ui.h2, bg=C["card"], fg=C["text"]).pack(side="left")
        Button(top, ui, "Add files", self.add_files, "secondary").pack(side="right")
        Button(top, ui, "Add folder", self.add_folder, "secondary").pack(side="right", padx=(0, P(8)))

        box = tk.Frame(card.inner, bg=C["line"])
        box.pack(fill="both", expand=True)
        self.list = ItemList(box, ui, "remove", "Nothing picked yet.\nAdd a folder or some files.",
                             height=5, on_remove=self.remove)
        self.list.pack(fill="both", expand=True, padx=1, pady=1)

        options = tk.Frame(card.inner, bg=C["card"])
        options.pack(fill="x", pady=(P(14), 0))
        self.pin = Field(options, ui, "PIN (optional)", width=14)
        self.pin.pack(side="left")
        self.port = Field(options, ui, "Port", width=8)
        self.port.pack(side="left", padx=(P(14), 0))
        self.port.set(str(self.app.settings.get("port", server.DEFAULT_PORT)))
        hint = "With a PIN, downloaders must type it first."
        if firewall.supported():
            hint += "\nThe first time, LanShare offers to let other devices through Windows Firewall."
        tk.Label(options, text=hint, font=ui.small, fg=C["muted"], bg=C["card"], justify="left").pack(
            side="left", padx=(P(18), 0))

        bottom = tk.Frame(self.idle, bg=C["bg"])
        bottom.pack(fill="x", pady=(P(14), 0))
        self.error = tk.Label(bottom, text="", font=ui.font, fg=C["danger"], bg=C["bg"], anchor="w", justify="left")
        self.error.pack(side="left", fill="x", expand=True)
        self.start_button = Button(bottom, ui, "Start sharing", self.start)
        self.start_button.pack(side="right")

    def _build_running(self):
        ui, P = self.ui, self.ui.px
        self.running = tk.Frame(self, bg=C["bg"])
        self.banner = tk.Frame(self.running, bg=C["ok_soft"])
        self.banner.pack(fill="x")
        row = tk.Frame(self.banner, bg=C["ok_soft"])
        row.pack(fill="x", padx=P(16), pady=P(12))
        self.status = tk.Label(row, text="", font=ui.h2, bg=C["ok_soft"], fg=C["ok"])
        self.status.pack(side="left")
        Button(row, ui, "Stop sharing", self.stop, "danger").pack(side="right")

        # shown only while Windows Firewall may be keeping other devices out
        self.strip = tk.Frame(self.running, bg=C["warn_soft"])
        strip_row = tk.Frame(self.strip, bg=C["warn_soft"])
        strip_row.pack(fill="x", padx=P(16), pady=P(10))
        # buttons first, so the text takes what is left and wraps to it
        self.strip_fix = Button(strip_row, ui, "Allow access", self.fix_clicked)
        self.strip_fix.pack(side="right", padx=(P(10), 0))
        self.strip_manual = Button(strip_row, ui, "Do it myself", self.show_manual, "link")
        self.strip_text = tk.Label(strip_row, text="", font=ui.font, bg=C["warn_soft"], fg=C["warn"],
                                   justify="left", anchor="w")
        self.strip_text.pack(side="left", fill="x", expand=True)
        self.strip_text.bind("<Configure>", lambda event: self.strip_text.configure(wraplength=max(100, event.width - 4)))

        card = Card(self.running, ui)
        card.pack(fill="x", pady=(P(14), 0))
        tk.Label(card.inner, text="Open this address on the other device", font=ui.h2,
                 bg=C["card"], fg=C["text"]).pack(anchor="w")
        self.addresses = tk.Frame(card.inner, bg=C["card"])
        self.addresses.pack(fill="x", pady=(P(10), 0))
        self.how = tk.Label(card.inner, text="", font=ui.small, fg=C["muted"], bg=C["card"], justify="left", anchor="w")
        self.how.pack(fill="x")
        if firewall.supported():
            Button(card.inner, ui, "Other devices can't connect?", self.fix_clicked, "link").pack(
                anchor="w", pady=(P(6), 0))

        log = Card(self.running, ui)
        log.pack(fill="both", expand=True, pady=(P(14), 0))
        tk.Label(log.inner, text="Activity", font=ui.h2, bg=C["card"], fg=C["text"]).pack(anchor="w")
        self.log = tk.Text(log.inner, height=6, relief="flat", bd=0, bg=C["card"], fg=C["text"], font=ui.font,
                           wrap="word", cursor="arrow", highlightthickness=0, padx=0, pady=P(6), state="disabled")
        self.log.tag_configure("time", foreground=C["muted"])
        self.log.pack(fill="both", expand=True, pady=(P(8), 0))

    def _show(self, which):
        self.idle.pack_forget()
        self.running.pack_forget()
        (self.idle if which == "idle" else self.running).pack(fill="both", expand=True)

    # ---- choosing what to share ------------------------------------------------
    def refresh(self):
        self.list.set_rows([_row(p) for p in self.items])
        self.app.settings["share"] = list(self.items)
        self.app.settings.save()

    def _add(self, paths):
        known = {_key(p) for p in self.items}
        for path in paths:
            path = os.path.normpath(path)
            if _key(path) not in known and os.path.exists(path):
                self.items.append(path)
                known.add(_key(path))
        self.error.configure(text="")
        self.refresh()

    def add_folder(self):
        path = filedialog.askdirectory(parent=self.app.root, title="Choose a folder to share", mustexist=True)
        if path:
            self._add([path])

    def add_files(self):
        paths = filedialog.askopenfilenames(parent=self.app.root, title="Choose files to share")
        if paths:
            self._add(paths)

    def remove(self, index):
        if 0 <= index < len(self.items):
            del self.items[index]
            self.refresh()

    # ---- sharing -----------------------------------------------------------------
    def start(self):
        if self.checking:
            return
        if not self.items:
            self.error.configure(text="Add at least one folder or file first.", fg=C["danger"])
            return
        pin = self.pin.get().strip()
        if pin and len(pin) < 4:
            self.error.configure(text="Use at least 4 characters for the PIN, or leave it empty.", fg=C["danger"])
            return
        try:
            port = int(self.port.get())
            if not 1024 <= port <= 65535:
                raise ValueError
        except ValueError:
            self.error.configure(text="The port must be a number from 1024 to 65535.", fg=C["danger"])
            return
        if not firewall.supported():
            self._launch(port, pin)
            return
        # Windows Firewall is looked at before the server opens its port, so Windows has no reason to ask its
        # own easy-to-miss question (and Cancel on that question would block everybody for good).
        self._busy("Checking Windows Firewall…")

        def check():
            self.app.post("firewall", {"phase": "status", "state": firewall.status(), "port": port, "pin": pin})

        threading.Thread(target=check, daemon=True).start()

    def _busy(self, text):
        self.checking = True
        self.start_button.enable(False)
        self.error.configure(text=text, fg=C["muted"])

    def _idle_again(self):
        self.checking = False
        self.start_button.enable(True)
        self.error.configure(text="")

    def on_firewall(self, result):
        settings, name = self.app.settings, firewall.rule_name()
        if result["phase"] == "status":
            state = result["state"]
            if state == "ok" or (state == "missing" and settings.get("firewall_done") == name):
                self.fw_state = "ok"
            elif state == "unknown":
                self.fw_state = "unknown"   # Windows could not be asked; do not bother the person about it
            elif settings.get("firewall_declined") == name:
                self.fw_state = "declined"
            elif messagebox.askyesno(ASK_TITLE, ASK_TEXT, parent=self.app.root):
                self._busy("Waiting for you to confirm in the Windows window…")
                self._allow_in_background(result["port"], result["pin"])
                return
            else:
                settings["firewall_declined"] = name
                settings.save()
                self.fw_state = "declined"
            self._idle_again()
            self._launch(result["port"], result["pin"])
            return
        outcome = result["outcome"]  # phase "fixed"
        if outcome["ok"]:
            self.fw_state, self.fw_message = "ok", ""
            settings["firewall_done"] = name
            settings.pop("firewall_declined", None)
            settings.save()
        else:
            self.fw_state = "failed"
            self.fw_message = "" if outcome.get("cancelled") else outcome["message"]
        self._idle_again()
        if result.get("launch"):
            self._launch(result["port"], result["pin"])
        else:
            self._update_strip()

    def _allow_in_background(self, port, pin, launch=True):
        def work():
            self.app.post("firewall", {"phase": "fixed", "outcome": firewall.allow(), "port": port, "pin": pin,
                                       "launch": launch})

        threading.Thread(target=work, daemon=True).start()

    def fix_clicked(self):
        """The buttons that (re)do the firewall step, also while already sharing."""
        if self.checking or not firewall.supported():
            return
        if messagebox.askyesno(ASK_TITLE, ASK_TEXT, parent=self.app.root):
            self.checking = True
            self.strip_fix.enable(False)
            self._allow_in_background(0, "", launch=False)

    def show_manual(self):
        messagebox.showinfo("Allow LanShare in Windows Firewall", firewall.manual_steps(), parent=self.app.root)

    def _update_strip(self):
        self.strip_fix.enable(True)
        self.strip_manual.pack_forget()
        if self.fw_state == "failed":
            text = ("Windows Firewall may still be blocking other devices. "
                    + (self.fw_message or "Permission was not given."))
            self.strip_manual.pack(side="right", before=self.strip_text)
        elif self.fw_state == "declined":
            text = "Other devices may not be able to connect while Windows Firewall blocks them."
        else:
            self.strip.pack_forget()
            return
        self.strip_text.configure(text=text)
        if not self.strip.winfo_ismapped():
            self.strip.pack(fill="x", pady=(self.ui.px(14), 0), after=self.banner)

    def _launch(self, port, pin):
        try:
            self.server = server.start_server(self.items, port, pin, socket.gethostname(),
                                              lambda event: self.app.post("server", event))
        except (OSError, ValueError) as error:
            self.error.configure(text=str(error), fg=C["danger"])
            return
        self.app.settings["port"] = port
        self.app.settings.save()
        self._show_running(bool(pin))

    def _show_running(self, has_pin):
        ui, P = self.ui, self.ui.px
        count = len(self.items)
        self.status.configure(text=f"●  Sharing {count} item{'s' if count != 1 else ''}")
        for child in self.addresses.winfo_children():
            child.destroy()
        port = self.server.server_port
        addresses = [network["ip"] for network in discovery.local_networks(fresh=True)] or ["127.0.0.1"]
        for position, ip in enumerate(addresses[:4]):
            if position == 1:
                tk.Label(self.addresses, text="Other addresses of this computer, if the first one does not work:",
                         font=ui.small, bg=C["card"], fg=C["muted"], anchor="w").pack(fill="x", pady=(P(4), P(4)))
            line = tk.Frame(self.addresses, bg=C["soft"])
            line.pack(fill="x", pady=(0, P(6)))
            url = f"http://{ip}:{port}"
            tk.Label(line, text=url, font=ui.big if position == 0 else ui.mono, bg=C["soft"],
                     fg=C["accent"] if position == 0 else C["text"], padx=P(12),
                     pady=P(8) if position == 0 else P(4)).pack(side="left")
            copy = Button(line, ui, "Copy", None, "secondary")
            copy.configure(command=lambda text=url, button=copy: self._copy(text, button))
            copy.pack(side="right", padx=P(6))
        text = ("LanShare on the other device finds this computer by itself: open Download there.\n"
                f"Or type  {addresses[0]}:{port}  there, or open the address above in any web browser on the "
                "same network.")
        if has_pin:
            text += "\nDownloaders will be asked for the PIN you set."
        self.how.configure(text=text)
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self._log("Sharing started")
        self._update_strip()
        self._show("running")

    def _copy(self, text, button):
        self.clipboard_clear()
        self.clipboard_append(text)
        button.configure(text="Copied")
        self.after(1200, lambda: button.winfo_exists() and button.configure(text="Copy"))

    def stop(self):
        if self.server:
            self.server.stop()
            self.server = None
        self._show("idle")

    def shutdown(self):
        if self.server:
            self.server.stop()
            self.server = None

    # ---- activity ------------------------------------------------------------------
    def _log(self, message):
        self.log.configure(state="normal")
        # newest first: the message goes in, then the time is placed in front of it on the same line
        self.log.insert("1.0", message + "\n")
        self.log.insert("1.0", time.strftime("%H:%M   "), "time")
        if int(self.log.index("end-1c").split(".")[0]) > 200:
            self.log.delete("201.0", "end")
        self.log.configure(state="disabled")

    def on_server(self, event):
        if not self.server:
            return
        kind, who = event.get("event"), event.get("client", "")
        if kind == "client":
            self._log(f"{who} connected")
        elif kind == "download":
            size = server.human_size(event.get("size", 0))
            if event.get("complete"):
                self._log(f"{who} downloaded {event['name']} ({size})")
            else:
                self._log(f"{who} stopped {event['name']} partway")
