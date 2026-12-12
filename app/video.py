"""In-process H.264/H.265 decoding (PyAV / FFmpeg) and the video widget.

iOS screen mirroring sends ONE keyframe when mirroring starts (and again only when
the picture changes size, e.g. the phone is rotated). Every later frame depends on
the one before it. So the decoder must never throw frames away and then "wait for
the next keyframe": that keyframe may never come, which froze the picture until the
phone was rotated. Instead it decodes every frame, and when it falls behind it only
skips the expensive part (colour conversion + scaling) for frames nobody would see.
If decoding really gets stuck it restarts itself from the last parameter sets and
keeps going (a little smearing until the picture refreshes beats a frozen screen).
"""
from __future__ import annotations

import collections
import threading
import time

import av
from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal, Slot
from PySide6.QtGui import (QBrush, QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter,
                           QPainterPath, QPen, QPixmap, QRadialGradient)
from PySide6.QtWidgets import QWidget

MAX_BACKLOG = 300        # ~5 s of 60 fps: only then is old data really thrown away
STALL_S = 1.5            # data keeps coming but no picture for this long -> restart decoder
MAX_ERRORS = 30          # this many decode errors in a row -> restart decoder
SHOW_EVERY_S = 0.1       # when behind, still show a frame at least this often

H264_PARAMS = (7, 8)          # SPS, PPS
H265_PARAMS = (32, 33, 34)    # VPS, SPS, PPS


def split_nals(au: bytes):
    """Annex-B access unit -> list of NAL units (without start codes)."""
    out, i, n = [], 0, len(au)
    starts = []
    while True:
        j = au.find(b"\x00\x00\x01", i)
        if j < 0:
            break
        starts.append(j + 3)
        i = j + 3
    for k, s in enumerate(starts):
        e = starts[k + 1] - 3 if k + 1 < len(starts) else n
        if k + 1 < len(starts) and e > s and au[e - 1] == 0:
            e -= 1                         # 4-byte start code of the next NAL
        if e > s:
            out.append(au[s:e])
    return out


def nal_type(codec, nal):
    return nal[0] & 0x1F if codec == "h264" else (nal[0] >> 1) & 0x3F


