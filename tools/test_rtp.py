"""Unit checks for the RTP depacketizer: python3 tools/test_rtp.py"""
import struct
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
from rtp import Depacketizer

def rtp(seq, ts, payload, marker=False):
    return struct.pack(">BBHII", 0x80, (0x80 if marker else 0) | 96, seq, ts, 1) + payload

d = Depacketizer()
sps, pps, idr = b"\x67\x42\x00\x1f\xaa", b"\x68\xce\x3c\x80", b"\x65" + b"\x11" * 3000
stap = b"\x18" + struct.pack(">H", len(sps)) + sps + struct.pack(">H", len(pps)) + pps
out = d.push(rtp(1, 1000, stap))
frags = [idr[1:][i:i + 1000] for i in range(0, len(idr) - 1, 1000)]
for i, f in enumerate(frags):
    s, e = i == 0, i == len(frags) - 1
    out += d.push(rtp(2 + i, 1000, bytes([0x7C, (0x80 if s else 0) | (0x40 if e else 0) | 5]) + f, marker=e))
assert len(out) == 1, out
codec, au, key = out[0]
assert codec == "h264" and key
assert au == b"\0\0\0\1" + sps + b"\0\0\0\1" + pps + b"\0\0\0\1" + idr
# lost fragment -> partial NAL dropped, no crash
d.push(rtp(10, 2000, bytes([0x7C, 0x81]) + b"x" * 10))
units = d.push(rtp(12, 2000, bytes([0x7C, 0x41]) + b"y" * 10, marker=True))
assert units == [] or all(b"y" * 10 not in u[1] for u in units)
print("rtp depacketizer: OK")
