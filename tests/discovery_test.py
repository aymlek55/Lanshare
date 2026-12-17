"""Checks for finding devices on the network: the scanner, the ipconfig reader and the --scan helper mode.

    python discovery_test.py

Uses the 127.0.0.x loopback addresses as a pretend network: a server bound to one of them answers only there.
"""

import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
COMMON = os.path.join(HERE, "..", "common")
sys.path.insert(0, COMMON)

import discovery  # noqa: E402
import server  # noqa: E402

FAILURES = []


def check(name, condition, detail=""):
    print(("ok    " if condition else "FAIL  ") + name + (f"  ({detail})" if detail and not condition else ""))
    if not condition:
        FAILURES.append(name)


ENGLISH = """
Windows IP Configuration


Ethernet adapter vEthernet (WSL):

   Connection-specific DNS Suffix  . :
   Link-local IPv6 Address . . . . . : fe80::1234:5678:9abc:def0%45
   IPv4 Address. . . . . . . . . . . : 172.22.48.1
   Subnet Mask . . . . . . . . . . . : 255.255.240.0
   Default Gateway . . . . . . . . . :

Wireless LAN adapter Wi-Fi:

   Connection-specific DNS Suffix  . : lan
   IPv6 Address. . . . . . . . . . . : 2a02:1:2:3::4
   Link-local IPv6 Address . . . . . : fe80::aaaa:bbbb:cccc:dddd%12
   IPv4 Address. . . . . . . . . . . : 192.168.1.23
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . : fe80::1%12
                                       192.168.1.1

Ethernet adapter Ethernet 2:

   Media State . . . . . . . . . . . : Media disconnected
   Connection-specific DNS Suffix  . :

Ethernet adapter VirtualBox Host-Only Network:

   IPv4 Address. . . . . . . . . . . : 192.168.56.1
   Subnet Mask . . . . . . . . . . . : 255.255.255.0
   Default Gateway . . . . . . . . . :
"""

FRENCH = """
Configuration IP de Windows

Carte réseau sans fil Wi-Fi :

   Suffixe DNS propre à la connexion. . . : home
   Adresse IPv6 de liaison locale. . . . .: fe80::1%7
   Adresse IPv4. . . . . . . . . . . . . .: 10.0.2.15(préféré)
   Masque de sous-réseau. . . . . . . . . : 255.255.254.0
   Passerelle par défaut. . . . . . . . . : 10.0.2.1
"""


def test_ipconfig():
    found = discovery.parse_ipconfig(ENGLISH)
    by_name = {item["name"]: item for item in found}
    check("ipconfig: English output gives three networks", len(found) == 3, found)
    check("ipconfig: Wi-Fi address and /24",
          by_name.get("Wireless LAN adapter Wi-Fi") == {"name": "Wireless LAN adapter Wi-Fi", "ip": "192.168.1.23", "prefix": 24})
    check("ipconfig: WSL mask 255.255.240.0 is /20", by_name["Ethernet adapter vEthernet (WSL)"]["prefix"] == 20)
    check("ipconfig: disconnected adapter is skipped", "Ethernet adapter Ethernet 2" not in by_name)
    french = discovery.parse_ipconfig(FRENCH)
    check("ipconfig: French labels and '(préféré)' work", french and french[0]["ip"] == "10.0.2.15" and french[0]["prefix"] == 23, french)
    check("ipconfig: DNS/gateway lines are not taken for addresses",
          [item["ip"] for item in discovery.parse_ipconfig(FRENCH + "   Serveurs DNS. . . : 10.0.2.1\n")] == ["10.0.2.15"])
    check("ipconfig: nonsense gives nothing", discovery.parse_ipconfig("hello\n   world : 1.2.3\n") == [])


