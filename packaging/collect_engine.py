#!/usr/bin/env python3
"""
Collect a self-contained AirPlay engine (UxPlay + the GStreamer pieces it needs)
into packaging/engine/, so PyInstaller can ship it inside ScreenLink.

    engine/
      bin/uxplay(.exe)  + (Windows) all DLLs it needs
      lib/              (macOS) dylibs, rewritten to @rpath
      lib/gstreamer-1.0/  selected plugins
      libexec/gstreamer-1.0/gst-plugin-scanner(.exe)

Run on the build machine (CI) after building UxPlay:
    Windows (MSYS2 UCRT64 shell): python packaging/collect_engine.py --uxplay build/uxplay.exe --prefix /ucrt64
    macOS (Homebrew):             python3 packaging/collect_engine.py --uxplay build/uxplay --prefix $(brew --prefix)
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Plugins UxPlay uses with -vrtp (video forwarded as RTP) plus audio playback.
COMMON_PLUGINS = [
    "coreelements", "app", "typefindfunctions", "playback",         # core / base
    "rtp", "rtpmanager", "udp",                                       # -vrtp forwarding
    "videoparsersbad", "videoconvertscale", "videoconvert", "videoscale", "autodetect",
    "audioconvert", "audioresample", "audioparsers", "volume", "audiorate",
    "libav",                                                           # avdec_aac (AAC-ELD), h264/h265 fallback
    # elements named in UxPlay's own pipelines (renderers/*.c)
    "level", "videofilter", "imagefreeze", "pango", "isomp4", "matroska",
]
WIN_PLUGINS = ["wasapi", "wasapi2", "directsound", "d3d11", "d3d12"]
MAC_PLUGINS = ["osxaudio", "applemedia", "osxvideo"]


def run(cmd):
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def plugin_file(plugdir: Path, name: str):
    for ext in (".dll", ".dylib", ".so"):
        p = plugdir / f"libgst{name}{ext}"
        if p.exists():
            return p
    return None


# ---------------------------------------------------------------- Windows ----
def win_deps(binary: Path, bindir: Path, seen: set):
    """DLLs from the MSYS2 bin dir that `binary` imports, recursively (objdump -p)."""
    found = []
    todo = [binary]
    while todo:
        f = todo.pop()
        out = run(["objdump", "-p", str(f)])
        for name in re.findall(r"DLL Name:\s*(\S+)", out):
            cand = bindir / name
            key = name.lower()
            if key in seen or not cand.exists():
                continue          # system DLL (kernel32, ucrtbase, ...) or already taken
            seen.add(key)
            found.append(cand)
            todo.append(cand)
    return found


def collect_windows(args, out: Path):
    prefix = Path(args.prefix)
    win_prefix = Path(run(["cygpath", "-w", str(prefix)]).strip())
    plugdir = win_prefix / "lib" / "gstreamer-1.0"
    (out / "bin").mkdir(parents=True)
    (out / "lib" / "gstreamer-1.0").mkdir(parents=True)
    (out / "libexec" / "gstreamer-1.0").mkdir(parents=True)

    files = [Path(args.uxplay)]
    scanner = win_prefix / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner.exe"
    shutil.copy2(args.uxplay, out / "bin")
    if scanner.exists():
        shutil.copy2(scanner, out / "libexec" / "gstreamer-1.0")
        files.append(scanner)
    for name in COMMON_PLUGINS + WIN_PLUGINS:
        p = plugin_file(plugdir, name)
        if p:
            shutil.copy2(p, out / "lib" / "gstreamer-1.0")
            files.append(p)
        else:
            print(f"  (plugin not available: {name})")
    seen = set()
    bindir = win_prefix / "bin"
    for f in files:
        for dll in win_deps(f, bindir, seen):
            shutil.copy2(dll, out / "bin")
    if not seen:
        sys.exit("no DLLs collected - objdump not working?")
    # the scanner looks for DLLs next to itself
    for dll in (out / "bin").glob("*.dll"):
        shutil.copy2(dll, out / "libexec" / "gstreamer-1.0")
    print(f"collected {len(seen)} DLLs")


# ------------------------------------------------------------------ macOS ----
SYSTEM = ("/usr/lib/", "/System/")


def mac_refs(binary: Path):
    out = run(["otool", "-L", str(binary)]).splitlines()[1:]
    return [l.strip().split(" (")[0] for l in out if l.strip()]


def resolve(ref: str, binary: Path, prefix: Path):
    if ref.startswith("@loader_path/"):
        return (binary.parent / ref[len("@loader_path/"):]).resolve()
    if ref.startswith("@rpath/"):
        for d in (prefix / "lib", binary.parent):
            cand = d / ref[len("@rpath/"):]
            if cand.exists():
                return cand.resolve()
        return None
    p = Path(ref)
    return p.resolve() if p.exists() else None


def collect_macos(args, out: Path):
    prefix = Path(args.prefix)
    plugdir = prefix / "lib" / "gstreamer-1.0"
    libdir = out / "lib"
    (out / "bin").mkdir(parents=True)
    (libdir / "gstreamer-1.0").mkdir(parents=True)
    (out / "libexec" / "gstreamer-1.0").mkdir(parents=True)

    roots = [(Path(args.uxplay), out / "bin" / "uxplay", "@executable_path/../lib")]
    scanner = prefix / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner"
    if not scanner.exists():
        hits = sorted((prefix / "Cellar" / "gstreamer").glob("*/libexec/gstreamer-1.0/gst-plugin-scanner"))
        scanner = hits[-1] if hits else scanner
    print("plugin scanner:", scanner, scanner.exists())
    if scanner.exists():
        roots.append((scanner, out / "libexec" / "gstreamer-1.0" / "gst-plugin-scanner",
                      "@executable_path/../../lib"))
    for name in COMMON_PLUGINS + MAC_PLUGINS:
        p = plugin_file(plugdir, name)
        if p:
            roots.append((p, libdir / "gstreamer-1.0" / p.name, "@loader_path/.."))
        else:
            print(f"  (plugin not available: {name})")

    copied: dict[str, Path] = {}
    todo = []
    for src, dst, rpath in roots:
        shutil.copy2(src.resolve(), dst)
        os.chmod(dst, 0o755)
        todo.append((src.resolve(), dst, rpath))

    while todo:
        src, dst, rpath = todo.pop()
        for ref in mac_refs(dst):
            if ref.startswith(SYSTEM):
                continue
            real = resolve(ref, src, prefix)
            if real is None:
                print(f"  warning: cannot resolve {ref} for {src.name}")
                continue
            name = real.name
            if name not in copied:
                target = libdir / name
                shutil.copy2(real, target)
                os.chmod(target, 0o755)
                copied[name] = target
                subprocess.run(["install_name_tool", "-id", f"@rpath/{name}", str(target)], check=True)
                todo.append((real, target, "@loader_path"))
            subprocess.run(["install_name_tool", "-change", ref, f"@rpath/{name}", str(dst)], check=True)
        subprocess.run(["install_name_tool", "-add_rpath", rpath, str(dst)], capture_output=True)

    for f in [p for p in out.rglob("*") if p.is_file()]:
        subprocess.run(["codesign", "--force", "--sign", "-", str(f)], capture_output=True)
    print(f"collected {len(copied)} dylibs")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--uxplay", required=True)
    ap.add_argument("--prefix", required=True, help="/ucrt64 (MSYS2) or brew --prefix")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "engine"))
    args = ap.parse_args()
    out = Path(args.out)
    if out.exists():
        shutil.rmtree(out)
    if sys.platform == "win32" or os.environ.get("MSYSTEM"):
        collect_windows(args, out)
    elif sys.platform == "darwin":
        collect_macos(args, out)
    else:
        sys.exit("Linux builds use the distro's uxplay + GStreamer; nothing to collect.")


if __name__ == "__main__":
    main()
