"""In-process H.264/H.265 decoding (PyAV / FFmpeg) and the video widget."""
from __future__ import annotations

import queue
import threading
import time

import av
from PySide6.QtCore import QObject, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QWidget


class Decoder(QObject):
    """Decodes access units on a worker thread and emits ready-to-paint QImages,
    already scaled to the widget size (scaling in FFmpeg is much cheaper than in Qt)."""

    frame_ready = Signal(QImage, int, int)   # image, source width, source height

    def __init__(self):
        super().__init__()
        self.q: queue.Queue = queue.Queue(maxsize=6)
        self.ctx = None
        self.codec = None
        self.target = (1280, 720)            # set by the widget (physical pixels)
        self.fps = 0.0
        self._frames = 0
        self._t = time.monotonic()
        self._waiting_key = True
        self.decode_ms = 5.0
        threading.Thread(target=self._run, daemon=True).start()

    def submit(self, codec, data, key):
        try:
            self.q.put_nowait((codec, data, key))
        except queue.Full:
            # decoder behind (slow PC): drop the backlog, resume at the next keyframe
            with self.q.mutex:
                self.q.queue.clear()
            self._waiting_key = True

    def _open(self, codec):
        ctx = av.CodecContext.create(codec, "r")
        ctx.thread_type = "SLICE"            # frame threading would add latency
        ctx.thread_count = 0
        try:
            ctx.flags |= av.codec.context.Flags.low_delay
        except Exception:
            pass
        self.ctx, self.codec = ctx, codec

    def _run(self):
        while True:
            codec, data, key = self.q.get()
            if self.ctx is None or codec != self.codec:
                self._open(codec)
                self._waiting_key = True
            if self._waiting_key:
                if not key:
                    continue
                self._waiting_key = False
            t0 = time.monotonic()
            try:
                frames = self.ctx.decode(av.Packet(data))
            except av.FFmpegError:
                continue
            for f in frames:
                self._emit(f)
            # moving average of how long decode + scaling takes (part of the video path)
            self.decode_ms = 0.9 * self.decode_ms + 0.1 * (time.monotonic() - t0) * 1000

    def _emit(self, f):
        tw, th = self.target
        sw, sh = f.width, f.height
        scale = min(tw / sw, th / sh) if sw and sh else 1
        if abs(scale - 1) < 0.03:
            scale = 1                     # 1:1 pixels: no resampling blur at all
        w = max(2, int(sw * scale) & ~1)
        h = max(2, int(sh * scale) & ~1)
        # AREA keeps text crisp when shrinking; BICUBIC is sharper than bilinear when enlarging
        # (bicubic only up to ~1080p output: above that it costs too much time per frame)
        interp = "AREA" if scale < 1 else ("BICUBIC" if w * h <= 2_200_000 else "BILINEAR")
        rgb = f.reformat(width=w, height=h, format="rgb24", interpolation=interp)
        plane = rgb.planes[0]
        buf = bytes(plane)
        img = QImage(buf, w, h, plane.line_size, QImage.Format.Format_RGB888).copy()
        self._frames += 1
        now = time.monotonic()
        if now - self._t >= 1:
            self.fps = self._frames / (now - self._t)
            self._frames, self._t = 0, now
        self.frame_ready.emit(img, sw, sh)


class VideoWidget(QWidget):
    """Shows the newest frame letterboxed on black. When there is no picture it shows
    an instruction overlay; after a drop it keeps the last frame with a banner."""

    def __init__(self, decoder: Decoder, parent=None):
        super().__init__(parent)
        self.decoder = decoder
        self.img: QImage | None = None
        self.overlay_title = ""
        self.overlay_lines: list[str] = []
        self.banner = ""
        self.delay_ms = 0                  # hold frames back to line up with the audio
        self.setMinimumSize(320, 240)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        decoder.frame_ready.connect(self._on_frame)

    def resizeEvent(self, e):
        dpr = self.devicePixelRatioF()
        self.decoder.target = (max(2, int(self.width() * dpr)), max(2, int(self.height() * dpr)))
        super().resizeEvent(e)

    def _on_frame(self, img, sw, sh):
        img.setDevicePixelRatio(self.devicePixelRatioF())
        if self.delay_ms >= 1:
            t = QTimer(self)
            t.setSingleShot(True)
            t.setTimerType(Qt.TimerType.PreciseTimer)
            t.timeout.connect(lambda: (self._show(img), t.deleteLater()))
            t.start(int(round(self.delay_ms)))
        else:
            self._show(img)

    def _show(self, img):
        self.img = img
        self.update()

    def clear(self):
        self.img = None
        self.update()

    def set_overlay(self, title, lines):
        self.overlay_title, self.overlay_lines = title, lines
        self.update()

    def set_banner(self, text):
        if text != self.banner:
            self.banner = text
            self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.fillRect(self.rect(), Qt.GlobalColor.black)
        if self.img is not None:
            dpr = self.img.devicePixelRatio()
            w, h = self.img.width() / dpr, self.img.height() / dpr
            x, y = (self.width() - w) / 2, (self.height() - h) / 2
            p.drawImage(int(x), int(y), self.img)
        else:
            self._paint_overlay(p)
        if self.banner:
            r = QRect(0, 0, self.width(), 44)
            p.fillRect(r, QColor(240, 166, 58, 235))
            p.setPen(QColor(20, 20, 20))
            f = self._font(1.1, True)
            p.setFont(f)
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, self.banner)
        p.end()

    def _font(self, scale, bold=False):
        f = QFont(self.font())
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * scale)
        else:
            f.setPixelSize(max(8, int(f.pixelSize() * scale)))
        f.setBold(bold)
        return f

    def _paint_overlay(self, p):
        if not self.overlay_title:
            return
        p.setPen(QColor(232, 237, 243))
        p.setFont(self._font(1.9, True))
        top = self.height() // 2 - 30 - 16 * len(self.overlay_lines)
        p.drawText(QRect(0, top, self.width(), 50), Qt.AlignmentFlag.AlignCenter, self.overlay_title)
        p.setFont(self._font(1.15))
        p.setPen(QColor(150, 160, 175))
        y = top + 64
        for line in self.overlay_lines:
            p.drawText(QRect(20, y, self.width() - 40, 30), Qt.AlignmentFlag.AlignCenter, line)
            y += 32
