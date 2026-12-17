"""Drives the phone UI in Chromium against the real Python server/client (see mock_phone.py).

    python ui_test.py OUTDIR            # screenshots go to OUTDIR

It builds a fake phone in a temporary folder; the page sees it as /storage/emulated/0, like on a real phone.
"""

import contextlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import mock_phone  # noqa: E402

OUT = os.path.abspath(sys.argv[1] if len(sys.argv) > 1 else "ui-shots")
os.makedirs(OUT, exist_ok=True)
VIRTUAL = mock_phone.VIRTUAL
RESULTS = []


def check(name, ok, detail=""):
    RESULTS.append(bool(ok))
    print(("PASS  " if ok else "FAIL  ") + name + (f"   [{detail}]" if detail and not ok else ""), flush=True)


def until(page, expression, timeout=30):
    """Poll a JS expression until it is truthy (wait_for_function would need eval, which the page's CSP forbids)."""
    end = time.time() + timeout
    while time.time() < end:
        if page.evaluate("() => !!(" + expression + ")"):
            return
        time.sleep(0.1)
    raise AssertionError("timed out waiting for: " + expression)


def make_phone(storage):
    files = {
        "DCIM/Camera/IMG_0001.jpg": 300_000, "DCIM/Camera/IMG_0002.jpg": 250_000,
        "Holiday photos/beach.jpg": 200_000, "Holiday photos/sunset.jpg": 1_200_000, "Holiday photos/notes.txt": 120,
        "Holiday photos/sub/deep.bin": 3_000_000,
        "Documents/report.pdf": 500_000, "Documents/ملف عربي.txt": 2_000,
        "Music/song.mp3": 4_000_000, ".hidden/secret.txt": 10,
    }
    for rel, size in files.items():
        path = os.path.join(storage, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as handle:
            handle.write(os.urandom(size))
    os.makedirs(os.path.join(storage, "Download"), exist_ok=True)


def slow_wget(work, seconds):
    base = os.environ.get("LS_WGET") or "wget"
    path = os.path.join(work, f"wget-slow{seconds}")
    with open(path, "w") as handle:
        handle.write(f'#!/bin/sh\nsleep {seconds}\nexec {base} "$@"\n')
    os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR)
    return path


STUB = r"""
(function () {
  var ok = JSON.stringify({ ok: true });
  window.Android = {
    getInit: function () { return JSON.stringify({ sdk: 34, version: '1.1.0', device: 'x', dark: true, filesAccess: true, notifications: true,
      prefs: { picks: [{ name: 'Photos', path: '/storage/emulated/0/Photos', dir: true, size: 0 }], recent: ['192.168.1.20:8000'] },
      downloadDir: '/storage/emulated/0/Download/LanShare' }); },
    getState: function () { return JSON.stringify({ share: { state: 'stopped' }, log: [], dl: { running: false, event: null } }); },
    roots: function () { return JSON.stringify([{ name: 'Internal storage', path: '/storage/emulated/0' }]); },
    listDir: function (p) { return JSON.stringify({ ok: true, path: p, parent: null, entries: [], truncated: false }); },
    askFileAccess: function () { return ok; }, askNotifications: function () { return ok; },
    startShare: function () { return ok; }, stopShare: function () { return ok; },
    browse: function (id) {
      setTimeout(function () { LS.native({ type: 'browse', id: id, reply: { ok: true, name: '<b>Pixel</b>', address: '192.168.1.20:8000',
        entries: [{ name: '<img src=x onerror="window.__xss=1">', path: 'A', dir: true, size: 0, mtime: 0 },
                  { name: 'b.txt', path: 'b.txt', dir: false, size: 5, mtime: 0 }] } }); }, 50);
      return ok;
    },
    startDownload: function () {
      setTimeout(function () { LS.native({ type: 'dl', event: { event: 'progress', index: 1, count: 2, name: 'b.txt', total: 100, done: 40, speed: 10 } }); }, 50);
      return ok;
    },
    cancelDownload: function () { return ok; }, copy: function () { return ok; }, toast: function () { return ok; },
    setBack: function () { return ok; }, savePrefs: function () { return ok; },
    networks: function () { return JSON.stringify([{ ip: '192.168.1.5', label: 'Wi-Fi', prefix: 24 }]); },
    scan: function (id) {
      setTimeout(function () { LS.native({ type: 'scan', id: id, event: { event: 'done', count: 0, hosts: 253 } }); }, 50);
      return ok;
    },
    cancelScan: function () { return ok; },
    search: function (id) {
      setTimeout(function () { LS.native({ type: 'search', id: id, items: [], done: true, truncated: false }); }, 50);
      return ok;
    },
    cancelSearch: function () { return ok; }
  };
})();
"""


