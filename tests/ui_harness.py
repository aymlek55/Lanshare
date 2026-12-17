"""Drives the real Windows window through a full share-and-download session.

Meant to run under Wine (or Windows) next to a screenshot taker: at every step it writes
<shots>/<name>.ready and waits for <shots>/<name>.ack, so an outside program can photograph the screen.

    python ui_harness.py WORKDIR PATH_TO_WGET_EXE
"""

import os
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "common"))
sys.path.insert(0, os.path.join(HERE, "..", "windows"))

WORK, WGET = os.path.abspath(sys.argv[1]), sys.argv[2]
SHOTS = os.path.join(WORK, "shots")
os.makedirs(SHOTS, exist_ok=True)
os.environ["APPDATA"] = os.path.join(WORK, "appdata")

LOG = open(os.path.join(WORK, "harness.log"), "w", encoding="utf-8", buffering=1)
problems = []


def say(text):
    LOG.write(text + "\n")


def check(condition, label):
    say(("ok    " if condition else "FAIL  ") + label)
    if not condition:
        problems.append(label)


import discovery  # noqa: E402
import server  # noqa: E402
from lanshare_ui import firewall, share_page  # noqa: E402
from lanshare_ui.app import App  # noqa: E402

# A pretend network: 127.0.0.x. A server bound to one address answers only there, so the scan finds exactly it.
PRETEND = [{"ip": "127.0.0.200", "prefix": 24, "name": "Pretend Wi-Fi", "virtual": False}]
discovery.scan_networks = lambda: PRETEND
discovery.local_networks = lambda fresh=False: PRETEND
HOST = "127.0.0.7"
_real_start = server.start_server
server.start_server = lambda paths, port=8000, pin="", name="", on_event=None, host="0.0.0.0": _real_start(
    paths, port, pin, name, on_event, HOST)
firewall.supported = lambda: False  # the Windows Firewall flow has its own section below, with a pretend firewall


def make_files():
    source = os.path.join(WORK, "source")
    pretty = os.path.join(source, "Holiday photos")
    os.makedirs(os.path.join(pretty, "Day 2"), exist_ok=True)
    for name, size in (("IMG_0001.jpg", 2_400_000), ("IMG_0002.jpg", 3_100_000), ("صورة العائلة.png", 800_000),
                       ("video clip.mp4", 6_000_000), ("Day 2/sunset.jpg", 1_900_000), ("Day 2/notes.txt", 1_200)):
        with open(os.path.join(pretty, *name.split("/")), "wb") as handle:
            handle.write(os.urandom(size))
    for name, size in (("Quarterly report.pdf", 540_000), ("todo.txt", 300)):
        with open(os.path.join(source, name), "wb") as handle:
            handle.write(os.urandom(size))
    return source, pretty


