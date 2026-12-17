"""LanShare client: browse a LanShare server and download from it with wget.

Both apps use this module. It also runs on its own:

    python client.py 192.168.1.20:8000 --to downloads            # everything
    python client.py 192.168.1.20:8000 --to downloads Photos     # one item
"""

from __future__ import annotations

import argparse
import base64
import collections
import hashlib
import http.client
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import ProxyHandler, Request, build_opener

try:
    import discovery
except ImportError:  # started from another folder under a stricter sys.path
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import discovery

DEFAULT_PORT = 8000
PIN_USER = "lanshare"

_BAD_CHARS = re.compile(r'[\x00-\x1f<>:"/\\|?*]')
_RESERVED = re.compile(r"^(con|prn|aux|nul|com\d|lpt\d)(\.|$)", re.IGNORECASE)

Job = collections.namedtuple("Job", "path parts size mtime")  # one file to fetch


class ClientError(Exception):
    """An error whose message is fit to show to the user."""


class _Cancelled(Exception):
    pass


def normalize_address(text):
    """Turn whatever the user typed into http://host:port."""
    text = text.strip()
    if not text:
        raise ClientError("Type the address shown on the sharing device.")
    if "://" not in text:
        text = "http://" + text
    try:
        parts = urlsplit(text)
        port = parts.port or DEFAULT_PORT
    except ValueError:
        raise ClientError("That is not a valid address. Example: 192.168.1.20:8000") from None
    host = parts.hostname
    if parts.scheme != "http" or not host or any(c.isspace() for c in host):
        raise ClientError("That is not a valid address. Example: 192.168.1.20:8000")
    if ":" in host:
        host = f"[{host}]"
    return f"http://{host}:{port}"


def safe_name(name):
    """A version of `name` that Windows and Android storage both accept.

    It also stops a hostile server from writing outside the download folder.
    """
    name = name.encode("utf-8", "replace").decode("utf-8")
    name = _BAD_CHARS.sub("_", name).rstrip(" .")
    if not name:
        name = "_"
    if _RESERVED.match(name):
        name = "_" + name
    if len(name.encode("utf-8")) > 200:
        stem, ext = os.path.splitext(name)
        ext = ext[:16]
        while len((stem + ext).encode("utf-8")) > 200:
            stem = stem[:-1]
        name = stem + ext
    return name


def human_size(size):
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024


class Client:
    def __init__(self, address, pin="", timeout=15):
        self.base = normalize_address(address)
        self.pin = pin
        self.timeout = timeout
        self._opener = build_opener(ProxyHandler({}))  # LAN traffic never goes through a proxy

    def _get(self, route, path=None):
        url = self.base + route
        if path is not None:
            url += "?path=" + quote(path, safe="", errors="surrogateescape")
        request = Request(url)
        if self.pin:
            token = base64.b64encode(f"{PIN_USER}:{self.pin}".encode()).decode("ascii")
            request.add_header("Authorization", "Basic " + token)
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code == 401:
                raise ClientError("Wrong PIN." if self.pin else "This share needs a PIN.") from None
            if error.code == 429:
                raise ClientError("Too many wrong PINs. Wait a minute and try again.") from None
            if error.code == 404 and route != "/api/info":
                raise ClientError("That item is no longer shared. Press Connect to refresh.") from None
            if error.code == 404:
                raise ClientError("That address is not a LanShare device.") from None
            raise ClientError(f"The other device answered with error {error.code}.") from None
        except (OSError, http.client.HTTPException):
            raise ClientError("Can't reach that address. Check that sharing is on and "
                              "both devices are on the same Wi-Fi or network.") from None
        except ValueError:
            raise ClientError("That address is not a LanShare device.") from None

    def info(self):
        data = self._get("/api/info")
        if not isinstance(data, dict) or data.get("app") != "LanShare":
            raise ClientError("That address is not a LanShare device.")
        return data

    def listdir(self, path=""):
        return self._get("/api/list", path)["entries"]

    def tree(self, path=""):
        return self._get("/api/tree", path)

    def file_url(self, path):
        return self.base + "/files/" + quote(path, safe="/", errors="surrogateescape")


