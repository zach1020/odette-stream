from multiprocessing import freeze_support
if __name__ == "__main__":
    freeze_support()
    # GitHub's Python distribution embeds CA paths belonging to the build host.
    # Use the Mac's trusted certificates for both Twitch HTTPS and WebSockets.
    import truststore
    truststore.inject_into_ssl()
import os
import subprocess
import sys
import threading
import time
import webbrowser
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QEvent, QObject, Signal, QTimer, Qt, QLockFile
from PySide6.QtGui import QAction, QColor, QIcon, QKeySequence
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QSystemTrayIcon,
    QVBoxLayout,
    QWidget,
)
from local_llm import any_server_ready, ensure_local_no_proxy, find_ollama_binary
from neon import (
    AutochromePlate,
    BODY_FONT,
    DISPLAY_FONT,
    DotButton,
    FleuronDivider,
    LanternCanvas,
    LanternSwitch,
    MenuEntryButton,
    MicHoldButton,
    MoreButton,
    ProductionRowButton,
    WaveformWidget,
    build_stylesheet,
    create_swan_icon,
    load_lantern_fonts,
    palette_for,
)
from studio import DATA, Desk
from twitch import Twitch, default_reminder_text
import updater
from voice import Voice, ROOT
from wake import Listener, llm_is_addressed

IPC_NAME = "studio.odette.stream.ipc"
TRAY_LOG_SLOTS = 10


def _activate_macos_app():
    """Bring the macOS app to the foreground when reopened from menu bar, Dock, or IPC."""
    if sys.platform != "darwin":
        return
    try:
        import ctypes
        import ctypes.util
        objc_path = ctypes.util.find_library("objc")
        appkit_path = ctypes.util.find_library("AppKit")
        if not objc_path or not appkit_path:
            return
        ctypes.cdll.LoadLibrary(appkit_path)
        objc = ctypes.cdll.LoadLibrary(objc_path)
        objc.objc_getClass.restype = ctypes.c_void_p
        objc.objc_getClass.argtypes = [ctypes.c_char_p]
        objc.sel_registerName.restype = ctypes.c_void_p
        objc.sel_registerName.argtypes = [ctypes.c_char_p]
        objc.objc_msgSend.restype = ctypes.c_void_p
        objc.objc_msgSend.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        ns_app_cls = objc.objc_getClass(b"NSApplication")
        shared_sel = objc.sel_registerName(b"sharedApplication")
        ns_app = objc.objc_msgSend(ns_app_cls, shared_sel)
        if not ns_app:
            return
        activate_sel = objc.sel_registerName(b"activateIgnoringOtherApps:")
        send_bool = ctypes.CFUNCTYPE(None, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_bool)(("objc_msgSend", objc))
        send_bool(ns_app, activate_sel, True)
    except Exception:
        pass


class _AppReopenFilter(QObject):
    """Reopen Odette's main window when the macOS Dock icon is clicked while hidden."""

    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.ready_at = time.monotonic() + 1.2

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.ApplicationActivate:
            now = time.monotonic()
            if now >= self.ready_at and now - getattr(self.window, "_last_hidden_at", 0.0) > 0.6:
                if not self.window.isVisible():
                    QTimer.singleShot(0, self.window.show_window)
        return False


class _ComposerInput(QLineEdit):
    """Bottom-bordered composer input emitting focus change signals for quick chips."""

    focusedChanged = Signal(bool)

    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.focusedChanged.emit(True)

    def focusOutEvent(self, event):
        super().focusOutEvent(event)
        self.focusedChanged.emit(False)


class Events(QObject):
    done = Signal(object)
    hotkey = Signal(str)
    notice = Signal(str)
    wake = Signal(str)
    heard = Signal(str)
    chat = Signal(str, str, str)


def _rule(name="lineRule"):
    line = QFrame()
    line.setObjectName(name)
    line.setFrameShape(QFrame.Shape.NoFrame)
    return line


def _centered_column(parent=None, max_width=640):
    outer = QWidget(parent)
    row = QHBoxLayout(outer)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(0)
    row.addStretch(1)
    inner = QWidget()
    inner.setMaximumWidth(max_width)
    inner.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
    row.addWidget(inner, 100)
    row.addStretch(1)
    return outer, inner


