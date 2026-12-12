"""Checks for the audio path: python3 tools/test_audio.py"""
import random
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import audio  # noqa: E402
from audio import BYTES_PER_FRAME, BYTES_PER_MS, JitterBuffer, _retime, l16_payload  # noqa: E402

# RTP L16 big-endian -> native int16
pcm_be = struct.pack(">4h", 1, -2, 300, -400)
pkt = struct.pack(">BBHII", 0x80, 96, 1, 0, 1) + pcm_be
assert struct.unpack("=4h", l16_payload(pkt)) == (1, -2, 300, -400)

# retime keeps the requested length
chunk = bytes(range(256)) * 7            # 448 frames
for out in (440, 448, 456):
    assert len(_retime(chunk[:448 * 4], out)) == out * BYTES_PER_FRAME

ms10 = b"\1\0" * int(BYTES_PER_MS * 10 / 2)
jb = JitterBuffer()
assert jb.pull(400) == b"\0" * 400                 # not primed -> silence
for _ in range(4):
    jb.push(ms10)
assert jb.primed and abs(jb.level_ms - 40) < 1
assert jb.pull(400) != b"\0" * 400                  # plays once the cushion is there
for _ in range(60):                                  # burst of 600 ms
    jb.push(ms10)
assert jb.level_ms <= 40 + 200 + 1, jb.level_ms     # latency stays bounded
jb.extra_ms = 100                                    # user delays the audio by 100 ms
jb.clear()
for _ in range(14):
    jb.push(ms10)
assert jb.primed and jb.level_ms >= 140


def simulate(seconds, sender_rate, jitter_ms, spikes):
    """Phone sends 10 ms packets at its own clock with Wi‑Fi jitter; sound card pulls
    10 ms blocks at exactly 44.1 kHz. Returns (underruns, final target, final level)."""
    random.seed(1)
    jb = JitterBuffer()
    events = []
    t = 0.0
    last = 0.0
    while t < seconds:
        delay = random.random() * jitter_ms / 1000
        if spikes and random.random() < 0.004:
            delay += 0.12                            # a bad Wi‑Fi moment...
        last = max(last, t + delay)                  # ...holds up everything behind it
        events.append((last, "push"))
        t += 0.010 * 44100 / sender_rate
    tc = 0.0
    while tc < seconds:
        events.append((tc, "pull"))
        tc += 0.010
    events.sort()
    pkt = b"\1\0\1\0" * 441
    clock = [0.0]
    audio.time.monotonic = lambda: clock[0]
    for ts, kind in events:
        clock[0] = ts
        if kind == "push":
            jb.push(pkt)
        else:
            jb.pull(441 * 4)
    return jb.underruns, jb.target_ms, jb.level_ms


real_monotonic = audio.time.monotonic
# phone clock 0.5 % fast, light jitter: no stutter, delay stays near the minimum
u, target, level = simulate(120, 44100 * 1.005, 15, spikes=False)
assert u <= 1 and level < target + 30, (u, target, level)
# phone clock 0.5 % slow: the buffer must not run dry over and over
u, target, level = simulate(120, 44100 * 0.995, 15, spikes=False)
assert u <= 2, (u, target, level)
# busy Wi‑Fi with spikes: the cushion grows so stutters stop repeating
u, target, level = simulate(120, 44100, 30, spikes=True)
assert u <= 8 and target > 40, (u, target, level)
audio.time.monotonic = real_monotonic
print("audio path: OK")
