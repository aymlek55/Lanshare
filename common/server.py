"""LanShare server: share files and folders over HTTP on your local network.

Both apps use this module. It also runs on its own:

    python server.py "C:/Photos" report.pdf --port 8000 --pin 1234

Routes
    /                    web page for any browser
    /browse/<path>       web page of a sub-folder
    /files/<path>        file download (resumable)
    /api/info            who is serving, and whether a PIN is needed (answered without the PIN)
    /api/list?path=...   one folder, as JSON
    /api/tree?path=...   everything below a folder, as JSON
"""

from __future__ import annotations

import argparse
import base64
import hmac
import html
import json
import mimetypes
import os
import socket
import socketserver
import stat
import sys
import threading
import time
from email.utils import formatdate
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlsplit

try:
    import discovery
except ImportError:  # started from another folder under a stricter sys.path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import discovery

APP_NAME = "LanShare"
PROTOCOL = 1
DEFAULT_PORT = 8000
CHUNK = 256 * 1024
MAX_PIN_FAILURES = 10
LOCKOUT_SECONDS = 60
_ALWAYS_HIDDEN = {"desktop.ini", "thumbs.db"}


def is_hidden(name, st=None):
    """Hidden files are never shared from inside a folder."""
    if name.startswith(".") or name.lower() in _ALWAYS_HIDDEN:
        return True
    return bool(getattr(st, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN)


def _inside(path, base):
    """True if `path`, after following links, is still within `base`."""
    real = os.path.normcase(os.path.realpath(path))
    root = os.path.normcase(os.path.realpath(base))
    try:
        return os.path.commonpath([real, root]) == root
    except ValueError:  # different Windows drives
        return False


class Share:
    """A read-only virtual folder made of whatever the user picked.

    One folder on its own shows its contents. Anything else (a file, several
    files, several folders) lists each pick by name at the top level.
    """

    def __init__(self, paths):
        picked = []
        for path in paths:
            full = os.path.abspath(path)
            if os.path.exists(full) and full not in picked:
                picked.append(full)
        if not picked:
            raise ValueError("None of the selected files or folders exist any more.")

        self.root = picked[0] if len(picked) == 1 and os.path.isdir(picked[0]) else None
        self.items = {}
        if self.root is None:
            used = set()
            for full in picked:
                base = os.path.basename(os.path.normpath(full)) or full.strip(":\\/") or "root"
                stem, ext = os.path.splitext(base) if os.path.isfile(full) else (base, "")
                name, number = base, 2
                while name.lower() in used:
                    name = f"{stem} ({number}){ext}"
                    number += 1
                used.add(name.lower())
                self.items[name] = full

    @staticmethod
    def split(vpath):
        parts = [p for p in vpath.split("/") if p not in ("", ".")]
        for part in parts:
            windows_trick = os.sep != "/" and (os.sep in part or ":" in part)
            if part == ".." or "\0" in part or windows_trick:
                raise LookupError("bad path")
        return parts

    def locate(self, vpath):
        """Return (real_path, base). (None, None) means the virtual top level."""
        parts = self.split(vpath)
        if self.root is not None:
            base, rest = self.root, parts
        else:
            if not parts:
                return None, None
            base, rest = self.items.get(parts[0]), parts[1:]
            if base is None:
                raise LookupError(vpath)

        full = base
        for part in rest:
            full = os.path.join(full, part)
            if is_hidden(part, os.stat(full) if os.path.exists(full) else None):
                raise LookupError(vpath)
        if not os.path.exists(full) or (rest and not _inside(full, base)):
            raise LookupError(vpath)
        return full, base

    def listdir(self, vpath=""):
        real, base = self.locate(vpath)
        prefix = "/".join(self.split(vpath))
        entries = []

        def add(name, st, link):
            is_dir = stat.S_ISDIR(st.st_mode)
            if not is_dir and not stat.S_ISREG(st.st_mode):
                return
            entries.append({
                "name": name,
                "path": f"{prefix}/{name}" if prefix else name,
                "dir": is_dir,
                "size": 0 if is_dir else st.st_size,
                "mtime": int(st.st_mtime),
                "link": link,
            })

        if real is None:
            for name, path in self.items.items():
                try:
                    add(name, os.stat(path), False)
                except OSError:
                    pass
        else:
            if not os.path.isdir(real):
                raise LookupError(vpath)
            with os.scandir(real) as found:
                for entry in found:
                    try:
                        st = entry.stat()
                        link = entry.is_symlink()
                        if is_hidden(entry.name, st):
                            continue
                        if link and not _inside(entry.path, base):
                            continue
                        add(entry.name, st, link)
                    except OSError:
                        continue
        entries.sort(key=lambda e: (not e["dir"], e["name"].lower()))
        return entries

    def walk(self, vpath=""):
        """Return (files, folders) at and below `vpath`."""
        real, _ = self.locate(vpath)
        if real is not None and os.path.isfile(real):
            st = os.stat(real)
            clean = "/".join(self.split(vpath))
            return [{"path": clean, "size": st.st_size, "mtime": int(st.st_mtime)}], []

        files, folders = [], []
        pending = [vpath]
        while pending:
            current = pending.pop()
            try:
                entries = self.listdir(current)
            except (OSError, LookupError):
                if current == vpath:
                    raise
                continue
            for entry in entries:
                if entry["dir"]:
                    folders.append(entry["path"])
                    if not entry["link"]:  # never follow folder links: they can loop
                        pending.append(entry["path"])
                else:
                    files.append({k: entry[k] for k in ("path", "size", "mtime")})
        return files, folders


def parse_range(header, size):
    """(start, end) for one byte range, None to ignore it, False if out of bounds."""
    unit, _, spec = header.partition("=")
    if unit.strip() != "bytes" or "," in spec:
        return None
    first, dash, last = spec.strip().partition("-")
    if not dash:
        return None
    try:
        if not first:
            count = int(last)
            return (max(size - count, 0), size - 1) if count > 0 and size else False
        start = int(first)
        end = int(last) if last else size - 1
    except ValueError:
        return None
    if start >= size:
        return False
    if end < start:
        return None
    return start, min(end, size - 1)


def human_size(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>LanShare</title>
<style>
:root{{--bg:#f4f6fa;--card:#fff;--text:#151a23;--muted:#667085;--line:#e6e9f0;--accent:#2f6bff}}
@media (prefers-color-scheme:dark){{:root{{--bg:#0f131a;--card:#181e27;--text:#eef1f6;--muted:#98a2b3;--line:#2a323f;--accent:#6c95ff}}}}
body{{margin:0;background:var(--bg);color:var(--text);font:16px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}}
main{{max-width:720px;margin:0 auto;padding:24px 16px}}
h1{{margin:0;font-size:24px}} p{{margin:4px 0 16px;color:var(--muted);overflow-wrap:anywhere}}
a{{color:var(--accent);text-decoration:none}}
ul{{list-style:none;margin:0;padding:0;background:var(--card);border:1px solid var(--line);border-radius:14px;overflow:hidden}}
li+li{{border-top:1px solid var(--line)}}
li a{{display:flex;gap:12px;align-items:center;padding:14px 16px;color:var(--text)}}
li a:hover{{background:var(--bg)}}
.n{{flex:1;overflow-wrap:anywhere}} .s{{color:var(--muted);font-size:13px;white-space:nowrap}}
</style></head><body><main>
<h1>LanShare</h1><p>{crumbs}</p>
<ul>{rows}</ul>
</main></body></html>
"""


class Handler(BaseHTTPRequestHandler):
    server_version = f"{APP_NAME}/{PROTOCOL}"
    sys_version = ""
    timeout = 120

    def log_message(self, *args):  # events go through the server's callback instead
        pass

    def do_GET(self):
        self._handle(body=True)

    def do_HEAD(self):
        self._handle(body=False)

    def _handle(self, body):
        self._started = False
        try:
            self._route(body)
        except (BrokenPipeError, ConnectionError, TimeoutError):
            pass
        except LookupError:
            self._fail(404, "Not found")
        except PermissionError:
            self._fail(403, "This device does not allow reading that item")
        except OSError:
            self._fail(500, "Could not read that item")

    def _route(self, body):
        url = urlsplit(self.path)
        route = unquote(url.path, errors="surrogateescape")
        query = parse_qs(url.query, errors="surrogateescape")
        if route == "/api/info":
            # Answered without the PIN on purpose: it is how other devices find this one and learn that a PIN
            # is needed. It says nothing about what is shared, and a scan does not count as someone connecting.
            self._send_json({"app": APP_NAME, "protocol": PROTOCOL, "name": self.server.display_name,
                             "pin": bool(self.server.pin)}, body)
            return
        if not self._check_pin():
            return
        self.server.note_client(self.client_address[0])
        share = self.server.share
        wanted = query.get("path", [""])[0]

        if route == "/api/list":
            self._send_json({"path": wanted, "entries": share.listdir(wanted)}, body)
        elif route == "/api/tree":
            files, folders = share.walk(wanted)
            self._send_json({"path": wanted, "files": files, "dirs": folders}, body)
        elif route.startswith("/files/"):
            self._send_file(route[len("/files/"):], body)
        elif route == "/" or route.startswith("/browse/"):
            self._send_page(route[len("/browse/"):] if route != "/" else "", body)
        else:
            raise LookupError(route)

    def _check_pin(self):
        server = self.server
        if not server.pin:
            return True
        ip = self.client_address[0]
        if server.locked_out(ip):
            self._fail(429, "Too many wrong PINs. Wait a minute.")
            return False
        header = self.headers.get("Authorization", "")
        if header.startswith("Basic "):
            try:
                supplied = base64.b64decode(header[6:], validate=True).decode("utf-8").partition(":")[2]
            except ValueError:
                supplied = ""
            if hmac.compare_digest(supplied.encode(), server.pin.encode()):
                server.clear_failures(ip)
                return True
            server.record_failure(ip)
        message = b"PIN required. Type anything as the user name and the PIN as the password.\n"
        self._start(401, "text/plain; charset=utf-8", len(message),
                    {"WWW-Authenticate": 'Basic realm="LanShare", charset="UTF-8"'})
        if self.command != "HEAD":
            self.wfile.write(message)
        return False

    def _start(self, status, content_type, length, extra=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self._started = True

    def _fail(self, status, message):
        if self._started:  # headers already went out; dropping the link is the only signal left
            self.close_connection = True
            return
        data = (message + "\n").encode()
        try:
            self._start(status, "text/plain; charset=utf-8", len(data))
            if self.command != "HEAD":
                self.wfile.write(data)
        except OSError:
            pass

    def _send_json(self, value, body):
        data = json.dumps(value).encode("ascii")
        self._start(200, "application/json", len(data))
        if body:
            self.wfile.write(data)

    def _send_page(self, vpath, body):
        share = self.server.share
        parts = share.split(vpath)
        crumbs = ['<a href="/">Shared</a>']
        for index, part in enumerate(parts):
            href = "/browse/" + quote("/".join(parts[: index + 1]), errors="surrogateescape")
            crumbs.append(f'<a href="{href}">{html.escape(part)}</a>')
        rows = []
        for entry in share.listdir(vpath):
            prefix = "/browse/" if entry["dir"] else "/files/"
            href = prefix + quote(entry["path"], errors="surrogateescape")
            icon = "&#128193;" if entry["dir"] else "&#128196;"
            size = "" if entry["dir"] else human_size(entry["size"])
            rows.append(f'<li><a href="{href}"><span>{icon}</span>'
                        f'<span class="n">{html.escape(entry["name"])}</span>'
                        f'<span class="s">{size}</span></a></li>')
        if not rows:
            rows.append('<li><a><span class="n">This folder is empty.</span></a></li>')
        page = PAGE.format(crumbs=" &rsaquo; ".join(crumbs), rows="".join(rows))
        data = page.encode("utf-8", "replace")
        self._start(200, "text/html; charset=utf-8", len(data))
        if body:
            self.wfile.write(data)

    def _send_file(self, vpath, body):
        real, _ = self.server.share.locate(vpath)
        if real is None or not os.path.isfile(real):
            raise LookupError(vpath)
        name = os.path.basename(real)
        with open(real, "rb") as source:
            info = os.fstat(source.fileno())
            size = info.st_size
            start, end, status = 0, size - 1, 200
            extra = {"Accept-Ranges": "bytes", "Last-Modified": formatdate(info.st_mtime, usegmt=True)}

            requested = self.headers.get("Range")
            wanted = parse_range(requested, size) if requested else None
            if wanted is False:
                self._start(416, "text/plain", 0, {"Content-Range": f"bytes */{size}"})
                return
            if wanted:
                start, end = wanted
                status = 206
                extra["Content-Range"] = f"bytes {start}-{end}/{size}"

            ascii_name = "".join(c if 32 <= ord(c) < 127 and c not in '"\\' else "_" for c in name)
            utf8_name = quote(name.encode("utf-8", "replace"), safe="")
            extra["Content-Disposition"] = f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{utf8_name}"
            content_type = mimetypes.guess_type(name)[0] or "application/octet-stream"
            remaining = end - start + 1
            self._start(status, content_type, remaining, extra)
            if not body:
                return

            source.seek(start)
            try:
                while remaining:
                    chunk = source.read(min(CHUNK, remaining))
                    if not chunk:
                        self.close_connection = True
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)
            finally:
                self.server.emit({
                    "event": "download",
                    "client": self.client_address[0],
                    "name": name,
                    "size": size,
                    "complete": remaining == 0 and end == size - 1,
                })


class ShareServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets two programs grab one port, so leave it off there.
    allow_reuse_address = os.name != "nt"

    def __init__(self, address, share, pin="", name="", on_event=None):
        self.share = share
        self.pin = pin
        self.display_name = name or socket.gethostname()
        self._on_event = on_event
        self._lock = threading.Lock()
        self._active = set()
        self._clients = set()
        self._failures = {}
        super().__init__(address, Handler)

    def server_bind(self):
        # Skip HTTPServer's reverse-DNS lookup: it can stall for seconds on phones.
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def emit(self, event):
        if self._on_event:
            try:
                self._on_event(event)
            except Exception:  # a UI hiccup must never break a transfer
                pass

    def note_client(self, ip):
        with self._lock:
            new = ip not in self._clients
            self._clients.add(ip)
        if new:
            self.emit({"event": "client", "client": ip})

    def locked_out(self, ip):
        with self._lock:
            count, since = self._failures.get(ip, (0, 0.0))
            if count < MAX_PIN_FAILURES:
                return False
            if time.monotonic() - since > LOCKOUT_SECONDS:
                del self._failures[ip]
                return False
            return True

    def record_failure(self, ip):
        with self._lock:
            count, _ = self._failures.get(ip, (0, 0.0))
            self._failures[ip] = (count + 1, time.monotonic())

    def clear_failures(self, ip):
        with self._lock:
            self._failures.pop(ip, None)

    def process_request(self, request, client_address):
        with self._lock:
            self._active.add(request)
        super().process_request(request, client_address)

    def shutdown_request(self, request):
        with self._lock:
            self._active.discard(request)
        super().shutdown_request(request)

    def handle_error(self, request, client_address):  # dropped connections are normal
        pass

    def stop(self):
        """Stop accepting, then cut any transfer still running."""
        self.shutdown()
        with self._lock:
            active = list(self._active)
        for connection in active:
            try:
                connection.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self.server_close()


def start_server(paths, port=DEFAULT_PORT, pin="", name="", on_event=None, host="0.0.0.0"):
    """Serve `paths` in a background thread on `port`, or the next free one."""
    share = Share(paths)
    candidates = range(port, min(port + 10, 65536)) if port else [0]
    last_error = None
    for candidate in candidates:
        try:
            server = ShareServer((host, candidate), share, pin, name, on_event)
            break
        except OSError as error:
            last_error = error
    else:
        raise OSError(f"Could not open port {port} or the nine after it: {last_error}")
    try:
        threading.stack_size(1 << 20)  # musl's default thread stack is tiny; 1 MiB is plenty and cheap
    except (ValueError, RuntimeError):
        pass
    threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.2}, daemon=True).start()
    return server


def local_addresses():
    """This computer's LAN IPv4 addresses, the one other devices should use first."""
    return [network["ip"] for network in discovery.local_networks()]


def _run_for_app(config_path):
    """Machine mode for the Android app: JSON lines out, stops when stdin closes."""
    lock = threading.Lock()

    def emit(event):
        with lock:
            sys.stdout.write(json.dumps(event) + "\n")
            sys.stdout.flush()

    try:
        with open(config_path, encoding="utf-8") as handle:
            config = json.load(handle)
        server = start_server(config["paths"], config.get("port", DEFAULT_PORT), config.get("pin", ""),
                              config.get("name", ""), emit)
    except (OSError, ValueError, KeyError) as error:
        emit({"event": "error", "message": str(error)})
        return 1
    emit({"event": "ready", "port": server.server_port})
    try:
        while os.read(0, 4096):
            pass
    except (OSError, KeyboardInterrupt):
        pass
    server.stop()
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Share files and folders on your local network.")
    parser.add_argument("paths", nargs="*", help="files and folders to share")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT)
    parser.add_argument("--pin", default="", help="ask downloaders for this PIN")
    parser.add_argument("--config", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.config:
        return _run_for_app(args.config)
    if not args.paths:
        parser.error("name at least one file or folder to share")

    def show(event):
        if event["event"] == "download":
            state = "downloaded" if event["complete"] else "partly downloaded"
            print(f"{event['client']} {state} {event['name']}")

    try:
        server = start_server(args.paths, args.port, args.pin, on_event=show)
    except (OSError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    print("Sharing. Open one of these on the other device (Ctrl+C stops):")
    for ip in local_addresses() or ["127.0.0.1"]:
        print(f"  http://{ip}:{server.server_port}")
    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        server.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
