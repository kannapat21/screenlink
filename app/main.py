#!/usr/bin/env python3
"""ScreenLink: AirPlay screen-mirroring receiver for streaming iPhone games.

Open the app, then on the iPhone: Control Center → Screen Mirroring → ScreenLink.
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QAction, QIcon, QKeySequence
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFormLayout, QFrame, QHBoxLayout,
                               QLabel, QLineEdit, QMainWindow, QMenu, QPlainTextEdit, QPushButton,
                               QScrollArea, QSlider, QToolButton, QVBoxLayout, QWidget)

sys.path.insert(0, str(Path(__file__).resolve().parent))
from airplay import AirPlayEngine, base_dir, data_dir  # noqa: E402
from i18n import default_lang, tr  # noqa: E402
from audio import AudioPlayer  # noqa: E402
from rtp import RtpReceiver  # noqa: E402
from video import Decoder, VideoWidget  # noqa: E402
import netinfo  # noqa: E402

APP_VERSION = "2.2.0"
DEFAULTS = {"name": "ScreenLink", "resolution": "1080p", "fps": 60, "codec": "h264",
            "audio": True, "av_offset": 0, "network": "auto", "lang": default_lang()}

STYLE = """
QMainWindow, QWidget#root { background: #0e1116; }
QWidget { color: #e8edf3; font-size: 13px; }
QFrame#bar { background: #161b22; border-bottom: 1px solid #252c36; }
QFrame#panel { background: #161b22; border-left: 1px solid #252c36; }
QLabel#title { font-size: 16px; font-weight: 700; }
QLabel#muted, QLabel#hint { color: #8b96a5; }
QLabel#hint { font-size: 11px; }
QLabel#pill { border-radius: 11px; padding: 3px 12px; font-weight: 600; }
QComboBox, QLineEdit { background: #0f141a; border: 1px solid #2a313c; border-radius: 8px; padding: 5px 8px; }
QComboBox QAbstractItemView { background: #161b22; selection-background-color: #2a313c; }
QPushButton, QToolButton { background: #2a313c; border: 0; border-radius: 8px; padding: 6px 12px; }
QPushButton:hover, QToolButton:hover { background: #343c48; }
QPushButton#primary { background: #4f8cff; color: white; font-weight: 600; }
QPushButton#primary:hover { background: #5f98ff; }
QToolButton:checked { background: #4f8cff; color: white; }
QPlainTextEdit { background: #0b0e12; border: 1px solid #252c36; border-radius: 8px; font-family: monospace; font-size: 11px; color: #b9c3cf; }
QCheckBox::indicator { width: 16px; height: 16px; }
"""

PILL = {
    "streaming": ("#173d2a", "#2fbf71"),
    "waiting": ("#1b2a45", "#7fa9ff"),
    "lost": ("#45331a", "#f0a63a"),
    "error": ("#451c1a", "#ff7b72"),
}


class SettingsStore:
    def __init__(self):
        self.path = data_dir() / "settings.json"
        self.data = dict(DEFAULTS)
        try:
            self.data.update(json.loads(self.path.read_text(encoding="utf-8")))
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
        self.decoder = Decoder()
        self.src_size = (0, 0)
        self.decoder.frame_ready.connect(lambda img, w, h: setattr(self, "src_size", (w, h)))
        self.rtp = self._open_rtp()
        self.audio = self._open_audio()
        self.audio.enabled = bool(self.s["audio"])
        self.engine = AirPlayEngine(self.rtp.port, self.audio.port, on_log=self.log_line.emit)
        self.no_engine = no_engine
        self.had_video = False
        self.lost_since = None

        self._build_ui()
        self.log_line.connect(self._append_log)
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
        audio_path = self.audio.path_latency_ms if playing_audio else 0.0
        rel = audio_path - self.decoder.decode_ms - user     # how much later video must be
        self.video.delay_ms = max(0.0, rel)
        self.audio.set_extra_delay(max(0.0, -rel) if playing_audio else 0.0)

    # -- UI --------------------------------------------------------------------------
    def _build_ui(self):
        root = QWidget(objectName="root")
        v = QVBoxLayout(root)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        self.bar = QFrame(objectName="bar")
        b = QHBoxLayout(self.bar)
        b.setContentsMargins(14, 8, 14, 8)
        b.setSpacing(12)
        logo = QLabel()
        icon = base_dir() / "app" / "icon.png"
        if icon.exists():
            logo.setPixmap(QIcon(str(icon)).pixmap(28, 28))
        b.addWidget(logo)
        b.addWidget(QLabel("ScreenLink", objectName="title"))
        self.pill = QLabel(objectName="pill")
        b.addWidget(self.pill)
        self.stats = QLabel(objectName="muted")
        b.addWidget(self.stats)
        b.addStretch(1)
        self.lang_box = QComboBox()
        self.lang_box.addItem("ไทย", "th")
        self.lang_box.addItem("English", "en")
        self.lang_box.setCurrentIndex(0 if self.s["lang"] == "th" else 1)
        self.lang_box.currentIndexChanged.connect(self._lang_changed)
        b.addWidget(self.lang_box)
        self.clean_btn = QPushButton()
        self.clean_btn.clicked.connect(lambda: self._set_clean(True))
        b.addWidget(self.clean_btn)
        self.settings_btn = QToolButton(checkable=True)
        self.settings_btn.toggled.connect(lambda on: self.panel.setVisible(on))
        b.addWidget(self.settings_btn)
        v.addWidget(self.bar)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        self.video = VideoWidget(self.decoder)
        self.video.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.video.customContextMenuRequested.connect(self._context_menu)
        self.video.mouseDoubleClickEvent = lambda e: self._toggle_fullscreen()
        body.addWidget(self.video, 1)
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

    def _build_panel(self):
        panel = QFrame(objectName="panel")
        v = QVBoxLayout(panel)
        v.setContentsMargins(18, 16, 18, 16)
        v.setSpacing(10)
        self.panel_title = QLabel(objectName="title")
        v.addWidget(self.panel_title)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setVerticalSpacing(6)

        self.name_edit = QLineEdit(self.s["name"])
        self.res_box = QComboBox()
        for k, label in (("720p", "720p (1280×720)"), ("1080p", "1080p (1920×1080)"),
                         ("1440p", "1440p (2560×1440)"), ("4k", "4K (3840×2160)")):
            self.res_box.addItem(label, k)
        self.res_box.setCurrentIndex(max(0, self.res_box.findData(self.s["resolution"])))
        self.fps_box = QComboBox()
        self.fps_box.addItem("60 fps", 60)
        self.fps_box.addItem("30 fps", 30)
        self.fps_box.setCurrentIndex(0 if int(self.s["fps"]) == 60 else 1)
        self.codec_box = QComboBox()
        self.codec_box.addItem("H.264", "h264")
        self.codec_box.addItem("H.265 / HEVC", "hevc")
        self.codec_box.setCurrentIndex(0 if self.s["codec"] == "h264" else 1)
        self.audio_chk = QCheckBox()
        self.audio_chk.setChecked(bool(self.s["audio"]))
        self.net_box = QComboBox()
        self._fill_networks()

        self.lbl = {k: QLabel() for k in ("name", "resolution", "fps", "codec", "network")}
        self.res_hint = QLabel(objectName="hint", wordWrap=True)
        self.codec_hint = QLabel(objectName="hint", wordWrap=True)
        form.addRow(self.lbl["name"], self.name_edit)
        form.addRow(self.lbl["resolution"], self.res_box)
        form.addRow(self.res_hint)
        form.addRow(self.lbl["fps"], self.fps_box)
        form.addRow(self.lbl["codec"], self.codec_box)
        form.addRow(self.codec_hint)
        form.addRow(self.lbl["network"], self.net_box)
        self.net_hint = QLabel(objectName="hint", wordWrap=True)
        form.addRow(self.net_hint)
        v.addLayout(form)
        v.addWidget(self.audio_chk)
        self.audio_chk.toggled.connect(self._audio_toggled)

        self.sync_title = QLabel()
        v.addWidget(self.sync_title)
        row = QHBoxLayout()
        self.sync_slider = QSlider(Qt.Orientation.Horizontal)
        self.sync_slider.setRange(-300, 300)
        self.sync_slider.setSingleStep(5)
        self.sync_slider.setPageStep(20)
        self.sync_slider.setValue(int(self.s.get("av_offset", 0)))
        self.sync_slider.valueChanged.connect(self._offset_changed)
        self.sync_slider.sliderReleased.connect(self._save_offset)
        row.addWidget(self.sync_slider, 1)
        self.sync_value = QLabel()
        self.sync_value.setMinimumWidth(64)
        row.addWidget(self.sync_value)
        self.sync_reset = QToolButton()
        self.sync_reset.setText("0")
        self.sync_reset.clicked.connect(lambda: (self.sync_slider.setValue(0), self._save_offset()))
        row.addWidget(self.sync_reset)
        v.addLayout(row)
        self.sync_hint = QLabel(objectName="hint", wordWrap=True)
        v.addWidget(self.sync_hint)

        self.apply_btn = QPushButton(objectName="primary")
        self.apply_btn.clicked.connect(self._apply)
        v.addWidget(self.apply_btn)
        self.apply_note = QLabel(objectName="hint", wordWrap=True)
        v.addWidget(self.apply_note)
        self.fw_btn = QPushButton()
        self.fw_btn.setVisible(sys.platform == "win32")
        self.fw_btn.clicked.connect(self._fix_firewall)
        v.addWidget(self.fw_btn)
        self.fw_note = QLabel(objectName="hint", wordWrap=True)
        self.fw_note.setVisible(sys.platform == "win32")
        v.addWidget(self.fw_note)

        self.log_btn = QToolButton(checkable=True)
        self.copy_log_btn = QToolButton()
        self.copy_log_btn.clicked.connect(self._copy_log)
        logrow = QHBoxLayout()
        logrow.addWidget(self.log_btn)
        logrow.addWidget(self.copy_log_btn)
        logrow.addStretch(1)
        v.addLayout(logrow)
        self.log_view = QPlainTextEdit(readOnly=True)
        self.log_view.setMaximumBlockCount(400)
        self.log_view.setMinimumHeight(220)
        self.log_view.setVisible(False)
        self.log_btn.toggled.connect(self.log_view.setVisible)
        v.addWidget(self.log_view, 1)
        v.addStretch(0)
        self.about = QLabel(objectName="hint", wordWrap=True)
        v.addWidget(self.about)
        scroll = QScrollArea()
        scroll.setWidget(panel)
        scroll.setWidgetResizable(True)
        scroll.setFixedWidth(340)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        return scroll

    def t(self, key, **kw):
        return tr(self.s["lang"], key, **kw)

    def _retranslate(self):
        self.clean_btn.setText(self.t("clean"))
        self.settings_btn.setText("⚙ " + self.t("settings"))
        self.panel_title.setText(self.t("settings"))
        for k, l in self.lbl.items():
            l.setText(self.t(k))
        self.res_hint.setText(self.t("res_hint"))
        self.codec_hint.setText(self.t("codec_hint"))
        self.audio_chk.setText(self.t("audio"))
        self.apply_btn.setText(self.t("apply"))
        self.sync_title.setText(self.t("sync"))
        self.sync_hint.setText(self.t("sync_hint"))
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

    def _lang_changed(self):
        self.s["lang"] = self.lang_box.currentData()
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
        m.addAction("Fullscreen (F11)", self._toggle_fullscreen)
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
                               + self.t("fps_label", fps=self.decoder.fps))
        else:
            self.stats.setText("")
        self.video.set_banner(self.t("lost_banner", name=name) if state == "lost" else "")
        if state == "error" and not self.no_engine and self.engine.crash_code is not None:
            from airplay import explain_exit
            self.video.set_overlay(self.t("engine_crash"),
                                   [self.t("engine_crash_hint"), explain_exit(self.engine.crash_code)])
            return
        lines = [self.t("how1"), self.t("how2"), self.t("how3", name=self.engine.advertised_name()), ""]
        if not self.no_engine and self.engine.lan:
            ip = self.engine.lan[1]
            if self.engine.mdns_ok:
                lines.append(self.t("net_ok", ip=ip))
            elif self.engine.mdns_ok is False:
                lines.append(self.t("net_bad", ip=ip))
            if sys.platform == "win32":
                lines.append(self.t("net_fw"))
            lines.append("")
        lines.append(self.t("how4"))
        self.video.set_overlay(self.t("how_title"), lines)

    def closeEvent(self, e):
        self.store.save()
        self.engine.stop()
        self.audio.stop()
        self.rtp.stop()
        super().closeEvent(e)


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("ScreenLink")
    app.setStyleSheet(STYLE)
    w = MainWindow(no_engine="--no-engine" in sys.argv)
    if "--settings" in sys.argv:
        w.settings_btn.setChecked(True)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
