# PyInstaller spec: builds the ScreenLink desktop app.
#   pyinstaller packaging/screenlink.spec --noconfirm
# Output: dist/ScreenLink/ (Windows/Linux folder app) or dist/ScreenLink.app (macOS)
import sys
from pathlib import Path

ROOT = Path(SPECPATH).parent
ENGINE = ROOT / "packaging" / "engine"

datas = [(str(ROOT / "app" / "icon.png"), "app"), (str(ROOT / "LICENSE"), ".")]
binaries = []
if ENGINE.is_dir():
    # ship UxPlay + GStreamer untouched (already relocatable), keep folder layout
    for f in ENGINE.rglob("*"):
        if f.is_file():
            datas.append((str(f), str(Path("engine") / f.parent.relative_to(ENGINE))))
else:
    print("WARNING: packaging/engine missing - app will look for uxplay on PATH")

icon = None
if sys.platform == "win32" and (ROOT / "packaging" / "icon.ico").exists():
    icon = str(ROOT / "packaging" / "icon.ico")
elif sys.platform == "darwin" and (ROOT / "packaging" / "icon.icns").exists():
    icon = str(ROOT / "packaging" / "icon.icns")

a = Analysis(
    [str(ROOT / "app" / "main.py")],
    pathex=[str(ROOT / "app")],
    binaries=binaries,
    datas=datas,
    hiddenimports=["av", "av.codec.context", "sounddevice", "_cffi_backend", "psutil", "netinfo"],
    excludes=["tkinter", "numpy", "PySide6.QtWebEngineCore", "PySide6.QtQml", "PySide6.QtQuick",
              "PySide6.Qt3DCore", "PySide6.QtMultimedia", "PySide6.QtPdf"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="ScreenLink",
    console=False,
    icon=icon,
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="ScreenLink", upx=False)

if sys.platform == "darwin":
    app = BUNDLE(
        coll,
        name="ScreenLink.app",
        icon=icon,
        bundle_identifier="app.screenlink.receiver",
        info_plist={
            "CFBundleDisplayName": "ScreenLink",
            "CFBundleShortVersionString": "2.2.0",
            "NSHighResolutionCapable": True,
            "NSLocalNetworkUsageDescription": "ScreenLink receives AirPlay screen mirroring from your iPhone.",
            "NSMicrophoneUsageDescription": "Not used. ScreenLink only plays audio.",
            "NSBonjourServices": ["_airplay._tcp", "_raop._tcp"],
            "LSMinimumSystemVersion": "12.0",
        },
    )
