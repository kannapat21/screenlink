#!/usr/bin/env python3
"""ScreenLink: AirPlay screen-mirroring receiver for streaming iPhone games.

Open the app, then on the iPhone: Control Center → Screen Mirroring → ScreenLink.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence, QPainter
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QPlainTextEdit, QPushButton,
                               QScrollArea, QSlider, QToolButton, QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airplay import AirPlayEngine, base_dir, data_dir  # noqa: E402
from i18n import default_lang, tr  # noqa: E402
from audio import AudioPlayer  # noqa: E402
from rtp import RtpReceiver  # noqa: E402
from video import Decoder, GLVideoWidget, VideoWidget, opengl_status  # noqa: E402
import netinfo  # noqa: E402

APP_VERSION = "2.4.1"
DEFAULTS = {"name": "ScreenLink", "resolution": "1080p", "fps": 60, "codec": "h264",
            "audio": True, "av_offset": 0, "network": "auto", "lang": default_lang(),
            "gpu_decode": False, "gpu_render": False, "picture_first": False, "rev": 3}

ACCENT = "#6c8cff"

STYLE = """
QMainWindow, QWidget#root { background: #0a0d13; }
QWidget { color: #eef2f7; font-size: 13px; }
QToolTip { background: #1a2130; color: #eef2f7; border: 1px solid #2a3344; padding: 6px 8px; border-radius: 6px; }

QFrame#bar { background: #0f131b; border-bottom: 1px solid #1c2330; }
QLabel#brand { font-size: 15px; font-weight: 700; letter-spacing: 0.2px; }
QLabel#stats { color: #8a94a6; font-size: 12px; }
QLabel#pill { border-radius: 13px; padding: 4px 12px 4px 10px; font-weight: 600; font-size: 12px; }

QPushButton, QToolButton { background: #1a2130; border: 1px solid #252e3f; border-radius: 9px;
    padding: 6px 12px; color: #dfe6f0; }
QPushButton:hover, QToolButton:hover { background: #222a3b; border-color: #303a4f; }
QPushButton:pressed, QToolButton:pressed { background: #161c28; }
QPushButton#primary { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #6c8cff, stop:1 #8b6dff);
    border: 0; color: white; font-weight: 700; padding: 10px 14px; border-radius: 10px; }
QPushButton#primary:hover { background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #7d9aff, stop:1 #9a7fff); }
QToolButton#gear:checked { background: #26315a; border-color: #6c8cff; color: white; }
QToolButton#ghost { background: transparent; border: 0; color: #8a94a6; padding: 4px 8px; }
QToolButton#ghost:hover { color: #eef2f7; background: #1a2130; }

QFrame#seg { background: #141a25; border: 1px solid #232b3b; border-radius: 9px; }
QToolButton#segbtn { background: transparent; border: 0; border-radius: 7px; padding: 4px 10px;
    color: #8a94a6; font-weight: 600; font-size: 12px; }
QToolButton#segbtn:checked { background: #26315a; color: white; }

QFrame#panel { background: #0f131b; border-left: 1px solid #1c2330; }
QScrollArea, QWidget#panelBody { background: transparent; }
QLabel#panelTitle { font-size: 17px; font-weight: 700; }
QFrame#section { background: #141a25; border: 1px solid #1f2736; border-radius: 14px; }
QLabel#sectionTitle { color: #8ea2ff; font-size: 11px; font-weight: 700; }
QLabel#field { color: #c9d2de; font-weight: 600; }
QLabel#hint { color: #7d889b; font-size: 11px; }
QLabel#value { color: #b8c6ff; font-weight: 700; }
QFrame#footer { background: #0f131b; border-top: 1px solid #1c2330; }

QComboBox, QLineEdit { background: #0d1118; border: 1px solid #252e3f; border-radius: 9px; padding: 7px 10px;
    selection-background-color: #34408a; }
QComboBox:hover, QLineEdit:hover { border-color: #34405a; }
QComboBox:focus, QLineEdit:focus { border-color: #6c8cff; }
QComboBox::drop-down { border: 0; width: 26px; }
QComboBox QAbstractItemView { background: #141a25; border: 1px solid #252e3f; selection-background-color: #26315a;
    outline: 0; padding: 4px; }

QSlider::groove:horizontal { height: 6px; background: #232b3b; border-radius: 3px; }
QSlider::sub-page:horizontal { background: #6c8cff; border-radius: 3px; }
QSlider::handle:horizontal { background: white; width: 16px; height: 16px; margin: -5px 0; border-radius: 8px; }

QPlainTextEdit { background: #0a0d13; border: 1px solid #1f2736; border-radius: 10px; font-family: Consolas, Menlo, monospace;
    font-size: 11px; color: #aab4c3; padding: 4px; }
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px; }
QScrollBar::handle:vertical { background: #2a3344; border-radius: 4px; min-height: 30px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height: 0; }
QMenu { background: #141a25; border: 1px solid #252e3f; border-radius: 10px; padding: 6px; }
QMenu::item { padding: 7px 18px; border-radius: 6px; }
QMenu::item:selected { background: #26315a; }
"""

PILL = {
    "streaming": ("rgba(61,220,151,0.14)", "#3ddc97"),
    "waiting": ("rgba(108,140,255,0.15)", "#9fb3ff"),
    "lost": ("rgba(255,181,71,0.15)", "#ffb547"),
    "error": ("rgba(255,107,107,0.15)", "#ff8a8a"),
}


class Switch(QCheckBox):
    """iOS-style on/off switch (a QCheckBox underneath)."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(28)

    def sizeHint(self):
        fm = self.fontMetrics()
        return QSize(52 + fm.horizontalAdvance(self.text()), max(28, fm.height() + 8))

    def hitButton(self, pos):
        return self.rect().contains(pos)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        h = 22
        w = 40
        y = (self.height() - h) / 2
        track = QRectF(0, y, w, h)
        on = self.isChecked()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(QColor(ACCENT) if on else QColor("#2a3344"))
        p.drawRoundedRect(track, h / 2, h / 2)
        p.setBrush(QColor("white"))
        d = h - 6
        p.drawEllipse(QRectF(w - d - 3 if on else 3, y + 3, d, d))
        p.setPen(QColor("#eef2f7"))
        p.drawText(QRectF(w + 12, 0, self.width() - w - 12, self.height()),
                   int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap),
                   self.text())
        p.end()


def arrow_style():
    """Style sheets can only show a drop-down arrow from an image file: draw one."""
    from PySide6.QtGui import QPen, QPixmap
    try:
        path = data_dir() / "ui-arrow.png"
        pm = QPixmap(24, 16)
        pm.fill(Qt.GlobalColor.transparent)
        p = QPainter(pm)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        pen = QPen(QColor("#8a94a6"), 2.6)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.drawPolyline([QPointF(5, 5), QPointF(12, 11), QPointF(19, 5)])
        p.end()
        pm.save(str(path))
        url = path.as_posix()
        return ("QComboBox::down-arrow { image: url(\"%s\"); width: 12px; height: 8px; }"
                "QComboBox::drop-down { subcontrol-origin: padding; subcontrol-position: center right;"
                " width: 28px; border: 0; }" % url)
    except Exception:
        return ""


class SettingsStore:
    def __init__(self):
        self.path = data_dir() / "settings.json"
        self.data = dict(DEFAULTS)
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if int(saved.get("rev", 1)) < 3:
                # 2.4.0 turned the graphics card on for everyone; on real PCs the CPU
                # path looked sharper and reacted sooner, so it is opt-in again
                saved.pop("gpu_decode", None)
                saved.pop("gpu_render", None)
                saved["rev"] = 3
            self.data.update(saved)
        except Exception:
            pass

    def save(self):
        self.path.write_text(json.dumps(self.data, indent=2, ensure_ascii=False), encoding="utf-8")


class MainWindow(QMainWindow):
    log_line = Signal(str)

    def __init__(self, no_engine=False):
        super().__init__()
        self.store = SettingsStore()
        self.s = self.store.data
        self.setWindowTitle("ScreenLink")
        icon = base_dir() / "app" / "icon.png"
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.resize(1280, 760)

        # video pipeline: UxPlay --RTP--> RtpReceiver --> Decoder --> VideoWidget
        self.decoder = Decoder(on_log=self.log_line.emit)
        self.src_size = (0, 0)
        self.decoder.frame_ready.connect(lambda img, w, h: setattr(self, "src_size", (w, h)))
        self.rtp = self._open_rtp()
        self.audio = self._open_audio()
        self.audio.enabled = bool(self.s["audio"])
        self.engine = AirPlayEngine(self.rtp.port, self.audio.port, on_log=self.log_line.emit)
        self.no_engine = no_engine
        self.had_video = False
        self.lost_since = None
        # use the graphics card: decoding (D3D11VA / VideoToolbox / ...) and drawing (OpenGL)
        self.decoder.configure(hw_mode="auto" if self.s["gpu_decode"] else "off")
        self.gl_ok, self.gl_desc = opengl_status()
        self._gl_failed = False

        self._build_ui()
        self.log_line.connect(self._append_log)
        self._append_log(time.strftime("[%H:%M:%S] ") + f"graphics: {self.gl_desc}"
                         + ("" if self.gl_ok else " - drawing with the CPU"))
        self.rtp.start()
        if not no_engine:
            self.engine.start(self.s)

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(250)
        self._retranslate()

    def _open_rtp(self):
        for port in (57650, 57651, 57652, 0):
            try:
                r = RtpReceiver(port, self.decoder.submit)
                r.port = r.sock.getsockname()[1]
                return r
            except OSError:
                continue
        raise SystemExit("cannot open a local UDP port")

    def _open_audio(self):
        for port in (57660, 57661, 57662, 0):
            try:
                a = AudioPlayer(port)
                a.port = a.sock.getsockname()[1]
                return a
            except OSError:
                continue
        raise SystemExit("cannot open a local UDP port")

    def _update_sync(self):
        """Line the picture up with the sound.

        Both streams reach us the instant the iPhone sends them. The sound then spends
        jitter-buffer + sound-card time before it is heard, the picture only its decode
        time, so the picture is held back by the difference. The user's offset moves
        the sound later (+) or earlier (-) on top of that."""
        user = float(self.s.get("av_offset", 0))
        playing_audio = self.audio.enabled and self.audio.stream is not None
        if self.s.get("picture_first"):
            # lowest delay: show every picture the moment it is decoded, play the sound
            # as soon as it can (it may then be heard a little after the picture)
            self.video.delay_ms = 0.0
            if self.audio.jb.extra_ms:
                self.audio.set_extra_delay(0.0)
            return
        audio_path = self.audio.path_latency_ms if playing_audio else 0.0
        rel = audio_path - self.decoder.decode_ms - user     # how much later video must be
        # follow changes smoothly: a jumpy delay makes the picture stutter and makes
        # the audio buffer correct itself all the time
        want_video = max(0.0, rel)
        self.video.delay_ms += (want_video - self.video.delay_ms) * 0.3
        extra = max(0.0, -rel) if playing_audio else 0.0
        if abs(extra - self.audio.jb.extra_ms) > 5 or extra == 0.0:
            self.audio.set_extra_delay(extra)

    # -- UI --------------------------------------------------------------------------
    def _build_ui(self):
        root = QWidget(objectName="root")
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.bar = QFrame(objectName="bar")
        b = QHBoxLayout(self.bar)
        b.setContentsMargins(16, 10, 12, 10)
        b.setSpacing(10)
        logo = QLabel()
        icon = base_dir() / "app" / "icon.png"
        if icon.exists():
            logo.setPixmap(QIcon(str(icon)).pixmap(26, 26))
        b.addWidget(logo)
        b.addWidget(QLabel("ScreenLink", objectName="brand"))
        b.addSpacing(6)
        self.pill = QLabel(objectName="pill")
        b.addWidget(self.pill)
        self.stats = QLabel(objectName="stats")
        b.addWidget(self.stats)
        b.addStretch(1)

        seg = QFrame(objectName="seg")
        sl = QHBoxLayout(seg)
        sl.setContentsMargins(3, 3, 3, 3)
        sl.setSpacing(2)
        self.lang_group = QButtonGroup(self)
        for code, label in (("th", "ไทย"), ("en", "EN")):
            btn = QToolButton(objectName="segbtn", checkable=True, text=label)
            btn.setChecked(self.s["lang"] == code)
            btn.setProperty("lang", code)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.lang_group.addButton(btn)
            sl.addWidget(btn)
        self.lang_group.buttonClicked.connect(self._lang_changed)
        b.addWidget(seg)
        self.clean_btn = QPushButton()
        self.clean_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clean_btn.clicked.connect(lambda: self._set_clean(True))
        b.addWidget(self.clean_btn)
        self.settings_btn = QToolButton(objectName="gear", checkable=True)
        self.settings_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.settings_btn.toggled.connect(lambda on: self.panel.setVisible(on))
        b.addWidget(self.settings_btn)
        v.addWidget(self.bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.body = body
        self.video = None
        self._install_video()
        self.panel = self._build_panel()
        self.panel.setVisible(False)
        body.addWidget(self.panel)
        v.addLayout(body, 1)
        self.setCentralWidget(root)

        for seq, fn in (("F11", self._toggle_fullscreen), ("Esc", self._escape)):
            a = QAction(self)
            a.setShortcut(QKeySequence(seq))
            a.triggered.connect(fn)
            self.addAction(a)

    def _install_video(self):
        """Create (or swap) the picture widget: OpenGL when allowed and working,
        otherwise the CPU one. The overlay, notice and sync delay carry over."""
        use_gl = bool(self.s.get("gpu_render")) and self.gl_ok and not self._gl_failed
        old = self.video
        if old is not None and old.gpu == use_gl:
            return
        w = GLVideoWidget(self.decoder) if use_gl else VideoWidget(self.decoder)
        if use_gl:
            w.gl_failed.connect(self._on_gl_failed)
        icon = base_dir() / "app" / "icon.png"
        if icon.exists():
            w.icon = QIcon(str(icon)).pixmap(72, 72)
        w.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        w.customContextMenuRequested.connect(self._context_menu)
        w.mouseDoubleClickEvent = lambda e: self._toggle_fullscreen()
        if old is not None:
            w.set_overlay(old.title, old.steps, old.notes, old.footer, old.subtitle, old.kind)
            w.set_banner(old.banner)
            w.delay_ms = old.delay_ms
            old.detach()
            self.body.replaceWidget(old, w)
            self.body.setStretchFactor(w, 1)
            old.hide()
            old.deleteLater()
        else:
            self.body.addWidget(w, 1)
        self.video = w

    def _on_gl_failed(self, why):
        self._append_log(time.strftime("[%H:%M:%S] ") + f"graphics: {why} - drawing with the CPU")
        self._gl_failed = True
        self._install_video()

    def _picture_first_toggled(self, on):
        self.s["picture_first"] = bool(on)
        self.store.save()
        self.sync_slider.setEnabled(not on)
        self._update_sync()

    def _gpu_decode_toggled(self, on):
        self.s["gpu_decode"] = bool(on)
        self.store.save()
        self.decoder.configure(hw_mode="auto" if on else "off")

    def _gpu_render_toggled(self, on):
        self.s["gpu_render"] = bool(on)
        self.store.save()
        self._gl_failed = False
        self._install_video()

    def _section(self, parent_layout):
        box = QFrame(objectName="section")
        lay = QVBoxLayout(box)
        lay.setContentsMargins(16, 14, 16, 16)
        lay.setSpacing(8)
        title = QLabel(objectName="sectionTitle")
        lay.addWidget(title)
        parent_layout.addWidget(box)
        return lay, title

    def _field(self, lay, widget, key=None, hint=None):
        if key:
            lbl = QLabel(objectName="field")
            self.lbl[key] = lbl
            lay.addSpacing(2)
            lay.addWidget(lbl)
        lay.addWidget(widget)
        if hint is not None:
            lay.addWidget(hint)

    def _build_panel(self):
        panel = QFrame(objectName="panel")
        panel.setFixedWidth(372)
        outer = QVBoxLayout(panel)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        head = QHBoxLayout()
        head.setContentsMargins(20, 16, 12, 8)
        self.panel_title = QLabel(objectName="panelTitle")
        head.addWidget(self.panel_title)
        head.addStretch(1)
        close = QToolButton(objectName="ghost", text="✕")
        close.setCursor(Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(lambda: self.settings_btn.setChecked(False))
        head.addWidget(close)
        outer.addLayout(head)

        body = QWidget(objectName="panelBody")
        v = QVBoxLayout(body)
        v.setContentsMargins(16, 4, 16, 16)
        v.setSpacing(12)
        self.lbl = {}
        self.sec = {}

        # connection
        lay, self.sec["connection"] = self._section(v)
        self.name_edit = QLineEdit(self.s["name"])
        self._field(lay, self.name_edit, "name")
        self.net_box = QComboBox()
        self._fill_networks()
        self.net_hint = QLabel(objectName="hint", wordWrap=True)
        self._field(lay, self.net_box, "network", self.net_hint)
        self.fw_btn = QPushButton()
        self.fw_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.fw_btn.clicked.connect(self._fix_firewall)
        self.fw_note = QLabel(objectName="hint", wordWrap=True)
        if sys.platform == "win32":
            lay.addSpacing(4)
            lay.addWidget(self.fw_btn)
            lay.addWidget(self.fw_note)
        else:
            self.fw_btn.hide()
            self.fw_note.hide()

        # picture
        lay, self.sec["picture"] = self._section(v)
        self.res_box = QComboBox()
        for k, label in (("720p", "720p · 1280×720"), ("1080p", "1080p · 1920×1080"),
                         ("1440p", "1440p · 2560×1440"), ("4k", "4K · 3840×2160")):
            self.res_box.addItem(label, k)
        self.res_box.setCurrentIndex(max(0, self.res_box.findData(self.s["resolution"])))
        self.res_hint = QLabel(objectName="hint", wordWrap=True)
        self._field(lay, self.res_box, "resolution", self.res_hint)
        self.fps_box = QComboBox()
        self.fps_box.addItem("60 fps", 60)
        self.fps_box.addItem("30 fps", 30)
        self.fps_box.setCurrentIndex(0 if int(self.s["fps"]) == 60 else 1)
        self.codec_box = QComboBox()
        self.codec_box.addItem("H.264", "h264")
        self.codec_box.addItem("H.265 / HEVC", "hevc")
        self.codec_box.setCurrentIndex(0 if self.s["codec"] == "h264" else 1)
        pair = QHBoxLayout()
        pair.setSpacing(10)
        for key, box in (("fps", self.fps_box), ("codec", self.codec_box)):
            col = QVBoxLayout()
            col.setSpacing(6)
            lbl = QLabel(objectName="field")
            self.lbl[key] = lbl
            col.addWidget(lbl)
            col.addWidget(box)
            pair.addLayout(col, 1)
        lay.addSpacing(2)
        lay.addLayout(pair)
        self.codec_hint = QLabel(objectName="hint", wordWrap=True)
        lay.addWidget(self.codec_hint)

        # graphics card
        lay, self.sec["gpu"] = self._section(v)
        self.gpu_dec_chk = Switch()
        self.gpu_dec_chk.setChecked(bool(self.s["gpu_decode"]))
        self.gpu_dec_chk.toggled.connect(self._gpu_decode_toggled)
        lay.addWidget(self.gpu_dec_chk)
        self.gpu_ren_chk = Switch()
        self.gpu_ren_chk.setChecked(bool(self.s["gpu_render"]))
        self.gpu_ren_chk.toggled.connect(self._gpu_render_toggled)
        lay.addWidget(self.gpu_ren_chk)
        self.gpu_hint = QLabel(objectName="hint", wordWrap=True)
        lay.addWidget(self.gpu_hint)
        self.gpu_state = QLabel(objectName="hint", wordWrap=True)
        lay.addWidget(self.gpu_state)

        # sound
        lay, self.sec["sound"] = self._section(v)
        self.audio_chk = Switch()
        self.audio_chk.setChecked(bool(self.s["audio"]))
        self.audio_chk.toggled.connect(self._audio_toggled)
        lay.addWidget(self.audio_chk)
        lay.addSpacing(4)
        row = QHBoxLayout()
        self.sync_title = QLabel(objectName="field")
        row.addWidget(self.sync_title, 1)
        self.sync_value = QLabel(objectName="value")
        row.addWidget(self.sync_value)
        lay.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(8)
        self.sync_slider = QSlider(Qt.Orientation.Horizontal)
        self.sync_slider.setRange(-300, 300)
        self.sync_slider.setSingleStep(5)
        self.sync_slider.setPageStep(20)
        self.sync_slider.setValue(int(self.s.get("av_offset", 0)))
        self.sync_slider.valueChanged.connect(self._offset_changed)
        self.sync_slider.sliderReleased.connect(self._save_offset)
        row.addWidget(self.sync_slider, 1)
        self.sync_reset = QToolButton(objectName="ghost")
        self.sync_reset.setCursor(Qt.CursorShape.PointingHandCursor)
        self.sync_reset.clicked.connect(lambda: (self.sync_slider.setValue(0), self._save_offset()))
        row.addWidget(self.sync_reset)
        lay.addLayout(row)
        self.sync_hint = QLabel(objectName="hint", wordWrap=True)
        lay.addWidget(self.sync_hint)
        self.fast_chk = Switch()
        self.fast_chk.setChecked(bool(self.s.get("picture_first")))
        self.fast_chk.toggled.connect(self._picture_first_toggled)
        lay.addSpacing(4)
        lay.addWidget(self.fast_chk)
        self.fast_hint = QLabel(objectName="hint", wordWrap=True)
        lay.addWidget(self.fast_hint)
        self.sync_now = QLabel(objectName="value", wordWrap=True)
        lay.addWidget(self.sync_now)

        # help
        lay, self.sec["help"] = self._section(v)
        logrow = QHBoxLayout()
        logrow.setSpacing(8)
        self.log_btn = QToolButton(checkable=True)
        self.log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_log_btn = QToolButton()
        self.copy_log_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.copy_log_btn.clicked.connect(self._copy_log)
        logrow.addWidget(self.log_btn)
        logrow.addWidget(self.copy_log_btn)
        logrow.addStretch(1)
        lay.addLayout(logrow)
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(400)
        self.log_view.setMinimumHeight(220)
        self.log_view.setVisible(False)
        self.log_btn.toggled.connect(self.log_view.setVisible)
        lay.addWidget(self.log_view)
        self.about = QLabel(objectName="hint", wordWrap=True)
        lay.addWidget(self.about)
        v.addStretch(1)

        scroll = QScrollArea()
        scroll.setWidget(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        outer.addWidget(scroll, 1)

        footer = QFrame(objectName="footer")
        fl = QVBoxLayout(footer)
        fl.setContentsMargins(16, 12, 16, 14)
        fl.setSpacing(6)
        self.apply_btn = QPushButton(objectName="primary")
        self.apply_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self.apply_btn.clicked.connect(self._apply)
        fl.addWidget(self.apply_btn)
        self.apply_note = QLabel(objectName="hint", wordWrap=True)
        self.apply_note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        fl.addWidget(self.apply_note)
        outer.addWidget(footer)
        return panel

    def t(self, key, **kw):
        return tr(self.s["lang"], key, **kw)

    def _retranslate(self):
        for btn in self.lang_group.buttons():
            btn.setChecked(btn.property("lang") == self.s["lang"])
        self.clean_btn.setText(self.t("clean"))
        self.clean_btn.setToolTip(self.t("clean_tip"))
        self.settings_btn.setText("⚙  " + self.t("settings"))
        self.panel_title.setText(self.t("settings"))
        for k, w in self.sec.items():
            w.setText(self.t("sec_" + k).upper())
        for k, l in self.lbl.items():
            l.setText(self.t(k))
        self.res_hint.setText(self.t("res_hint"))
        self.codec_hint.setText(self.t("codec_hint"))
        self.gpu_dec_chk.setText(self.t("gpu_decode"))
        self.gpu_ren_chk.setText(self.t("gpu_render"))
        self.gpu_hint.setText(self.t("gpu_hint"))
        self.audio_chk.setText(self.t("audio"))
        self.audio_chk.updateGeometry()
        self.apply_btn.setText(self.t("apply"))
        self.sync_title.setText(self.t("sync"))
        self.sync_hint.setText(self.t("sync_hint"))
        self.sync_reset.setText(self.t("reset"))
        self.fast_chk.setText(self.t("picture_first"))
        self.fast_hint.setText(self.t("picture_first_hint"))
        self.sync_slider.setEnabled(not self.s.get("picture_first"))
        self._offset_changed(self.sync_slider.value())
        self.apply_note.setText(self.t("apply_note"))
        self.fw_note.setText(self.t("firewall"))
        self.fw_btn.setText(self.t("fw_fix"))
        self.net_hint.setText(self.t("network_hint"))
        self.net_box.setItemText(0, self.t("network_auto"))
        self.log_btn.setText(self.t("log"))
        self.copy_log_btn.setText(self.t("copy_log"))
        self.about.setText(f"ScreenLink {APP_VERSION} · " + self.t("about"))
        self._tick()

    def _copy_log(self):
        QApplication.clipboard().setText(f"ScreenLink {APP_VERSION} ({sys.platform})\n" + self.log_view.toPlainText())
        self.copy_log_btn.setText(self.t("copied"))
        QTimer.singleShot(1500, lambda: self.copy_log_btn.setText(self.t("copy_log")))

    def _fill_networks(self):
        self.net_box.clear()
        self.net_box.addItem("Auto", "auto")
        try:
            cands = netinfo.lan_candidates()
        except Exception:
            cands = []
        for name, ip in cands:
            self.net_box.addItem(f"{name} · {ip}" if name else ip, ip)
        i = self.net_box.findData(self.s.get("network", "auto"))
        self.net_box.setCurrentIndex(max(0, i))

    def _fix_firewall(self):
        if netinfo.firewall_fix(self.engine.exe):
            self.log_line.emit(time.strftime("[%H:%M:%S] ") + "firewall: allow rule for all networks requested")
            QTimer.singleShot(4000, lambda: None if self.no_engine else self.engine.start(self.s))

    def _audio_toggled(self, on):
        self.s["audio"] = bool(on)
        self.audio.enabled = bool(on)
        if not on:
            self.audio.jb.clear()
        self.store.save()

    def _offset_changed(self, v):
        self.s["av_offset"] = int(v)
        self.sync_value.setText(f"{v:+d} ms" if v else "0 ms")
        self._update_sync()

    def _save_offset(self):
        self.store.save()

    def _lang_changed(self, btn):
        self.s["lang"] = btn.property("lang")
        self.store.save()
        self._retranslate()

    def _apply(self):
        self.s.update(name=self.name_edit.text().strip() or "ScreenLink",
                      resolution=self.res_box.currentData(), fps=self.fps_box.currentData(),
                      codec=self.codec_box.currentData(), network=self.net_box.currentData() or "auto")
        self.store.save()
        self.had_video = False
        self.video.clear()
        if not self.no_engine:
            self.engine.start(self.s)
        self._tick()

    # -- view modes --------------------------------------------------------------------
    def _set_clean(self, on):
        self.bar.setVisible(not on)
        if on:
            self.panel.setVisible(False)
        else:
            self.panel.setVisible(self.settings_btn.isChecked())

    def _toggle_fullscreen(self):
        if self.isFullScreen():
            self.showNormal()
            self._set_clean(False)
        else:
            self._set_clean(True)
            self.showFullScreen()

    def _escape(self):
        if self.isFullScreen():
            self.showNormal()
        self._set_clean(False)

    def _context_menu(self, pos):
        m = QMenu(self)
        m.addAction(self.t("clean"), lambda: self._set_clean(self.bar.isVisible()))
        m.addAction(self.t("fullscreen"), self._toggle_fullscreen)
        m.exec(self.video.mapToGlobal(pos))

    # -- status ------------------------------------------------------------------------
    def _append_log(self, line):
        self.log_view.appendPlainText(line)

    def _tick(self):
        self._update_sync()
        name = self.s["name"]
        now = time.monotonic()
        live = self.rtp.last_packet and now - self.rtp.last_packet < 1.0
        if live:
            self.had_video = True
            self.lost_since = None
            state, text = "streaming", self.t("streaming")
        elif not self.no_engine and not self.engine.available():
            state, text = "error", self.t("engine_missing")
        elif not self.no_engine and self.engine.crash_code is not None:
            state, text = "error", self.t("engine_crash")
            if not self.settings_btn.isChecked():       # show the details once
                self.settings_btn.setChecked(True)
                self.log_btn.setChecked(True)
        elif not self.no_engine and self.engine.last_error and not self.engine.running():
            state, text = "error", self.t("engine_error")
        elif self.had_video:
            self.lost_since = self.lost_since or now
            state, text = "lost", self.t("lost")
            if now - self.lost_since > 30:          # give up on the frozen frame
                self.had_video = False
                self.video.clear()
        else:
            state, text = "waiting", self.t("waiting")

        bg, fg = PILL[state]
        self.pill.setText("●  " + text)
        self.pill.setStyleSheet(f"background:{bg}; color:{fg};")
        if live and self.src_size[0]:
            codec = "H.265" if self.rtp.depack.codec == "hevc" else "H.264"
            self.stats.setText(f"{self.src_size[0]}×{self.src_size[1]} · {codec} · "
                               + self.t("fps_label", fps=self.decoder.fps) + " · " + self._gpu_text())
        else:
            self.stats.setText("")
        state_txt = self.t("gpu_now", dec=self._dec_text(), ren=self._ren_text())
        if self.s.get("gpu_render") and not self.gl_ok:
            state_txt += f" ({self.gl_desc})"
        self.gpu_state.setText(state_txt)
        hold = self.video.delay_ms if self.video is not None else 0.0
        self.sync_now.setText(self.t("hold_now", ms=hold) if live and hold >= 5 else "")
        self.video.set_banner(self.t("lost_banner", name=name) if state == "lost" else "")
        self._log_health(now)
        if state == "error" and not self.no_engine and self.engine.crash_code is not None:
            from airplay import explain_exit
            self.video.set_overlay(self.t("engine_crash"), kind="error",
                                   notes=[(self.t("engine_crash_hint"), "bad"),
                                          (explain_exit(self.engine.crash_code), "muted")])
            return
        steps = [self.t("how1"), self.t("how2"), self.t("how3", name=self.engine.advertised_name())]
        notes = []
        if not self.no_engine and self.engine.lan:
            ip = self.engine.lan[1]
            if self.engine.mdns_ok:
                notes.append((self.t("net_ok", ip=ip), "good"))
            elif self.engine.mdns_ok is False:
                notes.append((self.t("net_bad", ip=ip), "warn"))
            if sys.platform == "win32":
                notes.append((self.t("net_fw"), "muted"))
        self.video.set_overlay(self.t("how_title"), steps, notes, footer=self.t("how4"),
                               subtitle=self.t("how_sub"))

    def _dec_text(self):
        d = self.decoder
        if d.hw_active or (d.hw_name and not self.src_size[0]):
            return d.hw_name.upper()
        if not self.src_size[0] and self.s.get("gpu_decode"):
            return "GPU (auto)"                  # decided when the picture starts
        return "CPU"

    def _ren_text(self):
        return "OpenGL" if self.video is not None and self.video.gpu else "CPU"

    def _gpu_text(self):
        dec, ren = self._dec_text(), self._ren_text()
        if dec == "CPU" and ren == "CPU":
            return "CPU"
        return "GPU " + " + ".join(x for x in (dec if dec != "CPU" else "", ren if ren != "CPU" else "") if x)

    def _log_health(self, now):
        """Every 30 s while mirroring, note anything that went wrong (for Copy log)."""
        if now - getattr(self, "_health_t", 0) < 30:
            return
        self._health_t = now
        h = (self.rtp.depack.lost, self.decoder.restarts, self.audio.jb.underruns)
        if h != getattr(self, "_health", (0, 0, 0)):
            self._health = h
            self._append_log(time.strftime("[%H:%M:%S] ") +
                             f"health: rtp packets lost {h[0]}, decoder restarts {h[1]}, "
                             f"audio underruns {h[2]}, audio cushion {self.audio.jb.target_ms:.0f} ms, "
                             f"picture held {self.video.delay_ms:.0f} ms for sync, decode {self.decoder.decode_ms:.1f} ms, "
                             f"{self._gpu_text()}")

    def closeEvent(self, e):
        self.store.save()
        self.engine.stop()
        self.audio.stop()
        self.rtp.stop()
        super().closeEvent(e)


def main():
    # Python lets one thread hold the interpreter for 5 ms by default; the sound card
    # callback must not wait that long behind the video thread (audible as crackles)
    sys.setswitchinterval(0.001)
    # OpenGL drawing must not wait for the screen refresh (adds up to a frame of delay)
    from PySide6.QtGui import QSurfaceFormat
    fmt = QSurfaceFormat.defaultFormat()
    fmt.setSwapInterval(0)
    QSurfaceFormat.setDefaultFormat(fmt)
    # the picture widget can be swapped between OpenGL and CPU while running
    QApplication.setAttribute(Qt.ApplicationAttribute.AA_ShareOpenGLContexts)
    app = QApplication(sys.argv)
    app.setApplicationName("ScreenLink")
    app.setStyleSheet(STYLE + arrow_style())
    w = MainWindow(no_engine="--no-engine" in sys.argv)
    if "--settings" in sys.argv:
        w.settings_btn.setChecked(True)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
