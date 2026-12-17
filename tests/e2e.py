"""End-to-end test of server.py + client.py + a real wget.

Uses only plain asserts so it runs on any of the three Pythons (desktop,
Android ARM64, Windows):  python e2e.py --wget PATH_TO_WGET
"""

import argparse
import base64
import hashlib
import os
import shutil
import sys
import tempfile
import threading
import time
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "common"))
import client as lc  # noqa: E402
import server as ls  # noqa: E402

WINDOWS = os.name == "nt"
OPENER = build_opener(ProxyHandler({}))


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as handle:
        handle.write(data)


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def snapshot(folder):
    out = {}
    for root, dirs, files in os.walk(folder):
        rel = os.path.relpath(root, folder).replace(os.sep, "/")
        for d in dirs:
            out[f"{rel}/{d}/".replace("./", "")] = "dir"
        for f in files:
            out[f"{rel}/{f}".replace("./", "")] = digest(os.path.join(root, f))
    return out


def fetch(url, headers=None):
    try:
        with OPENER.open(Request(url, headers=headers or {}), timeout=20) as response:
            return response.status, dict(response.headers), response.read()
    except HTTPError as error:
        return error.code, dict(error.headers), error.read()


def download(client, wget, dest, selections, cancel=None, on_event=None):
    events = []

    def record(event):
        events.append(event)
        if on_event:
            on_event(event)

    lc.Downloader(client, wget, dest, record, cancel).run(selections)
    return events[-1], events