class Window(QMainWindow):
    def __init__(self, desk):
        super().__init__()
        ensure_local_no_proxy()
        load_lantern_fonts(ROOT)
        self.desk = desk
        self.theme = desk.cfg.get("theme", "oled")
        if self.theme not in ("oled", "sepia"):
            self.theme = "oled"
        self.events = Events()
        self.events.done.connect(lambda fn: fn())
        self.events.hotkey.connect(self.key_event)
        self.events.notice.connect(self.notice)
        self.events.wake.connect(self.woken)
        self.events.heard.connect(self.on_voice_heard)
        self.events.chat.connect(self.on_twitch_chat)
        self.listener = None
        self.pending_voice = []
        self.activity_log = deque(maxlen=40)
        self.transcript = deque(maxlen=36)
        self._live_has_reply = False
        self._live_meta_text = "ready"
        self._live_reply_text = "Say “Hey, Odette, are we good?”"
        self._quitting = False
        self._shutdown_done = False
        self._last_hidden_at = 0.0
        self._rehearsal_playing = False
        self.ipc_server = None
        self.chat_speech = ThreadPoolExecutor(max_workers=1, thread_name_prefix="odette-chat-tts")
        self.tray = None
        self.tray_menu = None
        self._themed_widgets = []
        self._production_rows = []
        self._settings_tab_buttons = {}
        self._cadence_buttons = {}
        self._theme_buttons = {}

        self.twitch = Twitch(desk, self.events.notice.emit, on_chat=self.events.chat.emit)
        self.desk.twitch_clip = self.twitch.create_clip
        self.replay_stream_start = 0
        self.voice = Voice(desk.cfg.get("voice_volume", 85))
        self.voice.device = desk.cfg.get("local_mic") or None
        self.muted = bool(desk.cfg.get("muted", False))
        self._unmuted_volume = max(5, int(desk.cfg.get("unmuted_volume", self.voice.volume or 85)))
        if self.muted:
            self.voice.volume = 0
        self.helper = None
        self.busy = False
        self.pairing = False

        self.setWindowTitle("Odette Stream")
        self.setMinimumSize(560, 560)
        self.resize(820, 860)
        icon_path = ROOT / "Odette.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))

        self.canvas = LanternCanvas(self.theme)
        self._themed_widgets.append(self.canvas)
        self.setCentralWidget(self.canvas)
        root_lay = QVBoxLayout(self.canvas)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # Compatibility status labels (kept synced for tray & notices)
        self.status = QLabel("Personal stream desk")
        self.chat_status = QLabel("")

        self.stack = QStackedWidget()
        root_lay.addWidget(self.stack)

        self.pages = {}
        self.pages["conversation"] = self._build_conversation_page()
        self.pages["production"] = self._build_production_page()
        self.pages["tonight"] = self._build_tonight_page()
        self.pages["settings"] = self._build_settings_page()
        self.pages["rehearsal"] = self._build_rehearsal_page()
        self.pages["guide"] = self._build_guide_page()
        self.pages["updates"] = self._build_updates_page()

        for page in self.pages.values():
            self.stack.addWidget(page)

        self._build_more_menu()
        self.apply_theme(self.theme, persist=False)
        self.go("conversation")

        self.refresh()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(1500)
        self.wave_poll = QTimer(self)
        self.wave_poll.timeout.connect(self._sync_waveforms)
        self.wave_poll.start(160)
        self.stream_poll = QTimer(self)
        self.stream_poll.timeout.connect(self.check_stream)
        self.stream_poll.start(15000)
        self.checking_stream = False
        if not self.desk.cfg.get("opened"):
            self.go("guide")
            self.desk.settings(opened=True)
        self.launch_hotkey()
        self.setup_menubar()
        self.setup_tray()
        self.setup_ipc()
        QTimer.singleShot(500, lambda: self.listening(self.handsfree.isChecked()))
        self.chat_model = None
        if not any_server_ready():
            binary = find_ollama_binary()
            if binary is not None:
                self.chat_model = subprocess.Popen(
                    [str(binary), "serve"],
                    env={**os.environ, "OLLAMA_HOST": "127.0.0.1:11439"},
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        if "channel" in self.twitch.tokens:
            self.connect_chat()

    # ------------------------------------------------------------------
    # Page builders (La Lanterne)
    # ------------------------------------------------------------------

    def _subpage_shell(self, title):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        head_outer, head_inner = _centered_column()
        hl = QVBoxLayout(head_inner)
        hl.setContentsMargins(28, 20, 28, 0)
        hl.setSpacing(12)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(12)
        back = QPushButton("← CONVERSATION")
        back.setObjectName("backLink")
        back.setCursor(Qt.CursorShape.PointingHandCursor)
        back.clicked.connect(lambda: self.go("conversation"))
        back.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        bar.addWidget(back, 1)
        heading = QLabel(title)
        heading.setObjectName("pageTitle")
        heading.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(heading, 0)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        bar.addWidget(spacer, 1)
        hl.addLayout(bar)
        hl.addWidget(_rule("headerRule"))
        v.addWidget(head_outer)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        body_outer, body_inner = _centered_column()
        body_lay = QVBoxLayout(body_inner)
        body_lay.setContentsMargins(28, 24, 28, 40)
        body_lay.setSpacing(18)
        body_lay.setAlignment(Qt.AlignmentFlag.AlignTop)
        scroll.setWidget(body_outer)
        v.addWidget(scroll, 1)
        return page, body_lay

    def _build_conversation_page(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)

        # Top header
        head_outer, head_inner = _centered_column()
        hl = QVBoxLayout(head_inner)
        hl.setContentsMargins(28, 20, 28, 0)
        hl.setSpacing(12)
        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(12)

        self.indicator = DotButton("Starting", "ink2", self.theme)
        self._themed_widgets.append(self.indicator)
        self.indicator.setToolTip("Toggle hands-free listening")
        self.indicator.clicked.connect(lambda: self.handsfree.setChecked(not self.handsfree.isChecked()))
        left_wrap = QWidget()
        lw = QHBoxLayout(left_wrap)
        lw.setContentsMargins(0, 0, 0, 0)
        lw.addWidget(self.indicator)
        lw.addStretch()
        bar.addWidget(left_wrap, 1)

        brand = QLabel("Odette")
        brand.setObjectName("wordmark")
        brand.setAlignment(Qt.AlignmentFlag.AlignCenter)
        bar.addWidget(brand, 0)

        right_wrap = QWidget()
        rw = QHBoxLayout(right_wrap)
        rw.setContentsMargins(0, 0, 0, 0)
        rw.setSpacing(14)
        rw.addStretch()
        self.header_channel = QPushButton("chat offline")
        self.header_channel.setCursor(Qt.CursorShape.PointingHandCursor)
        self.header_channel.setStyleSheet("QPushButton { border: none; background: transparent; padding: 2px 0; font-size: 13px; }")
        self.header_channel.clicked.connect(lambda: self.open_settings_tab("twitch"))
        rw.addWidget(self.header_channel)
        self.more_btn = MoreButton(self.theme)
        self._themed_widgets.append(self.more_btn)
        self.more_btn.clicked.connect(self.toggle_more_menu)
        rw.addWidget(self.more_btn)
        bar.addWidget(right_wrap, 1)

        hl.addLayout(bar)
        hl.addWidget(_rule("headerRule"))
        v.addWidget(head_outer)

        # Scrollable conversation body (Tonight fleuron + log + Autochrome speech plate)
        self.conv_scroll = QScrollArea()
        self.conv_scroll.setWidgetResizable(True)
        self.conv_scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll_outer, scroll_inner = _centered_column()
        conv_lay = QVBoxLayout(scroll_inner)
        conv_lay.setContentsMargins(28, 20, 28, 20)
        conv_lay.setSpacing(16)

        tonight_hdr = QVBoxLayout()
        tonight_hdr.setSpacing(2)
        tonight_hdr.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        tonight_lbl = QLabel("Tonight")
        tonight_lbl.setObjectName("tonightHeading")
        tonight_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tonight_hdr.addWidget(tonight_lbl)
        fleuron = FleuronDivider(self.theme)
        self._themed_widgets.append(fleuron)
        fleuron_row = QHBoxLayout()
        fleuron_row.addStretch()
        fleuron_row.addWidget(fleuron)
        fleuron_row.addStretch()
        tonight_hdr.addLayout(fleuron_row)
        conv_lay.addLayout(tonight_hdr)

        self.transcript_box = QWidget()
        self.transcript_layout = QVBoxLayout(self.transcript_box)
        self.transcript_layout.setContentsMargins(0, 4, 0, 4)
        self.transcript_layout.setSpacing(14)
        conv_lay.addWidget(self.transcript_box)
        conv_lay.addStretch(1)

        # Live Autochrome Speech Plate
        self.live_plate = AutochromePlate(self.theme)
        self._themed_widgets.append(self.live_plate)
        plate_lay = QVBoxLayout(self.live_plate)
        plate_lay.setContentsMargins(24, 22, 24, 22)
        plate_lay.setSpacing(12)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(10)
        od_tag = QLabel("ODETTE")
        od_tag.setObjectName("odetteTag")
        meta_row.addWidget(od_tag)
        self.live_meta_label = QLabel(self._live_meta_text)
        self.live_meta_label.setObjectName("plateMeta")
        meta_row.addWidget(self.live_meta_label)
        meta_row.addStretch()
        plate_lay.addLayout(meta_row)

        self.output = QLabel(self._live_reply_text)
        self.output.setObjectName("liveQuote")
        self.output.setTextFormat(Qt.TextFormat.PlainText)
        self.output.setWordWrap(True)
        plate_lay.addWidget(self.output)

        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 4, 0, 0)
        controls_row.setSpacing(10)
        self.live_wave = WaveformWidget(self.theme)
        self._themed_widgets.append(self.live_wave)
        controls_row.addWidget(self.live_wave)
        controls_row.addStretch()

        vol_down = QPushButton("−")
        vol_down.setObjectName("volCircle")
        vol_down.setToolTip("Lower voice volume 5%")
        vol_down.setAutoRepeat(True)
        vol_down.clicked.connect(lambda: self.adjust_volume(-5))
        controls_row.addWidget(vol_down)

        self.volume_label = QLabel()
        self.volume_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.volume_label.setMinimumWidth(112)
        controls_row.addWidget(self.volume_label)

        vol_up = QPushButton("+")
        vol_up.setObjectName("volCircle")
        vol_up.setToolTip("Raise voice volume 5%")
        vol_up.setAutoRepeat(True)
        vol_up.clicked.connect(lambda: self.adjust_volume(5))
        controls_row.addWidget(vol_up)

        self.mute_btn = QPushButton("Mute")
        self.mute_btn.setObjectName("pillSmall")
        self.mute_btn.setToolTip("Mute or unmute Odette's voice immediately")
        self.mute_btn.clicked.connect(self.toggle_mute)
        controls_row.addSpacing(4)
        controls_row.addWidget(self.mute_btn)

        plate_lay.addLayout(controls_row)
        conv_lay.addWidget(self.live_plate)

        self.conv_scroll.setWidget(scroll_outer)
        v.addWidget(self.conv_scroll, 1)

        # Bottom composer (quick chips + underline input + circular mic button + shortcut hint)
        foot_outer, foot_inner = _centered_column()
        fl = QVBoxLayout(foot_inner)
        fl.setContentsMargins(28, 4, 28, 18)
        fl.setSpacing(10)

        self.chips_row = QWidget()
        chips_lay = QHBoxLayout(self.chips_row)
        chips_lay.setContentsMargins(0, 0, 0, 0)
        chips_lay.setSpacing(8)
        for text in ("Are we good?", "Clip that", "Take a break", "Next question"):
            chip = QPushButton(text)
            chip.setObjectName("pillChip")
            chip.setCursor(Qt.CursorShape.PointingHandCursor)
            chip.pressed.connect(lambda cmd=text: self._run_chip(cmd))
            chips_lay.addWidget(chip)
        chips_lay.addStretch()
        self.chips_row.setVisible(False)
        fl.addWidget(self.chips_row)

        comp_row = QHBoxLayout()
        comp_row.setSpacing(12)
        self.command = _ComposerInput()
        self.command.setObjectName("composer")
        self.command.setPlaceholderText("Say something to Odette")
        self.command.returnPressed.connect(self.send)
        self.command.focusedChanged.connect(self._update_chips)
        self.command.textChanged.connect(lambda _: self._update_chips(self.command.hasFocus()))
        comp_row.addWidget(self.command, 1)

        self.talk = MicHoldButton(self.theme)
        self._themed_widgets.append(self.talk)
        self.talk.pressed.connect(lambda: self.key_event("down"))
        self.talk.released.connect(lambda: self.key_event("up"))
        comp_row.addWidget(self.talk)
        fl.addLayout(comp_row)

        self.footer_hint = QLabel("Say “Hey, Odette”, or hold ⌃ ⌥ Space to talk.")
        self.footer_hint.setObjectName("noticeStrip")
        self.footer_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.footer_hint.setWordWrap(True)
        fl.addWidget(self.footer_hint)

        v.addWidget(foot_outer)
        self._sync_volume_ui()
        return page

    def _build_more_menu(self):
        self.more_menu = QFrame(self.canvas)
        self.more_menu.setObjectName("moreMenu")
        self.more_menu.setFixedWidth(268)
        shadow = QGraphicsDropShadowEffect(self.more_menu)
        shadow.setBlurRadius(28)
        shadow.setOffset(0, 10)
        shadow.setColor(QColor(0, 0, 0, 90))
        self.more_menu.setGraphicsEffect(shadow)

        ml = QVBoxLayout(self.more_menu)
        ml.setContentsMargins(8, 8, 8, 8)
        ml.setSpacing(2)

        entries = [
            ("Production", "Soundcheck, clips, breaks", "production"),
            ("Tonight", "Notes, viewer questions, replays", "tonight"),
            ("Settings", "Voice, mic, OBS, Twitch, memory", "settings"),
            ("Rehearsal", "Try replies in private", "rehearsal"),
            ("Guide", "", "guide"),
            ("Updates", "", "updates"),
        ]
        for title, sub, target in entries:
            btn = MenuEntryButton(title, sub, self.theme)
            btn.clicked.connect(lambda dest=target: self.go(dest))
            self._themed_widgets.append(btn)
            ml.addWidget(btn)

        ml.addSpacing(4)
        ml.addWidget(_rule("lineRule"))
        ml.addSpacing(4)

        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(12, 4, 8, 4)
        theme_row.setSpacing(6)
        page_lbl = QLabel("Page")
        page_lbl.setStyleSheet("font-size: 16px;")
        theme_row.addWidget(page_lbl)
        theme_row.addStretch()
        for key, label in (("sepia", "Sepia"), ("oled", "OLED dark")):
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, t=key: self.apply_theme(t, persist=True))
            self._theme_buttons[key] = btn
            theme_row.addWidget(btn)
        ml.addLayout(theme_row)

        hide_btn = QPushButton("Hide to menu bar")
        hide_btn.setObjectName("menuItemMuted")
        hide_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        hide_btn.clicked.connect(self._hide_from_menu)
        ml.addWidget(hide_btn)

        self.more_menu.adjustSize()
        self.more_menu.hide()

    def _build_production_page(self):
        page, lay = self._subpage_shell("Production")
        self.prod_status = DotButton("On air", "ok", self.theme)
        self.prod_status.setEnabled(False)
        self._themed_widgets.append(self.prod_status)
        lay.addWidget(self.prod_status)

        actions_wrap = QVBoxLayout()
        actions_wrap.setSpacing(0)
        rows = [
            ("Soundcheck", "Checks the OBS scene, mic signal and replay buffer", "“Are we good?”", "soundcheck"),
            ("Clip that", "Saves a local OBS replay and creates a live Twitch clip", "“Clip that”", "clip that"),
            ("Take a break", "Switches to the break scene and mutes the OBS mic", "“Take a break”", "take a break"),
            ("Return to stream", "Restores the previous scene and mic state", "“I’m back”", "I'm back"),
            ("Current scene", "Reports the OBS program scene", "", "what can they see"),
            ("Next question", "Reads the next viewer !ask from the queue", "", "next question"),
        ]
        for label, sub, cue, cmd in rows:
            btn = ProductionRowButton(label, sub, cue, self.theme)
            btn.clicked.connect(lambda c=cmd: self.owner(c))
            self._production_rows.append(btn)
            self._themed_widgets.append(btn)
            actions_wrap.addWidget(btn)
        lay.addLayout(actions_wrap)

        self.prod_plate = AutochromePlate(self.theme)
        self._themed_widgets.append(self.prod_plate)
        pl = QVBoxLayout(self.prod_plate)
        pl.setContentsMargins(24, 20, 24, 20)
        pl.setSpacing(8)
        m = QHBoxLayout()
        m.setSpacing(10)
        t = QLabel("ODETTE")
        t.setObjectName("odetteTag")
        m.addWidget(t)
        s = QLabel("aloud, to you only")
        s.setObjectName("plateMeta")
        m.addWidget(s)
        m.addStretch()
        pl.addLayout(m)
        self.prod_reply = QLabel("Her answer appears here.")
        self.prod_reply.setObjectName("plateQuoteEmpty")
        self.prod_reply.setWordWrap(True)
        self.prod_reply.setMinimumHeight(64)
        pl.addWidget(self.prod_reply)
        lay.addWidget(self.prod_plate)
        lay.addStretch(1)
        return page

    def _build_tonight_page(self):
        page, lay = self._subpage_shell("Tonight")

        self.tonight_break_badge = DotButton("On break", "warn", self.theme)
        self.tonight_break_badge.setEnabled(False)
        self.tonight_break_badge.setVisible(False)
        self._themed_widgets.append(self.tonight_break_badge)
        lay.addWidget(self.tonight_break_badge)

        s1_hdr = QLabel("REMEMBERED FOR TONIGHT")
        s1_hdr.setObjectName("microLabel")
        lay.addWidget(s1_hdr)
        self.tonight_facts_box = QWidget()
        self.tonight_facts_lay = QVBoxLayout(self.tonight_facts_box)
        self.tonight_facts_lay.setContentsMargins(0, 0, 0, 0)
        self.tonight_facts_lay.setSpacing(6)
        lay.addWidget(self.tonight_facts_box)

        lay.addWidget(_rule())

        self.tonight_q_hdr = QLabel("VIEWER QUESTIONS")
        self.tonight_q_hdr.setObjectName("microLabel")
        lay.addWidget(self.tonight_q_hdr)
        self.tonight_q_box = QWidget()
        self.tonight_q_lay = QVBoxLayout(self.tonight_q_box)
        self.tonight_q_lay.setContentsMargins(0, 0, 0, 0)
        self.tonight_q_lay.setSpacing(6)
        lay.addWidget(self.tonight_q_box)

        lay.addWidget(_rule())

        s3_hdr = QLabel("SAVED REPLAYS")
        s3_hdr.setObjectName("microLabel")
        lay.addWidget(s3_hdr)
        self.tonight_clips_box = QWidget()
        self.tonight_clips_lay = QVBoxLayout(self.tonight_clips_box)
        self.tonight_clips_lay.setContentsMargins(0, 0, 0, 0)
        self.tonight_clips_lay.setSpacing(6)
        lay.addWidget(self.tonight_clips_box)

        lay.addWidget(_rule())

        self.tonight_idle_row = QWidget()
        ir = QHBoxLayout(self.tonight_idle_row)
        ir.setContentsMargins(0, 0, 0, 0)
        ir.setSpacing(10)
        open_btn = QPushButton("Open latest replay")
        open_btn.clicked.connect(self.open_clip)
        ir.addWidget(open_btn)
        end_btn = QPushButton("End session…")
        end_btn.setObjectName("pillDanger")
        end_btn.clicked.connect(self._ask_end_session)
        ir.addWidget(end_btn)
        ir.addStretch()
        lay.addWidget(self.tonight_idle_row)

        self.tonight_confirm_box = QFrame()
        self.tonight_confirm_box.setObjectName("confirmBox")
        cl = QVBoxLayout(self.tonight_confirm_box)
        cl.setContentsMargins(16, 16, 16, 16)
        cl.setSpacing(12)
        msg = QLabel("Clear tonight’s notes and question queue? Replay files are kept.")
        msg.setWordWrap(True)
        msg.setStyleSheet("font-size: 18px;")
        cl.addWidget(msg)
        cr = QHBoxLayout()
        cr.setSpacing(10)
        keep = QPushButton("Keep session")
        keep.clicked.connect(lambda: self._set_end_confirm(False))
        cr.addWidget(keep)
        do_end = QPushButton("End session")
        do_end.setObjectName("pillDanger")
        do_end.clicked.connect(self._confirm_end_session)
        cr.addWidget(do_end)
        cr.addStretch()
        cl.addLayout(cr)
        self.tonight_confirm_box.setVisible(False)
        lay.addWidget(self.tonight_confirm_box)

        lay.addStretch(1)
        return page

    def _switch_row(self, parent_lay, title, subtitle, key, default, on_toggle=None):
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        col = QVBoxLayout()
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(2)
        t = QLabel(title)
        t.setStyleSheet("font-size: 18px; font-weight: 500;")
        col.addWidget(t)
        s = QLabel(subtitle)
        s.setObjectName("italicMuted")
        s.setWordWrap(True)
        col.addWidget(s)
        row.addLayout(col, 1)

        sw = LanternSwitch(self.theme)
        self._themed_widgets.append(sw)
        sw.setChecked(bool(self.desk.cfg.get(key, default)))
        sw.toggled.connect(lambda state, k=key: self.desk.settings(**{k: bool(state)}))
        if on_toggle is not None:
            sw.toggled.connect(on_toggle)
        row.addWidget(sw, 0, Qt.AlignmentFlag.AlignVCenter)
        parent_lay.addLayout(row)
        return sw

    def _build_settings_page(self):
        page, lay = self._subpage_shell("Settings")

        # Sub-tabs bar
        tabs_row = QHBoxLayout()
        tabs_row.setContentsMargins(0, 0, 0, 0)
        tabs_row.setSpacing(22)
        for key, label in (
            ("voice", "Voice"),
            ("audio", "Audio && OBS"),
            ("twitch", "Twitch"),
            ("memory", "Memory"),
            ("app", "App && Vault"),
        ):
            btn = QPushButton(label)
            btn.setObjectName("settingsTab")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, k=key: self.open_settings_tab(k))
            self._settings_tab_buttons[key] = btn
            tabs_row.addWidget(btn)
        tabs_row.addStretch()
        lay.addLayout(tabs_row)

        self.settings_stack = QStackedWidget()
        self.settings_tabs = {}

        # --- Tab 1: Voice ---
        voice_tab = QWidget()
        vl = QVBoxLayout(voice_tab)
        vl.setContentsMargins(0, 4, 0, 0)
        vl.setSpacing(16)
        h1 = QLabel("Listening & speech")
        h1.setObjectName("sectionHeading")
        vl.addWidget(h1)
        self.handsfree = self._switch_row(
            vl, "Listen for “Odette”", "Wakes on “Odette” or “Hey, Odette”", "handsfree", True, self.listening
        )
        self.smart_address = self._switch_row(
            vl, "Smart address detection", "Ignores talk about Odette, in the third person", "smart_address", True, self.toggle_smart_address
        )
        self.spoken = self._switch_row(
            vl, "Speak streamer replies", "Says her replies to you aloud", "spoken", True
        )
        self.speak_chat = self._switch_row(
            vl, "Speak Twitch chat replies", "Says her chat replies aloud as well", "speak_chat", True
        )
        vl.addWidget(_rule())
        h2 = QLabel("Search & safety")
        h2.setObjectName("sectionHeading")
        vl.addWidget(h2)
        self.smart_search = self._switch_row(
            vl, "Smart web search", "Looks up live news and facts when a question needs it", "smart_search", True
        )
        self.search_filter = self._switch_row(
            vl, "PG-13 filter for web searches", "Keeps queries and results safe for a livestream", "search_pg13", True
        )
        vl.addStretch(1)
        self.settings_tabs["voice"] = voice_tab

        # --- Tab 2: Audio & OBS ---
        audio_tab = QWidget()
        al = QVBoxLayout(audio_tab)
        al.setContentsMargins(0, 4, 0, 0)
        al.setSpacing(16)
        ah1 = QLabel("Microphone")
        ah1.setObjectName("sectionHeading")
        al.addWidget(ah1)
        mic_lbl = QLabel("STREAMER MICROPHONE")
        mic_lbl.setObjectName("microLabel")
        al.addWidget(mic_lbl)
        self.local_mic = QComboBox()
        self.local_mic.setObjectName("underline")
        self.local_mic.addItem("System default microphone", None)
        import sounddevice as sd
        try:
            seen = set()
            for device in sd.query_devices():
                name = device["name"]
                if device["max_input_channels"] and name not in seen:
                    seen.add(name)
                    self.local_mic.addItem(name, name)
        except sd.PortAudioError:
            pass
        index = self.local_mic.findData(self.voice.device)
        self.local_mic.setCurrentIndex(max(0, index))
        self.voice.device = self.local_mic.currentData()
        self.local_mic.currentIndexChanged.connect(self.change_mic)
        al.addWidget(self.local_mic)

        al.addWidget(_rule())
        ah2 = QLabel("OBS Studio")
        ah2.setObjectName("sectionHeading")
        al.addWidget(ah2)
        obs_hint = QLabel("In OBS, turn on Tools → WebSocket Server Settings first.")
        obs_hint.setObjectName("italicMuted")
        obs_hint.setWordWrap(True)
        al.addWidget(obs_hint)
        find_row = QHBoxLayout()
        find_btn = QPushButton("Find scenes and microphones")
        find_btn.setObjectName("pillPrimary")
        find_btn.clicked.connect(lambda: self.work(self.desk.setup, self.populate))
        find_row.addWidget(find_btn)
        find_row.addStretch()
        al.addLayout(find_row)

        obs_grid = QHBoxLayout()
        obs_grid.setSpacing(20)
        sc_col = QVBoxLayout()
        sc_col.setSpacing(4)
        sc_lbl = QLabel("BREAK SCENE")
        sc_lbl.setObjectName("microLabel")
        sc_col.addWidget(sc_lbl)
        self.scene = QComboBox()
        self.scene.setObjectName("underline")
        self.scene.addItem(self.desk.cfg.get("break_scene") or "Choose…")
        self.scene.currentTextChanged.connect(lambda s: self.desk.settings(break_scene=s) if s and s != "Choose…" else None)
        sc_col.addWidget(self.scene)
        obs_grid.addLayout(sc_col, 1)

        mc_col = QVBoxLayout()
        mc_col.setSpacing(4)
        mc_lbl = QLabel("OBS MICROPHONE")
        mc_lbl.setObjectName("microLabel")
        mc_col.addWidget(mc_lbl)
        self.mic = QComboBox()
        self.mic.setObjectName("underline")
        self.mic.addItem(self.desk.cfg.get("mic") or "Choose…")
        self.mic.currentTextChanged.connect(lambda s: self.desk.settings(mic=s) if s and s != "Choose…" else None)
        mc_col.addWidget(self.mic)
        obs_grid.addLayout(mc_col, 1)
        al.addLayout(obs_grid)

        prep_row = QHBoxLayout()
        prep_btn = QPushButton("Prepare OBS replays")
        prep_btn.clicked.connect(lambda: self.work(lambda: self.desk.prepare_replay(configure=True), self.notice))
        prep_row.addWidget(prep_btn)
        prep_row.addStretch()
        al.addLayout(prep_row)
        al.addStretch(1)
        self.settings_tabs["audio"] = audio_tab

        # --- Tab 3: Twitch ---
        twitch_tab = QWidget()
        tl = QVBoxLayout(twitch_tab)
        tl.setContentsMargins(0, 4, 0, 0)
        tl.setSpacing(16)
        th1 = QLabel("Twitch account & chat")
        th1.setObjectName("sectionHeading")
        tl.addWidget(th1)

        cid_row = QHBoxLayout()
        cid_row.setSpacing(12)
        cid_col = QVBoxLayout()
        cid_col.setSpacing(2)
        cid_lbl = QLabel("TWITCH APPLICATION CLIENT ID")
        cid_lbl.setObjectName("microLabel")
        cid_col.addWidget(cid_lbl)
        self.client = QLineEdit()
        self.client.setObjectName("underline")
        self.client.setEchoMode(QLineEdit.EchoMode.Password)
        self.client.setAccessibleName("Twitch application client ID")
        self.client.setPlaceholderText("Twitch application configured" if self.saved_client() else "Enter Twitch application client ID")
        cid_col.addWidget(self.client)
        cid_row.addLayout(cid_col, 1)
        get_cid = QPushButton("Get Client ID")
        get_cid.clicked.connect(lambda: webbrowser.open("https://dev.twitch.tv/console/apps/create"))
        cid_row.addWidget(get_cid, 0, Qt.AlignmentFlag.AlignBottom)
        tl.addLayout(cid_row)

        self.pair_status = QLabel()
        self.pair_status.setObjectName("monoOk")
        self.pair_status.setWordWrap(True)
        tl.addWidget(self.pair_status)

        pair_btns = QHBoxLayout()
        pair_btns.setSpacing(10)
        pb = QPushButton("Pair broadcaster")
        pb.clicked.connect(lambda: self.pair("channel"))
        pair_btns.addWidget(pb)
        pbot = QPushButton("Pair optional bot")
        pbot.clicked.connect(lambda: self.pair("bot"))
        pair_btns.addWidget(pbot)
        conn = QPushButton("Connect chat")
        conn.setObjectName("pillPrimary")
        conn.clicked.connect(self.connect_chat)
        pair_btns.addWidget(conn)
        pair_btns.addStretch()
        tl.addLayout(pair_btns)

        self._switch_row(tl, "Accept viewer questions", "Viewers queue a question with !ask", "viewer_questions", True)
        self._switch_row(tl, "Allow viewer replay requests", "Viewers save a replay with !clip", "viewer_clips", False)

        tl.addWidget(_rule())
        th2 = QLabel("Public channel bio")
        th2.setObjectName("sectionHeading")
        tl.addWidget(th2)
        bio_hint = QLabel("Your bio, the streamer’s, not Odette’s. She uses it to answer questions about you.")
        bio_hint.setObjectName("italicMuted")
        bio_hint.setWordWrap(True)
        tl.addWidget(bio_hint)
        self.bio = QPlainTextEdit(self.desk.cfg.get("bio", ""))
        self.bio.setObjectName("lanternBox")
        self.bio.setPlaceholderText("Import from Twitch, or enter channel details to rehearse.")
        self.bio.setMaximumHeight(104)
        tl.addWidget(self.bio)
        bio_row = QHBoxLayout()
        bio_row.setSpacing(10)
        save_bio_btn = QPushButton("Save bio")
        save_bio_btn.setObjectName("pillPrimary")
        save_bio_btn.clicked.connect(self.save_bio)
        bio_row.addWidget(save_bio_btn)
        imp_bio_btn = QPushButton("Import from Twitch")
        imp_bio_btn.clicked.connect(
            lambda: self.work(
                self.twitch.import_bio,
                self.loaded_bio,
                lambda _: self.notice("Twitch bio import failed. Check the account connection."),
            )
        )
        bio_row.addWidget(imp_bio_btn)
        bio_row.addStretch()
        tl.addLayout(bio_row)
        tl.addStretch(1)
        self.settings_tabs["twitch"] = twitch_tab

        # --- Tab 4: Memory & Reminders ---
        mem_tab = QWidget()
        ml = QVBoxLayout(mem_tab)
        ml.setContentsMargins(0, 4, 0, 0)
        ml.setSpacing(16)
        mh1 = QLabel("Viewer memory")
        mh1.setObjectName("sectionHeading")
        ml.addWidget(mh1)
        self._switch_row(
            ml,
            "Remember viewers with their consent",
            "Opt in with !rememberme, see it with !mymemory, erase with !forgetme",
            "viewer_memory",
            True,
        )
        self.memory_count_lbl = QLabel("CONSENTED VIEWERS, 0")
        self.memory_count_lbl.setObjectName("microLabel")
        ml.addWidget(self.memory_count_lbl)
        self.memory_status = QLabel("No viewers have opted in yet.")
        self.memory_status.setObjectName("tonightItem")
        self.memory_status.setWordWrap(True)
        ml.addWidget(self.memory_status)

        self.mem_clear_row = QWidget()
        mcr = QHBoxLayout(self.mem_clear_row)
        mcr.setContentsMargins(0, 0, 0, 0)
        clear_mem_btn = QPushButton("Clear viewer memories…")
        clear_mem_btn.setObjectName("pillDanger")
        clear_mem_btn.clicked.connect(self._ask_clear_memories)
        mcr.addWidget(clear_mem_btn)
        mcr.addStretch()
        ml.addWidget(self.mem_clear_row)

        self.mem_confirm_box = QFrame()
        self.mem_confirm_box.setObjectName("confirmBox")
        mcl = QVBoxLayout(self.mem_confirm_box)
        mcl.setContentsMargins(16, 16, 16, 16)
        mcl.setSpacing(12)
        self.mem_confirm_msg = QLabel("Erase saved memories and chat history for all consented viewers?")
        self.mem_confirm_msg.setWordWrap(True)
        self.mem_confirm_msg.setStyleSheet("font-size: 18px;")
        mcl.addWidget(self.mem_confirm_msg)
        mc_btns = QHBoxLayout()
        mc_btns.setSpacing(10)
        keep_m = QPushButton("Keep memories")
        keep_m.clicked.connect(lambda: self._set_mem_confirm(False))
        mc_btns.addWidget(keep_m)
        wipe_m = QPushButton("Erase all")
        wipe_m.setObjectName("pillDanger")
        wipe_m.clicked.connect(self._confirm_clear_memories)
        mc_btns.addWidget(wipe_m)
        mc_btns.addStretch()
        mcl.addLayout(mc_btns)
        self.mem_confirm_box.setVisible(False)
        ml.addWidget(self.mem_confirm_box)

        ml.addWidget(_rule())
        mh2 = QLabel("Live chat reminders")
        mh2.setObjectName("sectionHeading")
        ml.addWidget(mh2)
        self.reminders_sw = self._switch_row(
            ml,
            "Remind viewers about Odette",
            "Posts in chat while you are live",
            "chat_reminders",
            True,
            self._sync_reminder_enabled,
        )
        cad_lbl = QLabel("CADENCE")
        cad_lbl.setObjectName("microLabel")
        ml.addWidget(cad_lbl)
        cad_row = QHBoxLayout()
        cad_row.setSpacing(8)
        for minutes in (15, 30, 60):
            btn = QPushButton(f"Every {minutes} minutes")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _, m=minutes: self._set_cadence(m))
            self._cadence_buttons[minutes] = btn
            cad_row.addWidget(btn)
        cad_row.addStretch()
        ml.addLayout(cad_row)

        rem_lbl = QLabel("CUSTOM CHAT REMINDER")
        rem_lbl.setObjectName("microLabel")
        ml.addWidget(rem_lbl)
        self.reminder_box = QPlainTextEdit(self.desk.cfg.get("reminder_text", ""))
        self.reminder_box.setObjectName("lanternBox")
        self.reminder_box.setPlaceholderText(default_reminder_text(self.desk.cfg, mention="{mention}"))
        self.reminder_box.setMaximumHeight(96)
        ml.addWidget(self.reminder_box)
        rem_hint = QLabel("Leave blank for the default intro. Use {mention} for Odette’s @handle.")
        rem_hint.setObjectName("italicMuted")
        rem_hint.setWordWrap(True)
        ml.addWidget(rem_hint)
        rem_btns = QHBoxLayout()
        rem_btns.setSpacing(10)
        self.save_rem_btn = QPushButton("Save reminder")
        self.save_rem_btn.setObjectName("pillPrimary")
        self.save_rem_btn.clicked.connect(self.save_reminder)
        rem_btns.addWidget(self.save_rem_btn)
        self.reset_rem_btn = QPushButton("Reset to default")
        self.reset_rem_btn.clicked.connect(self.reset_reminder)
        rem_btns.addWidget(self.reset_rem_btn)
        rem_btns.addStretch()
        ml.addLayout(rem_btns)
        ml.addStretch(1)
        self.settings_tabs["memory"] = mem_tab

        # --- Tab 5: App & Vault ---
        app_tab = QWidget()
        pl = QVBoxLayout(app_tab)
        pl.setContentsMargins(0, 4, 0, 0)
        pl.setSpacing(16)
        ph1 = QLabel("App")
        ph1.setObjectName("sectionHeading")
        pl.addWidget(ph1)
        self._switch_row(
            pl,
            "Start minimized in the menu bar",
            "Headless. Odette waits under the swan icon.",
            "start_in_menubar",
            False,
        )
        pl.addWidget(_rule())
        ph2 = QLabel("Odette Vault")
        ph2.setObjectName("sectionHeading")
        pl.addWidget(ph2)
        vault_row = QHBoxLayout()
        vault_row.setSpacing(12)
        vc = QVBoxLayout()
        vc.setSpacing(2)
        vlbl = QLabel("LOCATION")
        vlbl.setObjectName("microLabel")
        vc.addWidget(vlbl)
        vpath = QLabel(str(self.desk.vault.root).replace(str(Path.home()), "~"))
        vpath.setObjectName("monoText")
        vc.addWidget(vpath)
        vault_row.addLayout(vc, 1)
        open_v = QPushButton("Open Odette Vault")
        open_v.clicked.connect(self.open_vault)
        vault_row.addWidget(open_v)
        pl.addLayout(vault_row)
        pl.addStretch(1)
        self.settings_tabs["app"] = app_tab

        for w in self.settings_tabs.values():
            self.settings_stack.addWidget(w)
        lay.addWidget(self.settings_stack)
        self._sync_cadence_ui()
        self._sync_reminder_enabled(self.reminders_sw.isChecked())
        self.open_settings_tab("voice", navigate=False)
        return page

    def _build_rehearsal_page(self):
        page, lay = self._subpage_shell("Rehearsal")
        warn = QLabel("LOCAL PREVIEW. NEVER POSTS TO LIVE TWITCH CHAT.")
        warn.setObjectName("warnBanner")
        lay.addWidget(warn)

        h1 = QLabel("Try a viewer message")
        h1.setObjectName("sectionHeading")
        lay.addWidget(h1)

        in_row = QHBoxLayout()
        in_row.setSpacing(20)
        vc = QVBoxLayout()
        vc.setSpacing(2)
        vl = QLabel("VIEWER")
        vl.setObjectName("microLabel")
        vc.addWidget(vl)
        self.sample_viewer = QLineEdit("Practice viewer")
        self.sample_viewer.setObjectName("underline")
        vc.addWidget(self.sample_viewer)
        in_row.addLayout(vc, 1)

        mc = QVBoxLayout()
        mc.setSpacing(2)
        ml = QLabel("MESSAGE")
        ml.setObjectName("microLabel")
        mc.addWidget(ml)
        self.sample = QLineEdit("@Odette what are we doing tonight?")
        self.sample.setObjectName("underline")
        self.sample.returnPressed.connect(self.preview)
        mc.addWidget(self.sample)
        in_row.addLayout(mc, 2)
        lay.addLayout(in_row)

        # Two tidy rows of quick-fill chips
        chip_texts = [
            "!rememberme",
            "@Odette what’s in the news?",
            "@Odette what do you remember about me?",
            "!forgetme",
            "@Odette what’s your name?",
        ]
        for chunk in (chip_texts[:3], chip_texts[3:]):
            cr = QHBoxLayout()
            cr.setSpacing(8)
            for txt in chunk:
                b = QPushButton(txt)
                b.setObjectName("rehearsalChip")
                b.setCursor(Qt.CursorShape.PointingHandCursor)
                b.clicked.connect(lambda _, s=txt: self._pick_rehearsal_chip(s))
                cr.addWidget(b)
            cr.addStretch()
            lay.addLayout(cr)

        try_row = QHBoxLayout()
        try_btn = QPushButton("Try text reply")
        try_btn.setObjectName("pillPrimary")
        try_btn.clicked.connect(self.preview)
        try_row.addWidget(try_btn)
        try_row.addStretch()
        lay.addLayout(try_row)

        self.rehearsal_plate = AutochromePlate(self.theme)
        self._themed_widgets.append(self.rehearsal_plate)
        rpl = QVBoxLayout(self.rehearsal_plate)
        rpl.setContentsMargins(24, 20, 24, 20)
        rpl.setSpacing(8)
        rm = QHBoxLayout()
        rm.setSpacing(10)
        rt = QLabel("ODETTE")
        rt.setObjectName("odetteTag")
        rm.addWidget(rt)
        rs = QLabel("local reply")
        rs.setObjectName("plateMeta")
        rm.addWidget(rs)
        rm.addStretch()
        rpl.addLayout(rm)
        self.preview_text = QLabel("Her reply appears here. Nothing leaves this Mac.")
        self.preview_text.setObjectName("plateQuoteEmpty")
        self.preview_text.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_text.setWordWrap(True)
        self.preview_text.setMinimumHeight(64)
        rpl.addWidget(self.preview_text)
        lay.addWidget(self.rehearsal_plate)

        lay.addWidget(_rule())

        h2 = QLabel("Voice check")
        h2.setObjectName("sectionHeading")
        lay.addWidget(h2)
        quote = QLabel("“Hello, I’m Odette. Ready when you are.”")
        quote.setObjectName("tonightItem")
        lay.addWidget(quote)

        self.rehearsal_wave = WaveformWidget(self.theme)
        self._themed_widgets.append(self.rehearsal_wave)
        lay.addWidget(self.rehearsal_wave)

        hear_row = QHBoxLayout()
        self.hear_btn = QPushButton("Hear Odette")
        self.hear_btn.clicked.connect(self._toggle_rehearsal_voice)
        hear_row.addWidget(self.hear_btn)
        hear_row.addStretch()
        lay.addLayout(hear_row)

        tip = QLabel("Plays on this Mac only. For a full check, wear headphones, make an OBS test recording, and try the global shortcut ⌃ ⌥ Space.")
        tip.setObjectName("italicMuted")
        tip.setWordWrap(True)
        lay.addWidget(tip)
        lay.addStretch(1)
        return page

    def _build_guide_page(self):
        page, lay = self._subpage_shell("Guide")
        chapters = [
            (
                "I",
                "Talk to Odette",
                "Say “Hey, Odette” and she listens, hands-free. She can tell being spoken to from being spoken about, and stays quiet for the latter. To talk on demand, hold ⌃ ⌥ Space. Her voice runs from 0 to 200%, and “Odette, mute” silences her at once.",
                None,
                None,
            ),
            (
                "II",
                "Ask about news and live facts",
                "Just ask: “What’s in the news?” or “When does GTA 6 come out?” She decides when to look something up, on Google News or Bing, with an optional PG-13 filter for the stream.",
                None,
                None,
            ),
            (
                "III",
                "Connect OBS and save moments",
                "Turn on the WebSocket server in OBS. “Take a break” switches to your break scene and mutes the mic, “I’m back” restores both, and “Clip that” saves a local replay and a live Twitch clip.",
                None,
                None,
            ),
            (
                "IV",
                "Connect Twitch and chat replies",
                "Add your public Client ID, pair the broadcaster and an optional bot. Viewers who write @Odette get an answer in chat, spoken aloud by default. Reminders are yours to word, and she remembers a viewer only by consent: !rememberme, !mymemory, !forgetme.",
                "Open Settings",
                lambda: self.go("settings"),
            ),
            (
                "V",
                "The Vault and the menu bar",
                "Say “Odette, save to your vault…” for a permanent note. Sessions and daily logs sync to ~/Documents/Odette Vault. Close the window and she keeps running under the swan in the menu bar.",
                "Open Rehearsal",
                lambda: self.go("rehearsal"),
            ),
        ]
        for idx, (roman, title, body, link_text, link_fn) in enumerate(chapters):
            if idx > 0:
                lay.addWidget(_rule())
            row = QHBoxLayout()
            row.setSpacing(16)
            num = QLabel(roman)
            num.setObjectName("romanNum")
            num.setFixedWidth(48)
            num.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            row.addWidget(num, 0, Qt.AlignmentFlag.AlignTop)

            col = QVBoxLayout()
            col.setSpacing(6)
            h = QLabel(title)
            h.setObjectName("sectionHeading")
            col.addWidget(h)
            p = QLabel(body)
            p.setWordWrap(True)
            col.addWidget(p)
            if link_text and link_fn:
                lnk = QPushButton(link_text)
                lnk.setObjectName("inlineLink")
                lnk.setCursor(Qt.CursorShape.PointingHandCursor)
                lnk.clicked.connect(link_fn)
                lr = QHBoxLayout()
                lr.setContentsMargins(0, 0, 0, 0)
                lr.addWidget(lnk)
                lr.addStretch()
                col.addLayout(lr)
            row.addLayout(col, 1)
            lay.addLayout(row)
        lay.addStretch(1)
        return page

    def _build_updates_page(self):
        page, lay = self._subpage_shell("Updates")
        box = QVBoxLayout()
        box.setContentsMargins(0, 40, 0, 40)
        box.setSpacing(18)
        box.setAlignment(Qt.AlignmentFlag.AlignHCenter)

        hdr = QLabel("INSTALLED BUILD")
        hdr.setObjectName("microLabel")
        hdr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(hdr)

        self.update_commit_lbl = QLabel("preview")
        self.update_commit_lbl.setObjectName("monoText")
        self.update_commit_lbl.setStyleSheet("font-size: 15px;")
        self.update_commit_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(self.update_commit_lbl)

        self.update_status = QLabel("Odette checks GitHub for a newer release.")
        self.update_status.setObjectName("plateQuote")
        self.update_status.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status.setWordWrap(True)
        self.update_status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_status.setMinimumHeight(66)
        self.update_status.setMaximumWidth(440)
        box.addWidget(self.update_status)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        self.update_control = QPushButton("Check for Updates")
        self.update_control.setObjectName("pillPrimaryLarge")
        self.update_control.clicked.connect(self.update_action)
        btn_row.addWidget(self.update_control)
        btn_row.addStretch()
        box.addLayout(btn_row)

        self.update_detail = QLabel("")
        self.update_detail.setObjectName("monoMuted")
        self.update_detail.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.update_detail.setMinimumHeight(18)
        box.addWidget(self.update_detail)

        lay.addLayout(box)
        lay.addStretch(1)

        self.release = None
        self.staged_update = None
        try:
            self.bundle = updater.installed_app()
            commit = updater.metadata(self.bundle).get("OdetteBuildCommit", "")
            self.update_commit_lbl.setText(commit[:8] or "preview")
            self.update_status.setText("Odette checks GitHub for a newer release.")
        except (updater.UpdateError, OSError, ValueError):
            self.bundle = None
            self.update_commit_lbl.setText("source")
            self.update_status.setText("Open the installed Mac app to check for updates.")
            self.update_control.setEnabled(False)
        failure = DATA / "update-failed"
        if failure.exists():
            self.update_status.setText("The last restart could not install the update. Check for updates to retry.")
            failure.unlink(missing_ok=True)
        return page

    # ------------------------------------------------------------------
    # Navigation, theme, and menus
    # ------------------------------------------------------------------

    def go(self, name):
        self.close_more_menu()
        if name in self.pages:
            self.stack.setCurrentWidget(self.pages[name])
            if name == "tonight":
                self._set_end_confirm(False)
                self._rebuild_tonight()

    def open_settings_tab(self, tab_key, navigate=True):
        if navigate:
            self.go("settings")
        if tab_key not in self.settings_tabs:
            return
        self.settings_stack.setCurrentWidget(self.settings_tabs[tab_key])
        for key, btn in self._settings_tab_buttons.items():
            btn.setObjectName("settingsTabActive" if key == tab_key else "settingsTab")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def toggle_more_menu(self):
        if self.more_menu.isVisible():
            self.close_more_menu()
        else:
            self._position_more_menu()
            self.more_menu.raise_()
            self.more_menu.show()

    def close_more_menu(self):
        if hasattr(self, "more_menu") and self.more_menu.isVisible():
            self.more_menu.hide()

    def _position_more_menu(self):
        if not hasattr(self, "more_btn") or not hasattr(self, "more_menu"):
            return
        pt = self.more_btn.mapTo(self.canvas, self.more_btn.rect().bottomRight())
        x = max(12, min(self.canvas.width() - self.more_menu.width() - 12, pt.x() - self.more_menu.width()))
        y = pt.y() + 8
        self.more_menu.move(x, y)

    def _hide_from_menu(self):
        self.close_more_menu()
        self.hide_window()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "more_menu") and self.more_menu.isVisible():
            self._position_more_menu()

    def mousePressEvent(self, event):
        if hasattr(self, "more_menu") and self.more_menu.isVisible():
            pos = event.position().toPoint()
            if not self.more_menu.geometry().contains(pos):
                btn_rect = self.more_btn.rect()
                btn_tl = self.more_btn.mapTo(self.canvas, btn_rect.topLeft())
                btn_geom = btn_rect.translated(btn_tl)
                if not btn_geom.contains(pos):
                    self.close_more_menu()
        super().mousePressEvent(event)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and hasattr(self, "more_menu") and self.more_menu.isVisible():
            self.close_more_menu()
            return
        super().keyPressEvent(event)

    def apply_theme(self, theme_name, persist=True):
        theme_name = "sepia" if theme_name == "sepia" else "oled"
        self.theme = theme_name
        if persist:
            self.desk.settings(theme=theme_name)
        app = QApplication.instance()
        if app is not None:
            app.setStyleSheet(build_stylesheet(theme_name))
        for w in self._themed_widgets:
            if hasattr(w, "set_theme"):
                w.set_theme(theme_name)
        for key, btn in self._theme_buttons.items():
            btn.setObjectName("pillSmallActive" if key == theme_name else "pillSmall")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        self._sync_volume_ui()
        self._sync_cadence_ui()
        self._render_transcript()
        self._rebuild_tonight()
        self._refresh_header_channel()

    def _update_chips(self, focused):
        if hasattr(self, "chips_row"):
            self.chips_row.setVisible(bool(focused) and not self.command.text().strip())

    def _run_chip(self, text):
        self.command.clear()
        self.command.clearFocus()
        self.chips_row.setVisible(False)
        self.owner(text)

    # ------------------------------------------------------------------
    # Transcript & live speech plate
    # ------------------------------------------------------------------

    def _append_transcript(self, kind, who, meta, text):
        clean = " ".join(str(text or "").split())
        if not clean:
            return
        self.transcript.append((kind, who, meta, clean))
        self._render_transcript()

    def _promote_live_to_transcript(self, fallback_meta="to you only"):
        if self._live_has_reply and self._live_reply_text:
            meta = self._live_meta_text.replace("speaking now, ", "")
            if meta in ("speaking now", "ready", "muted", ""):
                meta = fallback_meta
            self.transcript.append(("odette", "Odette", meta, self._live_reply_text))

    def _set_live_reply(self, text, meta="speaking now, to you only"):
        clean = " ".join(str(text or "").split())
        if not clean:
            return
        self._live_has_reply = True
        self._live_reply_text = clean
        self._live_meta_text = meta
        self.output.setText(clean)
        self._sync_live_meta()
        if hasattr(self, "prod_reply"):
            self.prod_reply.setObjectName("plateQuote")
            self.prod_reply.style().unpolish(self.prod_reply)
            self.prod_reply.style().polish(self.prod_reply)
            self.prod_reply.setText(clean)
        self._render_transcript()

    def _sync_live_meta(self):
        if not hasattr(self, "live_meta_label"):
            return
        eff_muted = bool(getattr(self, "muted", False)) or self.voice.volume == 0
        self.live_meta_label.setText("muted" if eff_muted else self._live_meta_text)

    def _render_transcript(self):
        if not hasattr(self, "transcript_layout"):
            return
        while self.transcript_layout.count():
            item = self.transcript_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        p = palette_for(self.theme)
        styles = {
            "you": (p["ink"], BODY_FONT, "normal", 18, p["ink"]),
            "viewer": (p["viewer"], BODY_FONT, "normal", 18, p["ink"]),
            "odette": (p["odette"], DISPLAY_FONT, "italic", 22, p["ink"]),
            "ignored": (p["ink2"], BODY_FONT, "italic", 17, p["ink2"]),
        }
        if not self.transcript:
            empty = QLabel("Quiet for now. Say “Hey, Odette” or type below.")
            empty.setObjectName("italicMuted")
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.transcript_layout.addWidget(empty)
        else:
            for kind, who, meta, text in self.transcript:
                who_c, ff, fs, sz, tc = styles.get(kind, styles["you"])
                row_w = QWidget()
                rl = QHBoxLayout(row_w)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(16)
                rl.setAlignment(Qt.AlignmentFlag.AlignTop)

                left = QWidget()
                left.setFixedWidth(108)
                ll = QVBoxLayout(left)
                ll.setContentsMargins(0, 2, 0, 0)
                ll.setSpacing(1)
                w_lbl = QLabel(who.upper())
                w_lbl.setStyleSheet(
                    f"font-family: '{BODY_FONT}', 'Georgia', serif; font-size: 12px; "
                    f"letter-spacing: 1.6px; font-weight: 500; color: {who_c}; background: transparent;"
                )
                ll.addWidget(w_lbl)
                m_lbl = QLabel(meta)
                m_lbl.setStyleSheet(
                    f"font-family: '{BODY_FONT}', 'Georgia', serif; font-size: 13px; "
                    f"font-style: italic; color: {p['ink2']}; background: transparent;"
                )
                ll.addWidget(m_lbl)
                rl.addWidget(left, 0, Qt.AlignmentFlag.AlignTop)

                body = QLabel(text)
                body.setTextFormat(Qt.TextFormat.PlainText)
                body.setWordWrap(True)
                body.setStyleSheet(
                    f"font-family: '{ff}', 'Baskerville', 'Georgia', serif; "
                    f"font-style: {fs}; font-size: {sz}px; color: {tc}; background: transparent;"
                )
                rl.addWidget(body, 1)
                self.transcript_layout.addWidget(row_w)

        if hasattr(self, "conv_scroll"):
            QTimer.singleShot(
                0,
                lambda: self.conv_scroll.verticalScrollBar().setValue(
                    self.conv_scroll.verticalScrollBar().maximum()
                ),
            )

    def _sync_waveforms(self):
        speaking = self.voice.speaking.is_set()
        muted = bool(getattr(self, "muted", False)) or self.voice.volume == 0
        if hasattr(self, "live_wave"):
            self.live_wave.set_state(running=speaking, muted=muted)
        if hasattr(self, "rehearsal_wave"):
            self.rehearsal_wave.set_state(running=(self._rehearsal_playing and speaking), muted=muted)

    # ------------------------------------------------------------------
    # Helpers, notices, and worker threads
    # ------------------------------------------------------------------

    def populate(self, lists):
        for box, values in zip((self.scene, self.mic), lists):
            old = box.currentText()
            box.blockSignals(True)
            box.clear()
            box.addItems(["Choose…"] + values)
            box.setCurrentText(old if old in values else "Choose…")
            box.blockSignals(False)
        self.notice("OBS connected. Choose a break scene and microphone.")

    def notice(self, text):
        msg = str(text)[:420]
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setText(msg)
        if hasattr(self, "footer_hint"):
            self.footer_hint.setText(msg if msg and msg != "Ready" else "Say “Hey, Odette”, or hold ⌃ ⌥ Space to talk.")

    def work(self, fn, success, fail=None):
        def run():
            try:
                value = fn()
                self.events.done.emit(lambda: success(value))
            except Exception as exc:
                self.events.done.emit(lambda msg=str(exc): (fail or self.notice)(msg))
        threading.Thread(target=run, daemon=True).start()

    # ------------------------------------------------------------------
    # Updates
    # ------------------------------------------------------------------

    def update_action(self):
        if self.staged_update is not None:
            try:
                updater.restart(self.bundle, self.staged_update)
            except OSError:
                self.update_status.setText("Odette could not start the installer. Try restarting again.")
                return
            self.quit_app()
            return

        downloading = self.release is not None
        self.update_control.setEnabled(False)
        self.update_control.setText("Downloading…" if downloading else "Checking…")
        self.update_status.setText("Downloading and verifying Odette…" if downloading else "Checking GitHub…")

        def run():
            try:
                if downloading:
                    return updater.prepare(self.bundle, self.release)
                return updater.check(self.bundle)
            except updater.UpdateError:
                raise
            except Exception:
                raise updater.UpdateError("Update failed. Check your connection and available disk space, then try again.") from None

        def finished(result):
            self.update_control.setEnabled(True)
            if downloading:
                self.staged_update = result
                self.update_control.setText("Restart and Update")
                self.update_status.setText("Verified and staged.")
                self.update_detail.setText("Restarting briefly disconnects chat and the mic.")
            elif result is None:
                self.update_control.setText("Check for Updates")
                self.update_status.setText("You have the latest published release.")
                self.update_detail.setText("")
            else:
                self.release = result
                self.update_status.setText("A newer build is ready.")
                self.update_detail.setText(f"{result.commit[:8]} · {result.size / 1_000_000:.1f} MB")
                self.update_control.setText("Download Update")

        def failed(message):
            self.release = None
            self.update_status.setText(message)
            self.update_detail.setText("")
            self.update_control.setText("Check for Updates")
            self.update_control.setEnabled(True)

        self.work(run, finished, failed)

    # ------------------------------------------------------------------
    # Hotkey, Volume, Mute, Microphone
    # ------------------------------------------------------------------

    def launch_hotkey(self):
        try:
            self.helper = subprocess.Popen([str(ROOT / "odette-hotkey")], stdout=subprocess.PIPE, text=True)
            def monitor():
                for line in self.helper.stdout:
                    self.events.hotkey.emit(line.strip())
                if self.helper.returncode or self.helper.poll():
                    self.events.notice.emit("Global shortcut unavailable. Use the mic button to talk.")
            threading.Thread(target=monitor, daemon=True).start()
        except OSError:
            self.notice("Use the mic button to talk.")

    def _sync_volume_ui(self):
        p = palette_for(self.theme)
        eff = 0 if getattr(self, "muted", False) else self.voice.volume
        if hasattr(self, "volume_label"):
            if eff == 0:
                self.volume_label.setText("Muted")
                self.volume_label.setStyleSheet(f"font-size: 16px; font-weight: 500; color: {p['ink3']};")
            elif eff > 100:
                self.volume_label.setText(f"{eff}%, boosted")
                self.volume_label.setStyleSheet(f"font-size: 16px; font-weight: 500; color: {p['odette2']};")
            else:
                self.volume_label.setText(f"{eff}%")
                self.volume_label.setStyleSheet(f"font-size: 16px; font-weight: 500; color: {p['ink']};")
        if hasattr(self, "mute_btn"):
            self.mute_btn.setText("Unmute" if eff == 0 else "Mute")
            self.mute_btn.setObjectName("pillSmallActive" if eff == 0 else "pillSmall")
            self.mute_btn.style().unpolish(self.mute_btn)
            self.mute_btn.style().polish(self.mute_btn)
        self._sync_live_meta()

    def set_muted(self, muted):
        muted = bool(muted)
        self.muted = muted
        if muted:
            if self.voice.volume > 0:
                self._unmuted_volume = self.voice.volume
            self.voice.volume = 0
            self.voice.stop()
            self.desk.settings(muted=True, voice_volume=0, unmuted_volume=self._unmuted_volume)
            self.notice("Odette is muted.")
        else:
            restored = max(5, int(getattr(self, "_unmuted_volume", 85) or 85))
            self.voice.volume = restored
            self.desk.settings(muted=False, voice_volume=restored)
            self.notice(f"Odette unmuted ({restored}%).")
        self._sync_volume_ui()
        self.update_tray_menu()

    def toggle_mute(self):
        self.set_muted(not self.muted)

    def adjust_volume(self, step):
        base = 0 if self.muted else self.voice.volume
        level = max(0, min(Voice.MAX_VOLUME, base + step))
        if level == 0:
            self.set_muted(True)
            return
        self.muted = False
        self._unmuted_volume = level
        if self.voice.volume != level:
            self.voice.volume = level
            self.desk.settings(muted=False, voice_volume=level, unmuted_volume=level)
            self._sync_volume_ui()
            self.update_tray_menu()

    def change_mic(self):
        self.voice.device = self.local_mic.currentData()
        self.desk.settings(local_mic=self.voice.device)
        self.listening(self.handsfree.isChecked())

    def toggle_smart_address(self, enabled):
        if self.listener is not None:
            self.listener.gate.smart = bool(enabled)

    def open_vault(self):
        self.desk.vault.ensure_structure()
        subprocess.Popen(["open", str(self.desk.vault.root)])

    def listening(self, enabled):
        if self.listener:
            self.listener.close()
            self.listener = None
        if not enabled:
            self.indicator.setText("Push to talk")
            self.indicator.set_color_key("ink2")
            self.update_tray_menu()
            return
        self.listener = Listener(
            self.voice,
            self.events.wake.emit,
            self.events.notice.emit,
            on_heard=self.events.heard.emit,
            smart_address=self.desk.cfg.get("smart_address", True),
            classifier=llm_is_addressed,
        )
        try:
            self.listener.start()
            self.indicator.setText("Listening")
            self.indicator.set_color_key("ok")
            self.notice("Say “Hey, Odette”, or hold ⌃ ⌥ Space to talk.")
            self.update_tray_menu()
        except Exception as exc:
            self.listener.close()
            self.listener = None
            self.indicator.setText("Mic unavailable")
            self.indicator.set_color_key("err")
            self.notice("Enable Microphone access for Odette Stream in System Settings, then toggle listening. " + str(exc))
            self.update_tray_menu()

    # ------------------------------------------------------------------
    # Menu bar, IPC, and Swan tray icon
    # ------------------------------------------------------------------

    def setup_menubar(self):
        bar = self.menuBar()
        window_menu = bar.addMenu("Window")
        show_act = QAction("Show Odette Window", self)
        show_act.setShortcut(QKeySequence("Ctrl+0"))
        show_act.triggered.connect(self.show_window)
        window_menu.addAction(show_act)
        hide_act = QAction("Hide to Menu Bar", self)
        hide_act.triggered.connect(self.hide_window)
        window_menu.addAction(hide_act)
        window_menu.addSeparator()
        quit_act = QAction("Quit Odette Stream", self)
        quit_act.setMenuRole(QAction.MenuRole.QuitRole)
        quit_act.triggered.connect(self.quit_app)
        window_menu.addAction(quit_act)

    def setup_ipc(self):
        QLocalServer.removeServer(IPC_NAME)
        server = QLocalServer(self)
        if server.listen(IPC_NAME):
            server.newConnection.connect(self._handle_ipc)
            self.ipc_server = server

    def _handle_ipc(self):
        if self.ipc_server is None:
            return
        while self.ipc_server.hasPendingConnections():
            conn = self.ipc_server.nextPendingConnection()
            if conn is None:
                continue
            conn.waitForReadyRead(200)
            msg = bytes(conn.readAll()).decode("utf-8", "ignore").strip().lower()
            conn.disconnectFromServer()
            conn.deleteLater()
            if msg in ("", "show"):
                self.show_window()

    def setup_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return
        self.tray = QSystemTrayIcon(create_swan_icon(), self)
        self.tray.setToolTip("Odette Stream · Listening in menu bar")
        menu = QMenu()
        self.tray_menu = menu

        self._tray_header = QAction("Odette", menu)
        self._tray_header.setEnabled(False)
        menu.addAction(self._tray_header)
        self._tray_sub = QAction("Chat offline", menu)
        self._tray_sub.setEnabled(False)
        menu.addAction(self._tray_sub)
        menu.addSeparator()

        self._tray_toggle_win = QAction("Show Odette Window", menu)
        self._tray_toggle_win.triggered.connect(self.toggle_window)
        menu.addAction(self._tray_toggle_win)

        self._tray_mute = QAction("Mute Odette", menu)
        self._tray_mute.setCheckable(True)
        self._tray_mute.triggered.connect(self.set_muted)
        menu.addAction(self._tray_mute)

        self._tray_listen = QAction("Hands-Free Listening (“Odette”)", menu)
        self._tray_listen.setCheckable(True)
        self._tray_listen.triggered.connect(self.handsfree.setChecked)
        menu.addAction(self._tray_listen)

        self._tray_spoken = QAction("Speak Streamer Replies", menu)
        self._tray_spoken.setCheckable(True)
        self._tray_spoken.triggered.connect(self.spoken.setChecked)
        menu.addAction(self._tray_spoken)

        self._tray_speak_chat = QAction("Speak Twitch Chat Replies", menu)
        self._tray_speak_chat.setCheckable(True)
        self._tray_speak_chat.triggered.connect(self.speak_chat.setChecked)
        menu.addAction(self._tray_speak_chat)

        self._tray_vault = QAction("Open Odette Vault", menu)
        self._tray_vault.triggered.connect(self.open_vault)
        menu.addAction(self._tray_vault)

        menu.addSeparator()
        log_header = QAction("Listened & Chat Log", menu)
        log_header.setEnabled(False)
        menu.addAction(log_header)

        self._tray_log_actions = []
        for _ in range(TRAY_LOG_SLOTS):
            act = QAction("", menu)
            act.setVisible(False)
            act.triggered.connect(self.show_window)
            menu.addAction(act)
            self._tray_log_actions.append(act)

        self._tray_empty_log = QAction("No heard speech or chat yet", menu)
        self._tray_empty_log.setEnabled(False)
        menu.addAction(self._tray_empty_log)

        self._tray_clear_log = QAction("Clear Log", menu)
        self._tray_clear_log.setVisible(False)
        self._tray_clear_log.triggered.connect(self.clear_activity)
        menu.addAction(self._tray_clear_log)

        menu.addSeparator()
        quit_act = QAction("Quit Odette Stream", menu)
        quit_act.triggered.connect(self.quit_app)
        menu.addAction(quit_act)

        menu.aboutToShow.connect(self.update_tray_menu)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(self._tray_activated)
        self.update_tray_menu()
        self.tray.show()

    def _tray_activated(self, reason):
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.show_window()

    def hide_window(self):
        self._last_hidden_at = time.monotonic()
        self.close_more_menu()
        self.hide()
        self.update_tray_menu()

    def show_window(self):
        self.setWindowState((self.windowState() & ~Qt.WindowState.WindowMinimized) | Qt.WindowState.WindowActive)
        self.show()
        self.showNormal()
        self.raise_()
        self.activateWindow()
        _activate_macos_app()
        self.update_tray_menu()

    def toggle_window(self):
        if self.isVisible() and not self.isMinimized():
            self.hide_window()
        else:
            self.show_window()

    def record_activity(self, kind, text):
        clean = " ".join(str(text or "").split())
        if not clean:
            return
        stamp = datetime.now().strftime("%H:%M")
        entry = f"[{stamp}] {kind}: {clean}"
        self.activity_log.append(entry)
        if kind != "Heard" and hasattr(self.desk, "vault"):
            try:
                self.desk.vault.append_log(kind, clean)
            except Exception:
                pass
        self.update_tray_menu()

    def clear_activity(self):
        self.activity_log.clear()
        self.transcript.clear()
        self._render_transcript()
        self.update_tray_menu()

    def on_voice_heard(self, text):
        self.record_activity("Heard", text)
        if "(talking about me — ignored)" in text:
            clean = text.replace("(talking about me — ignored)", "").strip()
            self._append_transcript("ignored", "Overheard", "not to her", clean)

    def speak_chat_reply(self, text):
        if not text or getattr(self, "_shutdown_done", False):
            return
        executor = getattr(self, "chat_speech", None)
        if executor is None:
            self.work(lambda: self.voice.say(text), lambda _: None)
            return

        def run():
            if getattr(self, "_shutdown_done", False) or getattr(self, "muted", False) is True:
                return
            if hasattr(self, "speak_chat") and not self.speak_chat.isChecked():
                return
            try:
                self.voice.say(text)
            except Exception as exc:
                self.events.notice.emit("Voice playback failed: " + str(exc))

        try:
            executor.submit(run)
        except RuntimeError:
            pass

    def on_twitch_chat(self, chatter, incoming, answer):
        self.record_activity(f"@{chatter}", incoming)
        self.record_activity("Odette", answer)
        if answer:
            stamp = datetime.now().strftime("%H:%M")
            speak_chat = getattr(self, "speak_chat", None)
            should_speak = True if speak_chat is None else bool(speak_chat.isChecked())
            aloud = should_speak and not (getattr(self, "muted", False) is True)
            if isinstance(self, Window):
                self._promote_live_to_transcript()
                self._append_transcript("viewer", chatter, f"{stamp}, in chat", incoming)
                self._set_live_reply(answer, meta="in chat, aloud" if aloud else "in chat")
            elif hasattr(self, "output"):
                self.output.setText(f"@{chatter}: {answer}")
            if aloud:
                self.speak_chat_reply(answer)

    def update_tray_menu(self):
        if self.tray_menu is None:
            return
        status_text = self.indicator.text() if hasattr(self, "indicator") else "Odette"
        chat_text = self.chat_status.text() if hasattr(self, "chat_status") and self.chat_status.text() else "Chat offline"
        self._tray_header.setText(f"Odette · {status_text}")
        self._tray_sub.setText(chat_text[:68])
        self._tray_toggle_win.setText("Hide Odette Window" if (self.isVisible() and not self.isMinimized()) else "Show Odette Window")
        self._tray_mute.setChecked(bool(getattr(self, "muted", False)))
        self._tray_listen.setChecked(self.handsfree.isChecked())
        self._tray_spoken.setChecked(self.spoken.isChecked())
        self._tray_speak_chat.setChecked(self.speak_chat.isChecked())

        recent = list(self.activity_log)[-TRAY_LOG_SLOTS:]
        has_log = bool(recent)
        for idx, act in enumerate(self._tray_log_actions):
            if idx < len(recent):
                item = recent[idx]
                act.setText(item if len(item) <= 78 else item[:75] + "…")
                act.setVisible(True)
            else:
                act.setVisible(False)
        self._tray_empty_log.setVisible(not has_log)
        self._tray_clear_log.setVisible(has_log)

        if self.tray is not None:
            self.tray.setToolTip(f"Odette Stream · {status_text}")

    # ------------------------------------------------------------------
    # Memory & Reminder settings
    # ------------------------------------------------------------------

    def _ask_clear_memories(self):
        count = len(self.desk.memory.consented_viewers())
        if not count:
            self.notice("No viewer memories are saved.")
            return
        self.mem_confirm_msg.setText(
            f"Erase saved memories and chat history for all {count} consented viewer{'s' if count != 1 else ''}?"
        )
        self._set_mem_confirm(True)

    def _set_mem_confirm(self, confirming):
        self.mem_clear_row.setVisible(not confirming)
        self.mem_confirm_box.setVisible(confirming)

    def _confirm_clear_memories(self):
        self.desk.memory.clear_all()
        self._set_mem_confirm(False)
        self.refresh()
        self.notice("Cleared all viewer memories.")

    def _set_cadence(self, minutes):
        self.desk.settings(reminder_minutes=minutes)
        self._sync_cadence_ui()

    def _sync_cadence_ui(self):
        current = self.desk.cfg.get("reminder_minutes", 30)
        for minutes, btn in self._cadence_buttons.items():
            btn.setObjectName("pillSmallActive" if minutes == current else "pillSmall")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    def _sync_reminder_enabled(self, enabled):
        enabled = bool(enabled)
        for btn in self._cadence_buttons.values():
            btn.setEnabled(enabled)
        if hasattr(self, "reminder_box"):
            self.reminder_box.setEnabled(enabled)
        if hasattr(self, "save_rem_btn"):
            self.save_rem_btn.setEnabled(enabled)
        if hasattr(self, "reset_rem_btn"):
            self.reset_rem_btn.setEnabled(enabled)

    # ------------------------------------------------------------------
    # Voice wake, Push-to-talk, and Owner commands
    # ------------------------------------------------------------------

    def woken(self, command):
        if self.listener is None or not self.handsfree.isChecked():
            return
        if not command:
            cue = "Yes? I’m listening."
            if isinstance(self, Window):
                self._set_live_reply(cue, meta="listening, to you only")
            else:
                self.output.setText(cue)
            self.record_activity("Odette", cue)
            if self.spoken.isChecked() and not self.busy and not (getattr(self, "muted", False) is True):
                self.work(lambda: self.voice.say(cue), lambda _: None)
            return
        if self.busy:
            if len(self.pending_voice) < 4:
                self.pending_voice.append(command)
        else:
            self.owner(command, how="aloud")

    def key_event(self, key):
        if self.busy:
            return
        try:
            if key == "down":
                if self.listener:
                    self.listener.manual.set()
                self.voice.start()
                self.talk.set_holding(True)
                self.command.setPlaceholderText("Listening… release to send")
            elif key == "up" and self.voice.stream is not None:
                audio = self.voice.finish()
                if self.listener:
                    self.listener.manual.clear()
                self.talk.set_holding(False)
                self.command.setPlaceholderText("Say something to Odette")
                if audio is not None and len(audio) > 2500 and abs(audio).max() > 0.004:
                    self.busy = True
                    self.notice("Transcribing…")
                    self.work(lambda: self.voice.hear(audio), self.transcribed, self.failed)
                else:
                    self.notice("No speech detected.")
        except Exception as exc:
            self.talk.set_holding(False)
            self.command.setPlaceholderText("Say something to Odette")
            self.failed(str(exc))

    def transcribed(self, text):
        self.busy = False
        if text:
            self.owner(text, how="aloud")
        else:
            self.notice("No words detected.")

    def send(self):
        text = self.command.text().strip()
        if text and not self.busy:
            self.command.clear()
            self.owner(text, how="typed")

    def failed(self, msg):
        self.busy = False
        self.notice(msg)
        if self.listener:
            self.listener.manual.clear()
        if self.pending_voice:
            cmd = self.pending_voice.pop(0)
            QTimer.singleShot(0, lambda: self.owner(cmd, how="aloud"))

    def owner(self, cmd, how="aloud"):
        if self.busy:
            return
        stamp = datetime.now().strftime("%H:%M")
        key = cmd.strip().casefold().replace("’", "'").strip(" .!?")
        if key in ("mute", "mute yourself", "mute odette", "be quiet", "quiet", "stop talking", "shush", "silence"):
            self.record_activity("You", cmd)
            if isinstance(self, Window):
                self._promote_live_to_transcript()
                self._append_transcript("you", "You", f"{stamp}, {how}", cmd)
            self.set_muted(True)
            if isinstance(self, Window):
                self._set_live_reply("Muted.", meta="muted")
            else:
                self.output.setText("Muted.")
            return
        if key in ("unmute", "unmute yourself", "unmute odette", "speak again"):
            self.record_activity("You", cmd)
            if isinstance(self, Window):
                self._promote_live_to_transcript()
                self._append_transcript("you", "You", f"{stamp}, {how}", cmd)
            self.set_muted(False)
            if isinstance(self, Window):
                self._set_live_reply("Unmuted.", meta="to you only")
            else:
                self.output.setText("Unmuted.")
            return
        self.busy = True
        self.notice(cmd)
        self.record_activity("You", cmd)
        if isinstance(self, Window):
            self._promote_live_to_transcript()
            self._append_transcript("you", "You", f"{stamp}, {how}", cmd)
        speak = bool(self.spoken.isChecked()) and not (getattr(self, "muted", False) is True)

        def result(text):
            if isinstance(self, Window):
                self._set_live_reply(text, meta="speaking now, to you only" if speak else "to you only")
            else:
                self.output.setText(text)
            self.record_activity("Odette", text)
            self.refresh()
            if speak:
                def done_speaking(_):
                    if isinstance(self, Window):
                        self._live_meta_text = "to you only"
                        self._sync_live_meta()
                    self.failed("Ready")
                self.work(lambda: self.voice.say(text), done_speaking, self.failed)
            else:
                self.failed("Ready")

        self.work(lambda: self.desk.command(cmd), result, self.failed)

    # ------------------------------------------------------------------
    # Refresh, Tonight list, and OBS stream polling
    # ------------------------------------------------------------------

    def _refresh_header_channel(self):
        if not hasattr(self, "header_channel"):
            return
        p = palette_for(self.theme)
        channel = self.twitch.tokens.get("channel", {}).get("login")
        if not channel:
            self.header_channel.setText("chat offline")
            color = p["ink2"]
        elif self.twitch.connected.is_set():
            self.header_channel.setText(f"#{channel}")
            color = p["viewer"]
        elif self.twitch.running:
            self.header_channel.setText(f"#{channel} · …")
            color = p["warn"]
        else:
            self.header_channel.setText(f"#{channel}")
            color = p["ink2"]
        self.header_channel.setStyleSheet(
            f"QPushButton {{ border: none; background: transparent; padding: 2px 0; "
            f"font-size: 13px; letter-spacing: 0.7px; color: {color}; }}"
        )
        self.header_channel.setToolTip(self.chat_status.text())

    def _rebuild_tonight(self):
        if not hasattr(self, "tonight_facts_lay"):
            return
        with self.desk.lock:
            on_break = bool(self.desk.session.get("break"))
            facts = list(self.desk.session.get("facts", []))
            questions = list(self.desk.session.get("questions", []))
            clips = list(self.desk.session.get("clips", []))

        self.tonight_break_badge.setVisible(on_break)
        if hasattr(self, "prod_status"):
            self.prod_status.setText("On break" if on_break else "On air")
            self.prod_status.set_color_key("warn" if on_break else "ok")

        def clear(lay):
            while lay.count():
                item = lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()

        clear(self.tonight_facts_lay)
        if facts:
            for fact in facts:
                lbl = QLabel(fact)
                lbl.setObjectName("tonightItem")
                lbl.setWordWrap(True)
                self.tonight_facts_lay.addWidget(lbl)
        else:
            empty = QLabel("Nothing remembered yet. Say “Remember for tonight…”")
            empty.setObjectName("italicMuted")
            self.tonight_facts_lay.addWidget(empty)

        self.tonight_q_hdr.setText(f"VIEWER QUESTIONS, {len(questions)} WAITING" if questions else "VIEWER QUESTIONS")
        clear(self.tonight_q_lay)
        p = palette_for(self.theme)
        if questions:
            for q in questions:
                asker, sep, body = q.partition(" asks: ")
                row_w = QWidget()
                rl = QHBoxLayout(row_w)
                rl.setContentsMargins(0, 0, 0, 0)
                rl.setSpacing(10)
                if sep:
                    a_lbl = QLabel(asker.upper())
                    a_lbl.setStyleSheet(
                        f"font-size: 12px; letter-spacing: 1.6px; font-weight: 500; color: {p['viewer']};"
                    )
                    rl.addWidget(a_lbl, 0, Qt.AlignmentFlag.AlignTop)
                    b_lbl = QLabel(body)
                else:
                    b_lbl = QLabel(q)
                b_lbl.setWordWrap(True)
                b_lbl.setStyleSheet("font-size: 18px;")
                rl.addWidget(b_lbl, 1)
                self.tonight_q_lay.addWidget(row_w)
        else:
            empty = QLabel("No viewer !ask questions waiting.")
            empty.setObjectName("italicMuted")
            self.tonight_q_lay.addWidget(empty)

        clear(self.tonight_clips_lay)
        if clips:
            for clip in clips:
                lbl = QLabel(Path(clip).name)
                lbl.setObjectName("monoText")
                self.tonight_clips_lay.addWidget(lbl)
        else:
            empty = QLabel("No saved replays yet.")
            empty.setObjectName("italicMuted")
            self.tonight_clips_lay.addWidget(empty)

    def refresh(self):
        channel = self.twitch.tokens.get("channel", {}).get("login")
        if not channel:
            state = "Chat offline · pair Twitch in Settings to publish replies."
        elif self.twitch.connected.is_set():
            state = f"Chat connected · #{channel}"
        elif self.twitch.running:
            issue = getattr(self.twitch, "connection_issue", "")
            state = f"Chat connecting · #{channel}" + (f" ({issue})" if issue else "")
        else:
            state = f"Chat paired · #{channel} · open Settings to connect"
        self.chat_status.setText("   ".join(filter(None, [state, self.twitch.delivery_issue])))
        self._refresh_header_channel()

        if self.desk.lock.acquire(blocking=False):
            try:
                s = self.desk.session
                rows = (["On break"] if s.get("break") else []) + list(s.get("facts", [])) + list(s.get("questions", [])) + [Path(p).name for p in s.get("clips", [])]
            finally:
                self.desk.lock.release()
            if rows != getattr(self, "rows", None):
                self.rows = rows
                self._rebuild_tonight()

        if self.listener and self.listener.closed.is_set():
            self.indicator.setText("Mic paused")
            self.indicator.set_color_key("warn")
        if not self.pairing and hasattr(self, "pair_status"):
            paired = " · ".join(f"{k.title()} @{v['login']}" for k, v in self.twitch.tokens.copy().items())
            self.pair_status.setText(paired or "Accounts awaiting pairing")
        if hasattr(self, "memory_status"):
            viewers = self.desk.memory.consented_viewers()
            if hasattr(self, "memory_count_lbl"):
                self.memory_count_lbl.setText(f"CONSENTED VIEWERS, {len(viewers)}")
            if viewers:
                names = ", ".join(v["name"] for v in viewers[:8])
                extra = f" (+{len(viewers) - 8} more)" if len(viewers) > 8 else ""
                self.memory_status.setText(f"{names}{extra}")
            else:
                self.memory_status.setText("No viewers have opted in yet.")

    def check_stream(self):
        if self.checking_stream:
            return
        self.checking_stream = True

        def sync():
            with self.desk.obs.connect() as obs:
                status = obs.call("GetStreamStatus")
            with self.desk.lock:
                active = status["outputActive"]
                previous = self.desk.session.get("stream_start", 0)
                start = time.time() - status.get("outputDuration", 0) / 1000 if active else 0
                if previous and (not active or abs(start - previous) > 60):
                    self.desk.session.pop("questions", None)
                    self.desk.session.pop("facts", None)
                if bool(previous) != active or (active and abs(previous - start) > 60):
                    self.desk.session["stream_start"] = start
                    self.desk.persist()
            if not active:
                self.replay_stream_start = 0
            elif self.desk.cfg.get("auto_replay") and abs(start - self.replay_stream_start) > 60:
                self.replay_stream_start = start
                self.desk.prepare_replay()

        def finished(_):
            self.checking_stream = False

        self.work(sync, finished, finished)

    def open_clip(self):
        clips = self.desk.session.get("clips", [])
        if clips and Path(clips[-1]).is_file():
            subprocess.Popen(["open", "-R", clips[-1]])
        else:
            self.notice("No saved replay file available.")

    def _ask_end_session(self):
        if self.desk.session.get("break"):
            self.notice("Return from break before ending the session.")
            return
        self._set_end_confirm(True)

    def _set_end_confirm(self, confirming):
        if hasattr(self, "tonight_idle_row"):
            self.tonight_idle_row.setVisible(not confirming)
        if hasattr(self, "tonight_confirm_box"):
            self.tonight_confirm_box.setVisible(confirming)

    def _confirm_end_session(self):
        with self.desk.lock:
            self.desk.session.pop("facts", None)
            self.desk.session.pop("questions", None)
            self.desk.persist()
        self._set_end_confirm(False)
        self.refresh()
        self.notice("Session notes and question queue cleared.")

    # ------------------------------------------------------------------
    # Twitch pairing, Bio, Reminders, Rehearsal
    # ------------------------------------------------------------------

    def saved_client(self):
        return self.twitch.client or os.getenv("ODETTE_TWITCH_CLIENT_ID", "").strip()

    def pair(self, role):
        if self.pairing or (self.twitch.running and role != "channel"):
            self.notice("Finish the current pairing or restart the app before changing live accounts.")
            return
        client = self.client.text().strip() or self.saved_client()
        if not client:
            self.notice("Enter your Twitch application client ID first.")
            return
        if self.twitch.tokens and client != self.twitch.client:
            self.notice("Use the same Twitch application for both accounts.")
            return
        self.desk.settings(client_id=client)
        self.client.clear()
        self.client.setPlaceholderText("Twitch application configured")
        expected_id = self.twitch.tokens.get("channel", {}).get("id") if self.twitch.running else None
        self.pairing = True

        def failed(_):
            self.pairing = False
            self.notice("Twitch pairing did not finish. Check the account in your browser and try again.")

        def granted(grant):
            code = grant.get("user_code", "")
            hint = f" (code: {code})" if code else ""
            self.pair_status.setText(f"Complete {role} authorization in your browser{hint}.")
            webbrowser.open(grant["verification_uri"])

            def paired(login):
                self.pairing = False
                self.bio.setPlainText(self.desk.cfg.get("bio", ""))
                self.notice("Paired @" + login + " — connecting chat…")
                self.refresh()
                if role == "channel" and not self.twitch.running:
                    self.connect_chat()

            self.work(lambda: self.twitch.pair(role, grant, expected_id), paired, failed)

        self.work(lambda: self.twitch.grant(role), granted, failed)

    def connect_chat(self):
        try:
            self.twitch.start()
        except Exception as exc:
            self.notice(exc)

    def save_bio(self):
        self.desk.settings(bio=self.bio.toPlainText().strip()[:4000])
        self.notice("Channel bio saved.")

    def save_reminder(self):
        text = " ".join(self.reminder_box.toPlainText().split())[:460]
        self.desk.settings(reminder_text=text)
        if text:
            self.reminder_box.setPlainText(text)
            self.notice("Custom chat reminder saved.")
        else:
            self.reminder_box.clear()
            self.notice("Using the default chat reminder.")

    def reset_reminder(self):
        self.reminder_box.clear()
        self.reminder_box.setPlaceholderText(default_reminder_text(self.desk.cfg, mention="{mention}"))
        self.desk.settings(reminder_text="")
        self.notice("Chat reminder reset to default.")

    def loaded_bio(self, bio):
        self.bio.setPlainText(bio)
        self.notice("Imported the broadcaster’s Twitch bio.")

    def _pick_rehearsal_chip(self, text):
        self.sample.setText(text)
        self.preview_text.setObjectName("plateQuoteEmpty")
        self.preview_text.style().unpolish(self.preview_text)
        self.preview_text.style().polish(self.preview_text)
        self.preview_text.setText("Her reply appears here. Nothing leaves this Mac.")

    def _toggle_rehearsal_voice(self):
        if self._rehearsal_playing:
            self.voice.stop()
            self._rehearsal_playing = False
            self.hear_btn.setText("Hear Odette")
            return
        self.hear_odette()

    def hear_odette(self):
        text = "Hello, I'm Odette. Ready when you are."
        self._rehearsal_playing = True
        if hasattr(self, "hear_btn"):
            self.hear_btn.setText("Stop")

        def done(_):
            self._rehearsal_playing = False
            if hasattr(self, "hear_btn"):
                self.hear_btn.setText("Hear Odette")
            self.notice("Voice check complete.")

        self.work(lambda: self.voice.say(text), done, done)

    def preview(self):
        msg = self.sample.text()
        viewer_widget = getattr(self, "sample_viewer", None)
        viewer_raw = viewer_widget.text() if viewer_widget is not None and hasattr(viewer_widget, "text") else "Practice viewer"
        viewer = viewer_raw.strip() if isinstance(viewer_raw, str) and viewer_raw.strip() else "Practice viewer"
        if msg.strip().casefold() == "!clip":
            self.preview_text.setText("Preview only. Live !clip saves a local replay when viewer clips are enabled.")
            return

        def show(answer):
            if hasattr(self.preview_text, "setObjectName"):
                self.preview_text.setObjectName("plateQuote" if answer else "plateQuoteEmpty")
                self.preview_text.style().unpolish(self.preview_text)
                self.preview_text.style().polish(self.preview_text)
            self.preview_text.setText(f"@{viewer}: {answer}" if answer else "No reply. Try tagging @Odette.")
            if answer:
                self.record_activity(f"@{viewer}", msg)
                self.record_activity("Odette", answer)

        self.work(lambda: self.desk.chat(viewer, msg, "Odette"), show)

    # ------------------------------------------------------------------
    # Shutdown & close
    # ------------------------------------------------------------------

    def shutdown(self):
        if self._shutdown_done:
            return
        self._shutdown_done = True
        if self.ipc_server is not None:
            self.ipc_server.close()
            QLocalServer.removeServer(IPC_NAME)
            self.ipc_server = None
        self.twitch.close()
        if self.listener:
            self.listener.close()
        if self.helper:
            self.helper.terminate()
        self.voice.stop()
        self.voice.finish()
        if getattr(self, "chat_speech", None) is not None:
            self.chat_speech.shutdown(wait=False, cancel_futures=True)
        if self.chat_model and self.chat_model.poll() is None:
            self.chat_model.terminate()
        if self.tray is not None:
            self.tray.hide()

    def quit_app(self):
        self._quitting = True
        self.shutdown()
        app = QApplication.instance()
        if app is not None:
            app.quit()

    def closeEvent(self, event):
        if not self._quitting and self.tray is not None and self.tray.isVisible():
            event.ignore()
            self.hide_window()
            return
        self.shutdown()
        super().closeEvent(event)


