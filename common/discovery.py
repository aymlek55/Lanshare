"""Finding LanShare devices on the local network, and this device's own network addresses.

A sharing device is found the plain way: try the LanShare ports on every address of the networks this device
is on and ask whoever answers who they are. Standard library only; the Windows app and the Android helper
both use it.
"""

from __future__ import annotations

import collections
import ipaddress
import json
import os
import re
import socket
import subprocess
import threading
import time

DEFAULT_PORT = 8000
PORTS = tuple(range(DEFAULT_PORT, DEFAULT_PORT + 10))  # a share moves to the next free port, nine at most
CONNECT_TIMEOUT = 0.5   # a device on the same Wi-Fi answers in a few milliseconds; silence means nobody is there
ASK_TIMEOUT = 2.0       # how long a device that did accept the connection gets to say who it is
WORKERS = 96
MIN_PREFIX = 22         # bigger networks are not swept whole; only the /24 around this device is

_QUAD = re.compile(r"(?<![\d.])(\d{1,3}(?:\.\d{1,3}){3})(?![\d.])")
_VIRTUAL = re.compile(
    r"vethernet|virtualbox|vmware|vmnet|hyper-v|wsl|docker|vpn|wireguard|tap-windows|openvpn|tailscale|zerotier|"
    r"hamachi|loopback|bluetooth|npcap|teredo|isatap|6to4|host-only|pseudo", re.IGNORECASE)


# ---- this device's networks ---------------------------------------------------------------------------

def _is_mask(text):
    try:
        value = int(ipaddress.IPv4Address(text))
    except ValueError:
        return False
    inverse = ~value & 0xFFFFFFFF
    return value != 0 and inverse & (inverse + 1) == 0


def parse_ipconfig(text):
    """[{name, ip, prefix}] from the output of `ipconfig`, in whatever language Windows speaks.

    The labels are translated, but an adapter's heading is the only line that starts at the left edge,
    and an IPv4 address line is always followed directly by its subnet mask line.
    """
    found, name, previous = [], "", None
    for raw in text.splitlines():
        if not raw.strip():
            continue
        if not raw[0].isspace():
            name, previous = raw.strip().rstrip(":").strip(), None
            continue
        quads = _QUAD.findall(raw)
        if not quads:
            previous = None
            continue
        quad = quads[-1]
        if _is_mask(quad) and previous and not _is_mask(previous):
            prefix = bin(int(ipaddress.IPv4Address(quad))).count("1")
            found.append({"name": name, "ip": previous, "prefix": prefix})
            previous = None
        else:
            previous = quad
    return found


def _decode(data):
    for codec in ("mbcs", "utf-8"):
        try:
            return data.decode(codec)
        except (LookupError, UnicodeError):
            continue
    return data.decode("latin-1")


