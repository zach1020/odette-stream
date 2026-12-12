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
from datetime import datetime
from pathlib import Path
from PySide6.QtCore import QEvent, QObject, Signal, QTimer, Qt, QLockFile
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import (QApplication, QMainWindow, QWidget, QFrame, QPushButton, QLabel, QTabWidget,
    QPlainTextEdit, QLineEdit, QComboBox, QCheckBox, QListWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QMessageBox, QScrollArea, QSystemTrayIcon, QMenu)
from local_llm import any_server_ready, ensure_local_no_proxy, find_ollama_binary
from studio import DATA, Desk
from twitch import Twitch, default_reminder_text
from voice import Voice, ROOT
import updater
from wake import Listener, llm_is_addressed
from neon import STYLE, LiquidGlassCanvas, bloom, create_swan_icon
from PySide6.QtGui import QAction, QIcon, QKeySequence, QPixmap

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


class Events(QObject):
    done = Signal(object)
    hotkey = Signal(str)
    notice = Signal(str)
    wake = Signal(str)
    heard = Signal(str)
    chat = Signal(str, str, str)


class Window(QMainWindow):
    def __init__(self, desk):
        super().__init__()
        ensure_local_no_proxy()
        self.desk = desk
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
        self._quitting = False
        self._shutdown_done = False
        self._last_hidden_at = 0.0
        self.ipc_server = None
        self.tray = None
        self.tray_menu = None
        self.twitch = Twitch(desk, self.events.notice.emit, on_chat=self.events.chat.emit)
        self.desk.twitch_clip = self.twitch.create_clip
        self.replay_stream_start = 0
        self.voice = Voice(desk.cfg.get("voice_volume", 50))
        self.voice.device = desk.cfg.get("local_mic") or None
        self.muted = bool(desk.cfg.get("muted", False))
        self._unmuted_volume = max(5, int(desk.cfg.get("unmuted_volume", self.voice.volume or 100)))
        if self.muted:
            self.voice.volume = 0
        self.helper = None
        self.busy = False
        self.pairing = False
        self.setWindowTitle("Odette · Stream desk")
        self.setMinimumSize(560, 560)
        self.resize(740, 800)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        shell = LiquidGlassCanvas()
        self.setCentralWidget(shell)
        layout = QVBoxLayout(shell)
        layout.setContentsMargins(24, 18, 24, 18)
        layout.setSpacing(10)
        brand = QLabel("Odette")
        brand.setObjectName("brand")
        head = QHBoxLayout()
        icon_path = ROOT / "Odette.png"
        if icon_path.exists():
            self.setWindowIcon(QIcon(str(icon_path)))
            portrait = QLabel()
            portrait.setPixmap(QPixmap(str(icon_path)).scaled(78,78,Qt.AspectRatioMode.KeepAspectRatio,Qt.TransformationMode.SmoothTransformation))
            head.addWidget(portrait)
        head.addWidget(brand)
        head.addStretch()
        volume = QHBoxLayout()
        volume.setSpacing(2)
        self.volume_label = QLabel()
        self.volume_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.volume_label.setMinimumWidth(92)
        self.volume_label.setText("Muted" if self.muted else f"Voice {self.voice.volume}%")
        for label, delta, description in (("−", -5, "Lower voice volume"), ("+", 5, "Raise voice volume")):
            control = QPushButton(label)
            control.setAccessibleName(description)
            control.setToolTip(description)
            control.setAutoRepeat(True)
            control.setFixedWidth(40)
            control.clicked.connect(lambda _, step=delta:self.adjust_volume(step))
            volume.addWidget(control)
            if delta < 0:
                volume.addWidget(self.volume_label)
        self.mute_btn = QPushButton("Unmute" if self.muted else "Mute")
        self.mute_btn.setToolTip("Mute or unmute Odette's voice immediately")
        self.mute_btn.setFixedWidth(74)
        self.mute_btn.clicked.connect(self.toggle_mute)
        volume.addSpacing(6)
        volume.addWidget(self.mute_btn)
        head.addLayout(volume)
        head.addSpacing(12)
        self.indicator = QLabel("MIC · STARTING")
        self.indicator.setObjectName("listen")
        head.addWidget(self.indicator)
        layout.addLayout(head)
        bloom(brand,"#b90061",18)
        bloom(self.indicator,"#159f47",12)
        self.status = QLabel("Personal stream desk")
        self.status.setWordWrap(True)
        self.status.setObjectName("subtitle")
        layout.addWidget(self.status)
        self.chat_status = QLabel()
        self.chat_status.setTextFormat(Qt.TextFormat.PlainText)
        self.chat_status.setWordWrap(True)
        layout.addWidget(self.chat_status)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs)
        studio = self.page("Studio")
        self.output = QLabel("Say “Hey, Odette, are we good?”")
        self.output.setTextFormat(Qt.TextFormat.PlainText)
        self.output.setObjectName("output")
        self.output.setWordWrap(True)
        studio.addWidget(self.output)
        self.talk = QPushButton("Hold to talk     ⌃ ⌥ Space")
        self.talk.setObjectName("talk")
        bloom(self.talk,"#98245f",13)
        self.talk.pressed.connect(lambda: self.key_event("down"))
        self.talk.released.connect(lambda: self.key_event("up"))
        studio.addWidget(self.talk)
        self.handsfree = self.check(studio,"Listen for “Odette” or “Hey, Odette”","handsfree",True)
        self.handsfree.toggled.connect(self.listening)
        self.smart_address = self.check(studio, "Smart address detection (ignore when talking about Odette)", "smart_address", True)
        self.smart_address.toggled.connect(self.toggle_smart_address)
        self.spoken = self.check(studio, "Speak streamer replies", "spoken", True)
        smart_search = self.check(studio, "Smart web search (auto-search news & live facts)", "smart_search", True)
        smart_search.setToolTip("Automatically looks up live news and factual questions without needing to say 'search for'.")
        search_filter = self.check(studio, "PG-13 filter for web searches", "search_pg13", True)
        search_filter.setToolTip("Applies to voice and chat. When off, unfiltered search results can appear in your channel.")
        self.section(studio,"Production controls")
        grid = QGridLayout()
        for i,(label,cmd) in enumerate([("Soundcheck","soundcheck"),("Clip that","clip that"),("Take a break","take a break"),("Return to stream","I'm back"),("Current scene","what can they see"),("Next question","next question")]):
            btn = QPushButton(label)
            btn.clicked.connect(lambda _,c=cmd:self.owner(c))
            grid.addWidget(btn,i//2,i%2)
        studio.addLayout(grid)
        row = QHBoxLayout()
        self.command = QLineEdit()
        self.command.setPlaceholderText("Remember for tonight, we’re building …")
        row.addWidget(self.command)
        self.button(row,"Send",self.send)
        self.command.returnPressed.connect(self.send)
        studio.addLayout(row)
        self.section(studio,"Listened & chat log")
        log_card = QFrame()
        log_card.setObjectName("glassCard")
        log_layout = QVBoxLayout(log_card)
        log_layout.setContentsMargins(10, 10, 10, 10)
        log_layout.setSpacing(6)
        self.activity_list = QListWidget()
        self.activity_list.setMinimumHeight(96)
        self.activity_list.setMaximumHeight(160)
        self.activity_list.addItem("Heard speech and Twitch @Odette chats appear here (and in the Swan menu bar).")
        log_layout.addWidget(self.activity_list)
        log_actions = QHBoxLayout()
        self.button(log_actions, "Open Odette Vault", self.open_vault)
        log_actions.addStretch()
        self.button(log_actions, "Clear log", self.clear_activity)
        self.button(log_actions, "Hide to menu bar", self.hide_window)
        log_layout.addLayout(log_actions)
        studio.addWidget(log_card)
        self.section(studio,"Session")
        self.items = QListWidget()
        self.items.setMinimumHeight(70)
        self.items.setMaximumHeight(123)
        studio.addWidget(self.items)
        line = QHBoxLayout()
        self.button(line,"Open latest replay",self.open_clip)
        self.button(line,"End session",self.end)
        studio.addLayout(line)

        settings = self.page("Connections")
        self.section(settings,"Streamer microphone")
        self.local_mic = QComboBox()
        self.local_mic.addItem("System default microphone", None)
        import sounddevice as sd
        try:
            seen = set()
            for device in sd.query_devices():
                name = device["name"]
                if device["max_input_channels"] and name not in seen:
                    seen.add(name)
                    self.local_mic.addItem(name,name)
        except sd.PortAudioError:
            pass
        index = self.local_mic.findData(self.voice.device)
        self.local_mic.setCurrentIndex(max(0,index))
        self.voice.device = self.local_mic.currentData()
        self.local_mic.currentIndexChanged.connect(self.change_mic)
        settings.addWidget(self.local_mic)
        self.section(settings,"OBS Studio")
        self.hint(settings,"Open OBS and enable Tools → WebSocket Server Settings. Odette pairs with OBS on this Mac.")
        self.button(settings,"Find scenes and microphones",lambda:self.work(self.desk.setup,self.populate))
        self.scene = self.combo(settings,"Break scene","break_scene")
        self.mic = self.combo(settings,"OBS microphone","mic")
        self.button(settings,"Prepare OBS replays",lambda:self.work(lambda:self.desk.prepare_replay(configure=True),self.notice))
        self.section(settings,"Twitch chat")
        self.hint(settings,"For this preview, register a public application at dev.twitch.tv/console/apps or use the publisher’s client ID. Pair your broadcaster to use @Odette in chat. Replies appear under your username with an Odette: prefix. Pair a separate bot only for a dedicated chat identity.")
        client_row = QHBoxLayout()
        self.client = QLineEdit()
        self.client.setEchoMode(QLineEdit.EchoMode.Password)
        self.client.setAccessibleName("Twitch application client ID")
        self.client.setPlaceholderText("Twitch application configured" if self.saved_client() else "Enter Twitch application client ID")
        client_row.addWidget(self.client, 1)
        self.button(client_row, "Get Client ID", lambda: webbrowser.open("https://dev.twitch.tv/console/apps/create"))
        settings.addLayout(client_row)
        self.pair_status = QLabel()
        self.pair_status.setWordWrap(True)
        settings.addWidget(self.pair_status)
        line = QHBoxLayout()
        self.button(line,"Pair broadcaster",lambda:self.pair("channel"))
        self.button(line,"Pair optional bot",lambda:self.pair("bot"))
        self.button(line,"Connect chat",self.connect_chat)
        settings.addLayout(line)
        self.check(settings,"Accept viewer questions (!ask)", "viewer_questions", True)
        self.check(settings,"Allow viewer replay requests (!clip)", "viewer_clips", False)
        self.check(settings,"Remember viewers with their consent (!rememberme / !forgetme)", "viewer_memory", True)
        self.memory_status = QLabel()
        self.memory_status.setObjectName("subtitle")
        self.memory_status.setWordWrap(True)
        settings.addWidget(self.memory_status)
        mem_row = QHBoxLayout()
        self.button(mem_row, "Clear viewer memories", self.clear_viewer_memories)
        mem_row.addStretch()
        settings.addLayout(mem_row)
        reminders = self.check(settings, "Remind viewers they can talk to Odette in chat while live", "chat_reminders", True)
        cadence = QComboBox()
        for minutes in (15, 30, 60):
            cadence.addItem(f"Every {minutes} minutes", minutes)
        cadence.setCurrentIndex(cadence.findData(self.desk.cfg.get("reminder_minutes", 30)))
        cadence.currentIndexChanged.connect(lambda _:self.desk.settings(reminder_minutes=cadence.currentData()))
        cadence.setEnabled(reminders.isChecked())
        reminders.toggled.connect(cadence.setEnabled)
        settings.addWidget(cadence)
        self.hint(settings, "Custom chat reminder (leave blank for the default intro; use {mention} for Odette’s @handle):")
        self.reminder_box = QPlainTextEdit(self.desk.cfg.get("reminder_text", ""))
        self.reminder_box.setPlaceholderText(default_reminder_text(self.desk.cfg, mention="{mention}"))
        self.reminder_box.setMaximumHeight(82)
        self.reminder_box.setEnabled(reminders.isChecked())
        reminders.toggled.connect(self.reminder_box.setEnabled)
        settings.addWidget(self.reminder_box)
        rem_row = QHBoxLayout()
        save_rem_btn = QPushButton("Save reminder")
        save_rem_btn.clicked.connect(self.save_reminder)
        save_rem_btn.setEnabled(reminders.isChecked())
        reminders.toggled.connect(save_rem_btn.setEnabled)
        rem_row.addWidget(save_rem_btn)
        reset_rem_btn = QPushButton("Reset to default")
        reset_rem_btn.clicked.connect(self.reset_reminder)
        reset_rem_btn.setEnabled(reminders.isChecked())
        reminders.toggled.connect(reset_rem_btn.setEnabled)
        rem_row.addWidget(reset_rem_btn)
        rem_row.addStretch()
        settings.addLayout(rem_row)
        self.section(settings,"Public channel bio")
        self.bio = QPlainTextEdit(self.desk.cfg.get("bio",""))
        self.bio.setPlaceholderText("Import from Twitch, or enter channel details to rehearse.")
        self.bio.setMaximumHeight(88)
        settings.addWidget(self.bio)
        line = QHBoxLayout()
        self.button(line,"Save bio",self.save_bio)
        self.button(line,"Import from Twitch",lambda:self.work(self.twitch.import_bio,self.loaded_bio,lambda _:self.notice("Twitch bio import failed. Check the account connection.")))
        settings.addLayout(line)
        self.section(settings,"Menu bar & headless mode")
        self.check(settings,"Start minimized in the menu bar (headless)", "start_in_menubar", False)
        self.hint(settings,"Closing the window keeps Odette running under the Swan icon in the macOS menu bar with a live listened & chat log. Use Quit from the Swan menu to exit.")
        self.section(settings,"Odette Vault (Obsidian)")
        self.hint(settings, f"Vault folder: {self.desk.vault.root}")
        vault_row = QHBoxLayout()
        self.button(vault_row, "Open Odette Vault", self.open_vault)
        vault_row.addStretch()
        settings.addLayout(vault_row)
        rehearsal = self.page("Rehearsal")
        self.section(rehearsal,"Try a viewer message")
        self.hint(rehearsal,"Rehearsal stays local and never posts to Twitch chat. Try !rememberme, @Odette remember that I love retro games, @Odette what do you remember about me?, or !forgetme.")
        viewer_row = QHBoxLayout()
        viewer_row.addWidget(QLabel("Viewer"))
        self.sample_viewer = QLineEdit("Practice viewer")
        self.sample_viewer.setPlaceholderText("Viewer username")
        viewer_row.addWidget(self.sample_viewer, 1)
        rehearsal.addLayout(viewer_row)
        self.sample = QLineEdit("@Odette what are we doing tonight?")
        rehearsal.addWidget(self.sample)
        self.button(rehearsal,"Try text reply",self.preview)
        self.preview_text = QLabel("Odette’s reply appears here.")
        self.preview_text.setTextFormat(Qt.TextFormat.PlainText)
        self.preview_text.setWordWrap(True)
        rehearsal.addWidget(self.preview_text)
        self.section(rehearsal,"Voice check")
        self.button(rehearsal,"Hear Odette",self.hear_odette)
        self.hint(rehearsal,"Say “Hey, Odette” and wait for her cue, or give the command in the same breath. Use headphones or make a short OBS test recording to check where her voice is heard. Hold Control–Option–Space while using another app to talk.")
        rehearsal.addStretch()
        guide = self.page("Getting Started")
        self.section(guide, "Talk to Odette")
        self.hint(guide, "In Studio, enable listening and say “Hey, Odette, are we good?” You can also hold Control–Option–Space to talk. Use − and + beside her name to change her volume. Zero mutes her voice, 100% is normal, and 200% doubles the gain.")
        self.section(guide, "Pair OBS")
        self.hint(guide, "In OBS, enable Tools → WebSocket Server Settings. In Connections, find scenes and microphones, then choose your break scene and OBS mic. Try “I need a minute” followed by “I’m back” before going live.")
        self.section(guide, "Connect Twitch")
        self.hint(guide, "In Connections, enter your public Twitch app client ID and choose Pair broadcaster. Finish authorization in your browser, then choose Connect chat. Set up before sharing your display. Odette imports your public bio for questions from chat.")
        self.button(guide, "Open Connections", lambda:self.tabs.setCurrentIndex(1))
        self.section(guide, "Try a question")
        self.hint(guide, "In Rehearsal, type “@Odette what does the streamer do?” to try a local text reply. Spoken streamer commands stay local (voice only), while live Twitch chat replies go to your channel when viewers tag @Odette or use !ask. A separately paired bot uses its own @handle.")
        self.button(guide, "Open Rehearsal", lambda:self.tabs.setCurrentIndex(2))
        self.section(guide, "Look something up")
        self.hint(guide, "Say “Odette, search for capybara habitat” or type “@Odette search for capybara habitat” in chat. Web results include a source. Studio lets you turn the PG-13 filter on or off for voice and chat.")
        self.section(guide, "Save a moment")
        self.hint(guide, "Choose Prepare OBS replays in Connections before going live, and pair the broadcaster for Twitch clip access. Say “Clip that” to save both. Odette posts the Twitch link when published. “Save replay” requests only the local file.")
        guide.addStretch()
        updates = self.page("Updates")
        self.section(updates, "GitHub builds")
        self.hint(updates, "Check for the latest published Mac release. Download it now and choose when to restart.")
        self.update_status = QLabel()
        self.update_status.setTextFormat(Qt.TextFormat.PlainText)
        self.update_status.setWordWrap(True)
        updates.addWidget(self.update_status)
        self.update_control = QPushButton("Check for Updates")
        self.update_control.clicked.connect(self.update_action)
        updates.addWidget(self.update_control)
        self.release = None
        self.staged_update = None
        try:
            self.bundle = updater.installed_app()
            commit = updater.metadata(self.bundle).get("OdetteBuildCommit", "")
            self.update_status.setText("Installed build " + (commit[:8] or "preview"))
        except (updater.UpdateError, OSError, ValueError):
            self.bundle = None
            self.update_status.setText("Open the installed Mac app to check for updates.")
            self.update_control.setEnabled(False)
        failure = DATA / "update-failed"
        if failure.exists():
            self.update_status.setText("The last restart could not install the update. Check for updates to retry.")
            failure.unlink(missing_ok=True)
        updates.addStretch()
        self.refresh()
        self.poll = QTimer(self)
        self.poll.timeout.connect(self.refresh)
        self.poll.start(1500)
        self.stream_poll = QTimer(self)
        self.stream_poll.timeout.connect(self.check_stream)
        self.stream_poll.start(15000)
        self.checking_stream = False
        if not self.desk.cfg.get("opened"):
            self.tabs.setCurrentIndex(3)
            self.desk.settings(opened=True)
        self.launch_hotkey()
        self.setup_menubar()
        self.setup_tray()
        self.setup_ipc()
        QTimer.singleShot(500,lambda:self.listening(self.handsfree.isChecked()))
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

    def page(self, name):
        widget = QWidget()
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(widget)
        self.tabs.addTab(area,name)
        layout = QVBoxLayout(widget)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        layout.setContentsMargins(4,14,6,6)
        layout.setSpacing(9)
        return layout

    def section(self,layout,text):
        label=QLabel(text)
        label.setObjectName("section")
        layout.addWidget(label)

    def hint(self,layout,text):
        label=QLabel(text)
        label.setWordWrap(True)
        label.setObjectName("subtitle")
        layout.addWidget(label)

    def button(self, layout, title, fn):
        btn=QPushButton(title)
        btn.clicked.connect(fn)
        layout.addWidget(btn)

    def check(self,layout,title,key,default):
        box=QCheckBox(title)
        box.setChecked(self.desk.cfg.get(key,default))
        box.toggled.connect(lambda state:self.desk.settings(**{key:state}))
        layout.addWidget(box)
        return box

    def combo(self,layout,title,key):
        row=QHBoxLayout()
        row.addWidget(QLabel(title))
        box=QComboBox()
        box.addItem(self.desk.cfg.get(key) or "Choose…")
        box.currentTextChanged.connect(lambda s:self.desk.settings(**{key:s}) if s and s!="Choose…" else None)
        row.addWidget(box,1)
        layout.addLayout(row)
        return box

    def populate(self, lists):
        for box,values in zip((self.scene,self.mic),lists):
            old=box.currentText()
            box.blockSignals(True)
            box.clear()
            box.addItems(["Choose…"]+values)
            box.setCurrentText(old if old in values else "Choose…")
            box.blockSignals(False)
        self.notice("OBS connected. Choose a break scene and microphone.")

    def notice(self,text):
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setText(str(text)[:420])

    def work(self, fn, success, fail=None):
        def run():
            try:
                value=fn()
                self.events.done.emit(lambda:success(value))
            except Exception as exc:
                self.events.done.emit(lambda msg=str(exc):(fail or self.notice)(msg))
        threading.Thread(target=run,daemon=True).start()

    def update_action(self):
        if self.staged_update is not None:
            try:
                updater.restart(self.bundle, self.staged_update)
            except OSError:
                self.update_status.setText("Odette could not start the installer. Try restarting again.")
                return
            self.close()
            return

        downloading = self.release is not None
        self.update_control.setEnabled(False)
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
                self.update_status.setText("Verified and ready. Restarting briefly disconnects Odette from chat and the microphone.")
            elif result is None:
                self.update_status.setText("You have the latest published release.")
            else:
                self.release = result
                self.update_status.setText(f"Build {result.commit[:8]} is ready to download ({result.size / 1_000_000:.0f} MB).")
                self.update_control.setText("Download Update")

        def failed(message):
            self.release = None
            self.update_status.setText(message)
            self.update_control.setText("Check for Updates")
            self.update_control.setEnabled(True)

        self.work(run, finished, failed)

    def launch_hotkey(self):
        try:
            self.helper=subprocess.Popen([str(ROOT/"odette-hotkey")],stdout=subprocess.PIPE,text=True)
            def monitor():
                for line in self.helper.stdout:
                    self.events.hotkey.emit(line.strip())
                if self.helper.returncode or self.helper.poll():
                    self.events.notice.emit("Global shortcut unavailable. Use Hold to talk.")
            threading.Thread(target=monitor,daemon=True).start()
        except OSError:
            self.notice("Use Hold to talk in Studio.")

    def set_muted(self, muted):
        muted = bool(muted)
        self.muted = muted
        if muted:
            if self.voice.volume > 0:
                self._unmuted_volume = self.voice.volume
            self.voice.volume = 0
            self.voice.stop()
            self.desk.settings(muted=True, voice_volume=0, unmuted_volume=self._unmuted_volume)
            if hasattr(self, "volume_label"):
                self.volume_label.setText("Muted")
            if hasattr(self, "mute_btn"):
                self.mute_btn.setText("Unmute")
            self.notice("Odette is muted.")
        else:
            restored = max(5, int(getattr(self, "_unmuted_volume", 100) or 100))
            self.voice.volume = restored
            self.desk.settings(muted=False, voice_volume=restored)
            if hasattr(self, "volume_label"):
                self.volume_label.setText(f"Voice {restored}%")
            if hasattr(self, "mute_btn"):
                self.mute_btn.setText("Mute")
            self.notice(f"Odette unmuted ({restored}%).")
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
            self.volume_label.setText(f"Voice {level}%")
            self.mute_btn.setText("Mute")
            self.desk.settings(muted=False, voice_volume=level, unmuted_volume=level)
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
            self.indicator.setText("MIC · PUSH TO TALK")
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
            self.indicator.setText("● LISTENING")
            self.notice("Say “Odette” or “Hey, Odette” followed by a request.")
            self.update_tray_menu()
        except Exception as exc:
            self.listener.close()
            self.listener = None
            self.indicator.setText("MIC · UNAVAILABLE")
            self.notice("Enable Microphone access for Odette Stream in System Settings, then toggle listening. " + str(exc))
            self.update_tray_menu()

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
        if hasattr(self, "activity_list"):
            self.activity_list.clear()
            for item in self.activity_log:
                self.activity_list.addItem(item)
            self.activity_list.scrollToBottom()
        if kind != "Heard" and hasattr(self.desk, "vault"):
            try:
                self.desk.vault.append_log(kind, clean)
            except Exception:
                pass
        self.update_tray_menu()

    def clear_activity(self):
        self.activity_log.clear()
        if hasattr(self, "activity_list"):
            self.activity_list.clear()
            self.activity_list.addItem("Heard speech and Twitch @Odette chats appear here (and in the Swan menu bar).")
        self.update_tray_menu()

    def on_voice_heard(self, text):
        self.record_activity("Heard", text)

    def on_twitch_chat(self, chatter, incoming, answer):
        self.record_activity(f"@{chatter}", incoming)
        self.record_activity("Odette", answer)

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

    def clear_viewer_memories(self):
        count = len(self.desk.memory.consented_viewers())
        if not count:
            self.notice("No viewer memories are saved.")
            return
        if QMessageBox.question(
            self,
            "Clear viewer memories?",
            f"Erase saved memories and chat history for all {count} consented viewer{'s' if count != 1 else ''}?",
        ) == QMessageBox.StandardButton.Yes:
            self.desk.memory.clear_all()
            self.refresh()
            self.notice("Cleared all viewer memories.")

    def woken(self, command):
        if self.listener is None or not self.handsfree.isChecked():
            return
        if not command:
            cue = "Yes? I’m listening."
            self.output.setText(cue)
            self.record_activity("Odette", cue)
            if self.spoken.isChecked() and not self.busy and not (getattr(self, "muted", False) is True):
                self.work(lambda:self.voice.say(cue),lambda _:None)
            return
        if self.busy:
            if len(self.pending_voice)<4:
                self.pending_voice.append(command)
        else:
            self.owner(command)

    def key_event(self, key):
        if self.busy:
            return
        try:
            if key=="down":
                if self.listener:
                    self.listener.manual.set()
                self.voice.start()
                self.talk.setText("Listening… release to send")
            elif key=="up" and self.voice.stream is not None:
                audio=self.voice.finish()
                if self.listener:
                    self.listener.manual.clear()
                self.talk.setText("Hold to talk     ⌃ ⌥ Space")
                if audio is not None and len(audio)>2500 and abs(audio).max()>.004:
                    self.busy=True
                    self.notice("Transcribing…")
                    self.work(lambda:self.voice.hear(audio),self.transcribed,self.failed)
                else:
                    self.notice("No speech detected.")
        except Exception as exc:
            self.failed(str(exc))

    def transcribed(self,text):
        self.busy=False
        if text:
            self.owner(text)
        else:
            self.notice("No words detected.")

    def send(self):
        text=self.command.text().strip()
        if text and not self.busy:
            self.command.clear()
            self.owner(text)

    def failed(self,msg):
        self.busy=False
        self.notice(msg)
        if self.listener:
            self.listener.manual.clear()
        if self.pending_voice:
            cmd = self.pending_voice.pop(0)
            QTimer.singleShot(0,lambda:self.owner(cmd))

    def owner(self,cmd):
        if self.busy:
            return
        key = cmd.strip().casefold().replace("’", "'").strip(" .!?")
        if key in ("mute", "mute yourself", "mute odette", "be quiet", "quiet", "stop talking", "shush", "silence"):
            self.record_activity("You", cmd)
            self.set_muted(True)
            self.output.setText("Muted.")
            return
        if key in ("unmute", "unmute yourself", "unmute odette", "speak again"):
            self.record_activity("You", cmd)
            self.set_muted(False)
            self.output.setText("Unmuted.")
            return
        self.busy=True
        self.notice(cmd)
        self.record_activity("You", cmd)
        speak = bool(self.spoken.isChecked()) and not (getattr(self, "muted", False) is True)
        def result(text):
            self.output.setText(text)
            self.record_activity("Odette", text)
            self.refresh()
            if speak:
                self.work(lambda:self.voice.say(text),lambda _:self.failed("Ready"),self.failed)
            else:
                self.failed("Ready")
        self.work(lambda:self.desk.command(cmd),result,self.failed)

    def refresh(self):
        channel = self.twitch.tokens.get("channel", {}).get("login")
        if not channel:
            state = "Chat offline · pair Twitch in Connections to publish replies."
        elif self.twitch.connected.is_set():
            state = f"Chat connected · #{channel}"
        elif self.twitch.running:
            issue = getattr(self.twitch, "connection_issue", "")
            state = f"Chat connecting · #{channel}" + (f" ({issue})" if issue else "")
        else:
            state = f"Chat paired · #{channel} · open Connections to connect"
        self.chat_status.setText("   ".join(filter(None, [state, self.twitch.delivery_issue])))
        if not self.desk.lock.acquire(blocking=False):
            return
        try:
            s=self.desk.session
            rows=(["On break"] if s.get("break") else [])+list(s.get("facts",[]))+list(s.get("questions",[]))+[Path(p).name for p in s.get("clips",[])]
        finally:
            self.desk.lock.release()
        if rows!=getattr(self,"rows",None):
            self.items.clear()
            self.items.addItems(rows or ["Tonight’s notes, questions and replays appear here."])
            self.rows=rows
        if self.listener and self.listener.closed.is_set():
            self.indicator.setText("MIC · PAUSED")
        if not self.pairing:
            self.pair_status.setText("   ·   ".join(f"{k.title()} @{v['login']}" for k,v in self.twitch.tokens.copy().items()) or "Accounts awaiting pairing")
        if hasattr(self, "memory_status"):
            viewers = self.desk.memory.consented_viewers()
            if viewers:
                names = ", ".join(v["name"] for v in viewers[:8])
                extra = f" (+{len(viewers) - 8} more)" if len(viewers) > 8 else ""
                self.memory_status.setText(f"Consented viewers remembered ({len(viewers)}): {names}{extra}")
            else:
                self.memory_status.setText("No viewers have opted in to chat memory yet.")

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
                start = time.time()-status.get("outputDuration",0)/1000 if active else 0
                if previous and (not active or abs(start-previous)>60):
                    self.desk.session.pop("questions",None)
                    self.desk.session.pop("facts",None)
                if bool(previous)!=active or (active and abs(previous-start)>60):
                    self.desk.session["stream_start"] = start
                    self.desk.persist()
            if not active:
                self.replay_stream_start = 0
            elif self.desk.cfg.get("auto_replay") and abs(start - self.replay_stream_start) > 60:
                self.replay_stream_start = start
                self.desk.prepare_replay()
        def finished(_):
            self.checking_stream = False
        self.work(sync,finished,finished)

    def open_clip(self):
        clips=self.desk.session.get("clips",[])
        if clips and Path(clips[-1]).is_file():
            subprocess.Popen(["open","-R",clips[-1]])
        else:
            self.notice("No saved replay file available.")

    def end(self):
        if self.desk.session.get("break"):
            self.notice("Return from break before ending the session.")
            return
        if QMessageBox.question(self,"End session?","Clear tonight’s facts and question queue? Saved replay files stay on disk.")==QMessageBox.StandardButton.Yes:
            with self.desk.lock:
                self.desk.session.pop("facts",None)
                self.desk.session.pop("questions",None)
                self.desk.persist()
            self.refresh()

    def saved_client(self):
        return self.twitch.client or os.getenv("ODETTE_TWITCH_CLIENT_ID","").strip()

    def pair(self,role):
        if self.pairing or (self.twitch.running and role != "channel"):
            self.notice("Finish the current pairing or restart the app before changing live accounts.")
            return
        client=self.client.text().strip() or self.saved_client()
        if not client:
            self.notice("Enter your Twitch application client ID first.")
            return
        if self.twitch.tokens and client!=self.twitch.client:
            self.notice("Use the same Twitch application for both accounts.")
            return
        self.desk.settings(client_id=client)
        self.client.clear()
        self.client.setPlaceholderText("Twitch application configured")
        expected_id = self.twitch.tokens.get("channel", {}).get("id") if self.twitch.running else None
        self.pairing=True
        def failed(_):
            self.pairing=False
            self.notice("Twitch pairing did not finish. Check the account in your browser and try again.")
        def granted(grant):
            code = grant.get("user_code", "")
            hint = f" (code: {code})" if code else ""
            self.pair_status.setText(f"Complete {role} authorization in your browser{hint}.")
            webbrowser.open(grant["verification_uri"])
            def paired(login):
                self.pairing=False
                self.bio.setPlainText(self.desk.cfg.get("bio",""))
                self.notice("Paired @"+login+" — connecting chat…")
                self.refresh()
                if role == "channel" and not self.twitch.running:
                    self.connect_chat()
            self.work(lambda:self.twitch.pair(role,grant,expected_id),paired,failed)
        self.work(lambda:self.twitch.grant(role),granted,failed)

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

    def loaded_bio(self,bio):
        self.bio.setPlainText(bio)
        self.notice("Imported the broadcaster’s Twitch bio.")

    def hear_odette(self):
        text = "Hello, I'm Odette. Ready when you are."
        self.work(lambda:self.voice.say(text),lambda _:self.notice("Voice check complete."))

    def preview(self):
        msg=self.sample.text()
        viewer_widget = getattr(self, "sample_viewer", None)
        viewer_raw = viewer_widget.text() if viewer_widget is not None and hasattr(viewer_widget, "text") else "Practice viewer"
        viewer = viewer_raw.strip() if isinstance(viewer_raw, str) and viewer_raw.strip() else "Practice viewer"
        if msg.strip().casefold()=="!clip":
            self.preview_text.setText("Preview only. Live !clip saves a local replay when viewer clips are enabled.")
            return
        def show(answer):
            self.preview_text.setText(answer or "No reply. Try tagging @Odette.")
            if answer:
                self.record_activity(f"@{viewer}", msg)
                self.record_activity("Odette", answer)
        self.work(lambda:self.desk.chat(viewer,msg,"Odette"),show)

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
        self.voice.finish()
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

    def closeEvent(self,event):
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
    sample = np.interp(np.arange(0,len(speech),rate/16000), np.arange(len(speech)), speech).astype("float32")
    phrase = voice.hear(sample)
    if "question" not in phrase.casefold():
        raise RuntimeError("Speech round trip returned " + phrase)
    with TemporaryDirectory() as tmp:
        desk = Desk(Path(tmp))
        desk.chat("Maya","!ask Why **Rust**?","Odette")
        command = WakeGate().accept(phrase,1)
        assert command and desk.command(command) == "Maya asks: Why Rust?", phrase
    print("Packaged voice, wake name, transcription and question handoff passed.", flush=True)


if __name__=="__main__":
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
    app=QApplication(sys.argv)
    app.setApplicationName("Odette Stream")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setStyleSheet(STYLE)
    DATA.mkdir(parents=True,exist_ok=True)
    lock=QLockFile(str(DATA/"instance.lock"))
    if lock.tryLock(0):
        desk=Desk()
        window=Window(desk)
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