def self_test():
    from wake import WakeGate
    import numpy as np
    from tempfile import TemporaryDirectory
    voice = Voice()
    speech, rate = voice.render("Odette, next question.")
    sample = np.interp(np.arange(0, len(speech), rate / 16000), np.arange(len(speech)), speech).astype("float32")
    phrase = voice.hear(sample)
    if "question" not in phrase.casefold():
        raise RuntimeError("Speech round trip returned " + phrase)
    with TemporaryDirectory() as tmp:
        desk = Desk(Path(tmp))
        desk.chat("Maya", "!ask Why **Rust**?", "Odette")
        command = WakeGate().accept(phrase, 1)
        assert command and desk.command(command) == "Maya asks: Why Rust?", phrase
    print("Packaged voice, wake name, transcription and question handoff passed.", flush=True)


if __name__ == "__main__":
    if "--self-test" in sys.argv:
        self_test()
        if "--check-network" in sys.argv:
            from urllib.error import HTTPError
            from urllib.request import urlopen
            try:
                urlopen("https://id.twitch.tv/oauth2/validate", timeout=12).close()
            except HTTPError as error:
                if error.code != 401:
                    raise
            print("Twitch HTTPS certificate verified.", flush=True)
        sys.exit(0)
    app = QApplication(sys.argv)
    app.setApplicationName("Odette Stream")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    load_lantern_fonts(ROOT)
    DATA.mkdir(parents=True, exist_ok=True)
    lock = QLockFile(str(DATA / "instance.lock"))
    if lock.tryLock(0):
        desk = Desk()
        window = Window(desk)
        reopen_filter = _AppReopenFilter(window)
        app.installEventFilter(reopen_filter)
        app.aboutToQuit.connect(window.shutdown)
        headless = ("--headless" in sys.argv) or ("--menu-bar" in sys.argv) or bool(desk.cfg.get("start_in_menubar", False))
        if not headless or window.tray is None:
            window.show()
        sys.exit(app.exec())
    else:
        sock = QLocalSocket()
        sock.connectToServer(IPC_NAME)
        if sock.waitForConnected(400):
            sock.write(b"show\n")
            sock.flush()
            sock.waitForBytesWritten(300)
            sock.disconnectFromServer()
