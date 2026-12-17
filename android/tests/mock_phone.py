"""A stand-in for the Java side of the Android app, so the phone UI can be tested in a desktop browser.

It serves the real files from android/assets/ui and answers the same `Android.*` calls as the app. The work
behind those calls is done by the real server.py and client.py, started in the same machine modes the app uses,
so these tests also exercise those modes.

    PhoneSim(storage_root)      the fake phone
    serve(sim, port=0)          HTTP front for it (returns the server; .server_port is the port)
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
UI_DIR = os.path.join(ROOT, "android", "assets", "ui")
COMMON = os.path.join(ROOT, "common")
# The scripts the helpers run. LS_SCRIPTS points at a folder filled in by the phone's own copy code
# (see layout_test.py), so that what is missing there shows up here.
SCRIPTS = os.environ.get("LS_SCRIPTS") or COMMON
sys.path.insert(0, COMMON)
import server as lanshare_server  # noqa: E402  (only for local_addresses)

LIST_CAP = 5000
VIRTUAL = "/storage/emulated/0"      # where the page thinks the phone's storage is


class PhoneSim:
    def __init__(self, storage, workdir, python=None, wget=None, dark=False, files_access=False, notifications=False,
                 python_cmd=None, prefs=None, extra_env=None):
        self.storage = os.path.realpath(storage)    # a real folder that plays the part of /storage/emulated/0
        self.workdir = workdir
        self.python = python_cmd or [python or sys.executable, "-B"]
        self.extra_env = extra_env or {}
        self.wget = wget or shutil.which("wget")
        self.dark, self.files_access, self.notifications = dark, files_access, notifications
        self.prefs = prefs or {}
        self.download_dir = VIRTUAL + "/Download/LanShare"
        self.calls = []                             # everything the UI asked for, for the tests to inspect
        self.toasts, self.copied, self.back = [], [], False
        self._events, self._cond = [], threading.Condition()
        self._lock = threading.Lock()
        self.share_proc = None
        self.share_state = {"state": "stopped"}
        self.share_log = []
        self.browse_proc = None
        self.browse_ids = []
        self.job_proc = None
        self.dl = {"running": False, "event": None}
        # the networks this phone says it is on; a pretend one, so scans stay on this machine
        self.network_list = [{"ip": "127.0.0.200", "prefix": 24, "label": "Wi-Fi"}]
        self.scan_proc, self.scan_gen = None, 0
        self.search_id = 0

    # ---- plumbing ----------------------------------------------------------------------------------
    def push(self, message):
        with self._cond:
            self._events.append(message)
            self._cond.notify_all()

    def events_after(self, seq, wait=20):
        with self._cond:
            if len(self._events) <= seq:
                self._cond.wait(wait)
            return self._events[seq:], len(self._events)

    def _spawn(self, args, **kw):
        env = dict(os.environ, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", **self.extra_env)
        return subprocess.Popen(self.python + args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, **kw)

    def _lines(self, process, handler, on_exit=None):
        def work():
            for raw in process.stdout:
                try:
                    handler(json.loads(raw.decode("utf-8")))
                except ValueError:
                    pass
            process.wait()
            if on_exit:
                on_exit(process)
        threading.Thread(target=work, daemon=True).start()

    def call(self, method, args):
        self.calls.append((method, args))
        out = getattr(self, method)(*args)
        if out is None:
            return ""
        return out if isinstance(out, str) else json.dumps(out)

    def close(self):
        self.cancelScan()
        self.cancelSearch()
        for proc in (self.share_proc, self.browse_proc, self.job_proc):
            if proc and proc.poll() is None:
                try:
                    proc.stdin.close()
                except OSError:
                    pass
                try:
                    proc.wait(5)
                except subprocess.TimeoutExpired:
                    proc.kill()

    # ---- what the app tells the page at start --------------------------------------------------------
    def getInit(self):
        return {"sdk": 34, "version": "1.1.0", "device": "Test phone", "dark": self.dark,
                "filesAccess": self.files_access, "notifications": self.notifications,
                "prefs": self.prefs, "downloadDir": self.download_dir}

    def getState(self):
        return {"share": self.share_state, "log": list(self.share_log), "dl": self.dl}

    def savePrefs(self, text):
        self.prefs = json.loads(text)
        return {"ok": True}

    def copy(self, text):
        self.copied.append(text)
        return {"ok": True}

    def toast(self, text):
        self.toasts.append(text)
        return {"ok": True}

    def setBack(self, on):
        self.back = bool(on)
        return {"ok": True}

    def askFileAccess(self):
        self.files_access = True
        self.push({"type": "perm", "filesAccess": True, "notifications": self.notifications})
        return {"ok": True}

    def askNotifications(self):
        self.notifications = True
        self.push({"type": "perm", "filesAccess": self.files_access, "notifications": True})
        return {"ok": True}

    # ---- files on the phone ---------------------------------------------------------------------------
    def roots(self):
        return [{"name": "Internal storage", "path": VIRTUAL}]

    def real(self, path):
        """The real folder behind a path the page uses, or None if it is outside the phone's storage."""
        if not isinstance(path, str) or "\x00" in path or (path != VIRTUAL and not path.startswith(VIRTUAL + "/")):
            return None
        full = os.path.realpath(self.storage + path[len(VIRTUAL):])
        return full if full == self.storage or full.startswith(self.storage + os.sep) else None

    def virtual(self, full):
        return VIRTUAL + full[len(self.storage):]

    def listDir(self, path):
        full = self.real(path)
        if full is None:
            return {"ok": False, "error": "That folder is not available."}
        while not os.path.isdir(full) and full != self.storage:   # a folder that is not made yet: the nearest one that is
            full = os.path.dirname(full)
        try:
            names = os.listdir(full)
        except OSError as error:
            return {"ok": False, "error": "Could not open that folder: " + str(error)}
        entries = []
        for name in names:
            if name.startswith("."):
                continue
            child = os.path.join(full, name)
            try:
                info = os.stat(child)
            except OSError:
                continue
            is_dir = os.path.isdir(child)
            entries.append({"name": name, "path": self.virtual(child), "dir": is_dir, "size": 0 if is_dir else info.st_size})
        entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        parent = None if full == self.storage else self.virtual(os.path.dirname(full))
        return {"ok": True, "path": self.virtual(full), "parent": parent, "entries": entries[:LIST_CAP],
                "truncated": len(entries) > LIST_CAP}

    # ---- sharing ----------------------------------------------------------------------------------------
    def startShare(self, text):
        if self.share_proc and self.share_proc.poll() is None:
            return {"ok": False, "error": "Already sharing."}
        job = json.loads(text)
        paths = [self.real(p) for p in (job.get("paths") or [])]
        if not paths or None in paths:
            return {"ok": False, "error": "Pick something to share first."}
        config = os.path.join(self.workdir, "share.json")
        with open(config, "w", encoding="utf-8") as handle:
            json.dump({"paths": paths, "port": job.get("port", 8000), "pin": job.get("pin", ""), "name": "Test phone"}, handle)
        self.share_log = []
        self.share_state = {"state": "starting"}
        self.push({"type": "share", "state": "starting"})
        process = self.share_proc = self._spawn([os.path.join(SCRIPTS, "server.py"), "--config", config])
        count, has_pin = len(paths), bool(job.get("pin"))

        def handle(event):
            if event["event"] == "ready":
                urls = [{"ip": ip, "label": "Wi-Fi"} for ip in (lanshare_server.local_addresses() or ["127.0.0.1"])[:2]]
                self.share_state = {"state": "running", "port": event["port"], "urls": urls, "count": count, "pin": has_pin}
                self.push(dict(self.share_state, type="share"))
            elif event["event"] == "error":
                self.share_state = {"state": "error", "message": event["message"]}
                self.push({"type": "share", "state": "error", "message": event["message"]})
            else:
                event["ts"] = int(time.time() * 1000)
                self.share_log.append(event)
                self.push({"type": "shareEvent", "event": event})

        def gone(proc):
            if proc is process and self.share_state.get("state") in ("starting", "running"):
                tail = proc.stderr.read().decode("utf-8", "replace").strip().splitlines()[-1:] or ["Sharing stopped."]
                self.share_state = {"state": "error", "message": tail[0]}
                self.push({"type": "share", "state": "error", "message": tail[0]})

        self._lines(process, handle, gone)
        return {"ok": True}

    def stopShare(self):
        process, self.share_proc = self.share_proc, None
        self.share_state = {"state": "stopped"}
        if process and process.poll() is None:
            process.stdin.close()
            try:
                process.wait(5)
            except subprocess.TimeoutExpired:
                process.kill()
        self.push({"type": "share", "state": "stopped"})
        return {"ok": True}

    # ---- looking at another device -------------------------------------------------------------------------
    def browse(self, ident, text):
        with self._lock:
            if self.browse_proc is None or self.browse_proc.poll() is not None:
                self.browse_ids = []
                process = self.browse_proc = self._spawn([os.path.join(SCRIPTS, "client.py"), "--browse"])

                def reply(message):
                    with self._lock:
                        ident_now = self.browse_ids.pop(0) if self.browse_ids else None
                    self.push({"type": "browse", "id": ident_now, "reply": message})

                self._lines(process, reply)
            self.browse_ids.append(ident)
            try:
                self.browse_proc.stdin.write(text.encode("utf-8") + b"\n")
                self.browse_proc.stdin.flush()
            except OSError as error:
                self.browse_ids.pop()
                return {"ok": False, "error": "The helper stopped: " + str(error)}
        return {"ok": True}

    # ---- looking for devices on the network ------------------------------------------------------------------
    def networks(self):
        return list(self.network_list)

    def scan(self, ident, text):
        """One sweep = one short-lived `client.py --scan`, like the app's Scan.java. Its lines go to the page."""
        request = json.loads(text)
        if not request.get("networks"):
            return {"ok": False, "error": "This phone is not on a network."}
        with self._lock:
            self._stop_scan()
            self.scan_gen += 1
            mine = self.scan_gen
            process = self.scan_proc = self._spawn([os.path.join(SCRIPTS, "client.py"), "--scan"])
        ended = {"yes": False}

        def handle(event):
            if mine != self.scan_gen:
                return
            if event.get("event") in ("done", "error"):
                ended["yes"] = True
            self.push({"type": "scan", "id": ident, "event": event})

        def gone(proc):
            if mine == self.scan_gen and not ended["yes"]:
                ended["yes"] = True
                self.push({"type": "scan", "id": ident, "event": {"event": "error", "message": "The search for devices stopped."}})

        self._lines(process, handle, gone)
        try:
            process.stdin.write(text.encode("utf-8") + b"\n")
            process.stdin.flush()
        except OSError as error:
            return {"ok": False, "error": "The helper stopped: " + str(error)}
        return {"ok": True}

    def _stop_scan(self):
        self.scan_gen += 1
        process, self.scan_proc = self.scan_proc, None
        if process and process.poll() is None:
            process.kill()
        if process:
            try:
                process.stdin.close()
            except OSError:
                pass            # the helper is already gone

    def cancelScan(self):
        with self._lock:
            self._stop_scan()
        return {"ok": True}

    # ---- searching the phone's storage (for the picker) ----------------------------------------------------------
    def search(self, ident, text):
        """The same walk as Bridge.search in Java: breadth first, names that contain every word, in batches."""
        request = json.loads(text)
        query = str(request.get("query", "")).strip()
        if not query or len(query) > 100:
            return {"ok": False, "error": "Type something to search for."}
        if not self.files_access:
            return {"ok": False, "error": "Allow access to your files first."}
        root = request.get("root") or VIRTUAL
        start = self.real(root)
        if start is None or not os.path.isdir(start):
            return {"ok": False, "error": "That folder is not available."}
        words = query.lower().split()
        dirs_only = bool(request.get("dirsOnly"))
        self.search_id = ident
        threading.Thread(target=self._run_search, args=(ident, start, words, dirs_only), daemon=True).start()
        return {"ok": True}

    def cancelSearch(self):
        self.search_id = 0
        return {"ok": True}

    def _run_search(self, ident, start, words, dirs_only):
        end, queue, batch = time.time() + 5, [start], []
        last, found, visited, cut = time.time(), 0, 0, False
        while queue and not cut:
            if self.search_id != ident:
                return
            folder = queue.pop(0)
            try:
                names = os.listdir(folder)
            except OSError:
                continue
            for name in names:
                if name.startswith("."):
                    continue
                child = os.path.join(folder, name)
                is_dir = os.path.isdir(child)
                visited += 1
                if (is_dir or not dirs_only) and all(word in name.lower() for word in words):
                    batch.append({"name": name, "path": self.virtual(child), "parent": self.virtual(folder), "dir": is_dir,
                                  "size": 0 if is_dir else os.path.getsize(child)})
                    found += 1
                if is_dir and not os.path.islink(child):
                    queue.append(child)
                if found >= 300 or visited >= 100000 or time.time() > end:
                    cut = True
                    break
            if batch and (len(batch) >= 25 or time.time() - last > 0.35):
                if self.search_id != ident:
                    return
                self.push({"type": "search", "id": ident, "items": batch, "done": False, "truncated": False})
                batch, last = [], time.time()
        if self.search_id == ident:
            self.push({"type": "search", "id": ident, "items": batch, "done": True, "truncated": cut})

    # ---- downloading --------------------------------------------------------------------------------------------
    def startDownload(self, text):
        if self.job_proc and self.job_proc.poll() is None:
            return {"ok": False, "error": "A download is already running."}
        job = json.loads(text)
        dest = self.real(job.get("dest", ""))
        if dest is None:
            return {"ok": False, "error": "Choose a folder on this phone to save into."}
        config = os.path.join(self.workdir, "job.json")
        with open(config, "w", encoding="utf-8") as handle:
            json.dump(dict(job, dest=dest, wget=self.wget), handle)
        self.dl = {"running": True, "event": None}
        process = self.job_proc = self._spawn([os.path.join(SCRIPTS, "client.py"), "--job", config])
        seen = {"final": False}

        def handle(event):
            event["ts"] = int(time.time() * 1000)
            if event.get("dest"):
                event["dest"] = self.virtual(event["dest"])
                event["paths"] = [self.virtual(p) for p in event.get("paths", [])]
            if event["event"] == "progress":
                self.dl = {"running": True, "event": event}
            else:
                seen["final"] = True
                self.dl = {"running": False, "event": event}
            self.push({"type": "dl", "event": event})

        def gone(proc):
            if not seen["final"]:
                event = {"event": "error", "message": "The download stopped unexpectedly.", "ts": int(time.time() * 1000)}
                self.dl = {"running": False, "event": event}
                self.push({"type": "dl", "event": event})

        self._lines(process, handle, gone)
        return {"ok": True}

    def cancelDownload(self):
        if self.job_proc and self.job_proc.poll() is None:
            self.job_proc.stdin.close()
        return {"ok": True}


