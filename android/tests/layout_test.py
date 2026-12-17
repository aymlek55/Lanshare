#!/usr/bin/env python3
"""What does a phone end up with after installing this APK? Checked without a phone.

    python3 android/tests/layout_test.py LanShare.apk [--work DIR] [--no-run]

1. The phone's own file-copying code (PyFiles.java, which has no Android classes in it) is compiled and run on
   this computer's Java against the APK, into an empty folder: the folder a phone has after the install.
   PyFilesCheck.java checks the result: every script arrives, an update copies again, a lost file is put back.
2. The helpers are started from that folder the way the app starts them (same command line and environment as
   PyEnv.java), with the phone's own ARM64 Python and wget taken out of the APK, run under qemu-aarch64-static
   or directly on an ARM computer: sharing, scanning for the device, browsing it, downloading from it.
   This is the step that fails with "ModuleNotFoundError" when a script is missing from the phone's folder.
   It is skipped, loudly, when ARM programs cannot run here (--no-run skips it on purpose).

At the end the folder is named ("INSTALLED ..."), so the phone page can be tested from it as well:
    LS_SCRIPTS=<folder> LS_PYHOME=<folder> LS_PY_CMD="<qemu> <native>/libpython.so -B -S" python3 android/tests/ui_test.py OUT
"""

import argparse
import json
import os
import platform
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(HERE))
COMMON = os.path.join(ROOT, "common")
PYFILES = os.path.join(ROOT, "android", "src", "com", "lanshare", "app", "PyFiles.java")
PYFILES_CHECK = os.path.join(HERE, "PyFilesCheck.java")

failures = []


def check(good, what, detail=""):
    print(("ok    " if good else "FAIL  ") + what + (f"  [{detail}]" if detail and not good else ""), flush=True)
    if not good:
        failures.append(what)
    return good


def install(apk, work):
    """Step 1. Returns the folder the phone would have, or None when the copying could not even be run."""
    classes = os.path.join(work, "classes")
    os.makedirs(classes)
    compiled = subprocess.run(["javac", "--release", "8", "-Xlint:-options", "-encoding", "UTF-8", "-d", classes,
                               PYFILES, PYFILES_CHECK], capture_output=True, text=True)
    if not check(compiled.returncode == 0, "the phone's copy code compiles", compiled.stderr.strip()):
        return None
    home = os.path.join(work, "phone-files")
    ran = subprocess.run(["java", "-cp", classes, "com.lanshare.app.PyFilesCheck", apk, home, COMMON],
                         capture_output=True, text=True)
    print(ran.stdout, end="")
    if ran.returncode != 0:
        failures.append("the copy checks")
        print(ran.stderr, end="")
    return home if os.path.isdir(home) else None