def smoke():
    """The page exactly as the app loads it (file:// URL, strict CSP, no network): it must boot, draw and stay inside the CSP."""
    url = "file://" + os.path.join(mock_phone.UI_DIR, "index.html")
    problems = []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2, is_mobile=True, has_touch=True)
        ctx.add_init_script(STUB)
        page = ctx.new_page()
        page.on("pageerror", lambda error: problems.append("pageerror: " + str(error)))
        page.on("console", lambda m: problems.append("console: " + m.text) if m.type in ("error", "warning") else None)
        page.goto(url)
        page.wait_for_selector("#screen-share h2")
        check("file:// page boots under the app's strict CSP", page.locator("#screen-share .item .name").inner_text() == "Photos")
        check("dark theme comes from the app", page.evaluate("document.documentElement.getAttribute('data-theme')") == "dark")
        page.locator("#tab-download").click()
        check("recent address is pre-filled", page.locator("#screen-download input[type=text]").input_value() == "192.168.1.20:8000")
        page.get_by_role("button", name="Connect", exact=True).click()
        page.wait_for_selector("#screen-download .listbox .item")
        names = page.locator("#screen-download .listbox .name").all_inner_texts()
        check("names from the other device are shown as text, never as markup",
              names[0] == '<img src=x onerror="window.__xss=1">' and page.evaluate("window.__xss === undefined")
              and page.locator("#screen-download .card.ok strong").inner_text() == "<b>Pixel</b>", str(names))
        page.get_by_role("button", name="Download everything here", exact=True).click()
        page.wait_for_selector("#screen-download .runname")
        until(page, "document.querySelector('#screen-download .runname').textContent === 'b.txt'")
        width = page.evaluate("document.querySelector('#screen-download .progress i').style.width")
        check("the progress bar moves (style set from script is allowed)", width == "40%", width)
        check("the page has no inline style attributes in its markup", page.evaluate("document.querySelectorAll('[style]').length") == 1)
        check("no CSP violations or errors on file://", not problems, "; ".join(problems[:4]))
        page.screenshot(path=os.path.join(OUT, "17-file-url-dark-download.png"))
        browser.close()


# ---- scenarios with other devices on a pretend network, and searching in the picker ------------------------------

NET_HERE = [{"ip": "127.0.0.200", "prefix": 24, "label": "Wi-Fi"}]    # 127.0.0.1 - .254: where the test devices live
NET_EMPTY = [{"ip": "127.0.5.200", "prefix": 24, "label": "Wi-Fi"}]   # a network where nobody is sharing


def start_device(files, name, host, pin=""):
    """Another LanShare device: a real share server that answers only on `host`, so a sweep finds exactly it."""
    device = mock_phone.lanshare_server.start_server(files, 8000, pin, name, None, host)
    if device.server_port != 8000:
        raise AssertionError(f"port 8000 is taken on {host}")
    return device


def stop_device(device):
    device.shutdown()
    device.server_close()


class Phone:
    """A fake phone with its page open in Chromium."""

    def __init__(self, pw, work, **options):
        self.storage = os.path.join(os.path.realpath(work), "phone")
        make_phone(self.storage)
        # like main_flow: LS_PY_CMD / LS_PYHOME / LS_WGET run it on the phone's own ARM64 Python and wget under qemu
        command, home = os.environ.get("LS_PY_CMD"), os.environ.get("LS_PYHOME")
        options.setdefault("python_cmd", command.split() if command else None)
        options.setdefault("extra_env", {"PYTHONHOME": home} if home else None)
        options.setdefault("wget", os.environ.get("LS_WGET") or None)
        self.sim = mock_phone.PhoneSim(self.storage, work, files_access=True, notifications=True, **options)
        self.httpd = mock_phone.serve(self.sim)
        self.browser = pw.chromium.launch()
        context = self.browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                           is_mobile=True, has_touch=True, color_scheme="light")
        self.page = context.new_page()
        self.problems = []
        self.page.on("pageerror", lambda error: self.problems.append("pageerror: " + str(error)))
        self.page.on("console", lambda m: self.problems.append("console: " + m.text)
                     if m.type in ("error", "warning") and "Synchronous XMLHttpRequest" not in m.text else None)
        self.page.goto(f"http://127.0.0.1:{self.httpd.server_port}/ui/index.html")
        self.page.wait_for_selector("#screen-share h2")

    def close(self):
        self.sim.close()
        self.httpd.shutdown()
        self.browser.close()

    def shot(self, name):
        self.page.screenshot(path=os.path.join(OUT, name + ".png"))

    def button(self, text):
        return self.page.get_by_role("button", name=text, exact=True)

    def finder(self):
        return self.page.locator("#screen-download .finder strong").inner_text()

    def scans(self):
        return len([call for call in self.sim.calls if call[0] == "scan"])

    def wait_finder(self, text, timeout=30):
        until(self.page, f"document.querySelector('#screen-download .finder strong')?.textContent === {json.dumps(text)}", timeout)

    def wait_connected(self, name, timeout=30):
        until(self.page, f"document.querySelector('#screen-download .card.ok strong')?.textContent === {json.dumps(name)}", timeout)

    def on_connect_view(self):
        return self.page.locator("#screen-download .finder").count() == 1


@contextlib.contextmanager
def phone(pw, work, **options):
    made = Phone(pw, work, **options)
    try:
        yield made
    finally:
        made.close()


