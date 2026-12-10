"""Runs the bundled UxPlay AirPlay engine (GPL-3.0) as a child process.

UxPlay does the AirPlay part (advertising, pairing, decryption) and forwards the
decrypted video as RTP to our own decoder on 127.0.0.1 (option -vrtp), so the
picture is drawn inside the ScreenLink window. Audio is played by UxPlay itself.
"""
from __future__ import annotations

import collections
import os
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

from netinfo import choose_ip, mdns_probe

RESOLUTIONS = {"720p": (1280, 720), "1080p": (1920, 1080), "1440p": (2560, 1440), "4k": (3840, 2160)}


def base_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parent.parent


def data_dir() -> Path:
    if sys.platform == "win32":
        d = Path(os.environ.get("APPDATA", Path.home())) / "ScreenLink"
    elif sys.platform == "darwin":
        d = Path.home() / "Library" / "Application Support" / "ScreenLink"
    else:
        d = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "screenlink"
    d.mkdir(parents=True, exist_ok=True)
    return d


def find_uxplay():
    """Bundled engine first (packaging/ puts it in <app>/engine), then PATH (dev)."""
    exe = "uxplay.exe" if sys.platform == "win32" else "uxplay"
    for cand in (base_dir() / "engine" / "bin" / exe, base_dir() / "engine" / exe):
        if cand.exists():
            return cand
    found = shutil.which("uxplay")
    return Path(found) if found else None


def engine_env(exe: Path):
    env = dict(os.environ)
    root = exe.parent.parent if exe.parent.name == "bin" else exe.parent
    plugins = root / "lib" / "gstreamer-1.0"
    if plugins.is_dir():
        # use only our bundled GStreamer, never a system one
        env["GST_PLUGIN_SYSTEM_PATH"] = str(plugins)
        env["GST_PLUGIN_PATH"] = str(plugins)
        env["GST_REGISTRY"] = str(data_dir() / "gst-registry.bin")
        for scanner in (root / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner",
                        root / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner.exe",
                        root / "bin" / "gst-plugin-scanner.exe"):
            if scanner.exists():
                env["GST_PLUGIN_SCANNER"] = str(scanner)
        if sys.platform == "win32":
            env["PATH"] = str(root / "bin") + os.pathsep + env.get("PATH", "")
    return env


def key_arg() -> str:
    """Path of the receiver identity file as given to uxplay. On Windows uxplay gets its
    arguments in the ANSI code page, so a profile folder with Thai (or other non-ASCII)
    letters becomes "????" and the key cannot be written. Then we pass a relative name;
    the engine is always started with data_dir() as its working folder."""
    full = str(data_dir() / "airplay-key.pem")
    return full if full.isascii() else "airplay-key.pem"


