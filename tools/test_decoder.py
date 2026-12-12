"""Regression test for the "picture freezes until I rotate the phone" bug:
QT_QPA_PLATFORM=offscreen python3 tools/test_decoder.py

iOS sends one keyframe when mirroring starts and then only frames that depend on the
previous one. The old decoder threw frames away whenever it fell behind for ~0.1 s
and then waited for a keyframe that never came. Here a stream like that is fed in at
60 fps while the decoder is made to hang for a moment; the picture must keep moving.
"""
import sys
from pathlib import Path
import threading
import time
from fractions import Fraction

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import av  # noqa: E402
from PySide6.QtCore import QCoreApplication  # noqa: E402

import video  # noqa: E402


def make_stream(seconds=4, w=640, h=360):
    """H.264 with a single keyframe at the start, like iOS screen mirroring."""
    enc = av.CodecContext.create("libx264", "w")
    enc.width, enc.height, enc.pix_fmt = w, h, "yuv420p"
    enc.time_base = Fraction(1, 60)
    enc.options = {"preset": "ultrafast", "tune": "zerolatency", "bf": "0",
                   "x264-params": "keyint=infinite:scenecut=0"}
    units = []
    for i in range(seconds * 60):
        fr = av.VideoFrame(w, h, "yuv420p")
        for pl in fr.planes:
            pl.update(bytes([(i * 3 + 40) & 0xFF]) * pl.buffer_size)
        fr.pts = i
        units += [(bytes(p), p.is_keyframe) for p in enc.encode(fr)]
    units += [(bytes(p), p.is_keyframe) for p in enc.encode(None)]
    return units


def run(units, stall_at, stall_s, pause_at=None, output="rgb"):
    calls = [0]

    class SlowCtx:
        def __init__(self, ctx):
            object.__setattr__(self, "_c", ctx)

        def __getattr__(self, k):
            return getattr(self._c, k)

        def __setattr__(self, k, v):
            setattr(self._c, k, v)

        def decode(self, pkt):
            calls[0] += 1
            if calls[0] == stall_at:
                time.sleep(stall_s)
            return self._c.decode(pkt)

    orig = video.Decoder._open

    def patched(self, codec):
        orig(self, codec)
        self.ctx = SlowCtx(self.ctx)

    video.Decoder._open = patched
    try:
        dec = video.Decoder()
        dec.configure(hw_mode="off", output=output)
        shown = []
        dec.frame_ready.connect(lambda *a: shown.append(time.monotonic()))

        def feed():
            for i, (u, k) in enumerate(units):
                if i == pause_at:
                    time.sleep(3)          # static screen: iOS sends nothing for a while
                dec.submit("h264", u, k)
                time.sleep(1 / 60)

        t0 = time.monotonic()
        threading.Thread(target=feed, daemon=True).start()
        total = len(units) / 60 + (3 if pause_at is not None else 0)
        end = t0 + total + 1.0
        while time.monotonic() < end:
            app.processEvents()
            time.sleep(0.002)
        run.restarts = dec.restarts
        return len([s for s in shown if s - t0 > total - 1.0])
    finally:
        video.Decoder._open = orig


app = QCoreApplication([])
units = make_stream()
assert units[0][1] and not any(k for _, k in units[1:]), "expected exactly one keyframe"
# hang 0.4 s right after the first keyframe (what happens on the first connection)
late = run(units, stall_at=2, stall_s=0.4)
assert late > 30, f"picture froze after a short decoder hang ({late} frames in the last second)"
# hang 0.4 s in the middle of a game
late = run(units, stall_at=120, stall_s=0.4)
assert late > 30, f"picture froze mid-stream ({late} frames in the last second)"
# a pause in the stream is normal and must not restart the decoder (that smears the picture)
late = run(units, stall_at=-1, stall_s=0, pause_at=100)
assert late > 30 and run.restarts == 0, (late, run.restarts)
# same with raw planes for the OpenGL widget
late = run(units, stall_at=2, stall_s=0.4, output="yuv")
assert late > 30, f"picture froze (OpenGL output) ({late} frames in the last second)"
print("decoder keeps the picture moving: OK")