def shared_things(root):
    """What the test devices share: ten files and a folder."""
    share = os.path.join(root, "kitchen")
    os.makedirs(os.path.join(share, "extras"))
    names = [f"report-{i:02d}.txt" for i in range(1, 6)] + [f"photo-{i:02d}.jpg" for i in range(1, 6)]
    for index, name in enumerate(names):
        with open(os.path.join(share, name), "wb") as handle:
            handle.write(os.urandom(2000 + 10 * index))
    with open(os.path.join(share, "extras", "note.txt"), "wb") as handle:
        handle.write(b"hello")
    return names, [os.path.join(share, name) for name in names] + [os.path.join(share, "extras")]


def finding_flow():
    print("\n-- the Download tab finds the other device by itself --", flush=True)
    work = tempfile.mkdtemp(prefix="lanshare-find-")
    names, files = shared_things(os.path.realpath(work))
    running = []

    def start(*args, **kw):
        running.append(start_device(*args, **kw))
        return running[-1]

    try:
        with sync_playwright() as pw:
            # one device in range, nobody types anything: it connects by itself
            kitchen = start(files, "Kitchen PC", "127.0.0.7")
            with phone(pw, work) as ph:
                page, sim, button = ph.page, ph.sim, ph.button
                sim.network_list = NET_HERE
                page.locator("#tab-download").click()
                ph.wait_connected("Kitchen PC")
                check("with one device in range, opening Download connects to it by itself", True)
                shown = page.locator("#screen-download .listbox .name").all_inner_texts()
                check("its files are listed", sorted(shown) == sorted(names + ["extras"]), str(shown))
                check("the address is remembered", sim.prefs.get("recent", [None])[0] == "127.0.0.7:8000", str(sim.prefs))
                before = ph.scans()
                time.sleep(3.5)
                check("it stops searching once connected", ph.scans() == before, f"{before} -> {ph.scans()}")
                ph.shot("18-find-connected")

                # the filter box on a long list
                flt = page.locator("#screen-download input.filter")
                check("a long list gets a filter box", flt.count() == 1)
                flt.fill("report")
                shown = page.locator("#screen-download .listbox .name").all_inner_texts()
                check("the filter keeps only the names that match", sorted(shown) == names[:5], str(shown))
                check("the download button counts what is shown", button("Download 5 shown").is_enabled())
                ph.shot("19-find-filter")
                button("Select all").click()
                check("Select all ticks what is shown", button("Download 5 selected").is_enabled() and button("Clear").is_enabled())
                flt.fill("photo")
                check("ticks on hidden rows are kept; the rows now shown are not ticked",
                      button("Download 5 selected").is_enabled() and button("Select all").is_enabled())
                flt.fill("report")
                button("Clear").click()
                check("Clear unticks what is shown", button("Download 5 shown").is_enabled())
                flt.fill("zzz")
                check("a filter that matches nothing says so",
                      page.locator("#screen-download .listbox .empty").inner_text() == "No matches." and button("Nothing matches").is_disabled())
                flt.fill("report")
                button("Download 5 shown").click()
                until(page, "document.querySelector('#screen-download .card.run strong')?.innerText === 'Done'", 60)
                got = sorted(os.listdir(os.path.join(ph.storage, "Download", "LanShare")))
                check("only the files that were shown were downloaded", got == names[:5], str(got))
                button("OK").click()
                flt.fill("ext")
                page.locator("#screen-download .listbox .item", has_text="extras").click()
                until(page, "document.querySelector('#screen-download .crumbline').innerText.includes('extras')")
                check("opening a folder clears the filter",
                      page.locator("#screen-download input.filter").count() == 0
                      and page.locator("#screen-download .listbox .name").all_inner_texts() == ["note.txt"])
                page.evaluate("LS.back()")
                until(page, "!document.querySelector('#screen-download .crumbline').innerText.includes('extras')")
                check("back at the top the filter box is empty", page.locator("#screen-download input.filter").input_value() == "")

                # leaving on purpose: it must not jump back in, but the device stays one tap away
                button("Disconnect").click()
                ph.wait_finder("Found 1 device on your network")
                time.sleep(1.5)
                check("after Disconnect it does not jump back in by itself", ph.on_connect_view())
                check("the device is listed, ready to tap", page.locator("#screen-download .finder .item .name").all_inner_texts() == ["Kitchen PC"])
                ph.shot("20-find-after-disconnect")
                page.locator("#screen-download .finder .item").click()
                ph.wait_connected("Kitchen PC")
                check("tapping the device in the list connects", True)
                check("no script errors", not ph.problems, "; ".join(ph.problems[:5]))
            stop_device(kitchen)

            # typing an address stops the phone from deciding; Scan again hands the decision back
            with phone(pw, work) as ph:
                page, sim, button = ph.page, ph.sim, ph.button
                sim.network_list = NET_EMPTY
                page.locator("#tab-download").click()
                check("it starts looking as soon as the tab opens", ph.finder() == "Looking for devices on your network…", ph.finder())
                page.locator("#d-address").fill("10.9.9.9:8000")
                kitchen = start(files, "Kitchen PC", "127.0.0.7")
                sim.network_list = NET_HERE
                ph.wait_finder("Found 1 device on your network")
                time.sleep(1.5)
                check("a device that turns up is listed, but not joined while an address is being typed",
                      ph.on_connect_view() and page.locator("#d-address").input_value() == "10.9.9.9:8000")
                button("Scan again").click()
                ph.wait_connected("Kitchen PC")
                check("Scan again lets the phone connect by itself again", True)
            stop_device(kitchen)

            # two devices, a PIN, a device leaving, tabs, no network, a failing helper, nothing found
            kitchen = start(files, "Kitchen PC", "127.0.0.7")
            office = start(files[:3], "Office laptop", "127.0.0.9", "4321")
            with phone(pw, work) as ph:
                page, sim, button = ph.page, ph.sim, ph.button
                sim.network_list = NET_HERE
                page.locator("#tab-download").click()
                ph.wait_finder("Found 2 devices on your network")
                time.sleep(1.5)
                check("with two devices it does not choose for the person", ph.on_connect_view())
                rows = page.locator("#screen-download .finder .item .name").all_inner_texts()
                check("both are listed by name", rows == ["Kitchen PC", "Office laptop"], str(rows))
                metas = page.locator("#screen-download .finder .item .meta").all_inner_texts()
                check("the one with a PIN says so", "needs a PIN" in metas[1] and "needs a PIN" not in metas[0], str(metas))
                ph.shot("21-find-two-devices")
                page.locator("#screen-download .finder .item", has_text="Office laptop").click()
                check("choosing a device with a PIN asks for the PIN",
                      "needs a PIN" in page.locator("#screen-download .note").inner_text()
                      and page.locator("#d-address").input_value() == "127.0.0.9:8000"
                      and page.evaluate("document.activeElement && document.activeElement.id") == "d-pin")
                page.locator("#d-pin").fill("0000")
                button("Connect").click()
                until(page, "document.querySelector('#screen-download .note.error')?.innerText.includes('Wrong')")
                check("a wrong PIN is reported", True)
                page.locator("#d-pin").fill("4321")
                button("Connect").click()
                ph.wait_connected("Office laptop")
                shown = page.locator("#screen-download .listbox .name").all_inner_texts()
                check("the right PIN connects", sorted(shown) == names[:3], str(shown))
                button("Disconnect").click()
                page.locator("#screen-download .finder .item", has_text="Kitchen PC").click()
                ph.wait_connected("Kitchen PC")
                check("a device without a PIN connects at a tap", True)
                button("Disconnect").click()

                stop_device(office)
                ph.wait_finder("Found 1 device on your network", 40)
                check("a device that went away leaves the list",
                      page.locator("#screen-download .finder .item .name").all_inner_texts() == ["Kitchen PC"])

                page.locator("#tab-share").click()
                time.sleep(0.5)
                before = ph.scans()
                time.sleep(4)
                check("it does not search while another tab is showing", ph.scans() == before, f"{before} -> {ph.scans()}")
                page.locator("#tab-download").click()
                end = time.time() + 10
                while ph.scans() == before and time.time() < end:
                    time.sleep(0.1)
                check("and it starts again when the Download tab is back", ph.scans() > before)

                sim.network_list = []
                ph.wait_finder("No network found", 20)
                check("with no network it says so and what to do", "same Wi-Fi" in page.locator("#screen-download .finder .hint").inner_text())
                sim.network_list = NET_HERE
                ph.wait_finder("Found 1 device on your network", 30)
                check("it carries on by itself when the network is back", True)

                stop_device(kitchen)
                sim.network_list = NET_EMPTY
                ph.wait_finder("No device found yet. Still looking…", 60)
                hint = page.locator("#screen-download .finder .hint").inner_text()
                check("after a few empty rounds it says what to check", "Start sharing" in hint and "Windows Firewall" in hint, hint)
                ph.shot("22-find-nothing")

                working_python = sim.python
                sim.python = ["false"]
                ph.wait_finder("Could not search the network", 60)
                check("when the search itself fails it says so and points to typing the address",
                      "type the address" in page.locator("#screen-download .finder .hint").inner_text())
                sim.python = working_python
                kitchen = start(files, "Kitchen PC", "127.0.0.7")
                sim.network_list = NET_HERE
                ph.wait_finder("Found 1 device on your network", 40)
                check("and it recovers by itself", True)
                check("no script errors", not ph.problems, "; ".join(ph.problems[:5]))
            stop_device(kitchen)

            # a lone device that needs a PIN: not joined, but the address is filled in and the PIN is asked for
            office = start(files[:3], "Office laptop", "127.0.0.9", "4321")
            with phone(pw, work) as ph:
                page, sim, button = ph.page, ph.sim, ph.button
                sim.network_list = NET_HERE
                page.locator("#tab-download").click()
                ph.wait_finder("Found 1 device on your network")
                until(page, "document.querySelector('#screen-download .note')?.textContent.startsWith('Found Office laptop')", 10)
                check("a lone device with a PIN is not joined; its address is filled in",
                      ph.on_connect_view() and page.locator("#d-address").input_value() == "127.0.0.9:8000")
                check("the PIN box is ready for typing", page.evaluate("document.activeElement && document.activeElement.id") == "d-pin")
                ph.shot("23-find-needs-pin")
                page.locator("#d-pin").fill("4321")
                button("Connect").click()
                ph.wait_connected("Office laptop")
                check("typing the PIN connects", True)
                check("the PIN is not stored on the phone", "4321" not in str(sim.prefs))
    finally:
        for device in running:
            stop_device(device)
        shutil.rmtree(work, ignore_errors=True)