class Phone:
    """The phone's own programs: Python and wget out of the APK, plus how to launch them here."""

    def __init__(self, apk, work, home):
        self.home = home
        self.native = os.path.join(work, "native")
        os.makedirs(self.native)
        with zipfile.ZipFile(apk) as archive:
            for name in ("libpython.so", "libwget.so"):
                path = os.path.join(self.native, name)
                with open(path, "wb") as out:
                    out.write(archive.read("lib/arm64-v8a/" + name))
                os.chmod(path, 0o755)
        if platform.machine().lower() in ("aarch64", "arm64"):
            self.prefix = []
        else:
            qemu = os.environ.get("LS_QEMU") or shutil.which("qemu-aarch64-static") or shutil.which("qemu-aarch64")
            self.prefix = [qemu] if qemu else None
        self.cache = os.path.join(work, "cache")
        os.makedirs(self.cache)

    def runnable(self):
        return self.prefix is not None

    def python(self):
        return self.prefix + [os.path.join(self.native, "libpython.so")]

    def wget_wrapper(self, work):
        """A script the download job can run as 'wget': the same libwget.so, started the same way."""
        path = os.path.join(work, "wget-phone")
        with open(path, "w") as out:
            out.write("#!/bin/sh\nexec " + " ".join(self.prefix + [os.path.join(self.native, "libwget.so")]) + ' "$@"\n')
        os.chmod(path, 0o755)
        return path

    def env(self):
        """What PyEnv.environment() adds."""
        env = dict(os.environ)
        env.update(PYTHONHOME=self.home, PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1", HOME=self.home, TMPDIR=self.cache)
        env.pop("PYTHONPATH", None)
        env.pop("LD_PRELOAD", None)
        return env


class Helper:
    """One helper started like PyEnv.command() starts it; its output is read line by line."""

    def __init__(self, phone, script, *args):
        command = phone.python() + ["-B", "-S", os.path.join(phone.home, script)] + list(args)
        self.process = subprocess.Popen(command, cwd=phone.home, env=phone.env(), stdin=subprocess.PIPE,
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.lines, self.errors = queue.Queue(), []
        threading.Thread(target=self._read, daemon=True).start()
        threading.Thread(target=self._read_errors, daemon=True).start()

    def _read(self):
        for raw in self.process.stdout:
            try:
                self.lines.put(json.loads(raw.decode("utf-8")))
            except ValueError:
                self.errors.append("not JSON: " + raw.decode("utf-8", "replace").strip())
        self.lines.put(None)

    def _read_errors(self):
        for raw in self.process.stderr:
            self.errors.append(raw.decode("utf-8", "replace").strip())

    def send(self, value):
        self.process.stdin.write(json.dumps(value).encode("utf-8") + b"\n")
        self.process.stdin.flush()

    def next(self, timeout=120):
        """The next line as a dict; None when the helper ended or nothing came in time."""
        try:
            return self.lines.get(timeout=timeout)
        except queue.Empty:
            return None

    def until(self, wanted, timeout=120):
        """Reads lines until one has an event in `wanted`; returns (that line, every line before it)."""
        end, before = time.time() + timeout, []
        while time.time() < end:
            line = self.next(max(1, end - time.time()))
            if line is None:
                return None, before
            if line.get("event") in wanted:
                return line, before
            before.append(line)
        return None, before

    def why(self):
        self.process.poll()
        return (" | ".join(self.errors[-4:]) or "no error text") + f" (exit {self.process.returncode})"

    def stop(self):
        try:
            self.process.stdin.close()
        except OSError:
            pass
        try:
            self.process.wait(10)
        except subprocess.TimeoutExpired:
            self.process.kill()


def run_helpers(phone, work):
    """Step 2: sharing, scanning, browsing and downloading, all from the folder the phone would have."""
    shared = os.path.join(work, "shared")
    os.makedirs(shared)
    with open(os.path.join(shared, "hello.txt"), "w", encoding="utf-8") as out:
        out.write("hello from the layout test\n" * 50)
    config = os.path.join(work, "share.json")
    with open(config, "w", encoding="utf-8") as out:
        json.dump({"paths": [os.path.join(shared, "hello.txt")], "port": 8000, "pin": "", "name": "Layout test"}, out)

    helpers = []
    try:
        server = Helper(phone, "server.py", "--config", config)
        helpers.append(server)
        ready, _ = server.until({"ready", "error"}, 150)
        if not check(bool(ready) and ready.get("event") == "ready", "sharing starts from the phone's folder",
                     (ready or {}).get("message") or server.why()):
            return
        port = ready["port"]
        print(f"      (sharing on port {port})")

        # A device on a pretend network: 127.0.0.1/30 holds this phone (127.0.0.1) and one other address, 127.0.0.2.
        scan = Helper(phone, "client.py", "--scan")
        helpers.append(scan)
        scan.send({"networks": [{"ip": "127.0.0.1", "prefix": 30}], "deep": True})
        found, before = [], []
        while True:
            line = scan.next(150)
            if line is None or line.get("event") in ("done", "error"):
                break
            if line.get("event") == "found":
                found.append(line["device"])
        check(line is not None and line.get("event") == "done", "the network scan runs to its end",
              (line or {}).get("message") or scan.why())
        check(any(d.get("name") == "Layout test" and d.get("port") == port for d in found),
              "the scan finds the sharing device by name and port", f"found {found}")

        browse = Helper(phone, "client.py", "--browse")
        helpers.append(browse)
        browse.send({"action": "connect", "server": f"127.0.0.1:{port}", "pin": "", "path": ""})
        reply = browse.next(150)
        entries = (reply or {}).get("entries") or []
        check(bool(reply) and reply.get("ok") is True and [e["name"] for e in entries] == ["hello.txt"],
              "browsing lists what is shared", str(reply) if reply else browse.why())

        if entries:
            dest = os.path.join(work, "downloaded")
            job = os.path.join(work, "job.json")
            with open(job, "w", encoding="utf-8") as out:
                json.dump({"server": f"127.0.0.1:{port}", "pin": "", "dest": dest, "wget": phone.wget_wrapper(work),
                           "selections": entries}, out)
            download = Helper(phone, "client.py", "--job", job)
            helpers.append(download)
            end, _ = download.until({"done", "error", "cancelled"}, 180)
            saved = os.path.join(dest, "hello.txt")
            check(bool(end) and end.get("event") == "done" and os.path.isfile(saved)
                  and open(saved, encoding="utf-8").read() == "hello from the layout test\n" * 50,
                  "the phone's own wget downloads the file, whole", str(end) if end else download.why())
    finally:
        for helper in helpers:
            helper.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("apk")
    parser.add_argument("--work", help="a new, empty folder to work in (default: a temporary one)")
    parser.add_argument("--no-run", action="store_true", help="only check the copying; do not start the helpers")
    args = parser.parse_args()
    apk = os.path.abspath(args.apk)
    work = os.path.abspath(args.work) if args.work else tempfile.mkdtemp(prefix="lanshare-layout-")
    os.makedirs(work, exist_ok=True)
    if os.listdir(work):
        sys.exit(f"{work} is not empty")

    print(f"== what a phone has after installing {os.path.basename(apk)}")
    home = install(apk, work)
    if home is None:
        failures.append("no installed folder")
    elif not args.no_run:
        phone = Phone(apk, work, home)
        print("== starting the helpers from that folder with the phone's own Python and wget")
        if phone.runnable():
            run_helpers(phone, work)
        else:
            print("SKIPPED  ARM programs cannot run here (no qemu-aarch64-static); only the copying was checked")
    if home:
        print(f"INSTALLED {home}")
        print(f"NATIVE {os.path.join(work, 'native')}")
    print("LAYOUT OK" if not failures else f"{len(failures)} LAYOUT CHECK(S) FAILED: " + "; ".join(failures))
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