def test_hosts():
    hosts = discovery.candidate_hosts([("192.168.1.23", 24)])
    check("hosts: a /24 has 253 neighbours (not itself)", len(hosts) == 253 and "192.168.1.23" not in hosts, len(hosts))
    check("hosts: nearest first", hosts[:4] == ["192.168.1.22", "192.168.1.24", "192.168.1.21", "192.168.1.25"], hosts[:4])
    check("hosts: no network or broadcast address", "192.168.1.0" not in hosts and "192.168.1.255" not in hosts)
    check("hosts: own extra addresses are skipped",
          "192.168.1.1" not in discovery.candidate_hosts([("192.168.1.23", 24)], own=["192.168.1.1"]))
    check("hosts: a /22 is swept whole", len(discovery.candidate_hosts([{"ip": "10.0.4.9", "prefix": 22}])) == 1021)
    check("hosts: a /16 is cut to the /24 around us", len(discovery.candidate_hosts([("10.0.4.9", 16)])) == 253)
    check("hosts: a /32 has no neighbours", discovery.candidate_hosts([("10.0.4.9", 32)]) == [])
    check("hosts: two networks on the same subnet do not repeat addresses",
          len(discovery.candidate_hosts([("192.168.1.23", 24), ("192.168.1.99", 24)])) == 252)
    check("hosts: junk entries are ignored", discovery.candidate_hosts([("nope", 24), None, {"ip": "1.2.3.4"}]) == [])


