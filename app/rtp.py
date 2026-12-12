"""Receive RTP H.264 / H.265 (as forwarded by UxPlay's -vrtp option) and
rebuild Annex-B access units for the decoder.

No jitter buffer on purpose: packets come from localhost, so every access unit
is handed to the decoder the moment its last packet arrives (lowest latency).
"""
from __future__ import annotations

import socket
import struct
import threading
import time

START = b"\x00\x00\x00\x01"

H264_IDR = 5
H264_SPS = 7
H265_IRAP = range(16, 22)
H265_VPS = 32


def _h264_types(nal):
    return nal[0] & 0x1F


def _h265_type(nal):
    return (nal[0] >> 1) & 0x3F


class Depacketizer:
    """RFC 6184 (H.264) and RFC 7798 (H.265) depacketizer, single session."""

    def __init__(self):
        self.lost = 0
        self.reset()

    def reset(self):
        self.codec = None         # "h264" / "hevc", detected from the stream
        self.ts = None
        self.nals: list[bytes] = []
        self.fu = bytearray()
        self.fu_ok = False
        self.have_config = False  # SPS (+VPS) seen, decoder can start
        self.last_seq = None
        self.prev_codec = None

    def soft_reset(self):
        """After a pause in the stream: forget partial data and re-detect the codec,
        but keep decoding without waiting for new parameter sets if it is unchanged."""
        self.prev_codec, self.codec = self.codec, None
        self.ts = None
        self.nals = []
        self.fu = bytearray()
        self.fu_ok = False
        self.last_seq = None

    # -- codec detection -------------------------------------------------------
    def _detect(self, payload):
        b0 = payload[0]
        if len(payload) >= 2 and b0 & 0x81 == 0 and _h265_type(payload) in (32, 33, 34, 48, 49) \
                and payload[1] & 0xF8 == 0 and payload[1] & 0x07 != 0:
            # H.265 NAL header: F=0, type, layer id 0, tid >= 1
            return "hevc"
        if b0 & 0x80 == 0 and _h264_types(payload) in (1, 5, 6, 7, 8, 24, 28):
            return "h264"
        return None

    # -- packets -----------------------------------------------------------------
    def push(self, pkt: bytes):
        """Feed one RTP packet. Returns a list of (codec, annexb, keyframe) units."""
        if len(pkt) < 12 or pkt[0] >> 6 != 2:
            return []
        cc = pkt[0] & 0x0F
        has_ext = pkt[0] & 0x10
        padding = pkt[0] & 0x20
        marker = pkt[1] & 0x80
        seq, ts = struct.unpack(">HI", pkt[2:8])
        off = 12 + 4 * cc
        if has_ext:
            if len(pkt) < off + 4:
                return []
            ext_len = struct.unpack(">H", pkt[off + 2:off + 4])[0]
            off += 4 + 4 * ext_len
        end = len(pkt) - (pkt[-1] if padding else 0)
        payload = pkt[off:end]
        if not payload:
            return []

        out = []
        if self.last_seq is not None and seq != (self.last_seq + 1) & 0xFFFF:
            self.fu_ok = False          # lost a fragment: drop the partial NAL
            gap = (seq - self.last_seq - 1) & 0xFFFF
            if gap < 1000:
                self.lost += gap
        self.last_seq = seq

        if self.ts is not None and ts != self.ts and self.nals:
            out += self._flush()
        self.ts = ts

        if self.codec is None:
            # after a pause the stream simply continues: if this packet alone doesn't
            # say which codec it is, it is still the one we were decoding
            self.codec = self._detect(payload) or self.prev_codec
            if self.codec is None:
                return out
            if self.codec != self.prev_codec:
                self.have_config = False
        if self.codec == "h264":
            self._h264(payload)
        else:
            self._h265(payload)

        if marker and self.nals:
            out += self._flush()
        return out

    def _h264(self, p):
        t = p[0] & 0x1F
        if 1 <= t <= 23:
            self.nals.append(bytes(p))
        elif t == 24:  # STAP-A
            i = 1
            while i + 2 <= len(p):
                n = struct.unpack(">H", p[i:i + 2])[0]
                i += 2
                if n and i + n <= len(p):
                    self.nals.append(bytes(p[i:i + n]))
                i += n
        elif t == 28 and len(p) > 2:  # FU-A
            fu = p[1]
            if fu & 0x80:
                self.fu = bytearray([(p[0] & 0xE0) | (fu & 0x1F)])
                self.fu_ok = True
            if self.fu_ok:
                self.fu += p[2:]
                if fu & 0x40:
                    self.nals.append(bytes(self.fu))
                    self.fu_ok = False

    def _h265(self, p):
        if len(p) < 3:
            return
        t = _h265_type(p)
        if t < 48:
            self.nals.append(bytes(p))
        elif t == 48:  # aggregation packet
            i = 2
            while i + 2 <= len(p):
                n = struct.unpack(">H", p[i:i + 2])[0]
                i += 2
                if n and i + n <= len(p):
                    self.nals.append(bytes(p[i:i + n]))
                i += n
        elif t == 49 and len(p) > 3:  # fragmentation unit
            fu = p[2]
            if fu & 0x80:
                self.fu = bytearray([(p[0] & 0x81) | ((fu & 0x3F) << 1), p[1]])
                self.fu_ok = True
            if self.fu_ok:
                self.fu += p[3:]
                if fu & 0x40:
                    self.nals.append(bytes(self.fu))
                    self.fu_ok = False

    def _flush(self):
        nals, self.nals = self.nals, []
        if self.codec == "h264":
            types = [_h264_types(n) for n in nals]
            key = H264_IDR in types
            if H264_SPS in types:
                self.have_config = True
        else:
            types = [_h265_type(n) for n in nals]
            key = any(t in H265_IRAP for t in types)
            if H265_VPS in types or 33 in types:
                self.have_config = True
        if not self.have_config:
            return []           # can't decode anything before the parameter sets
        return [(self.codec, b"".join(START + n for n in nals), key)]


def set_rcvbuf(sock, size):
    """Big receive buffer so a burst (a keyframe is hundreds of packets) is never lost while
    Python is busy elsewhere. macOS refuses sizes above its limit, so step down."""
    while size >= 256 * 1024:
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, size)
            return size
        except OSError:
            size //= 2
    return 0


class RtpReceiver:
    """UDP listener on localhost. Calls on_unit(codec, annexb, key) from its thread."""

    def __init__(self, port, on_unit):
        self.port = port
        self.on_unit = on_unit
        self.depack = Depacketizer()
        self.last_packet = 0.0
        self.packets = 0
        self._stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        set_rcvbuf(self.sock, 8 * 1024 * 1024)
        self.sock.bind(("127.0.0.1", port))
        self.sock.settimeout(0.5)
        self.thread = threading.Thread(target=self._run, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self._stop.set()
        self.thread.join(2)
        self.sock.close()

    def _run(self):
        while not self._stop.is_set():
            try:
                pkt = self.sock.recv(65536)
            except socket.timeout:
                continue
            except OSError:
                return
            now = time.monotonic()
            if now - self.last_packet > 1.5:
                # new mirroring session (or resumed after a gap)
                self.depack.soft_reset()
            self.last_packet = now
            self.packets += 1
            for unit in self.depack.push(pkt):
                self.on_unit(*unit)
