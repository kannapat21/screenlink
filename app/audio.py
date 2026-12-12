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


def _fade(pcm: bytes, fade_in: bool, frames: int = 96) -> bytes:
    """Short linear fade at the start (in) or end (out) of a chunk: no click when the
    sound stops for an underrun or starts again."""
    a = array.array("h")
    a.frombytes(pcm)
    n = min(frames, len(a) // CHANNELS)
    if not n:
        return pcm
    total = len(a) // CHANNELS
    for i in range(n):
        g = (i + 1) / (n + 1)
        idx = i if fade_in else total - 1 - i
        for c in range(CHANNELS):
            a[idx * CHANNELS + c] = int(a[idx * CHANNELS + c] * g)
    return a.tobytes()


def _retime(pcm: bytes, out_frames: int) -> bytes:
    """Squeeze or stretch a chunk by a few frames, spread evenly (about 1 %: inaudible).
    Used to follow the iPhone's clock instead of cutting out whole pieces of sound."""
    n = len(pcm) // BYTES_PER_FRAME
    if n == out_frames or n == 0:
        return pcm
    F = BYTES_PER_FRAME
    if out_frames < n:                         # drop frames
        k = n - out_frames
        step = n / k
        parts, prev = [], 0
        for i in range(k):
            cut = min(n - 1, int((i + 0.5) * step))
            parts.append(pcm[prev * F:cut * F])
            prev = cut + 1
        parts.append(pcm[prev * F:])
        return b"".join(parts)
    k = out_frames - n                         # repeat frames
    step = n / k
    parts, prev = [], 0
    for i in range(k):
        at = min(n - 1, int((i + 0.5) * step))
        parts.append(pcm[prev * F:(at + 1) * F])
        parts.append(pcm[at * F:(at + 1) * F])
        prev = at + 1
    parts.append(pcm[prev * F:])
    return b"".join(parts)


class JitterBuffer:
    """Byte FIFO with an adaptive target fill level.

    * Starts with a small cushion (lowest delay). Every time Wi‑Fi hiccups badly enough
      to empty it, the cushion grows a little; after a long calm stretch it shrinks
      again. So a good network stays snappy and a busy one stops stuttering.
    * Clock drift / bursts are absorbed by playing ~1 % faster or slower instead of
      cutting chunks out of the sound (which was audible as crackles)."""

    MIN_TARGET = 40.0
    MAX_TARGET = 160.0
    STEP_UP = 20.0
    RELAX_AFTER_S = 20.0
    STEP_DOWN = 5.0

    def __init__(self):
        self.buf = bytearray()
        self.lock = threading.Lock()
        self.target_ms = self.MIN_TARGET   # cushion against Wi‑Fi/packet jitter
        self.extra_ms = 0.0                # deliberate audio delay (user offset)
        self.primed = False
        self.underruns = 0
        self.avg_ms = 0.0                  # smoothed fill level = real audio buffering delay
        self._calm_since = time.monotonic()
        self._fade_in = False

    @property
    def level_ms(self):
        return len(self.buf) / BYTES_PER_MS

    @property
    def want_ms(self):
        return self.target_ms + self.extra_ms

    def push(self, pcm: bytes):
        with self.lock:
            self.buf += pcm
            want = self.want_ms
            if self.level_ms > want + 200:
                # a big pile-up (e.g. after the PC stalled): jump back to the target once
                drop = int((self.level_ms - want) * BYTES_PER_MS) // BYTES_PER_FRAME * BYTES_PER_FRAME
                del self.buf[:drop]
                self.avg_ms = self.level_ms
                self._fade_in = True
            if not self.primed and self.level_ms >= want:
                self.primed = True
                self._fade_in = True
                self.avg_ms = self.level_ms

    def pull(self, nbytes: int) -> bytes:
        with self.lock:
            now = time.monotonic()
            if not self.primed:
                return b"\x00" * nbytes
            if len(self.buf) < nbytes:
                # ran dry: play what is left (faded out), then refill a bigger cushion
                left = len(self.buf) // BYTES_PER_FRAME * BYTES_PER_FRAME
                tail = _fade(bytes(self.buf[:left]), fade_in=False) if left else b""
                self.buf.clear()
                self.underruns += 1
                self.primed = False
                self.target_ms = min(self.MAX_TARGET, self.target_ms + self.STEP_UP)
                self._calm_since = now
                return tail + b"\x00" * (nbytes - len(tail))
            if now - self._calm_since > self.RELAX_AFTER_S and self.target_ms > self.MIN_TARGET:
                self.target_ms = max(self.MIN_TARGET, self.target_ms - self.STEP_DOWN)
                self._calm_since = now
            want = self.want_ms
            self.avg_ms = 0.97 * self.avg_ms + 0.03 * self.level_ms
            diff = self.avg_ms - want
            frames = nbytes // BYTES_PER_FRAME
            k = max(1, frames // 100)
            if diff > 80:
                # far too much queued (the user just moved the sync slider): skip once
                surplus = int(diff * BYTES_PER_MS) // BYTES_PER_FRAME * BYTES_PER_FRAME
                surplus = min(surplus, max(0, len(self.buf) - nbytes))
                del self.buf[:surplus]
                self.avg_ms = self.level_ms
                self._fade_in = True
                take = frames
            elif diff > 6:
                take = frames + k              # a little too much queued: play 1 % faster
            elif diff < -6 and len(self.buf) > nbytes:
                take = frames - k              # a little too little: play 1 % slower
            else:
                take = frames
            take_b = min(len(self.buf), take * BYTES_PER_FRAME)
            chunk = bytes(self.buf[:take_b])
            del self.buf[:take_b]
            out = _retime(chunk, frames)
            if self._fade_in:
                out = _fade(out, fade_in=True)
                self._fade_in = False
            if len(out) < nbytes:
                out += b"\x00" * (nbytes - len(out))
            return out[:nbytes]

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
        try:
            self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1024 * 1024)
        except OSError:
            pass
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
                # (games often go quiet for a few seconds: keep the device open meanwhile,
                # reopening it costs time and clicks)
                if self.stream and time.monotonic() - self.last_packet > 20:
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