def plan(client, selections):
    """Turn picked entries (as returned by listdir) into files and folders to make."""
    jobs, folders = [], []
    for item in selections:
        top = safe_name(item["name"])
        if not item["dir"]:
            jobs.append(Job(item["path"], [top], int(item["size"]), int(item["mtime"])))
            continue
        tree = client.tree(item["path"])
        skip = len(item["path"]) + 1

        def local(path):
            return [top] + [safe_name(p) for p in path[skip:].split("/")]

        folders.append([top])
        folders.extend(local(d) for d in tree["dirs"])
        jobs.extend(Job(f["path"], local(f["path"]), int(f["size"]), int(f["mtime"])) for f in tree["files"])
    return jobs, folders


def find_target(folder, name, size, mtime):
    """Pick where to save. Returns (path, already_downloaded). Never overwrites."""
    stem, ext = os.path.splitext(name)
    candidate, number = name, 1
    while True:
        path = os.path.join(folder, candidate)
        try:
            found = os.stat(path)
        except FileNotFoundError:
            return path, False
        if stat.S_ISREG(found.st_mode) and found.st_size == size and abs(found.st_mtime - mtime) < 3:
            return path, True
        candidate = f"{stem} ({number}){ext}"
        number += 1


def _size_of(path):
    try:
        return os.stat(path).st_size
    except OSError:
        return 0


