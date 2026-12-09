"""Checks for the audio path: python3 tools/test_audio.py"""
import struct, sys
sys.path.insert(0, __file__.rsplit("/tools/", 1)[0] + "/app")
from audio import BYTES_PER_MS, JitterBuffer, l16_payload

# RTP L16 big-endian -> native int16
pcm_be = struct.pack(">4h", 1, -2, 300, -400)
pkt = struct.pack(">BBHII", 0x80, 96, 1, 0, 1) + pcm_be
assert struct.unpack("=4h", l16_payload(pkt)) == (1, -2, 300, -400)

jb = JitterBuffer()
jb.target_ms = 30
ms10 = b"\1\0" * int(BYTES_PER_MS * 10 / 2)
assert jb.pull(400) == b"\0" * 400                 # not primed -> silence
for _ in range(3):
    jb.push(ms10)
assert jb.primed and abs(jb.level_ms - 30) < 1
assert jb.pull(400) != b"\0" * 400                  # plays once 30 ms buffered
for _ in range(30):                                  # burst of 300 ms
    jb.push(ms10)
assert jb.level_ms <= 30 + 80 + 1, jb.level_ms      # latency stays bounded
jb.extra_ms = 100                                    # user delays the audio by 100 ms
jb.clear()
for _ in range(13):
    jb.push(ms10)
assert jb.primed and jb.level_ms >= 130
print("audio path: OK")