def _ipconfig():
    if os.name != "nt":
        return []
    program = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "ipconfig.exe")
    try:
        done = subprocess.run([program], capture_output=True, timeout=8,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_ipconfig(_decode(done.stdout))


def _route_address():
    """The address this device uses to reach the outside world, which is its main network connection."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))  # sends nothing; only asks which network would be used
            return probe.getsockname()[0]
    except OSError:
        return None


def _host_addresses():
    try:
        return socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        return []


_cache = {"when": 0.0, "value": []}


def local_networks(fresh=False):
    """[{ip, prefix, name, virtual}] for this computer's IPv4 networks, the best one for sharing first.

    Real network cards come before virtual ones (WSL, VirtualBox, VPNs, ...), and among those the one that
    reaches the router comes first. Windows has no simple standard-library way to read the network mask, so it
    comes from `ipconfig`; anywhere else a /24 is assumed.
    """
    if not fresh and time.monotonic() - _cache["when"] < 15 and _cache["value"]:
        return [dict(item) for item in _cache["value"]]
    preferred = _route_address()
    found = _ipconfig()
    known = {item["ip"] for item in found}
    for ip in ([preferred] if preferred else []) + _host_addresses():
        if ip not in known:
            known.add(ip)
            found.append({"name": "", "ip": ip, "prefix": 24})
    usable = []
    for index, item in enumerate(found):
        ip = item["ip"]
        if ip.startswith(("127.", "169.254.", "0.")) or ip == "255.255.255.255":
            continue
        item = dict(item, virtual=bool(_VIRTUAL.search(item["name"])))
        usable.append((item["virtual"], ip != preferred, index, item))
    usable.sort(key=lambda row: row[:3])
    value = [row[3] for row in usable]
    _cache.update(when=time.monotonic(), value=value)
    return [dict(item) for item in value]


def scan_networks():
    """The networks worth sweeping for devices: real ones, or all of them when that leaves nothing."""
    every = local_networks()
    return [item for item in every if not item["virtual"]] or every


# ---- looking for LanShare ------------------------------------------------------------------------------

def candidate_hosts(networks, own=()):
    """Every address worth trying, nearest to this device first, never this device itself.

    `networks` holds (ip, prefix) pairs or {"ip", "prefix"} dictionaries.
    """
    skip, parsed = {str(address) for address in own}, []
    for item in networks:
        try:
            ip, prefix = (item["ip"], item["prefix"]) if isinstance(item, dict) else item
            parsed.append((ipaddress.IPv4Address(ip), int(prefix)))
        except (KeyError, ValueError, TypeError):
            continue
    skip.update(str(me) for me, _ in parsed)
    hosts, seen = [], set()
    for me, prefix in parsed:
        if prefix < MIN_PREFIX:
            prefix = 24
        if prefix > 30:
            continue
        network = ipaddress.ip_network((str(me), prefix), strict=False)
        for host in sorted(network.hosts(), key=lambda candidate: abs(int(candidate) - int(me))):
            text = str(host)
            if text not in skip and text not in seen:
                seen.add(text)
                hosts.append(text)
    return hosts


def probe(ip, port, timeout=CONNECT_TIMEOUT):
    """The LanShare device listening at ip:port as {address, ip, port, name, pin}, or None."""
    try:
        sock = socket.create_connection((ip, port), timeout=timeout)
    except OSError:
        return None
    try:
        sock.settimeout(ASK_TIMEOUT)
        sock.sendall(b"GET /api/info HTTP/1.0\r\nHost: lanshare\r\nConnection: close\r\n\r\n")
        data = b""
        while len(data) < 8192:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
    except OSError:
        pass
    finally:
        sock.close()
    head, _, body = data.partition(b"\r\n\r\n")
    lines = head.decode("latin-1").split("\r\n")
    try:
        status = int(lines[0].split()[1])
    except (IndexError, ValueError):
        return None
    server = next((line.partition(":")[2].strip() for line in lines[1:] if line.lower().startswith("server:")), "")
    device = {"address": f"{ip}:{port}", "ip": ip, "port": port, "name": "", "pin": False}
    if status == 200:
        try:
            info = json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            return None
        if not isinstance(info, dict) or info.get("app") != "LanShare":
            return None
        device["name"] = re.sub(r"[\x00-\x1f]", "", str(info.get("name", "")))[:64].strip()
        device["pin"] = bool(info.get("pin"))
        return device
    if status == 401 and server.startswith("LanShare/"):  # an older LanShare that hides everything behind its PIN
        device["pin"] = True
        return device
    return None


def scan(networks, ports=(DEFAULT_PORT,), cancel=None, on_found=None, own=(), timeout=CONNECT_TIMEOUT,
         workers=WORKERS):
    """Look for LanShare devices on `networks`; returns them all, and calls `on_found` as each one turns up.

    Ports are swept one after the other across every address, so the usual port finishes first.
    `cancel` is a threading.Event that stops the sweep early. `on_found` runs on a worker thread.
    """
    cancel = cancel or threading.Event()
    hosts = candidate_hosts(networks, own)
    tasks = collections.deque((ip, port) for port in ports for ip in hosts)
    found, lock = [], threading.Lock()

    def work():
        while not cancel.is_set():
            with lock:
                if not tasks:
                    return
                ip, port = tasks.popleft()
            device = probe(ip, port, timeout)
            if device:
                with lock:
                    found.append(device)
                if on_found:
                    on_found(device)

    threads = [threading.Thread(target=work, daemon=True) for _ in range(min(workers, len(tasks)))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    return sorted(found, key=lambda device: (device["ip"], device["port"]))