SHIM = r"""
(function () {
  function call(method, args) {
    var xhr = new XMLHttpRequest();
    xhr.open('POST', '/rpc/' + method, false);
    xhr.send(JSON.stringify(args));
    return xhr.responseText;
  }
  var names = ['getInit', 'getState', 'roots', 'listDir', 'askFileAccess', 'askNotifications', 'startShare', 'stopShare',
               'browse', 'startDownload', 'cancelDownload', 'copy', 'toast', 'setBack', 'savePrefs', 'networks', 'scan', 'cancelScan',
               'search', 'cancelSearch'];
  var A = {};
  names.forEach(function (name) {
    A[name] = function () { return call(name, Array.prototype.slice.call(arguments)); };
  });
  window.Android = A;
  var seen = 0;
  function pump() {
    var xhr = new XMLHttpRequest();
    xhr.open('GET', '/events?after=' + seen);
    xhr.onload = function () {
      try {
        var data = JSON.parse(xhr.responseText);
        seen = data.next;
        data.events.forEach(function (message) { if (window.LS) window.LS.native(message); });
      } catch (e) { }
      pump();
    };
    xhr.onerror = function () { setTimeout(pump, 300); };
    xhr.send();
  }
  pump();
})();
"""


def make_handler(sim):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _send(self, code, body, kind="text/plain; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass            # the page went away while waiting for events

        def do_GET(self):
            path = self.path.split("?")[0]
            if path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if path == "/mock.js":
                return self._send(200, SHIM, "text/javascript; charset=utf-8")
            if path == "/events":
                after = int(self.path.split("after=")[1]) if "after=" in self.path else 0
                events, nxt = sim.events_after(after)
                return self._send(200, json.dumps({"events": events, "next": nxt}), "application/json")
            if path.startswith("/ui/"):
                name = os.path.basename(path)
                full = os.path.join(UI_DIR, name)
                if not os.path.isfile(full):
                    return self._send(404, "not found")
                with open(full, "rb") as handle:
                    data = handle.read()
                if name == "index.html":
                    text = data.decode("utf-8")
                    text = text.replace("connect-src 'none'", "connect-src 'self'")        # the test bridge needs XHR
                    text = text.replace('<script src="app.js">', '<script src="/mock.js"></script>\n<script src="app.js">')
                    data = text.encode("utf-8")
                kind = {"html": "text/html; charset=utf-8", "js": "text/javascript; charset=utf-8",
                        "css": "text/css; charset=utf-8"}.get(name.rsplit(".", 1)[-1], "application/octet-stream")
                return self._send(200, data, kind)
            self._send(404, "not found")

        def do_POST(self):
            length = int(self.headers.get("Content-Length") or 0)
            body = self.rfile.read(length).decode("utf-8") if length else "[]"
            method = self.path.rsplit("/", 1)[-1]
            if not self.path.startswith("/rpc/") or not hasattr(sim, method) or method.startswith("_"):
                return self._send(404, "unknown call")
            try:
                self._send(200, sim.call(method, json.loads(body)))
            except Exception as error:  # the real bridge would also answer with an error object
                self._send(200, json.dumps({"ok": False, "error": str(error)}))

    return Handler


def serve(sim, port=0):
    httpd = ThreadingHTTPServer(("127.0.0.1", port), make_handler(sim))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd


def sha(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


if __name__ == "__main__":     # handy for looking at the UI by hand: python mock_phone.py /some/fake/storage
    import tempfile
    storage = os.path.realpath(sys.argv[1] if len(sys.argv) > 1 else tempfile.mkdtemp())
    work = tempfile.mkdtemp()
    phone = PhoneSim(storage, work)
    httpd = serve(phone, 8765)
    print("open http://127.0.0.1:8765/ui/index.html")
    threading.Event().wait()