class Downloader:
    """Fetches picked items, one wget run per file, and reports progress.

    Events: {"event": "progress", ...} while running, then exactly one of
    {"event": "done", ...} or {"event": "error", "message": ...}.
    """

    def __init__(self, client, wget, dest, on_event, cancel=None):
        self.client = client
        self.wget = wget
        self.dest = os.path.abspath(dest)
        self.emit = on_event
        self.cancel = cancel or threading.Event()
        self._samples = collections.deque()
        self._last_report = 0.0

    def run(self, selections):
        saved, skipped, failed, saved_paths = 0, 0, [], []
        try:
            jobs, folders = plan(self.client, selections)
            os.makedirs(self.dest, exist_ok=True)
            for parts in folders:
                os.makedirs(os.path.join(self.dest, *parts), exist_ok=True)
            total = sum(job.size for job in jobs)
            needed = sum(job.size for job in jobs
                         if not find_target(os.path.join(self.dest, *job.parts[:-1]), job.parts[-1],
                                            job.size, job.mtime)[1])
            free = shutil.disk_usage(self.dest).free
            if needed > free:
                raise ClientError(f"Not enough space: this needs {human_size(needed)} "
                                  f"but only {human_size(free)} is free.")
        except ClientError as error:
            self.emit({"event": "error", "message": str(error)})
            return
        except (OSError, KeyError, TypeError, ValueError) as error:
            self.emit({"event": "error", "message": f"Could not prepare the download: {error}"})
            return

        done = 0
        for number, job in enumerate(jobs, 1):
            if self.cancel.is_set():
                break
            status = {"event": "progress", "index": number, "count": len(jobs),
                      "name": job.parts[-1], "total": total}
            try:
                folder = os.path.join(self.dest, *job.parts[:-1])
                os.makedirs(folder, exist_ok=True)
                target, present = find_target(folder, job.parts[-1], job.size, job.mtime)
                if present:
                    skipped += 1
                else:
                    self._fetch(job, folder, target, status, done)
                    saved += 1
                    saved_paths.append(target)
            except _Cancelled:
                break
            except (ClientError, OSError) as error:
                failed.append({"name": "/".join(job.parts), "error": str(error)})
                if len(failed) >= 3 and saved == 0:  # the server is gone; don't grind on
                    break
            done += job.size

        self.emit({"event": "done", "saved": saved, "skipped": skipped, "failed": failed[:20],
                   "failed_count": len(failed), "count": len(jobs), "cancelled": self.cancel.is_set(),
                   "dest": self.dest, "paths": saved_paths[:500]})

    def _fetch(self, job, folder, target, status, done):
        # wget writes to a plain ASCII temp name inside `folder` (its working
        # directory), so names in Arabic, Chinese, emoji... survive on Windows.
        key = f"{self.client.base}|{job.path}|{job.size}|{job.mtime}".encode("utf-8", "surrogatepass")
        part_name = f".lanshare-{hashlib.sha1(key).hexdigest()[:20]}.part"
        part = os.path.join(folder, part_name)
        if os.path.exists(part) and _size_of(part) > job.size:
            os.remove(part)

        self._report(status, done + _size_of(part), force=True)
        if not (os.path.exists(part) and _size_of(part) == job.size):
            self._run_wget(job, folder, part_name, status, done)

        got = _size_of(part)
        if got != job.size:
            if os.path.exists(part):
                os.remove(part)
            raise ClientError("The file changed on the other device while downloading. Try again.")
        os.replace(part, target)
        try:
            os.utime(target, (job.mtime, job.mtime))  # lets a later run recognise this file
        except OSError:
            pass
        self._report(status, done + job.size, force=True)

    def _run_wget(self, job, folder, part_name, status, done):
        command = [self.wget, "--no-config", "--no-proxy", "--no-verbose", "--tries=3", "--waitretry=2",
                   "--timeout=30", "--continue", f"--output-document={part_name}"]
        if self.client.pin:
            command += ["--auth-no-challenge", f"--user={PIN_USER}", f"--password={self.client.pin}"]
        command.append(self.client.file_url(job.path))

        options = {"close_fds": False} if os.name != "nt" else {"creationflags": subprocess.CREATE_NO_WINDOW}
        try:
            process = subprocess.Popen(command, cwd=folder, stdin=subprocess.DEVNULL,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, **options)
        except OSError as error:
            raise ClientError(f"Could not start wget: {error}") from None

        messages = collections.deque(maxlen=6)
        reader = threading.Thread(target=lambda: messages.extend(process.stderr), daemon=True)
        reader.start()
        part = os.path.join(folder, part_name)
        try:
            while True:
                try:
                    code = process.wait(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    if self.cancel.is_set():
                        raise _Cancelled() from None
                    self._report(status, done + min(_size_of(part), job.size))
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
            reader.join(timeout=2)
            process.stderr.close()

        if code != 0:
            detail = b" ".join(messages).decode("utf-8", "replace")
            reason = {3: "could not write the file", 4: "the connection dropped",
                      6: "wrong PIN", 8: "the other device refused it"}.get(code, f"wget error {code}")
            if "No space left" in detail:
                reason = "no space left"
            raise ClientError(f"Download failed: {reason}.")

    def _report(self, status, done, force=False):
        now = time.monotonic()
        if not force and now - self._last_report < 0.2:
            return
        self._last_report = now
        self._samples.append((now, done))
        while len(self._samples) > 2 and now - self._samples[0][0] > 3:
            self._samples.popleft()
        first_time, first_done = self._samples[0]
        speed = (done - first_done) / (now - first_time) if now - first_time > 0.5 else 0
        self.emit(dict(status, done=done, speed=max(0, int(speed))))


def _print_line(value):
    sys.stdout.write(json.dumps(value) + "\n")
    sys.stdout.flush()


def _serve_app_requests():
    """Machine mode for the Android file browser: one JSON request per line."""
    for line in sys.stdin:
        try:
            request = json.loads(line)
            client = Client(request["server"], request.get("pin", ""))
            reply = {"ok": True, "address": client.base[len("http://"):]}
            if request["action"] == "connect":
                reply["name"] = client.info().get("name", "")
            reply["entries"] = client.listdir(request.get("path", ""))
        except ClientError as error:
            reply = {"ok": False, "error": str(error)}
        except (KeyError, TypeError, ValueError):
            reply = {"ok": False, "error": "That address is not a LanShare device."}
        except Exception as error:  # one odd answer must not end the helper process
            reply = {"ok": False, "error": f"Something went wrong: {error}"}
        _print_line(reply)


def _scan_for_app():
    """Machine mode for the Android auto-connect: one JSON request line in, JSON lines out.

    The request is {"networks": [{"ip", "prefix"}, ...], "deep": false}. Each device found is printed at once
    as {"event": "found", "device": {...}}, and {"event": "done", "count", "hosts"} ends the run.
    Closing stdin stops the sweep early.
    """
    try:
        threading.stack_size(1 << 20)
    except (ValueError, RuntimeError):
        pass
    try:
        request = json.loads(sys.stdin.readline())
        networks = request["networks"]
        if not isinstance(networks, list):
            raise TypeError
    except (ValueError, KeyError, TypeError):
        _print_line({"event": "error", "message": "That scan request was not understood."})
        return 1
    ports = discovery.PORTS if request.get("deep") else (discovery.DEFAULT_PORT,)
    cancel, lock = threading.Event(), threading.Lock()

    def watch():
        try:
            while os.read(0, 4096):
                pass
        except OSError:
            pass
        cancel.set()

    def found(device):
        with lock:
            _print_line({"event": "found", "device": device})

    threading.Thread(target=watch, daemon=True).start()
    hosts = len(discovery.candidate_hosts(networks))
    devices = discovery.scan(networks, ports, cancel, found)
    with lock:
        _print_line({"event": "done", "count": len(devices), "hosts": hosts})
    return 0


def _download_for_app(config_path):
    """Machine mode for the Android download service. Closing stdin cancels."""
    with open(config_path, encoding="utf-8") as handle:
        config = json.load(handle)
    cancel = threading.Event()
    try:
        threading.stack_size(1 << 20)
    except (ValueError, RuntimeError):
        pass

    def watch():
        try:
            while os.read(0, 4096):
                pass
        except OSError:
            pass
        cancel.set()

    threading.Thread(target=watch, daemon=True).start()
    try:
        client = Client(config["server"], config.get("pin", ""))
    except ClientError as error:
        _print_line({"event": "error", "message": str(error)})
        return 1
    Downloader(client, config["wget"], config["dest"], _print_line, cancel).run(config["selections"])
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description="Download from a LanShare device with wget.")
    parser.add_argument("address", nargs="?", help="for example 192.168.1.20:8000")
    parser.add_argument("items", nargs="*", help="top-level names to download (default: all)")
    parser.add_argument("--to", default=".", help="folder to save into")
    parser.add_argument("--pin", default="")
    parser.add_argument("--wget", default=shutil.which("wget") or "wget")
    parser.add_argument("--browse", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--scan", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--job", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.browse:
        return _serve_app_requests()
    if args.scan:
        return _scan_for_app()
    if args.job:
        return _download_for_app(args.job)
    if not args.address:
        parser.error("give the address of the sharing device")

    result = {}

    def show(event):
        if event["event"] != "progress":
            result.update(event)
            return
        percent = 100 * event["done"] // max(event["total"], 1)
        print(f"\r{percent:3d}%  file {event['index']}/{event['count']}", end="", flush=True)

    try:
        client = Client(args.address, args.pin)
        entries = client.listdir("")
        if args.items:
            missing = set(args.items) - {e["name"] for e in entries}
            if missing:
                raise ClientError("Not shared: " + ", ".join(sorted(missing)))
            entries = [e for e in entries if e["name"] in args.items]
        Downloader(client, args.wget, args.to, show).run(entries)
    except ClientError as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    if result.get("event") == "error":
        print(result["message"], file=sys.stderr)
        return 1
    print(f"\nSaved {result['saved']}, already had {result['skipped']}, failed {result['failed_count']}.")
    for item in result["failed"]:
        print(f"  {item['name']}: {item['error']}", file=sys.stderr)
    return 1 if result["failed_count"] else 0


if __name__ == "__main__":
    sys.exit(main())