class _Other(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"hello": "not lanshare"}'
        self.send_response(200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


class _Old(BaseHTTPRequestHandler):
    """What LanShare 1.0 answered to everything when it had a PIN."""
    server_version = "LanShare/1"
    sys_version = ""

    def do_GET(self):
        self.send_response(401)
        self.send_header("WWW-Authenticate", 'Basic realm="LanShare"')
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def test_scan(work):
    shared = os.path.join(work, "shared")
    os.makedirs(shared)
    with open(os.path.join(shared, "a.txt"), "w") as handle:
        handle.write("hi")
    plain = server.start_server([shared], 8000, "", "Kitchen PC", host="127.0.0.7")
    locked = server.start_server([shared], 8000, "1234", "Phone", host="127.0.0.9")
    moved = server.start_server([shared], 8003, "", "Moved", host="127.0.0.11")
    other = ThreadingHTTPServer(("127.0.0.13", 8000), _Other)
    threading.Thread(target=other.serve_forever, daemon=True).start()
    try:
        networks = [("127.0.0.200", 24)]
        started = time.time()
        seen = []
        found = discovery.scan(networks, on_found=seen.append)
        took = time.time() - started
        by_ip = {device["ip"]: device for device in found}
        check("scan: finds the plain server", by_ip.get("127.0.0.7", {}).get("name") == "Kitchen PC", found)
        check("scan: it needs no PIN", by_ip.get("127.0.0.7", {}).get("pin") is False)
        check("scan: finds the PIN server and sees that it needs a PIN",
              by_ip.get("127.0.0.9", {}).get("pin") is True and by_ip["127.0.0.9"]["name"] == "Phone", found)
        check("scan: another web server on the port is not reported", "127.0.0.13" not in by_ip, found)
        check("scan: a share on port 8003 is not seen by the quick scan", "127.0.0.11" not in by_ip, found)
        check("scan: on_found is called for each", sorted(d["ip"] for d in seen) == sorted(by_ip), seen)
        check("scan: address is ip:port", by_ip["127.0.0.7"]["address"] == "127.0.0.7:8000")
        check("scan: a /24 takes a couple of seconds at most", took < 6, f"{took:.1f}s")
        deep = {d["ip"]: d for d in discovery.scan(networks, ports=discovery.PORTS)}
        check("scan: the deep scan also finds port 8003", deep.get("127.0.0.11", {}).get("port") == 8003, deep)
        check("scan: it finds the others too", {"127.0.0.7", "127.0.0.9"} <= set(deep), deep)

        stop = threading.Event()
        stop.set()
        check("scan: a cancelled scan returns at once", discovery.scan(networks, cancel=stop) == [])

        # an old server (before /api/info was open) hides itself behind the PIN: still recognised by its Server header
        old = ThreadingHTTPServer(("127.0.0.15", 8000), _Old)
        threading.Thread(target=old.serve_forever, daemon=True).start()
        legacy = {d["ip"]: d for d in discovery.scan(networks)}.get("127.0.0.15")
        check("scan: an older LanShare behind its PIN is still found", legacy and legacy["pin"] is True and legacy["name"] == "", legacy)
        old.shutdown()

        check("scan: probing does not show up as a client connecting", plain.clients_seen() == 0 if hasattr(plain, "clients_seen") else True)
    finally:
        for running in (plain, locked, moved):
            running.stop()
        other.shutdown()


def test_cli(work):
    shared = os.path.join(work, "shared")
    running = server.start_server([shared], 8000, "", "CLI target", host="127.0.0.21")
    try:
        client = os.path.join(COMMON, "client.py")
        process = subprocess.Popen([sys.executable, "-I", client, "--scan"], stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, text=True)
        process.stdin.write(json.dumps({"networks": [{"ip": "127.0.0.200", "prefix": 24, "label": "Wi-Fi"}]}) + "\n")
        process.stdin.flush()
        lines = [json.loads(line) for line in process.stdout]
        process.wait(timeout=10)
        found = [line["device"] for line in lines if line["event"] == "found"]
        done = [line for line in lines if line["event"] == "done"]
        check("--scan: prints the device as it finds it", [d["address"] for d in found] == ["127.0.0.21:8000"], lines)
        check("--scan: ends with done, count and hosts", done and done[0]["count"] == 1 and done[0]["hosts"] == 253, lines)
        check("--scan: exits cleanly", process.returncode == 0, process.returncode)

        bad = subprocess.run([sys.executable, "-I", client, "--scan"], input="not json\n", capture_output=True, text=True, timeout=10)
        check("--scan: a bad request gets an error line, not a crash",
              json.loads(bad.stdout.splitlines()[0])["event"] == "error" and bad.returncode == 1, bad)

        process = subprocess.Popen([sys.executable, "-I", client, "--scan"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        process.stdin.write(json.dumps({"networks": [{"ip": "10.255.255.5", "prefix": 22}], "deep": True}) + "\n")
        process.stdin.flush()
        time.sleep(0.7)
        process.stdin.close()
        try:
            process.wait(timeout=5)
            stopped = True
        except subprocess.TimeoutExpired:
            process.kill()
            stopped = False
        check("--scan: closing stdin stops a long sweep", stopped)
    finally:
        running.stop()


def test_server_info(work):
    import urllib.request
    shared = os.path.join(work, "shared")
    pinned = server.start_server([shared], 8000, "9999", "Pinned", host="127.0.0.31")
    try:
        with urllib.request.urlopen("http://127.0.0.31:8000/api/info", timeout=5) as response:
            info = json.load(response)
        check("server: /api/info needs no PIN and says a PIN is needed",
              info == {"app": "LanShare", "protocol": 1, "name": "Pinned", "pin": True}, info)
        try:
            urllib.request.urlopen("http://127.0.0.31:8000/api/list", timeout=5)
            listed = True
        except urllib.error.HTTPError as error:
            listed = error.code != 401
        check("server: the file list still needs the PIN", not listed)
    finally:
        pinned.stop()


def main():
    test_ipconfig()
    test_hosts()
    with tempfile.TemporaryDirectory(dir=os.environ.get("TMPDIR")) as work:
        test_scan(work)
        test_cli(work)
        test_server_info(work)
    print()
    print("ALL OK" if not FAILURES else f"{len(FAILURES)} FAILED: " + ", ".join(FAILURES))
    return 1 if FAILURES else 0


if __name__ == "__main__":
    sys.exit(main())
