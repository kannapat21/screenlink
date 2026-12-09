#!/usr/bin/env python3
"""CI smoke test: start the bundled AirPlay engine with EXACTLY the arguments the
app uses (several settings combinations), let it run, print its output, and fail
if it exits or GStreamer reports problems."""
import os, subprocess, sys, tempfile, time
from pathlib import Path

root = Path(sys.argv[1]).resolve()                 # .../engine
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import airplay                                       # noqa: E402

# user profile folders with spaces / non-ASCII are common on Windows
tmp = Path(tempfile.mkdtemp(prefix="Screen Link ทดสอบ "))
airplay.data_dir = lambda: tmp

exe = root / "bin" / ("uxplay.exe" if os.name == "nt" else "uxplay")
cases = [
    {"name": "ScreenLink", "resolution": "1080p", "fps": 60, "codec": "h264", "audio": True},
    {"name": "Gun's PC", "resolution": "4k", "fps": 30, "codec": "hevc", "audio": True},
    {"name": "คอม Gun", "resolution": "720p", "fps": 60, "codec": "h264", "audio": False},
]
ok = True
for settings in cases:
    eng = airplay.AirPlayEngine.__new__(airplay.AirPlayEngine)
    eng.rtp_port, eng.audio_port, eng.exe, eng.settings = 57650, 57660, exe, settings
    cmd = eng.args()
    print("\n=== ", " ".join(cmd[1:]), flush=True)
    p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=airplay.engine_env(exe), cwd=str(tmp),
                         stdin=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    time.sleep(8)
    alive = p.poll() is None
    code = p.returncode
    p.terminate()
    try:
        out = p.communicate(timeout=5)[0]
    except subprocess.TimeoutExpired:
        p.kill(); out = p.communicate()[0]
    print(out)
    bad = [l for l in out.splitlines() if any(k in l.lower() for k in
           ("no element", "missing", "could not", "failed", "error", "invalid", "unknown option"))]
    print("engine alive after 8 s:", alive, "" if alive else f"(exit code {code})")
    for l in bad:
        print("PROBLEM:", l)
    ok = ok and alive and not bad
files = [f.name for f in tmp.iterdir()]
print("files written:", files)
if "airplay-key.pem" not in files:
    print("PROBLEM: identity key was not written"); ok = False
sys.exit(0 if ok else 1)