def fixture(base):
    photos = os.path.join(base, "Photos")
    names = [
        "été à Alger.jpg", "صورة العائلة.png", "party 🎉.txt", "café (1).txt",
        "sub dir/deeper/file #1 & 2 + 100%.bin", "sub dir/semi;colon=eq@at,comma.txt",
        "sub dir/brackets [x] {y} ~ $HOME 'q'.txt", "sub dir/%20 literal.txt",
    ]
    if not WINDOWS:
        names.append("sub dir/what? <odd>: name*.txt")  # legal on Android, not on Windows
    for index, name in enumerate(names):
        write(os.path.join(photos, name), os.urandom(1000 + index))
    write(os.path.join(photos, "big.bin"), os.urandom(24 * 1024 * 1024))
    write(os.path.join(photos, "empty.txt"), b"")
    write(os.path.join(photos, ".secret"), b"hidden")
    write(os.path.join(photos, ".thumbs", "x"), b"hidden")
    os.makedirs(os.path.join(photos, "empty folder"))
    write(os.path.join(base, "outside.txt"), b"never shared")
    write(os.path.join(base, "single file.pdf"), os.urandom(5000))
    write(os.path.join(base, "other", "Photos", "second.txt"), b"another folder with the same name")
    try:
        os.symlink(os.path.join(base, "outside.txt"), os.path.join(photos, "escape-link.txt"))
        os.symlink(photos, os.path.join(photos, "sub dir", "loop"))
    except (OSError, NotImplementedError):
        pass
    return photos, names


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--wget", required=True)
    args = parser.parse_args()
    work = tempfile.mkdtemp(prefix="lanshare-test-é-")
    passed = []

    def ok(label):
        passed.append(label)
        print("  ok ", label, flush=True)

    try:
        photos, names = fixture(os.path.join(work, "source"))
        events = []
        server = ls.start_server([photos], port=0, name="tester", on_event=events.append, host="127.0.0.1")
        base = f"127.0.0.1:{server.server_port}"
        client = lc.Client(base)

        assert client.info()["name"] == "tester"
        listed = {e["name"] for e in client.listdir("")}
        assert ".secret" not in listed and ".thumbs" not in listed, listed
        assert "escape-link.txt" not in listed, "a link pointing outside the share was listed"
        assert {"sub dir", "empty folder", "big.bin", "صورة العائلة.png", "party 🎉.txt"} <= listed
        ok("single folder lists its contents; hidden files and escaping links left out")

        # --- download everything with wget -----------------------------------
        dest = os.path.join(work, "تنزيلات out")
        done, log = download(client, args.wget, dest, client.listdir(""))
        assert done["event"] == "done" and not done["failed"], done
        got = snapshot(dest)
        for name in names + ["big.bin", "empty.txt"]:
            parts = name.split("/")
            local = "/".join(lc.safe_name(p) for p in parts)
            assert got.get(local) == digest(os.path.join(photos, name)), f"missing or wrong: {name} -> {local}"
        assert got.get("empty folder/") == "dir"
        assert not any(".part" in key for key in got), "temp files left behind"
        assert any(e["event"] == "progress" and e["done"] == e["total"] for e in log)
        ok(f"wget downloaded {done['saved']} files byte-for-byte, incl. Arabic/emoji/symbol names")

        done, _ = download(client, args.wget, dest, client.listdir(""))
        assert done["saved"] == 0 and done["skipped"] == done["count"], done
        ok("running the same download again skips what is already there")

        write(os.path.join(dest, "empty.txt"), b"my own edit")
        done, _ = download(client, args.wget, dest, [e for e in client.listdir("") if e["name"] == "empty.txt"])
        assert done["saved"] == 1, done
        assert open(os.path.join(dest, "empty.txt"), "rb").read() == b"my own edit"
        assert os.path.exists(os.path.join(dest, "empty (1).txt"))
        ok("an existing different file is never overwritten")

        # --- resume: a half-downloaded temp file is continued, not restarted --
        entry = [e for e in client.listdir("") if e["name"] == "big.bin"][0]
        dest2 = os.path.join(work, "resume")
        os.makedirs(dest2)
        key = f"{client.base}|{entry['path']}|{entry['size']}|{entry['mtime']}".encode()
        half = entry["size"] // 2
        write(os.path.join(dest2, f".lanshare-{hashlib.sha1(key).hexdigest()[:20]}.part"), b"\0" * half)
        done, _ = download(client, args.wget, dest2, [entry])
        assert done["saved"] == 1, done
        with open(os.path.join(photos, "big.bin"), "rb") as handle:
            original = handle.read()
        with open(os.path.join(dest2, "big.bin"), "rb") as handle:
            result = handle.read()
        assert result == b"\0" * half + original[half:], "wget did not continue from the partial file"
        ok("an interrupted download continues from where it stopped")

        # --- cancel ------------------------------------------------------------
        cancel = threading.Event()
        dest3 = os.path.join(work, "cancel")
        real_chunk, ls.CHUNK = ls.CHUNK, 64 * 1024
        real_send = ls.Handler._send_file

        def slow_send(self, vpath, body):
            real_write = self.wfile.write

            def crawl(data):
                time.sleep(0.05)
                return real_write(data)

            self.wfile.write = crawl
            return real_send(self, vpath, body)

        ls.Handler._send_file = slow_send
        started = time.monotonic()
        done, _ = download(client, args.wget, dest3, [entry], cancel,
                           lambda e: e.get("done", 0) > 200_000 and cancel.set())
        ls.Handler._send_file, ls.CHUNK = real_send, real_chunk
        assert done["cancelled"] and done["saved"] == 0, done
        assert time.monotonic() - started < 15
        assert not os.path.exists(os.path.join(dest3, "big.bin"))
        parts = [f for f in os.listdir(dest3) if f.endswith(".part")]
        assert len(parts) == 1, parts
        done, _ = download(client, args.wget, dest3, [entry])
        assert done["saved"] == 1 and digest(os.path.join(dest3, "big.bin")) == digest(os.path.join(photos, "big.bin"))
        ok("cancel stops wget at once and the next run resumes to a correct file")

        # --- HTTP details and safety -------------------------------------------
        url = client.base
        status, headers, body = fetch(url + "/files/big.bin", {"Range": "bytes=10-19"})
        assert status == 206 and body == original[10:20] and headers["Content-Range"] == f"bytes 10-19/{len(original)}"
        status, headers, body = fetch(url + "/files/big.bin", {"Range": "bytes=-7"})
        assert status == 206 and body == original[-7:]
        assert fetch(url + "/files/big.bin", {"Range": f"bytes={len(original)}-"})[0] == 416
        assert fetch(url + "/files/empty.txt")[0] == 200
        for attack in ["/files/../outside.txt", "/files/%2e%2e/outside.txt", "/files/..%2Foutside.txt",
                       "/files/sub%20dir/../../outside.txt", "/files//etc/passwd", "/files/C:/Windows/win.ini",
                       "/files/..%5Coutside.txt", "/files/.secret", "/files/escape-link.txt",
                       "/api/list?path=..", "/api/tree?path=../..", "/browse/../", "/nope"]:
            status, _, body = fetch(url + attack)
            assert status == 404 and b"never shared" not in body and b"root:" not in body, (attack, status, body[:80])
        status, headers, body = fetch(url + "/")
        assert status == 200 and "صورة العائلة.png".encode() in body and b"sub%20dir" in body
        assert fetch(url + "/browse/sub%20dir")[0] == 200
        ok("byte ranges work; paths outside the share are refused")
        assert any(e["event"] == "download" and e["complete"] for e in events)
        assert any(e["event"] == "client" for e in events)
        server.stop()
        try:
            client.info()
            raise AssertionError("server still answering after stop")
        except lc.ClientError:
            pass
        ok("server reports activity and stops cleanly")

        # --- several files and folders at once --------------------------------
        source = os.path.join(work, "source")
        multi = [photos, os.path.join(source, "single file.pdf"), os.path.join(source, "other", "Photos")]
        server = ls.start_server(multi, port=0, pin="4821", host="127.0.0.1")
        base = f"127.0.0.1:{server.server_port}"
        for pin, expected in (("", "needs a PIN"), ("0000", "Wrong PIN")):
            try:
                lc.Client(base, pin).listdir("")
                raise AssertionError("listing allowed without the right PIN")
            except lc.ClientError as error:
                assert expected in str(error), error
        assert fetch(f"http://{base}/files/single%20file.pdf")[0] == 401
        client = lc.Client(base, "4821")
        top = {e["name"]: e for e in client.listdir("")}
        assert set(top) == {"Photos", "single file.pdf", "Photos (2)"}, set(top)
        dest4 = os.path.join(work, "multi")
        done, _ = download(client, args.wget, dest4, [top["single file.pdf"], top["Photos (2)"]])
        assert done["saved"] == 2 and not done["failed"], done
        assert digest(os.path.join(dest4, "single file.pdf")) == digest(os.path.join(source, "single file.pdf"))
        assert os.path.exists(os.path.join(dest4, "Photos (2)", "second.txt"))
        ok("several files/folders share together; PIN is enforced and wget sends it")

        for _ in range(ls.MAX_PIN_FAILURES):
            fetch(f"http://{base}/", {"Authorization": "Basic " + base64.b64encode(b"x:1").decode()})
        assert fetch(f"http://{base}/")[0] == 429
        ok("repeated wrong PINs get locked out")
        server.stop()

        # --- one single file ---------------------------------------------------
        server = ls.start_server([os.path.join(source, "single file.pdf")], port=0, host="127.0.0.1")
        client = lc.Client(f"127.0.0.1:{server.server_port}")
        assert [e["name"] for e in client.listdir("")] == ["single file.pdf"]
        done, _ = download(client, args.wget, os.path.join(work, "one"), client.listdir(""))
        assert done["saved"] == 1
        taken = ls.start_server([photos], port=server.server_port, host="127.0.0.1")
        assert taken.server_port != server.server_port
        taken.stop()
        server.stop()
        ok("a single file can be shared; a busy port moves to the next one")

        # --- hostile or odd input ----------------------------------------------
        assert lc.safe_name("..") == "_" and lc.safe_name("../../x") == ".._.._x"
        assert lc.safe_name("CON.txt") == "_CON.txt" and lc.safe_name("console.txt") == "console.txt"
        assert lc.safe_name("a. ") == "a" and len(lc.safe_name("ص" * 300 + ".jpg").encode()) <= 200
        assert lc.normalize_address(" 192.168.1.5 ") == "http://192.168.1.5:8000"
        assert lc.normalize_address("http://10.0.0.2:9000/") == "http://10.0.0.2:9000"
        for bad in ("", "ftp://x", "a b:1", "1.2.3.4:99999"):
            try:
                lc.normalize_address(bad)
                raise AssertionError(f"accepted {bad!r}")
            except lc.ClientError:
                pass

        class Hostile(lc.Client):
            def tree(self, path=""):
                return {"dirs": ["d/../../.."], "files": [{"path": "d/../../evil", "size": 1, "mtime": 1}]}

        jobs, folders = lc.plan(Hostile("1.2.3.4"), [{"name": "..", "path": "d", "dir": True}])
        for pieces in [j.parts for j in jobs] + folders:
            assert all(p not in ("", ".", "..") and "/" not in p and "\\" not in p for p in pieces), pieces
        ok("hostile names from a server cannot escape the download folder")

        print(f"ALL {len(passed)} CHECKS PASSED")
        return 0
    finally:
        shutil.rmtree(work, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