class Decoder(QObject):
    """Decodes access units on a worker thread and hands the newest ready-to-paint
    QImage to the GUI thread (already scaled to the widget size: scaling in FFmpeg is
    much cheaper than in Qt). If the GUI is busy, older frames are replaced by newer
    ones instead of piling up."""

    frame_ready = Signal(QImage, int, int)   # image, source width, source height
    _avail = Signal()

    def __init__(self, on_log=None):
        super().__init__()
        self.on_log = on_log or (lambda line: None)
        self._q: collections.deque = collections.deque()
        self._cv = threading.Condition()
        self._broken = False                 # backlog was thrown away: references are gone
        self.ctx = None
        self.codec = None
        self.target = (1280, 720)            # set by the widget (physical pixels)
        self.fps = 0.0
        self.decode_ms = 5.0
        self.restarts = 0
        self.params: dict[str, dict[int, bytes]] = {"h264": {}, "hevc": {}}
        self._frames = 0
        self._t = time.monotonic()
        self._errors = 0
        self._starve_n = 0
        self._starve_t = 0.0
        self._last_frame = 0.0
        self._last_input = 0.0
        self._last_restart = 0.0
        self._last_show = 0.0
        self._latest = None
        self._lock = threading.Lock()
        self._pending = False
        self._avail.connect(self._deliver, Qt.ConnectionType.QueuedConnection)
        threading.Thread(target=self._run, daemon=True).start()

    # -- input (RTP thread) ------------------------------------------------------
    def submit(self, codec, data, key):
        with self._cv:
            if len(self._q) >= MAX_BACKLOG:
                # several seconds behind (PC asleep, debugger, ...): catching up would
                # only show old pictures. Jump to now and repair on the fly.
                self._q.clear()
                self._broken = True
            self._q.append((codec, data, key))
            self._cv.notify()

    def reset(self):
        """New mirroring session: forget everything (called when the engine restarts)."""
        with self._cv:
            self._q.clear()
            self._q.append(None)
            self._cv.notify()

    # -- decoding (worker thread) ---------------------------------------------------
    def _log(self, msg):
        self.on_log(time.strftime("[%H:%M:%S] ") + "video: " + msg)

    def _open(self, codec):
        ctx = av.CodecContext.create(codec, "r")
        ctx.thread_type = "SLICE"            # frame threading would add latency
        ctx.thread_count = 0
        F = av.codec.context.Flags
        F2 = av.codec.context.Flags2
        try:
            # low_delay: output each frame immediately.
            # output_corrupt + show_all: if a reference was lost, keep showing (slightly
            # damaged) pictures that heal as the scene changes, instead of nothing.
            ctx.flags = int(ctx.flags) | int(F.low_delay) | int(F.output_corrupt)
            ctx.flags2 = int(ctx.flags2) | int(F2.show_all)
        except Exception:
            pass
        self.ctx, self.codec = ctx, codec
        self._errors = 0
        self._starve_n = 0
        self._last_frame = time.monotonic()

    def _remember_params(self, codec, data):
        found = {}
        for n in split_nals(data):
            t = nal_type(codec, n)
            if t in (H264_PARAMS if codec == "h264" else H265_PARAMS):
                found[t] = n
        if found:
            p = self.params[codec]
            if any(p.get(t) != n for t, n in found.items()):
                p.update(found)
        return bool(found)

    def _param_prefix(self, codec):
        p = self.params[codec]
        order = H264_PARAMS if codec == "h264" else H265_PARAMS
        return b"".join(b"\x00\x00\x00\x01" + p[t] for t in order if t in p)

    def _starved(self, now):
        """Data keeps arriving but nothing comes out. (A pause in the stream is normal:
        iOS sends nothing while the screen doesn't change, so time alone isn't enough.)"""
        return (self._starve_n >= 20 and now - self._starve_t > STALL_S
                and now - self._last_restart > STALL_S)

    def _restart(self, codec, why):
        """Fresh decoder that starts from the cached parameter sets."""
        self.restarts += 1
        self._last_restart = time.monotonic()
        self._log(f"decoder restarted ({why})")
        self._open(codec)
        return self._param_prefix(codec)

    def _run(self):
        while True:
            with self._cv:
                while not self._q:
                    self._cv.wait()
                item = self._q.popleft()
                backlog = len(self._q)
                broken, self._broken = self._broken, False
            if item is None:                       # reset()
                self.ctx = self.codec = None
                self.params = {"h264": {}, "hevc": {}}
                continue
            codec, data, key = item
            now = time.monotonic()
            self._last_input = now
            has_params = self._remember_params(codec, data)
            prefix = b""
            if self.ctx is None or codec != self.codec:
                self._open(codec)
                if not has_params:
                    prefix = self._param_prefix(codec)
            elif broken and not key:
                prefix = self._restart(codec, "fell behind by several seconds")
            elif self._errors >= MAX_ERRORS:
                prefix = b"" if key else self._restart(codec, f"{self._errors} decode errors")
            elif self._starved(now):
                prefix = b"" if key else self._restart(codec, "no picture for %.1f s" % (now - self._starve_t))
            if prefix and has_params:
                prefix = b""
            t0 = time.monotonic()
            try:
                frames = self.ctx.decode(av.Packet(prefix + data))
                self._errors = 0
            except av.FFmpegError:
                self._errors += 1
                if not self._starve_n:
                    self._starve_t = now
                self._starve_n += 1
                continue
            if not frames:
                if not self._starve_n:
                    self._starve_t = now
                self._starve_n += 1
                continue
            self._starve_n = 0
            self._last_frame = time.monotonic()
            # Behind (a burst arrived, or the PC hiccuped)? Then skip converting this
            # frame: the next one is already waiting and replaces it anyway.
            with self._cv:
                backlog = len(self._q)
            if backlog and self._last_frame - self._last_show < SHOW_EVERY_S:
                continue
            self._emit(frames[-1])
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
        img = QImage(plane, w, h, plane.line_size, QImage.Format.Format_RGB888).copy()
        self._last_show = time.monotonic()
        self._frames += 1
        if self._last_show - self._t >= 1:
            self.fps = self._frames / (self._last_show - self._t)
            self._frames, self._t = 0, self._last_show
        with self._lock:
            self._latest = (img, sw, sh)
            if self._pending:
                return                     # GUI hasn't taken the previous one: replaced
            self._pending = True
        self._avail.emit()

    # -- GUI thread ------------------------------------------------------------------------
    @Slot()
    def _deliver(self):
        with self._lock:
            item, self._latest, self._pending = self._latest, None, False
        if item is not None:
            self.frame_ready.emit(*item)