def search_flow():
    print("\n-- searching in the file picker --", flush=True)
    work = tempfile.mkdtemp(prefix="lanshare-search-")
    try:
        with sync_playwright() as pw, phone(pw, work) as ph:
            page, sim, button = ph.page, ph.sim, ph.button
            sim.network_list = []
            bulk = os.path.join(ph.storage, "Bulk")
            os.makedirs(bulk)
            for number in range(320):
                with open(os.path.join(bulk, f"bulk-{number:03d}.dat"), "wb") as handle:
                    handle.write(b"x")
            search = page.locator("#picker-search")
            items = lambda: page.locator("#picker-list .item .name").all_inner_texts()
            settle = lambda: until(page, "!document.querySelector('#picker-list .searching')", 20)
            note = lambda: page.locator("#picker-list .empty").inner_text()

            button("Add files").click()
            page.wait_for_selector("#picker:not([hidden])")
            check("the picker has a search box", search.is_visible() and search.get_attribute("placeholder") == "Search in this folder")
            check("the clear button is hidden while the box is empty", page.locator("#picker-search-clear").is_hidden())
            search.press_sequentially("sunset", delay=40)
            check("typing shows a clear button and that it is searching",
                  page.locator("#picker-search-clear").is_visible() and page.locator("#picker-list .searching").count() == 1)
            settle()
            row = page.locator("#picker-list .item")
            check("a file further down is found, and its folder is shown",
                  items() == ["sunset.jpg"] and row.locator(".where").inner_text() == "Holiday photos", str(items()))
            asked = len([c for c in sim.calls if c[0] == "search"])
            check("one search for the whole word, not one per letter", 1 <= asked <= 2, str(asked))
            ph.shot("24-search-result")
            row.click()
            check("a result can be ticked like any file", button("Add 1 file").is_enabled())
            page.locator("#picker-search-clear").click()
            check("the clear button brings the folder back and keeps the tick",
                  search.input_value() == "" and "Holiday photos" in items() and button("Add 1 file").is_enabled(), str(items()))

            page.locator("#picker-list .item", has_text="Holiday photos").click()
            until(page, "document.querySelector('#picker-crumbs').innerText.includes('Holiday photos')")
            search.fill("beach")
            check("matches in the open folder show up at once", items() == ["beach.jpg"], str(items()))
            settle()
            search.fill("deep")
            settle()
            row = page.locator("#picker-list .item")
            check("a file two levels down says which subfolder it is in",
                  items() == ["deep.bin"] and row.locator(".where").inner_text() == "sub", str(items()))
            page.evaluate("LS.back()")
            check("back clears the search first and stays in the folder",
                  search.input_value() == "" and "Holiday photos" in page.locator("#picker-crumbs").inner_text() and "beach.jpg" in items(), str(items()))
            page.evaluate("LS.back()")
            until(page, "!document.querySelector('#picker-crumbs').innerText.includes('Holiday photos')")
            check("the next back goes up a folder", True)

            search.fill("zzzzqq")
            settle()
            check("no match says so", note() == "No matches.", note())
            ph.shot("25-search-nothing")
            search.fill("secret")
            settle()
            check("hidden folders are not searched", note() == "No matches.")
            search.fill("img 0002")
            settle()
            row = page.locator("#picker-list .item")
            check("capitals do not matter and every word has to match",
                  items() == ["IMG_0002.jpg"] and row.locator(".where").inner_text() == "DCIM/Camera", str(items()))
            search.fill("ملف")
            settle()
            check("Arabic names are found", items() == ["ملف عربي.txt"], str(items()))
            page.locator("#picker-list .item").click()
            check("a second search adds to the ticks", button("Add 2 files").is_enabled())
            search.fill("bulk")
            settle()
            check("a very broad search stops at 300 results and says so",
                  len(items()) == 300 and "Showing only the first matches" in page.locator("#picker-list .empty.small").inner_text(), str(len(items())))
            ph.shot("26-search-many")
            search.press("Enter")
            check("Enter puts the keyboard away", page.evaluate("document.activeElement && document.activeElement.id") != "picker-search")
            search.fill("")
            button("Add 2 files").click()
            page.wait_for_selector("#picker", state="hidden")
            names = page.locator("#screen-share .item .name").all_inner_texts()
            check("what was ticked through the search is added", names == ["sunset.jpg", "ملف عربي.txt"], str(names))

            button("Add folder").click()
            page.wait_for_selector("#picker:not([hidden])")
            search.fill("beach")
            settle()
            check("when choosing a folder, files are not offered", note() == "No matches.")
            search.fill("sub")
            settle()
            row = page.locator("#picker-list .item")
            check("folders are found below the open one", items() == ["sub"] and row.locator(".where").inner_text() == "Holiday photos", str(items()))
            row.click()
            until(page, "document.querySelector('#picker-crumbs').innerText.includes('sub')")
            check("tapping a found folder opens it and clears the search", search.input_value() == "" and button("Share this folder").is_enabled())
            button("Share this folder").click()
            page.wait_for_selector("#picker", state="hidden")
            check("the found folder is shared", "sub" in page.locator("#screen-share .item .name").all_inner_texts())

            button("Add files").click()
            page.wait_for_selector("#picker:not([hidden])")
            search.fill("a")
            page.locator("#picker-back").click()
            page.wait_for_selector("#picker", state="hidden")
            time.sleep(1)
            button("Add files").click()
            page.wait_for_selector("#picker:not([hidden])")
            check("closing the picker during a search leaves nothing behind",
                  search.input_value() == "" and page.locator("#picker-list .searching").count() == 0)
            page.locator("#picker-back").click()
            check("no script errors", not ph.problems, "; ".join(ph.problems[:5]))
    finally:
        shutil.rmtree(work, ignore_errors=True)


