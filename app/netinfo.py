"""Network helpers: pick the adapter the iPhone can reach, check that the AirPlay engine
really answers Bonjour (mDNS) queries, and open Windows Firewall for it."""
from __future__ import annotations

import ipaddress
import os
import socket
import struct
import subprocess
import sys
import time

try:
    import psutil
except Exception:          # the app still works, it just can't list adapter names
    psutil = None

# adapters the iPhone is almost never on (VPNs, virtual machines, game LAN tools …)
_AVOID = ("vpn", "virtual", "vethernet", "hyper-v", "wsl", "tap", "tun", "utun", "tailscale",
          "zerotier", "hamachi", "radmin", "wireguard", "vmware", "virtualbox", "vbox", "docker",
          "npcap", "loopback", "bluetooth", "awdl", "llw", "bridge", "nordlynx", "openvpn",
          "proton", "warp", "cloudflare", "softether", "anyconnect", "fortinet", "zscaler")
_LIKE = ("wi-fi", "wifi", "wlan", "wireless", "ethernet", "en0", "en1", "eth", "wlp", "enp")


def _default_route_ip() -> str | None:
    """Local address the OS would use to reach the internet (no packet is sent)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 53))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return None


def lan_candidates() -> list[tuple[str, str]]:
    """[(adapter name, IPv4)] best first."""
    found: list[tuple[int, str, str]] = []
    route = _default_route_ip()
    if psutil is not None:
        try:
            stats = psutil.net_if_stats()
            for name, addrs in psutil.net_if_addrs().items():
                st = stats.get(name)
                if st is not None and not st.isup:
                    continue
                for a in addrs:
                    if a.family != socket.AF_INET:
                        continue
                    found.append((_score(name, a.address, route), name, a.address))
        except Exception:
            found = []
    if not found and route:
        found.append((_score("", route, route), "", route))
    found = [f for f in found if f[0] > -100]
    found.sort(key=lambda f: -f[0])
    return [(n, ip) for _, n, ip in found]


def _score(name: str, ip: str, route: str | None) -> int:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return -1000
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
        return -1000
    low = name.lower()
    score = 0
    if addr.is_private:
        score += 40
    if ip.startswith(("192.168.", "10.", "172.")):
        score += 5
    if any(k in low for k in _AVOID):
        score -= 60
    if any(k in low for k in _LIKE):
        score += 20
    if ip == route:
        score += 15
    if addr in ipaddress.ip_network("100.64.0.0/10"):
        score -= 50            # carrier-grade NAT range: Tailscale and friends
    return score


def choose_ip(setting: str | None) -> tuple[str, str] | None:
    """The adapter to advertise on: the user's pick if it still exists, else the best."""
    cands = lan_candidates()
    if setting and setting != "auto":
        for n, ip in cands:
            if ip == setting:
                return n, ip
    return cands[0] if cands else None


# -- Bonjour self-check ----------------------------------------------------------------

def _qname(name: str) -> bytes:
    out = b""
    for part in name.rstrip(".").split("."):
        b = part.encode()
        out += bytes([len(b)]) + b
    return out + b"\0"


def _read_name(data: bytes, off: int) -> tuple[str, int]:
    labels, jumped, end = [], False, off
    for _ in range(64):
        n = data[off]
        if n == 0:
            off += 1
            break
        if n & 0xC0 == 0xC0:
            ptr = ((n & 0x3F) << 8) | data[off + 1]
            if not jumped:
                end = off + 2
            jumped, off = True, ptr
            continue
        labels.append(data[off + 1:off + 1 + n].decode("utf-8", "replace"))
        off += 1 + n
    return ".".join(labels), (end if jumped else off)


def mdns_probe(ip: str | None, timeout: float = 3.0) -> list[str]:
    """Ask the local network 'who offers AirPlay?' and return the receiver names that
    answered (e.g. ['ScreenLink']). Uses a legacy one-shot query from a random port so
    responders also answer us directly."""
    names: set[str] = set()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 255)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
        if ip:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(ip))
        s.bind(("", 0))
        s.settimeout(0.3)
        q = struct.pack(">HHHHHH", 0x1234, 0, 1, 0, 0, 0) + _qname("_airplay._tcp.local") + struct.pack(">HH", 12, 1)
        deadline = time.monotonic() + timeout
        last_send = 0.0
        while time.monotonic() < deadline:
            if time.monotonic() - last_send > 1.0:
                s.sendto(q, ("224.0.0.251", 5353))
                last_send = time.monotonic()
            try:
                data, _ = s.recvfrom(9000)
            except (socket.timeout, OSError):
                continue
            try:
                _, flags, qd, an, ns, ar = struct.unpack(">HHHHHH", data[:12])
                off = 12
                for _ in range(qd):
                    _, off = _read_name(data, off)
                    off += 4
                for _ in range(an + ns + ar):
                    rname, off = _read_name(data, off)
                    rtype, _, _, rdlen = struct.unpack(">HHIH", data[off:off + 10])
                    off += 10
                    if rtype == 12 and rname.lower() == "_airplay._tcp.local":
                        target, _ = _read_name(data, off)
                        names.add(target.split("._airplay")[0])
                    off += rdlen
            except Exception:
                continue
    finally:
        s.close()
    return sorted(names)


# -- Windows Firewall --------------------------------------------------------------------

def firewall_fix(engine_exe) -> bool:
    """Replace every firewall rule for the engine (including 'block' rules Windows makes
    when someone pressed Cancel) with one allow rule for ALL network types. Windows
    marks most home Wi‑Fi as 'Public', where a private-only rule does nothing.
    Shows one UAC prompt. Returns True if the prompt was shown."""
    if sys.platform != "win32" or not engine_exe:
        return False
    import ctypes
    exe = str(engine_exe)
    cmd = (f'/c netsh advfirewall firewall delete rule name=all program="{exe}" & '
           f'netsh advfirewall firewall delete rule name="ScreenLink AirPlay" & '
           f'netsh advfirewall firewall add rule name="ScreenLink AirPlay" dir=in action=allow '
           f'program="{exe}" profile=any enable=yes')
    r = ctypes.windll.shell32.ShellExecuteW(None, "runas", os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe"), cmd, None, 0)
    return int(r) > 32


def windows_network_public() -> bool | None:
    """True if Windows treats the current network as Public (best effort)."""
    if sys.platform != "win32":
        return None
    try:
        out = subprocess.run(
            ["powershell", "-NoProfile", "-Command",
             "(Get-NetConnectionProfile | Select-Object -ExpandProperty NetworkCategory) -join ','"],
            capture_output=True, text=True, timeout=8,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
        return "Public" in out
    except Exception:
        return None