# ---------------------------------------------------------------------------------------
# colours shared with the window style (see main.py)
BG = QColor("#0a0d13")
CARD = QColor("#121722")
CARD_LINE = QColor("#1f2633")
TEXT = QColor("#eef2f7")
MUTED = QColor("#8a94a6")
ACCENT = QColor("#6c8cff")
ACCENT2 = QColor("#a46bff")
GOOD = QColor("#3ddc97")
WARN = QColor("#ffb547")
BAD = QColor("#ff6b6b")
TONES = {"good": GOOD, "warn": WARN, "bad": BAD, "muted": MUTED}


class VideoWidget(QWidget):
    """Shows the newest frame letterboxed on black. When there is no picture it shows
    a guide card; after a drop it keeps the last frame with a floating notice."""

    def __init__(self, decoder: Decoder, parent=None):
        super().__init__(parent)
        self.decoder = decoder
        self.img: QImage | None = None
        self.icon: QPixmap | None = None
        self.title = ""
        self.subtitle = ""
        self.steps: list[str] = []
        self.notes: list[tuple[str, str]] = []
        self.footer = ""
        self.kind = "guide"
        self.banner = ""
        self.delay_ms = 0.0                # hold frames back to line up with the audio
        self._held: collections.deque = collections.deque()   # (due time, image)
        self._last_due = 0.0
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._release)
        self.setMinimumSize(320, 240)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)
        decoder.frame_ready.connect(self._on_frame)

    def resizeEvent(self, e):
        dpr = self.devicePixelRatioF()
        self.decoder.target = (max(2, int(self.width() * dpr)), max(2, int(self.height() * dpr)))
        super().resizeEvent(e)

    # -- frames ------------------------------------------------------------------------
    def _on_frame(self, img, sw, sh):
        img.setDevicePixelRatio(self.devicePixelRatioF())
        if self.delay_ms < 1 and not self._held:
            self._show(img)
            return
        # one FIFO + one timer: frames always come out in order, evenly spaced,
        # even while the sync delay is being adjusted
        now = time.monotonic()
        due = max(now + self.delay_ms / 1000, self._last_due)
        self._last_due = due
        self._held.append((due, img))
        while len(self._held) > 40:        # never hold more than ~0.6 s of pictures
            self._held.popleft()
        if not self._timer.isActive():
            self._schedule()

    def _schedule(self):
        if self._held:
            ms = (self._held[0][0] - time.monotonic()) * 1000
            self._timer.start(max(0, int(ms)))

    def _release(self):
        now = time.monotonic() + 0.001
        img = None
        while self._held and self._held[0][0] <= now:
            img = self._held.popleft()[1]
        if img is not None:
            self._show(img)
        self._schedule()

    def _show(self, img):
        self.img = img
        self.update()

    def clear(self):
        self.img = None
        self._held.clear()
        self.update()

    # -- overlay content ----------------------------------------------------------------
    def set_overlay(self, title, steps=(), notes=(), footer="", subtitle="", kind="guide"):
        new = (title, list(steps), list(notes), footer, subtitle, kind)
        if new != (self.title, self.steps, self.notes, self.footer, self.subtitle, self.kind):
            self.title, self.steps, self.notes, self.footer, self.subtitle, self.kind = new
            if self.img is None:
                self.update()

    def set_banner(self, text):
        if text != self.banner:
            self.banner = text
            self.update()

    # -- painting ------------------------------------------------------------------------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.TextAntialiasing)
        if self.img is not None:
            p.fillRect(self.rect(), Qt.GlobalColor.black)
            dpr = self.img.devicePixelRatio()
            w, h = self.img.width() / dpr, self.img.height() / dpr
            x, y = (self.width() - w) / 2, (self.height() - h) / 2
            p.drawImage(int(x), int(y), self.img)
        else:
            self._paint_backdrop(p)
            self._paint_card(p)
        if self.banner:
            self._paint_banner(p)
        p.end()

    def _font(self, scale, weight=QFont.Weight.Normal):
        f = QFont(self.font())
        if f.pointSizeF() > 0:
            f.setPointSizeF(f.pointSizeF() * scale)
        else:
            f.setPixelSize(max(8, int(f.pixelSize() * scale)))
        f.setWeight(weight)
        return f

    def _paint_backdrop(self, p):
        p.fillRect(self.rect(), BG)
        w, h = self.width(), self.height()
        for cx, cy, col, r in ((0.2, 0.15, ACCENT, 0.7), (0.85, 0.9, ACCENT2, 0.6)):
            g = QRadialGradient(QPointF(w * cx, h * cy), max(w, h) * r)
            c = QColor(col)
            c.setAlpha(34)
            g.setColorAt(0, c)
            c.setAlpha(0)
            g.setColorAt(1, c)
            p.fillRect(self.rect(), QBrush(g))

    def _wrapped_height(self, font, text, width):
        fm = QFontMetricsF(font)
        r = fm.boundingRect(QRectF(0, 0, width, 10_000),
                            int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft), text)
        return r.height()

    def _paint_card(self, p):
        if not self.title:
            return
        W = min(560.0, self.width() - 48.0)
        pad = 32.0
        inner = W - 2 * pad
        f_title = self._font(1.75, QFont.Weight.Bold)
        f_sub = self._font(1.05)
        f_step = self._font(1.08)
        f_num = self._font(0.95, QFont.Weight.Bold)
        f_note = self._font(0.98)
        f_foot = self._font(0.92)
        num_d = 28.0
        step_w = inner - num_d - 14

        # measure
        heights = []
        h = pad + 56 + 18
        h += self._wrapped_height(f_title, self.title, inner) + 6
        if self.subtitle:
            h += self._wrapped_height(f_sub, self.subtitle, inner) + 4
        h += 20
        for s in self.steps:
            sh = max(num_d, self._wrapped_height(f_step, s, step_w))
            heights.append(sh)
            h += sh + 12
        note_h = [self._wrapped_height(f_note, t, inner - 28) + 16 for t, _ in self.notes]
        if self.notes:
            h += 6 + sum(note_h) + 8 * (len(note_h) - 1) + 6
        if self.footer:
            h += 22 + self._wrapped_height(f_foot, self.footer, inner)
        h += pad
        x = (self.width() - W) / 2
        y = max(16.0, (self.height() - h) / 2)

        # card
        path = QPainterPath()
        path.addRoundedRect(QRectF(x, y, W, h), 22, 22)
        p.fillPath(path, CARD)
        p.setPen(QPen(CARD_LINE, 1))
        p.drawPath(path)

        cy = y + pad
        # icon tile
        tile = QRectF(x + pad, cy, 56, 56)
        if self.icon is not None and self.kind != "error":
            p.save()
            clip = QPainterPath()
            clip.addRoundedRect(tile, 14, 14)
            p.setClipPath(clip)
            p.drawPixmap(tile.toRect(), self.icon)
            p.restore()
            cy += 56 + 18
        else:
            self._paint_tile(p, tile)
            cy += 56 + 18
        self._paint_text(p, x, cy, pad, inner, heights, note_h, W, num_d, step_w,
                         f_title, f_sub, f_step, f_num, f_note, f_foot)

    def _paint_tile(self, p, tile):
        g = QLinearGradient(tile.topLeft(), tile.bottomRight())
        accent_a, accent_b = (BAD, WARN) if self.kind == "error" else (ACCENT, ACCENT2)
        g.setColorAt(0, accent_a)
        g.setColorAt(1, accent_b)
        tp = QPainterPath()
        tp.addRoundedRect(tile, 16, 16)
        p.fillPath(tp, QBrush(g))
        p.setPen(QColor("white"))
        p.setFont(self._font(1.9, QFont.Weight.Bold))
        p.drawText(tile, Qt.AlignmentFlag.AlignCenter, "!" if self.kind == "error" else "▶")

    def _paint_text(self, p, x, cy, pad, inner, heights, note_h, W, num_d, step_w,
                    f_title, f_sub, f_step, f_num, f_note, f_foot):
        flags = int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        p.setPen(TEXT)
        p.setFont(f_title)
        th = self._wrapped_height(f_title, self.title, inner)
        p.drawText(QRectF(x + pad, cy, inner, th + 4), flags, self.title)
        cy += th + 6
        if self.subtitle:
            p.setPen(MUTED)
            p.setFont(f_sub)
            sh = self._wrapped_height(f_sub, self.subtitle, inner)
            p.drawText(QRectF(x + pad, cy, inner, sh + 4), flags, self.subtitle)
            cy += sh + 4
        cy += 20

        for i, (s, sh) in enumerate(zip(self.steps, heights)):
            badge = QRectF(x + pad, cy, num_d, num_d)
            c = QColor(ACCENT)
            c.setAlpha(46)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(c)
            p.drawEllipse(badge)
            p.setPen(QColor("#b8c6ff"))
            p.setFont(f_num)
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, str(i + 1))
            p.setPen(TEXT)
            p.setFont(f_step)
            text_h = self._wrapped_height(f_step, s, step_w)
            ty = cy + max(0.0, (num_d - text_h) / 2)
            p.drawText(QRectF(x + pad + num_d + 14, ty, step_w, text_h + 4), flags, s)
            cy += sh + 12

        if self.notes:
            cy += 6
            for (t, tone), nh in zip(self.notes, note_h):
                col = TONES.get(tone, MUTED)
                bg = QColor(col)
                bg.setAlpha(26)
                r = QRectF(x + pad, cy, inner, nh)
                np_ = QPainterPath()
                np_.addRoundedRect(r, 10, 10)
                p.fillPath(np_, bg)
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                p.drawEllipse(QPointF(r.left() + 14, r.top() + 8 + QFontMetricsF(f_note).height() / 2), 3.5, 3.5)
                p.setPen(col.lighter(115) if tone != "muted" else MUTED)
                p.setFont(f_note)
                p.drawText(r.adjusted(26, 8, -10, -6), flags, t)
                cy += nh + 8
            cy -= 2

        if self.footer:
            cy += 10
            p.setPen(QPen(CARD_LINE, 1))
            p.drawLine(QPointF(x + pad, cy), QPointF(x + W - pad, cy))
            cy += 12
            p.setPen(MUTED)
            p.setFont(f_foot)
            fh = self._wrapped_height(f_foot, self.footer, inner)
            p.drawText(QRectF(x + pad, cy, inner, fh + 4), flags, self.footer)

    def _paint_banner(self, p):
        f = self._font(1.0, QFont.Weight.DemiBold)
        maxw = min(720.0, self.width() - 32.0)
        fm = QFontMetricsF(f)
        one = fm.horizontalAdvance(self.banner) + 48
        w = min(maxw, one)
        th = self._wrapped_height(f, self.banner, w - 48)
        h = th + 20
        r = QRectF((self.width() - w) / 2, 16, w, h)
        shadow = QPainterPath()
        shadow.addRoundedRect(r.translated(0, 3), 14, 14)
        p.fillPath(shadow, QColor(0, 0, 0, 90))
        path = QPainterPath()
        path.addRoundedRect(r, 14, 14)
        p.fillPath(path, QColor(42, 31, 12, 240))
        p.setPen(QPen(QColor(WARN.red(), WARN.green(), WARN.blue(), 150), 1))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(WARN)
        p.drawEllipse(QPointF(r.left() + 20, r.top() + 10 + fm.height() / 2), 4, 4)
        p.setPen(QColor("#ffe2b0"))
        p.setFont(f)
        p.drawText(r.adjusted(34, 10, -14, -10),
                   int(Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter),
                   self.banner)
