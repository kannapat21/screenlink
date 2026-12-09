"""Low-latency playback of the iPhone's audio.

UxPlay forwards the decoded audio as RTP L16 (44.1 kHz stereo, big-endian) with
no waiting (udpsink sync=false), exactly like the video. Playing it here, next to
the video, lets ScreenLink line the two up: both arrive the moment the iPhone
sends them, and we know precisely how long our own audio path takes (jitter
buffer + sound-card latency), so the video can be held back by that same amount.
"""
from __future__ import annotations

import array
import socket
import sys
import threading
import time

RATE = 44100
CHANNELS = 2
BYTES_PER_FRAME = 4                       # int16 stereo
BYTES_PER_MS = RATE * BYTES_PER_FRAME / 1000


class JitterBuffer:
    """Byte FIFO with a target fill level. Keeps latency bounded: if the iPhone's
    clock runs a little fast or a burst arrives, the excess is skipped."""

    def __init__(self):
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.target_ms = 30.0              # cushion against Wi‑Fi/packet jitter
        self.extra_ms = 0.0                # deliberate audio delay (user offset)
        self.primed = False
        self.underruns = 0
        self.avg_ms = 0.0                  # smoothed fill level = real audio buffering delay

    @property
    def level_ms(self):
        return len(self.buf) / BYTES_PER_MS

    def push(self, pcm: bytes):
        with self.lock:
            self.buf += pcm
            want = self.target_ms + self.extra_ms
            limit = want + 80                  # never let more than ~80 ms pile up
            if self.level_ms > limit:
                drop = int((self.level_ms - want) * BYTES_PER_MS) // BYTES_PER_FRAME * BYTES_PER_FRAME
                del self.buf[:drop]
            if not self.primed and self.level_ms >= want:
                self.primed = True

    def pull(self, nbytes: int) -> bytes:
        with self.lock:
            if not self.primed or len(self.buf) < nbytes:
                if self.primed:
                    self.underruns += 1
                    self.primed = False        # refill the cushion before resuming
                return b"\x00" * nbytes
            # Keep the real delay at the target: if data has been sitting above it
            # for a while (sender bursts, clock drift), skip the surplus.
            want = self.target_ms + self.extra_ms
            self.avg_ms = 0.98 * self.avg_ms + 0.02 * self.level_ms
            if self.avg_ms > want + 12:
                surplus = int((self.avg_ms - want) * BYTES_PER_MS) // BYTES_PER_FRAME * BYTES_PER_FRAME
                surplus = min(surplus, max(0, len(self.buf) - nbytes))
                del self.buf[:surplus]
                self.avg_ms = self.level_ms
            out = bytes(self.buf[:nbytes])
            del self.buf[:nbytes]
            return out

    def clear(self):
        with self.lock:
            self.buf.clear()
            self.primed = False
            self.avg_ms = 0.0


def l16_payload(pkt: bytes):
    """RTP packet -> native-endian int16 PCM bytes (or None)."""
    if len(pkt) < 12 or pkt[0] >> 6 != 2:
        return None
    cc = pkt[0] & 0x0F
    off = 12 + 4 * cc
    if pkt[0] & 0x10:
        if len(pkt) < off + 4:
            return None
        off += 4 + 4 * int.from_bytes(pkt[off + 2:off + 4], "big")
    end = len(pkt) - (pkt[-1] if pkt[0] & 0x20 else 0)
    data = pkt[off:end]
    data = data[:len(data) - len(data) % BYTES_PER_FRAME]
    if not data:
        return None
    if sys.byteorder == "little":
        a = array.array("h")
        a.frombytes(data)
        a.byteswap()
        return a.tobytes()
    return bytes(data)


class AudioPlayer:
    def __init__(self, port: int):
        self.port = port
        self.jb = JitterBuffer()
        self.enabled = True
        self.stream = None
        self.output_latency_ms = 0.0
        self.last_packet = 0.0
        self.error = ""
        self._stop = threading.Event()
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        self.sock.bind(("127.0.0.1", port))
        self.sock.settimeout(0.5)
        threading.Thread(target=self._rx, daemon=True).start()

    # total delay of our audio path: what the video must wait for to stay in sync
    @property
    def path_latency_ms(self):
        # measured buffering (minus the deliberate extra delay) + sound-card latency
        buffered = self.jb.avg_ms if self.jb.avg_ms > 0 else self.jb.target_ms
        return max(0.0, buffered - self.jb.extra_ms) + self.output_latency_ms

    def set_extra_delay(self, ms: float):
        self.jb.extra_ms = max(0.0, ms)

    def _open_stream(self):
        try:
            import sounddevice as sd
            self.stream = sd.RawOutputStream(samplerate=RATE, channels=CHANNELS, dtype="int16",
                                             latency="low", callback=self._callback)
            self.stream.start()
            self.output_latency_ms = float(self.stream.latency) * 1000
            self.error = ""
        except Exception as e:                 # no sound device, driver error, ...
            self.stream = None
            self.error = str(e)

    def _close_stream(self):
        s, self.stream = self.stream, None
        if s:
            try:
                s.stop()
                s.close()
            except Exception:
                pass

    def _callback(self, outdata, frames, _time, _status):
        outdata[:] = self.jb.pull(frames * BYTES_PER_FRAME)

    def _rx(self):
        while not self._stop.is_set():
            try:
                pkt = self.sock.recv(65536)
            except socket.timeout:
                # stream idle for a while: release the sound card, start clean next time
                if self.stream and time.monotonic() - self.last_packet > 3:
                    self._close_stream()
                    self.jb.clear()
                continue
            except OSError:
                return
            self.last_packet = time.monotonic()
            if not self.enabled:
                continue
            pcm = l16_payload(pkt)
            if pcm is None:
                continue
            if self.stream is None:
                self._open_stream()
            self.jb.push(pcm)

    def stop(self):
        self._stop.set()
        self._close_stream()
        self.sock.close()