def main_flow():
    work = tempfile.mkdtemp(prefix="lanshare-ui-")
    STORAGE = os.path.join(os.path.realpath(work), "phone")
    make_phone(STORAGE)
    # LS_PY_CMD / LS_PYHOME / LS_WGET run the same test against other binaries, e.g. the phone's ARM64 Python under qemu
    command = os.environ.get("LS_PY_CMD")
    home = os.environ.get("LS_PYHOME")
    sim = mock_phone.PhoneSim(STORAGE, work, wget=slow_wget(work, 1), python_cmd=command.split() if command else None,
                              extra_env={"PYTHONHOME": home} if home else None)
    sim.network_list = []      # this flow types addresses by hand; its own server would answer on every 127.x address
    print("python:", " ".join(sim.python), "| wget:", os.environ.get("LS_WGET") or "wget", flush=True)
    httpd = mock_phone.serve(sim)
    base = f"http://127.0.0.1:{httpd.server_port}/ui/index.html"
    problems = []
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            ctx = browser.new_context(viewport={"width": 390, "height": 844}, device_scale_factor=2,
                                      is_mobile=True, has_touch=True, color_scheme="light")
            page = ctx.new_page()
            page.on("pageerror", lambda error: problems.append("pageerror: " + str(error)))
            page.on("console", lambda m: problems.append("console: " + m.text)
                    if m.type in ("error", "warning") and "Synchronous XMLHttpRequest" not in m.text else None)
            shot = lambda name: page.screenshot(path=os.path.join(OUT, name + ".png"))
            button = lambda text: page.get_by_role("button", name=text, exact=True)

            page.goto(base)
            page.wait_for_selector("#screen-share h2")
            check("starts on the Share tab with the access card", page.locator("#screen-share h2").inner_text() == "Share from this phone"
                  and page.locator("#screen-share .card.warn").count() == 1)
            check("Start sharing is disabled until something is picked", button("Start sharing").is_disabled())
            shot("01-share-empty")

            button("Allow access").click()
            until(page, "document.querySelectorAll('#screen-share .card.warn').length === 0")
            check("the access card goes away once access is granted", True)

            # ---- picking a folder
            button("Add folder").click()
            page.wait_for_selector("#picker:not([hidden])")
            rows = page.locator("#picker-list .name").all_inner_texts()
            check("folder picker opens at Internal storage and lists only folders", rows == ["DCIM", "Documents", "Download", "Holiday photos", "Music"], str(rows))
            check("hidden folders are not offered", ".hidden" not in rows)
            check("picker title and crumb", page.locator("#picker-title").inner_text() == "Choose a folder to share"
                  and page.locator("#picker-crumbs").inner_text().replace("\n", " ").startswith("Internal storage"), page.locator("#picker-crumbs").inner_text())
            shot("02-picker-folder")
            page.locator("#picker-list .item", has_text="Holiday photos").click()
            until(page, "document.querySelector('#picker-crumbs').innerText.includes('Holiday photos')")
            check("the Share this folder button is ready", button("Share this folder").is_enabled())
            button("Share this folder").click()
            page.wait_for_selector("#picker", state="hidden")
            check("the folder shows up in the list", page.locator("#screen-share .item .name", has_text="Holiday photos").count() == 1)
            check("its location is shown the friendly way", "Internal storage/Holiday photos" in page.locator("#screen-share .item .meta").first.inner_text())

            # ---- picking files, including one with an Arabic name
            button("Add files").click()
            page.wait_for_selector("#picker:not([hidden])")
            check("file picker starts with the footer asking to tick", button("Tick the files to add").is_disabled())
            page.locator("#picker-list .item", has_text="Documents").click()
            until(page, "document.querySelector('#picker-crumbs').innerText.includes('Documents')")
            page.locator("#picker-list .item", has_text="report.pdf").click()
            page.locator("#picker-list .item", has_text="ملف عربي.txt").click()
            check("footer counts the ticked files", button("Add 2 files").is_enabled())
            shot("03-picker-files")
            check("the back button now steps up a folder", sim.back is True)
            button("Add 2 files").click()
            page.wait_for_selector("#picker", state="hidden")
            names = page.locator("#screen-share .item .name").all_inner_texts()
            check("three things are listed", names == ["Holiday photos", "report.pdf", "ملف عربي.txt"], str(names))
            check("the picks are remembered", len(sim.prefs.get("picks", [])) == 3)

            page.locator("#screen-share .item").nth(1).get_by_role("button", name="Remove").click()
            check("a pick can be removed", page.locator("#screen-share .item").count() == 2)
            button("Add files").click()
            page.wait_for_selector("#picker:not([hidden])")
            page.locator("#picker-list .item", has_text="Documents").click()
            until(page, "document.querySelector('#picker-crumbs').innerText.includes('Documents')")
            page.locator("#picker-list .item", has_text="report.pdf").click()
            button("Add 1 file").click()
            page.wait_for_selector("#picker", state="hidden")
            check("the same file can be added again", page.locator("#screen-share .item").count() == 3)
            shot("04-share-picks")

            # ---- PIN rules, then start
            pin = page.locator("#screen-share input[type=password]")
            pin.fill("12")
            button("Start sharing").click()
            check("a too-short PIN is refused", "at least 4" in page.locator("#screen-share .err").inner_text())
            pin.fill("1234")
            button("Start sharing").click()
            page.wait_for_selector("#screen-share .url")
            port = int(page.locator("#screen-share .url code").first.inner_text().split(":")[-1])
            check("sharing starts and shows the address", page.locator("#screen-share .card.ok strong").inner_text() == "Sharing 3 items")
            check("the notification permission was asked for once", sim.notifications is True)
            button("Copy").first.click()
            check("Copy puts the address on the clipboard", sim.copied and sim.copied[-1].endswith(f":{port}"), str(sim.copied))
            shot("05-share-running")

            # ---- the Download tab (this phone downloading from itself, over the real network stack)
            page.locator("#tab-download").click()
            check("the Download tab shows the connect form", page.locator("#screen-download h2").inner_text() == "Download from another device")
            until(page, "document.querySelector('#screen-download .finder strong')?.textContent === 'No network found'")
            check("with no network the finder says so, and the form below still works", page.locator("#screen-download input[type=text]").count() == 1)
            shot("06a-download-no-network")
            button("Connect").click()
            check("an empty address is refused", "Type the address" in page.locator("#screen-download .note").inner_text())
            address = page.locator("#screen-download input[type=text]")
            address.fill(f"127.0.0.1:{port}")
            button("Connect").click()
            until(page, "document.querySelector('#screen-download .note.error')")
            check("connecting without the PIN says a PIN is needed", "PIN" in page.locator("#screen-download .note").inner_text(),
                  page.locator("#screen-download .note").inner_text())
            shot("06-download-needs-pin")
            page.locator("#screen-download input[type=password]").fill("9999")
            button("Connect").click()
            until(page, "document.querySelector('#screen-download .note.error')?.innerText.includes('Wrong')")
            check("a wrong PIN is reported", True)
            page.locator("#screen-download input[type=password]").fill("1234")
            button("Connect").click()
            page.wait_for_selector("#screen-download .listbox .item")
            check("connected: the other device's name and its three shares", page.locator("#screen-download .card.ok strong").inner_text() == "Test phone"
                  and page.locator("#screen-download .listbox .name").all_inner_texts() == ["Holiday photos", "report.pdf", "ملف عربي.txt"])
            check("the address is remembered", sim.prefs.get("recent") == [f"127.0.0.1:{port}"], str(sim.prefs.get("recent")))
            check("the PIN is not stored on the phone", "1234" not in str(sim.prefs))
            check("the default save folder is shown the friendly way", page.locator("#screen-download .dest").first.inner_text().replace("\u200b", "") == "Internal storage/Download/LanShare")
            shot("07-download-connected")

            # ---- browsing, ticking
            page.locator("#screen-download .listbox .item", has_text="Holiday photos").click()
            until(page, "document.querySelector('#screen-download .crumbline').innerText.includes('Holiday photos')")
            names = page.locator("#screen-download .listbox .name").all_inner_texts()
            check("opening a folder lists what is inside", sorted(names) == sorted(["sub", "beach.jpg", "notes.txt", "sunset.jpg"]), str(names))
            check("the back key goes up a level", sim.back is True)
            page.evaluate("LS.back()")
            until(page, "!document.querySelector('#screen-download .crumbline').innerText.includes('Holiday photos')")
            check("back at the top, the back key is released", sim.back is False)
            page.locator("#screen-download .listbox .item", has_text="Holiday photos").click()
            until(page, "document.querySelector('#screen-download .crumbline').innerText.includes('Holiday photos')")
            check("nothing ticked means everything here", button("Download everything here").is_enabled())
            page.locator("#screen-download .listbox .item", has_text="beach.jpg").locator(".hit").click()
            check("ticking counts", button("Download 1 selected").is_enabled())
            button("Select all").click()
            check("Select all ticks every row", button("Download 4 selected").is_enabled() and button("Clear").is_enabled())
            button("Clear").click()
            check("Clear unticks them", button("Download everything here").is_enabled())
            page.locator("#screen-download .listbox .item", has_text="sunset.jpg").click()
            page.locator("#screen-download .listbox .item", has_text="notes.txt").click()
            page.locator("#screen-download .listbox .item", has_text="sub").locator(".hit").click()
            shot("08-download-ticked")
            button("Download 3 selected").click()
            page.wait_for_selector("#screen-download .runname")
            check("a progress card with Cancel appears", button("Cancel").is_visible() and page.locator("#screen-download .actionbar").is_hidden())
            shot("09-download-running")
            until(page, "document.querySelector('#screen-download .card.run strong')?.innerText === 'Done'", 60)
            result = page.locator("#screen-download .card.run").inner_text()
            check("it finishes with a summary", "3 files saved" in result.replace("\n", " "), result)
            dest = os.path.join(STORAGE, "Download", "LanShare")
            got = sorted(os.listdir(dest))
            check("the files landed in the save folder", got == ["notes.txt", "sub", "sunset.jpg"], str(got))
            same = (mock_phone.sha(os.path.join(dest, "sunset.jpg")) == mock_phone.sha(os.path.join(STORAGE, "Holiday photos/sunset.jpg"))
                    and mock_phone.sha(os.path.join(dest, "sub/deep.bin")) == mock_phone.sha(os.path.join(STORAGE, "Holiday photos/sub/deep.bin")))
            check("the downloads are byte-for-byte identical", same)
            check("the summary says where they went", "Internal storage/Download/LanShare" in result.replace("\u200b", "").replace("\n", " "), result)
            shot("10-download-done")
            button("OK").click()
            check("the summary can be dismissed", page.locator("#screen-download .card.run").count() == 0)

            button("Download 3 selected").click()
            until(page, "document.querySelector('#screen-download .card.run strong')?.innerText === 'Done'", 60)
            again = page.locator("#screen-download .card.run").inner_text().replace("\n", " ")
            check("downloading again skips what is already there", "already there" in again and "saved" not in again, again)
            button("OK").click()

            # ---- activity log on the Share tab
            page.locator("#tab-share").click()
            log = page.locator("#screen-share .log").inner_text()
            check("the Share tab logged the visit and the downloads", "connected" in log and "downloaded sunset.jpg" in log, log)
            shot("11-share-activity")

            # ---- choose another save folder, then cancel a download
            page.locator("#tab-download").click()
            button("Change").click()
            page.wait_for_selector("#picker:not([hidden])")
            check("the save-folder picker starts in the current save folder", "LanShare" in page.locator("#picker-crumbs").inner_text())
            page.locator("#picker-crumbs button", has_text="Internal storage").click()
            page.locator("#picker-list .item", has_text="Music").click()
            until(page, "document.querySelector('#picker-crumbs').innerText.includes('Music')")
            check("the footer says Save here", button("Save here").is_enabled())
            shot("12-picker-dest")
            button("Save here").click()
            page.wait_for_selector("#picker", state="hidden")
            check("the new save folder is shown and remembered", page.locator("#screen-download .dest").first.inner_text().replace("\u200b", "") == "Internal storage/Music"
                  and sim.prefs.get("dest") == VIRTUAL + "/Music", str(sim.prefs.get("dest")))
            sim.wget = slow_wget(work, 4)
            page.locator("#screen-download .crumbrow .icon-btn").click()      # Up
            until(page, "!document.querySelector('#screen-download .crumbline').innerText.includes('Holiday photos')")
            button("Download everything here").click()
            page.wait_for_selector("#screen-download .runname")
            time.sleep(1.5)
            button("Cancel").click()
            check("Cancel shows it is cancelling", page.locator("#screen-download").inner_text().count("Cancelling") >= 1)
            until(page, "document.querySelector('#screen-download .card.run strong')?.innerText === 'Cancelled'", 30)
            check("the download ends as Cancelled, and says nothing was saved", "Nothing was saved" in page.locator("#screen-download .card.run").inner_text())
            check("cancelling stopped the rest: report.pdf was never fetched", not os.path.exists(os.path.join(STORAGE, "Music", "report.pdf")))
            shot("13-download-cancelled")

            # ---- stop sharing
            page.locator("#tab-share").click()
            button("Stop").click()
            page.wait_for_selector("text=Share from this phone")
            check("stopping returns to the picker view", button("Start sharing").is_enabled())
            shot("14-share-stopped")

            # ---- dark mode
            page.evaluate("LS.setTheme(true)")
            shot("15-dark-share")
            page.locator("#tab-download").click()
            shot("16-dark-download")
            page.evaluate("LS.setTheme(false)")

            check("no script errors, warnings or CSP violations", not problems, "; ".join(problems[:5]))
            ctx.close()
            browser.close()
    finally:
        sim.close()
        httpd.shutdown()
        shutil.rmtree(work, ignore_errors=True)


def run():
    only = {name for name in os.environ.get("LS_UI_ONLY", "").split(",") if name}     # e.g. LS_UI_ONLY=finding,search
    for name, flow in (("main", main_flow), ("finding", finding_flow), ("search", search_flow), ("smoke", smoke)):
        if not only or name in only:
            flow()
    print(f"\n{sum(RESULTS)} of {len(RESULTS)} checks passed")
    return 0 if all(RESULTS) else 1


if __name__ == "__main__":
    sys.exit(run())