def main():
    source, pretty = make_files()
    app = App(os.path.join(HERE, "..", "windows"))
    app.wget = WGET
    app.root.report_callback_exception = lambda kind, value, trace: check(False, f"Tk callback raised {kind.__name__}: {value}")
    root, share, down = app.root, app.pages["share"], app.pages["download"]
    down.dest = os.path.join(WORK, "downloads")
    down._show_destination()

    def pump(seconds):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            root.update()
            time.sleep(0.02)

    def until(condition, label, timeout=20):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            root.update()
            if condition():
                return True
            time.sleep(0.02)
        check(False, "timed out waiting for " + label)
        return False

    def shot(name):
        pump(0.4)
        open(os.path.join(SHOTS, name + ".ready"), "w").close()
        end = time.monotonic() + 30
        while not os.path.exists(os.path.join(SHOTS, name + ".ack")) and time.monotonic() < end:
            root.update()
            time.sleep(0.05)

    pump(0.8)
    check(app.wget == WGET, "wget path configured")
    shot("01-share-empty")

    # ---- share ------------------------------------------------------------------
    share.start()
    check("Add at least one" in share.error.cget("text"), "starting with nothing picked explains why")
    share.pin.set("12")
    share._add([pretty, os.path.join(source, "Quarterly report.pdf"), os.path.join(source, "todo.txt")])
    share.start()
    check("at least 4" in share.error.cget("text"), "a too-short PIN is refused")
    share.pin.set("4821")
    share._add([pretty])
    check(len(share.items) == 3, "adding the same folder twice keeps one copy")
    shot("02-share-picked")

    share.start()
    check(share.server is not None, "sharing started")
    port = share.server.server_port
    shot("03-share-running")

    # ---- download from ourselves ---------------------------------------------------------
    app.show("download")
    check("Looking for devices" in down.finder_text.cget("text") or down.found, "the Download tab starts looking by itself")
    shot("04-download-looking")
    until(lambda: down.found, "the scan to find the sharing device", 30)
    check(list(down.found) == [f"{HOST}:{port}"], f"the scan found exactly the sharing device: {list(down.found)}")
    check(down.found[f"{HOST}:{port}"]["pin"] is True and down.found[f"{HOST}:{port}"]["name"], "it reports a name and that a PIN is needed")
    until(lambda: "needs a PIN" in down.status.cget("text"), "the PIN request after the scan")
    check(down.address.get() == f"{HOST}:{port}", "the scan filled in the address")
    check(down.client is None, "a PIN-protected share is not connected to without the PIN")
    shot("05a-download-found-pin")
    down.address.set(f"{HOST}:{port}")
    down.connect()
    until(lambda: not down.loading, "connect without PIN")
    check("needs a PIN" in down.status.cget("text"), "connecting without the PIN says a PIN is needed")
    shot("05-download-pin-needed")

    down.pin.set("4821")
    down.connect()
    until(lambda: down.client is not None, "connect with PIN")
    check(down.status.cget("text").startswith("Connected to"), "connected with the right PIN")
    names = [e["name"] for e in down.entries]
    check(names == ["Holiday photos", "Quarterly report.pdf", "todo.txt"], f"top level lists the three picks: {names}")
    check(app.settings.get("recent", [None])[0] == f"{HOST}:{port}", "the address is remembered")
    shot("06-download-connected")

    down.open_row(0)
    until(lambda: down.path == "Holiday photos", "open the folder")
    check(len(down.entries) == 5, f"folder shows five entries: {[e['name'] for e in down.entries]}")
    shot("07-inside-folder")

    wanted = [i for i, e in enumerate(down.entries) if e["name"] in ("video clip.mp4", "Day 2", "IMG_0001.jpg")]
    for index in wanted:
        down.toggle(index)
    check(down.go.cget("text") == "Download 3 selected", f"button counts the ticks: {down.go.cget('text')}")
    shot("08-selected")

    # slow the server down a little so the progress state can be photographed
    real_send, server.CHUNK = server.Handler._send_file, 64 * 1024

    def slow(self, vpath, body):
        original = self.wfile.write

        def crawl(data):
            time.sleep(0.03)
            return original(data)

        self.wfile.write = crawl
        return real_send(self, vpath, body)

    server.Handler._send_file = slow
    down.go_clicked()
    until(lambda: "File" in down.info.cget("text") and float(down.bar["value"]) > 15, "download progress", 30)
    check(down.go.cget("text") == "Cancel", "button turns into Cancel while downloading")
    shot("09-downloading")
    until(lambda: down.cancel is None, "download to finish", 60)
    server.Handler._send_file = real_send

    out = os.path.join(WORK, "downloads")
    got = sorted(os.path.relpath(os.path.join(r, f), out).replace(os.sep, "/") for r, _, fs in os.walk(out) for f in fs)
    say("downloaded: " + repr(got))
    check(got == ["Day 2/notes.txt", "Day 2/sunset.jpg", "IMG_0001.jpg", "video clip.mp4"],
          "the ticked items arrived under their own names, with the sub-folder contents")
    for rel in got:
        a = open(os.path.join(out, *rel.split("/")), "rb").read()
        b = open(os.path.join(pretty, *rel.split("/")), "rb").read()
        check(a == b, "identical bytes: " + rel)
    check(down.info.cget("text") == "4 files saved.", f"summary: {down.info.cget('text')!r}")
    shot("10-download-done")

    # nothing ticked means "everything in this folder"; what is already there is skipped
    down.toggle_all()
    down.toggle_all()
    check(down.go.cget("text") == "Download everything here", f"unticked button: {down.go.cget('text')!r}")
    down.go_clicked()
    until(lambda: down.cancel is None, "second download", 60)
    check(down.info.cget("text") == "2 files saved, 4 already there.", f"second summary: {down.info.cget('text')!r}")
    check(os.path.isfile(os.path.join(out, "IMG_0002.jpg")), "the missing photo arrived on the second run")
    check(os.path.isfile(os.path.join(out, "\u0635\u0648\u0631\u0629 \u0627\u0644\u0639\u0627\u0626\u0644\u0629.png")),
          "the Arabic-named file arrived")
    down.go_up()
    until(lambda: down.path == "", "go up")
    check(str(down.up_button.cget("state")) == "disabled", "Up is disabled at the top")

    app.show("share")
    until(lambda: "downloaded" in share.log.get("1.0", "end"), "activity log")
    check("connected" in share.log.get("1.0", "end"), "activity log shows the connection")
    shot("11-share-activity")

    share.stop()
    check(share.server is None, "sharing stopped")
    shot("12-share-stopped")

    # ---- automatic connection without a PIN -----------------------------------------------------
    share.pin.set("")
    share.start()
    check(share.server is not None, "sharing restarted without a PIN")
    down.client, down.entries, down.path = None, [], ""  # forget the old connection
    down.typed = False
    down.render()
    down.rescan()
    app.show("download")
    until(lambda: down.client is not None, "the computer to connect by itself", 30)
    check(down.status.cget("text").startswith("Connected to"), f"connected without anyone pressing Connect: {down.status.cget('text')!r}")
    check(down.keep_looking is False and down.scan_cancel is None, "scanning stops once connected")
    check(len(down.entries) == 3, "and the shared items are listed")
    shot("13-auto-connected")

    # ---- two devices: nothing is chosen for the person ----------------------------------------------
    second = _real_start([pretty], 8000, "", "Second device", None, "127.0.0.9")
    down.client, down.entries, down.path = None, [], ""
    down.render()
    down.rescan()
    until(lambda: len(down.found) == 2, "both devices to be listed", 30)
    pump(1.0)
    check(down.client is None, "with two devices the computer waits for a choice")
    check("Found 2 devices" in down.finder_text.cget("text"), f"the list says so: {down.finder_text.cget('text')!r}")
    shot("14-two-devices")
    down.pick(down.found[f"127.0.0.9:{second.server_port}"])
    until(lambda: down.client is not None, "connect to the picked device")
    check(down.server_name == "Second device", f"it connected to the one picked: {down.server_name!r}")
    second.stop()

    # ---- a long list can be filtered ---------------------------------------------------------------------
    lots = os.path.join(WORK, "lots")
    os.makedirs(lots, exist_ok=True)
    lot_names = [f"report-{i:02d}.txt" for i in range(1, 6)] + [f"photo-{i:02d}.jpg" for i in range(1, 6)]
    for index, name in enumerate(lot_names):
        with open(os.path.join(lots, name), "wb") as handle:
            handle.write(os.urandom(500 + index))
    third = _real_start([os.path.join(lots, name) for name in lot_names], 8000, "", "Many files", None, "127.0.0.5")
    down.client, down.entries, down.path = None, [], ""
    down.typed = True
    down.render()
    check(not down.filter.winfo_ismapped(), "no filter box while there is nothing to filter")
    down.address.set(f"127.0.0.5:{third.server_port}")
    down.pin.set("")
    down.connect()
    until(lambda: down.client is not None and len(down.entries) == 10, "connect to the device with ten files")
    pump(0.3)
    check(down.filter.winfo_ismapped(), "a long list gets a filter box")
    down.filter.set("report")
    check([row["name"] for row in down.list.rows] == lot_names[:5], "the filter keeps only the matching names")
    check(down.go.cget("text") == "Download 5 shown", f"the button counts what is shown: {down.go.cget('text')!r}")
    shot("16-filtered")
    down.toggle_all()
    check(down.go.cget("text") == "Download 5 selected" and down.all_button.cget("text") == "Clear", "Select all ticks what is shown")
    down.filter.set("photo")
    check(down.go.cget("text") == "Download 5 selected" and down.all_button.cget("text") == "Select all",
          "ticks on rows the filter hides are kept, and the shown rows are not ticked")
    down.filter.set("report")
    down.toggle_all()
    check(down.go.cget("text") == "Download 5 shown", "Clear unticks what is shown")
    down.filter.set("zzz")
    pump(0.3)
    check(down.list.empty.winfo_ismapped() and "No matches" in down.list.empty.cget("text"), "a filter that matches nothing says so")
    check(str(down.go["state"]) == "disabled", "and there is nothing to download then")
    down.filter.set("report")
    down.go_clicked()
    until(lambda: down.cancel is None, "the filtered download", 60)
    arrived = sorted(n for n in os.listdir(os.path.join(WORK, "downloads")) if n.startswith(("report-", "photo-")))
    check(arrived == lot_names[:5], f"only the files that were shown were downloaded: {arrived}")
    down.filter.set("")
    check(len(down.list.rows) == 10, "emptying the filter shows everything again")
    third.stop()

    # ---- nothing there ---------------------------------------------------------------------------------
    share.stop()
    down.client, down.entries, down.path = None, [], ""
    down.render()
    down.rescan()
    until(lambda: down.empty_rounds >= 3, "three empty sweeps", 60)
    check("No device found yet" in down.finder_text.cget("text") and down.finder_hint.winfo_ismapped(),
          "after a few empty sweeps it explains what to check")
    shot("15-nothing-found")
    app.show("share")
    check(down.scan_cancel is None and down.timer is None, "leaving the tab stops the scanning")

    # ---- Windows Firewall flow, with a pretend firewall -----------------------------------------------------
    firewall.supported = lambda: True
    asked = []

    def pretend(state, answer, outcome):
        asked.clear()
        firewall.status = lambda path=None: state
        share_page.messagebox.askyesno = lambda *a, **k: (asked.append(a[0]), answer)[1]
        firewall.allow = lambda path=None, timeout=120: outcome
        app.settings.pop("firewall_done", None)
        app.settings.pop("firewall_declined", None)

    def start_and_wait(label):
        share.start()
        until(lambda: share.server is not None, label)

    def finish():
        share.stop()
        pump(0.2)

    pretend("ok", True, {"ok": True})
    start_and_wait("sharing with the rule already in place")
    check(not asked and not share.strip.winfo_ismapped(), "rule already there: no question, no warning")
    finish()

    pretend("unknown", True, {"ok": True})
    start_and_wait("sharing when Windows cannot be asked")
    check(not asked and not share.strip.winfo_ismapped(), "firewall state unknown: no question, no warning")
    finish()

    pretend("missing", True, {"ok": True})
    start_and_wait("sharing after allowing the firewall rule")
    check(asked == [share_page.ASK_TITLE], "missing rule: the person is asked once")
    check(app.settings.get("firewall_done") == firewall.rule_name() and not share.strip.winfo_ismapped(),
          "allowed: remembered, no warning")
    finish()
    pretend("missing", True, {"ok": True})
    app.settings["firewall_done"] = firewall.rule_name()
    start_and_wait("sharing again with the rule remembered")
    check(not asked, "a rule we added before is not asked about again even if Windows cannot confirm it")
    finish()

    pretend("missing", False, {"ok": True})
    start_and_wait("sharing after declining")
    check(app.settings.get("firewall_declined") == firewall.rule_name(), "declining is remembered")
    check(share.strip.winfo_ismapped() and "may not be able to connect" in share.strip_text.cget("text"),
          "declined: a warning strip with a fix button shows while sharing")
    shot("16-firewall-declined")
    asked.clear()
    pretend("missing", True, {"ok": True})
    app.settings["firewall_declined"] = firewall.rule_name()
    share.fix_clicked()
    until(lambda: not share.strip.winfo_ismapped(), "the strip to go away after fixing it from the strip")
    check(asked == [share_page.ASK_TITLE] and app.settings.get("firewall_done") == firewall.rule_name(),
          "the Allow access button asks, fixes, and clears the warning")
    finish()
    pretend("missing", False, {"ok": True})
    app.settings["firewall_declined"] = firewall.rule_name()
    start_and_wait("sharing with the question switched off")
    check(not asked, "once declined, starting does not ask again")
    finish()

    pretend("missing", True, {"ok": False, "cancelled": False, "message": "Windows did not accept the rule (code 5)."})
    start_and_wait("sharing after a failed fix")
    check(share.strip.winfo_ismapped() and "code 5" in share.strip_text.cget("text") and share.strip_manual.winfo_ismapped(),
          "failed: the warning shows the reason and a Do it myself button")
    shot("17-firewall-failed")
    finish()

    pretend("missing", True, {"ok": False, "cancelled": True, "message": "Permission was not given."})
    start_and_wait("sharing after saying no to Windows")
    check(share.strip.winfo_ismapped() and "Permission was not given" in share.strip_text.cget("text"),
          "cancelled in the Windows window: warning, and sharing still works")
    check(share.start_button["state"] != "disabled", "the Start button is usable again")
    finish()
    check("LanShare " in firewall.rule_name() and len(firewall.rule_name()) == len("LanShare ") + 8, "rule names carry a short path hash")
    app.close()
    say("FINISHED " + ("with problems: " + "; ".join(problems) if problems else "cleanly"))


try:
    main()
except Exception:
    import traceback
    say("CRASH\n" + traceback.format_exc())
finally:
    open(os.path.join(WORK, "harness.done"), "w").close()