class AirPlayEngine:
    def __init__(self, rtp_port: int, audio_port: int, on_log=None):
        self.rtp_port = rtp_port
        self.audio_port = audio_port
        self.on_log = on_log or (lambda line: None)
        self.proc: subprocess.Popen | None = None
        self.settings: dict = {}
        self.exe = find_uxplay()
        self.log = collections.deque(maxlen=400)
        self.client_connected = False     # best-effort, from UxPlay's log lines
        self.last_error = ""
        self.crash_code = None            # set when the engine keeps crashing at start
        self.lan = None                   # (adapter name, IPv4) we announce on
        self.mdns_ok = None               # result of the Bonjour self-check
        self._started_at = 0.0
        self._quick_exits = 0
        self._want = False
        self._lock = threading.Lock()
        threading.Thread(target=self._watchdog, daemon=True).start()

    # -- control -------------------------------------------------------------------
    def available(self):
        return self.exe is not None

    def start(self, settings: dict):
        with self._lock:
            self.settings = dict(settings)
            self._want = True
            self.crash_code = None
            self._quick_exits = 0
            self._kill()
            self._spawn()

    def stop(self):
        with self._lock:
            self._want = False
            self._kill()

    def running(self):
        return self.proc is not None and self.proc.poll() is None

    # -- internals -------------------------------------------------------------
    def advertised_name(self):
        name = (self.settings.get("name") or "ScreenLink").strip()[:40] or "ScreenLink"
        if sys.platform == "win32":
            # uxplay.exe reads its arguments in the ANSI code page: non-ASCII turns into "?"
            name = "".join(c for c in name if c.isascii()).strip() or "ScreenLink"
        return name

    def args(self):
        s = self.settings
        w, h = RESOLUTIONS.get(s.get("resolution", "1080p"), (1920, 1080))
        fps = 30 if int(s.get("fps", 60)) == 30 else 60
        name = self.advertised_name()
        a = [str(self.exe),
             "-n", name, "-nh",
             # hand decrypted video to our in-app decoder instead of a GStreamer window
             "-vrtp", f"config-interval=1 ! udpsink host=127.0.0.1 port={self.rtp_port} sync=false",
             "-s", f"{w}x{h}@{fps}", "-fps", str(fps),
             # a new connection from the phone replaces a stale one immediately
             "-nohold",
             # notice a vanished phone after 5 s (default 15) so it can reconnect sooner
             "-reset", "5",
             # same identity every launch: the iPhone keeps recognising this receiver
             "-key", key_arg()]
        if s.get("codec") == "hevc" or h > 1080:
            a.append("-h265")
        # audio comes to us too (decoded PCM, sent the moment it is decoded) so the app
        # can play it in step with the picture instead of UxPlay's own delayed output
        a += ["-artp", f"pt=96 ! udpsink host=127.0.0.1 port={self.audio_port} sync=false"]
        if s.get("pin"):
            a += ["-pin", str(s["pin"])]
        return a

    def _spawn(self):
        if not self.exe:
            self.last_error = "engine-missing"
            return
        flags = 0
        if sys.platform == "win32":
            flags = subprocess.CREATE_NO_WINDOW
        env = engine_env(self.exe)
        try:
            self.lan = choose_ip(self.settings.get("network"))
        except Exception:
            self.lan = None
        if self.lan:
            # tell the engine which adapter to announce itself on: its own guess takes
            # the first adapter with a gateway, which may be a VPN or the wrong card
            env["SCREENLINK_MDNS_IPV4"] = self.lan[1]
        self.mdns_ok = None
        try:
            self.proc = subprocess.Popen(self.args(), stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                         stdin=subprocess.DEVNULL, env=env, cwd=str(data_dir()),
                                         creationflags=flags, bufsize=1, text=True,
                                         encoding="utf-8", errors="replace")
        except OSError as e:
            self.last_error = str(e)
            self.proc = None
            return
        self.last_error = ""
        self._started_at = time.monotonic()
        self._emit(f"AirPlay engine started: {' '.join(self.args()[1:])}")
        if self.lan:
            self._emit(f"network: {self.lan[0] or '?'} {self.lan[1]}")
        threading.Thread(target=self._reader, args=(self.proc,), daemon=True).start()
        threading.Thread(target=self._self_check, args=(self.proc,), daemon=True).start()

    def _self_check(self, p):
        """Confirm the engine really answers 'who offers AirPlay?' on the network."""
        time.sleep(3)
        for _ in range(2):
            if p is not self.proc or p.poll() is not None:
                return
            try:
                names = mdns_probe(self.lan[1] if self.lan else None)
            except Exception as e:
                self._emit(f"mDNS self-check error: {e}")
                return
            if p is not self.proc:
                return
            mine = self.advertised_name()
            self.mdns_ok = mine in names
            self._emit(f"mDNS self-check: {'OK' if self.mdns_ok else 'NO ANSWER'} "
                       f"(seen: {', '.join(names) or 'none'})")
            if self.mdns_ok:
                return
            time.sleep(5)

    def _kill(self):
        p, self.proc = self.proc, None
        self.client_connected = False
        if p and p.poll() is None:
            p.terminate()
            try:
                p.wait(3)
            except subprocess.TimeoutExpired:
                p.kill()

    def _emit(self, line):
        line = time.strftime("[%H:%M:%S] ") + line
        self.log.append(line)
        self.on_log(line)

    def _reader(self, p):
        for raw in p.stdout:
            line = raw.rstrip()
            if not line:
                continue
            low = line.lower()
            # UxPlay's wording varies between versions, so match loosely
            if "connection request" in low or "accepted" in low and "client" in low:
                self.client_connected = True
            if "connection closed" in low or "client disconnected" in low or "teardown" in low \
                    or "reset" in low and "client" in low:
                self.client_connected = False
            self._emit(line)

    def _watchdog(self):
        backoff = 1.0
        while True:
            time.sleep(1.0)
            with self._lock:
                if self._want and self.proc is not None and self.proc.poll() is not None:
                    code = self.proc.returncode
                    quick = time.monotonic() - self._started_at < 15
                    self._quick_exits = self._quick_exits + 1 if quick else 0
                    self._emit(f"AirPlay engine exited (code {code} = {explain_exit(code)})")
                    self.last_error = f"exit {code}"
                    if self._quick_exits >= 4:
                        # crashing on start every time: stop the loop and tell the user why
                        self.crash_code = code
                        self._want = False
                        self.proc = None
                        self._emit("AirPlay engine keeps crashing at start - stopped retrying")
                        continue
                    time.sleep(backoff)
                    backoff = min(backoff * 2, 10)
                    self._spawn()
                elif self.running():
                    backoff = 1.0


KNOWN_EXITS = {
    0xC000001D: "illegal CPU instruction (engine built for a newer CPU)",
    0xC0000135: "a required DLL is missing",
    0xC0000139: "a DLL entry point is missing (wrong DLL version)",
    0xC0000005: "access violation (crash)",
    0xC0000409: "stack buffer overrun (crash)",
}


def explain_exit(code):
    if code is None:
        return "?"
    u = code & 0xFFFFFFFF
    return KNOWN_EXITS.get(u, f"0x{u:08X}")
