#!/usr/bin/env python3
"""CI smoke test: start the bundled AirPlay engine exactly like the app does,
let it run a few seconds, print its output, fail if it died or GStreamer is broken."""
import os, subprocess, sys, time
from pathlib import Path

root = Path(sys.argv[1])                      # .../engine
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from airplay import engine_env                # noqa: E402

exe = root / "bin" / ("uxplay.exe" if os.name == "nt" else "uxplay")
cmd = [str(exe), "-n", "SmokeTest", "-nh", "-vrtp",
       "config-interval=1 ! udpsink host=127.0.0.1 port=57650 sync=false",
       "-s", "1920x1080@60", "-fps", "60", "-nohold", "-reset", "5"]
p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=engine_env(exe), text=True,
                     encoding="utf-8", errors="replace")
time.sleep(8)
alive = p.poll() is None
p.terminate()
try:
    out = p.communicate(timeout=5)[0]
except subprocess.TimeoutExpired:
    p.kill(); out = p.communicate()[0]
print(out)
bad = [l for l in out.splitlines() if "no element" in l.lower() or "missing" in l.lower()
       or "could not" in l.lower() or "failed" in l.lower()]
print("engine alive after 8 s:", alive)
for l in bad:
    print("PROBLEM:", l)
sys.exit(0 if alive and not bad else 1)
