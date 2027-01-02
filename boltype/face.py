"""Lekhani's window backed by boltype/page/index.html through WebView2."""
import ctypes.wintypes as wt
import datetime
import json
import os
import re
import subprocess
import threading
import time
import webbrowser
from copy import deepcopy

from PySide6.QtCore import QTimer, Qt, Signal
from PySide6.QtGui import QColor, QGuiApplication, QPalette
from PySide6.QtWidgets import QApplication, QFileDialog, QVBoxLayout, QWidget

from . import meeting, win
from .app import SOUND_DAYS
from .own import loudness
from .webview import View
from .window import DriveSetup, Guide, Home, copy, look, prompt, style

PAGE_MAP = {
    "Home": "home",
    "Meetings": "meetings",
    "Notes": "notes",
    "Dictionary": "words",
    "Snippets": "words",
    "Style": "style",
    "AI writing": "style",
    "Insights": "insights",
    "Settings": "settings",
}
VALID_PAGES = {"home", "today", "meetings", "notes", "words", "style", "insights", "settings"}
PAGE_BG, PAGE_BG_DARK = "#F7F8F5", "#101816"  # as in page/style.css, so nothing flashes while the page loads
HISTORY_LIMIT = 400
DELETED_LIMIT = 50
SEND_INTERVAL_MS = 80
RELEASE_DELAY_MS = 60000
CRASH_LIMIT = 3
CRASH_WINDOW_S = 600
LEVEL_INTERVAL_S = 1 / 12
DAY_TIME_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")

ALL_KEYS = (
    "phase", "seconds", "mode", "modes", "canRetry", "update", "version", "place", "key", "recordingKey",
    "history", "keepHistory", "today", "meetings", "folders", "thinking", "meeting",
    "recordingMeeting", "meetingOptions", "notes", "noteTalking", "words", "styles",
    "styleChoices", "styleApps", "styleKinds", "styleApart", "rewrites", "numbers", "settings",
    "lists", "shortcuts", "fixedKeys", "privacy", "credits", "drive", "mic",
)

BOOL_SETTINGS = (
    "live", "say_enter", "quiet", "only_here", "show_pill", "sounds", "keep_history",
    "clean", "meeting_pc", "meeting_sound", "sound_to_drive", "telegram", "drive", "drive_all", "learn_voice",
    "learn", "screen_names", "roman", "grammar", "marks", "guess_names",
    "paragraphs", "fit", "code", "wake",
)
SIMPLE_SETTINGS = (
    *BOOL_SETTINGS, "idle_minutes", "auto_meeting", "summary_language",
    "notes_kind", "key", "command_key", "mic", "theme", "copy_to", "my_name", "mode",
)

STYLE_CHOICES = [
    {"id": "", "name": "As spoken", "about": "I can't come today."},
    {"id": "formal", "name": "Formal", "about": "I cannot come today."},
    {"id": "light", "name": "Casual", "about": "I can't come today"},
    {"id": "small", "name": "Very casual", "about": "i can't come today"},
]
STYLE_APPS = [
    {"id": "email", "name": "In email", "about": "Outlook, Gmail, Thunderbird, Yahoo Mail"},
    {"id": "chat", "name": "In chats", "about": "WhatsApp, Telegram, Instagram, Discord, Messenger"},
    {"id": "work", "name": "At work", "about": "Teams, Slack, Word, PowerPoint, Google Docs, LinkedIn, Notion"},
    {"id": "other", "name": "Everywhere else", "about": ""},
]
STYLE_KINDS = [
    {"id": "email", "name": "Email"},
    {"id": "chat", "name": "Chat"},
    {"id": "work", "name": "Work"},
    {"id": "other", "name": "Everywhere else"},
]
STYLE_IDS = ("", "formal", "light", "small")
APP_KINDS = ("email", "chat", "work", "other")
SHORTCUT_LABELS = (
    ("meeting", "Start or stop meeting notes"),
    ("write", "Say what you need, and it writes it"),
    ("command", "Tell the PC what to do: open, play, search, click"),
    ("edit", "Change the selected text by voice"),
    ("again", "Type the last dictation again"),
    ("language", "Switch the language I speak"),
)
CREDITS_SERVER = (
    "Built with Indic-Transcribe-Flex from Bodhan AI / AI4Bharat (Indic Open Model License v1.0). "
    "Base model: Canary-1B-v2 by NVIDIA (CC-BY-4.0). Grammar, rewriting and summaries: Gemma 4 E2B by Google "
    "(Apache License 2.0), run by llama.cpp (MIT License)."
)
CREDITS_BIG = (
    "Built with Indic-Transcribe-Flex from Bodhan AI / AI4Bharat (Indic Open Model License v1.0). "
    "Base model: Canary-1B-v2 by NVIDIA (CC-BY-4.0). Run by transcribe.cpp."
)
CREDITS_LOCAL = (
    "Speech models on this PC: Shruti Hindi and Shruti Marathi by Udgam Labs, built on Cactus Whistle "
    "(Apache License 2.0). "
    "Words shown while you speak: TinyASR by Telegram (Apache License 2.0) with Silero VAD (MIT License)."
)


def _log(note):
    from .app import log
    log(ValueError(note))


def _is_pair_list(value):
    return isinstance(value, list) and all(
        type(item) is list and len(item) == 2 and type(item[0]) is str and type(item[1]) is str
        for item in value
    )


def _dedupe_pairs(items):
    seen, out = set(), []
    for a, b in items:
        a, b = a.strip(), b.strip()
        if a and b and a.lower() not in seen:
            seen.add(a.lower())
            out.append([a, b])
    return out


def _dedupe_words(items):
    seen, out = set(), []
    for word in items:
        w = word.strip()
        if w and w.lower() not in seen:
            seen.add(w.lower())
            out.append(w)
    return out


class _ModeAdapter:
    """Minimal combo-like object so Guide can switch modes through Face."""

    def __init__(self, face):
        self._face = face
        self._keys = list(face.modes)

    def findData(self, value):
        return self._keys.index(value) if value in self._keys else -1

    def setCurrentIndex(self, index):
        if 0 <= index < len(self._keys):
            self._face.change("mode", self._keys[index])


class Face(QWidget):
    VIEW = View
    system_look_changed = Signal()
    failed_before_ready = Signal(str)
    _loud = Signal(float)
    _test_started = Signal(object)
    _test_stopped = Signal(object)
    _backup_done = Signal(object, object, str)
    _key_recorded = Signal(str, str)

    def __init__(self, c, modes):
        super().__init__(objectName="face")
        self.c, self.store, self.w = c, c.store, self
        self.modes = dict(modes)
        self.mode = _ModeAdapter(self)
        self.guide, self._guide_shown = None, False
        self._shut_down = False
        self._ever_ready = False
        self._crash_times = []
        self._update_ready = False
        self._open_meeting_id = ""
        self._seen_meeting = None
        self._meeting_search = ""
        self._meeting_folder = ""
        self._note_talking = False
        self._note_talk_id = ""
        self._trying = None
        self._mic_testing = False
        self._mic_text = ""
        self._backup_busy = False
        self._recording_key = False
        self._pending_go = None

        self._id_counter = 0
        self._history_ids = {}
        self._history_objs = {}
        self._deleted_history = {}
        self._deleted_notes = {}

        self._last_sent = {}
        self._dirty_keys = set(ALL_KEYS)
        self._last_live = ""
        self._last_note = ""
        self._last_level_at = 0.0
        self._last_changed_sig = None
        self._startup = bool(win.starts_with_windows())

        self.setWindowTitle("Lekhani")
        area = QGuiApplication.primaryScreen().availableGeometry()
        self.setMinimumSize(760, 480)
        self.resize(min(1100, area.width() - 40), min(760, area.height() - 60))
        palette = self.palette()
        dark = self.store["theme"] == "dark" or (self.store["theme"] != "light" and QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark)
        palette.setColor(QPalette.Window, QColor(PAGE_BG_DARK if dark else PAGE_BG))
        self.setPalette(palette)
        self.setAutoFillBackground(True)

        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)

        self._page_folder = os.path.join(os.path.dirname(os.path.abspath(__file__)), "page")
        self._data_folder = os.path.join(self.store.folder, "view")
        self._view = None

        self._send_timer = QTimer(self, singleShot=True, interval=SEND_INTERVAL_MS, timeout=self._flush_state)
        self._release_timer = QTimer(self, singleShot=True, interval=RELEASE_DELAY_MS, timeout=self._release_view)
        self._clock_timer = QTimer(self, interval=1000, timeout=self._tick_clock)
        self._mic_timer = QTimer(self, singleShot=True, interval=5000, timeout=self._stop_mic_test)

        self._allowed_settings = self._build_allowed_settings()
        self._actions = self._build_actions()

        self._loud.connect(self._on_loud, Qt.QueuedConnection)
        self._test_started.connect(self._on_test_started)
        self._test_stopped.connect(self._on_test_stopped)
        self._backup_done.connect(self._on_backup_done)
        self._key_recorded.connect(self._on_key_recorded, Qt.QueuedConnection)

        self._connections = []
        self._connect(c.changed, self._on_changed)
        self._connect(c.finished, self._on_finished)
        self._connect(c.retried, self._on_retried)
        self._connect(c.meeting_changed, self._on_meeting_changed)
        self._connect(c.meeting_now, lambda text: self._send({"meetingNow": text}))
        self._connect(c.answered, self._on_answered)
        self._connect(c.meetings_answered, self._on_meetings_answered)
        self._connect(c.meeting_rewritten, self._on_meeting_rewritten)
        self._connect(c.drive_changed, self._on_drive_changed)
        self._connect(c.inputs_changed, self._on_inputs_changed)
        self._connect(c.newer, self._on_newer)
        self._connect(c.level, self._on_level)
        if hasattr(c, "lesson"):
            self._connect(c.lesson, self._on_lesson)
        if hasattr(c, "history_changed"):
            self._connect(c.history_changed, self._on_history_changed)
        self._connect(QGuiApplication.styleHints().colorSchemeChanged, self._on_scheme_changed)

        self.scheme()

    def _connect(self, signal, slot):
        signal.connect(slot)
        self._connections.append((signal, slot))

    def shutdown(self):
        if self._shut_down:
            return
        self._shut_down = True
        self._stop_recording_key()
        self._send_timer.stop()
        self._release_timer.stop()
        self._clock_timer.stop()
        self._mic_timer.stop()
        for signal, slot in self._connections:
            try:
                signal.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._connections.clear()
        self._release_view(force=True)
        self.hide()
        self.deleteLater()

    @property
    def view(self):
        return self._view

    def _build_allowed_settings(self):
        is_bool = lambda v: type(v) is bool
        is_idle = lambda v: type(v) is int and v in (0, 1, 5, 30)
        is_auto_meeting = lambda v: type(v) is str and v in ("start", "ask", "off")
        is_lang = lambda v: type(v) is str and v in meeting.LANGUAGES
        is_notes_kind = lambda v: type(v) is str and v in ("meeting", "lecture")
        is_key = lambda v: type(v) is str and win.key_code(v) is not None
        is_theme = lambda v: type(v) is str and v in ("", "light", "dark")
        is_mode = lambda v: type(v) is str and v in self.modes
        is_name = lambda v: type(v) is str and len(v) <= 200
        is_mic = lambda v: type(v) is str and (v == "" or v in {m["id"] for m in self._mic_list()})
        allowed = {name: is_bool for name in BOOL_SETTINGS}
        allowed.update({
            "idle_minutes": is_idle,
            "auto_meeting": is_auto_meeting,
            "summary_language": is_lang,
            "notes_kind": is_notes_kind,
            "key": is_key,
            "command_key": lambda v: type(v) is str and (v == "" or v in win.COMMAND_KEYS and v != self.store["key"]),
            "theme": is_theme,
            "mode": is_mode,
            "my_name": is_name,
            "mic": is_mic,
        })
        return allowed

    def _build_actions(self):
        return {
            "speak": self._act_speak,
            "cancel": self._act_cancel,
            "copy": self._act_copy,
            "copyExact": self._act_copy_exact,
            "mode": self._act_mode,
            "retry": self._act_retry,
            "update": self._act_update,
            "guide": self._act_guide,
            "correctEntry": self._act_correct_entry,
            "deleteEntry": self._act_delete_entry,
            "restoreEntry": self._act_restore_entry,
            "toNotes": self._act_to_notes,
            "forgetHistory": self._act_forget_history,
            "keepHistory": self._act_keep_history,
            "meetingStart": self._act_meeting_start,
            "meetingStop": self._act_meeting_stop,
            "openMeeting": self._act_open_meeting,
            "saveMeeting": self._act_save_meeting,
            "renameSpeaker": self._act_rename_speaker,
            "meetingFolder": self._act_meeting_folder,
            "meetingAgain": self._act_meeting_again,
            "ask": self._act_ask,
            "askAll": self._act_ask_all,
            "missed": self._act_missed,
            "meetingExport": self._act_meeting_export,
            "deleteMeeting": self._act_delete_meeting,
            "meetingCopy": self._act_meeting_copy,
            "meetingSound": self._act_meeting_sound,
            "soundToDrive": self._act_sound_to_drive,
            "meetingTelegram": self._act_meeting_telegram,
            "meetingDrive": self._act_meeting_drive,
            "searchMeetings": self._act_search_meetings,
            "chooseFolder": self._act_choose_folder,
            "noFolder": self._act_no_folder,
            "forgetVoice": self._act_forget_voice,
            "driveSetup": self._act_drive_setup,
            "newNote": self._act_new_note,
            "saveNote": self._act_save_note,
            "deleteNote": self._act_delete_note,
            "restoreNote": self._act_restore_note,
            "noteTalk": self._act_note_talk,
            "saveWords": self._act_save_words,
            "acceptWord": self._act_accept_word,
            "unlearnWord": self._act_unlearn_word,
            "saveStyle": self._act_save_style,
            "saveStyleApart": self._act_save_style_apart,
            "saveRewrites": self._act_save_rewrites,
            "set": self._act_set,
            "recordKey": self._act_record_key,
            "recordKeyStop": self._act_record_key_stop,
            "startup": self._act_startup,
            "setShortcut": self._act_set_shortcut,
            "resetShortcut": self._act_reset_shortcut,
            "micTest": self._act_mic_test,
            "backupSave": self._act_backup_save,
            "backupLoad": self._act_backup_load,
        }

    # ---- view lifecycle

    def _ensure_view(self):
        if self._view is not None or self._shut_down:
            return
        self._last_sent = {}
        self._dirty_keys = set(ALL_KEYS)
        view = self.VIEW(self._page_folder, self._data_folder, "index.html", self, more={"sound.lekhani.local": self._sound_folder()})
        view.message.connect(self._on_message)
        view.ready.connect(self._on_view_ready)
        view.failed.connect(self._on_view_failed)
        self._layout.addWidget(view)
        self._view = view

    def _release_view(self, force=False):
        if self._view is None or (not force and self.isVisible()):
            return
        view, self._view = self._view, None
        for sig, slot in ((view.message, self._on_message), (view.ready, self._on_view_ready), (view.failed, self._on_view_failed)):
            try:
                sig.disconnect(slot)
            except (RuntimeError, TypeError):
                pass
        self._layout.removeWidget(view)
        try:
            view.close_engine()
        except Exception as e:
            _log(f"face: close_engine failed: {type(e).__name__}")
        view.hide()
        view.deleteLater()
        self._last_sent = {}
        self._last_live = ""
        self._dirty_keys = set(ALL_KEYS)

    def _on_view_ready(self):
        self._ever_ready = True
        if self.isVisible():
            self._flush_state()
            if self._pending_go is not None:
                payload, self._pending_go = self._pending_go, None
                self._send(payload)

    def _on_view_failed(self, reason):
        _log(f"face: view failed ({type(reason).__name__})")
        if not self._ever_ready:
            self.failed_before_ready.emit(str(reason))
            return
        now = time.monotonic()
        self._crash_times = [t for t in self._crash_times if now - t < CRASH_WINDOW_S]
        if len(self._crash_times) >= CRASH_LIMIT:
            self.failed_before_ready.emit(str(reason))
            return
        self._crash_times.append(now)
        self._release_view(force=True)
        if self.isVisible():
            self._ensure_view()
            self._flush_state()
            live = getattr(self.c, "live_text", "") or ""
            if live != self._last_live:
                self._last_live = live
                self._send({"live": live})

    def _send(self, data):
        if self.isVisible() and self._view is not None:
            self._view.send(data)

    def _tell(self, text, bad=False):
        if text:
            self._send({"tell": str(text), "bad": bool(bad)})

    def _send_answer(self, text, passages="", sources=(), about=""):
        self._send({
            "answer": str(text),
            "passages": str(passages or ""),
            "sources": list(sources),
            "about": str(about or ""),
        })

    # ---- window interface used by App / Guide

    def show_guide(self):
        if self.guide and self.guide.isVisible():
            self.guide.raise_()
            self.guide.activateWindow()
            return
        self.guide = Guide(self)
        self.guide.show()

    def go(self, name, group=None):
        target = PAGE_MAP.get(name, name if name in VALID_PAGES else None)
        if not target:
            _log("face: unknown page")
            return
        payload = {"go": target}
        if isinstance(group, str) and group:
            payload["id"] = group
        if self.isVisible() and self._view is not None:
            self._send(payload)
        else:
            self._pending_go = payload

    def toggle_meeting(self):
        if self.c.meeting and self.c.meeting.state == "listening":
            self.c.stop_meeting()
        else:
            self.c.start_meeting(self._meeting_started)
        self._mark("meetings", "meeting", "recordingMeeting")

    def _meeting_started(self, m):
        self._meeting_search = ""
        self._meeting_folder = ""
        self._open_meeting_id = m.data["id"]
        self._mark("meetings", "meeting", "folders", "recordingMeeting")

    def change(self, name, value):
        if name == "mode":
            self.c.set_mode(value)
            self._mark("mode", "settings")
            return
        self.c.store[name] = value
        if name == "only_here":
            self.c.only_here(value)
            self._mark("place", "privacy", "settings")
        elif name == "mic":
            self.c.opener.submit(self.c._open_ahead)
            self._mark("settings", "lists")
        elif name == "theme":
            self.scheme()
            self._mark("settings")
        elif name == "key":
            self.c.handle("discard")
            self.c.keys.set_key(win.key_code(value))
            self._mark("key", "fixedKeys", "settings", "lists")
        elif name == "wake":
            self.c.listen_for_name()
            self._mark("settings")
        elif name == "command_key":
            self.c.handle("command_off")
            self.c.keys.set_command(win.key_code(value))
            self._mark("fixedKeys", "settings")
        elif name == "shortcuts":
            self.c.keys.set_shortcuts(value)
            self._mark("shortcuts")
        elif name == "keep_history":
            if not value:
                self.c.store.forget()
                self._deleted_history.clear()
                self._prune_history_ids()
            self._mark("keepHistory", "history", "settings")
        elif name == "styles":
            self._mark("styles")
        elif name == "apps":
            self._mark("styleApart")
        elif name == "copy_to":
            self._mark("meetingOptions", "settings")
        elif name == "learn_voice":
            self._mark("meetingOptions", "settings")
        else:
            self._mark("settings", "meetingOptions")
        self.c.changed.emit()

    def scheme(self):
        QGuiApplication.styleHints().setColorScheme(
            {"light": Qt.ColorScheme.Light, "dark": Qt.ColorScheme.Dark}.get(self.store["theme"], Qt.ColorScheme.Unknown)
        )
        self.dress()

    def dress(self):
        theme = self.store["theme"]
        look["dark"] = theme == "dark" or not theme and QGuiApplication.styleHints().colorScheme() == Qt.ColorScheme.Dark
        qt, sheet = QApplication.instance(), style()
        if qt is not None and qt.styleSheet() != sheet:
            qt.setStyleSheet(sheet)
        if self.guide:
            self.guide.show_step(self.guide.step)

    def _on_scheme_changed(self, _):
        self.dress()

    def nativeEvent(self, event_type, message):
        if event_type == b"windows_generic_MSG" and wt.MSG.from_address(int(message)).message in (0x001A, 0x031E):
            QTimer.singleShot(0, self, self.system_appearance)
        return super().nativeEvent(event_type, message)

    def system_appearance(self):
        self.dress()
        self.system_look_changed.emit()

    def showEvent(self, event):
        super().showEvent(event)
        self._release_timer.stop()
        self._ensure_view()
        self._startup = bool(win.starts_with_windows())
        self._dirty_keys.add("settings")
        self._flush_state()
        self._update_clock()
        live = getattr(self.c, "live_text", "") or ""
        if live != self._last_live:
            self._last_live = live
            self._send({"live": live})
        if self._pending_go is not None:
            payload, self._pending_go = self._pending_go, None
            self._send(payload)
        if not self._guide_shown and not self.store["guided"] and not self.store.history:
            self._guide_shown = True
            QTimer.singleShot(0, self, self.show_guide)

    def hideEvent(self, event):
        self._stop_recording_key()
        self._send_timer.stop()
        self._clock_timer.stop()
        if not self._shut_down:
            self._release_timer.start()
        super().hideEvent(event)

    def moveEvent(self, event):
        super().moveEvent(event)
        if self._view is not None:
            self._view.moved()

    # ---- stable history ids

    def deleted_sounds(self):
        return {entry["sound"] for entry, _ in self._deleted_history.values() if entry.get("sound")}

    def _entry_id(self, entry):
        key = id(entry)
        got = self._history_ids.get(key)
        if got is None or self._history_objs.get(key) is not entry:
            self._id_counter += 1
            got = str(self._id_counter)
            self._history_ids[key] = got
            self._history_objs[key] = entry
        return got

    def _prune_history_ids(self):
        live = {id(h) for h in self.store.history}
        live.update(id(item[0]) for item in self._deleted_history.values())
        for key in list(self._history_ids):
            if key not in live:
                del self._history_ids[key]
                self._history_objs.pop(key, None)

    def _find_history(self, entry_id):
        for i, h in enumerate(self.store.history):
            if self._entry_id(h) == entry_id:
                return i, h
        return None, None

    def _find_meeting(self, meeting_id):
        if not meeting_id:
            return None
        return next((d for d in self.c.meetings() if d["id"] == meeting_id), None)

    def _meeting_running(self, d):
        m = self.c.meeting
        return bool(d and m and m.data is d and m.state != "done")

    # ---- state building and throttled sending

    def _mark(self, *keys):
        self._dirty_keys.update(keys)
        if self.isVisible() and self._view is not None and not self._send_timer.isActive():
            self._send_timer.start()

    def _mark_all(self):
        self._mark(*ALL_KEYS)

    def _flush_state(self):
        self._send_timer.stop()
        if not self.isVisible() or self._view is None:
            return
        keys = set(ALL_KEYS) if not self._last_sent else self._dirty_keys
        if not keys:
            return
        self._dirty_keys = set()
        patch = {}
        for k in keys:
            if k not in ALL_KEYS:
                continue
            value = self._state_value(k)
            encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
            if self._last_sent.get(k) != encoded:
                self._last_sent[k] = encoded
                patch[k] = value
        if patch:
            self._view.send({"state": patch})

    def _update_clock(self):
        m = self.c.meeting
        active = self.isVisible() and (
            (self.c.phase in ("recording", "free") and bool(self.c.session))
            or bool(m and m.state == "listening")
        )
        if active:
            if not self._clock_timer.isActive():
                self._clock_timer.start()
        else:
            self._clock_timer.stop()

    def _tick_clock(self):
        if not self.isVisible():
            self._clock_timer.stop()
            return
        self._mark("seconds", "recordingMeeting")

    def _strong(self):
        return getattr(self.c.engine, "strong", False) is True

    def _has_server(self):
        return bool(getattr(self.c.engine, "links", (self.c.engine.remote,))[0])

    def _mic_list(self):
        selected = self.store["mic"]
        m = self.c.meeting
        session_rec = self.c.session.get("recorder") if isinstance(self.c.session, dict) else None
        meeting_rec = getattr(m, "recorder", None) if m and getattr(m, "state", None) == "listening" else None
        active = {r.name for r in (session_rec, self._trying, meeting_rec) if r and getattr(r, "stream", None)}
        names = list(dict.fromkeys(n for n in (*getattr(self.c.inputs, "names", ()), selected, *active) if n))
        return [{"id": "", "name": "Windows default"}] + [
            {"id": name, "name": name + (" (in use)" if name in active else "")}
            for name in names
        ]

    def _state_value(self, key):
        c, s = self.c, self.store
        if key == "phase":
            return c.phase if c.phase in ("idle", "note", "recording", "free", "working") else "idle"
        if key == "seconds":
            sess = c.session if isinstance(c.session, dict) else None
            if sess and c.phase in ("recording", "free") and isinstance(sess.get("started"), (int, float)):
                return int(max(0, time.time() - sess["started"]))
            return 0
        if key == "mode":
            return s["mode"]
        if key == "modes":
            return [{"id": k, "name": v} for k, v in Home.SPEAK.items()]
        if key == "canRetry":
            return bool(c.can_retry())
        if key == "update":
            return bool(self._update_ready)
        if key == "version":
            return str(win.VERSION)
        if key == "place":
            return str(c.speech_place())
        if key == "key":
            return s["key"]
        if key == "recordingKey":
            return bool(self._recording_key)
        if key == "history":
            self._prune_history_ids()
            can_retry = bool(c.can_retry())
            out = []
            for i, h in enumerate(s.history[:HISTORY_LIMIT]):
                t = h.get("time", "")
                raw = h.get("raw", "")
                text = h.get("text", "")
                sound = bool(h.get("sound"))
                out.append({
                    "id": self._entry_id(h),
                    "day": t[:10],
                    "time": t[11:16],
                    "text": text,
                    "exact": bool(raw and raw != text),
                    "again": sound or (i == 0 and can_retry),
                    "failed": bool(h.get("failed")),
                    "sound": sound and self._has_server() and not self._strong(),  # the server can write it better
                })
            return out
        if key == "keepHistory":
            return bool(s["keep_history"])
        if key == "today":
            return str(datetime.date.today())
        if key == "meetings":
            found = meeting.search(c.meetings(), self._meeting_search, self._meeting_folder)
            return [
                {
                    "id": d["id"],
                    "title": d["title"],
                    "day": d["started"][:10],
                    "time": d["started"][11:],
                    "minutes": max(1, int(d.get("seconds", 0)) // 60),
                    "folder": d.get("folder", ""),
                }
                for d in found
            ]
        if key == "folders":
            return meeting.folders(c.meetings())
        if key == "thinking":
            return bool(c.thinking)
        if key == "meeting":
            d = self._find_meeting(self._open_meeting_id)
            if not d:
                return None
            return {
                "id": d["id"],
                "title": d["title"],
                "day": d["started"][:10],
                "time": d["started"][11:],
                "minutes": max(1, int(d.get("seconds", 0)) // 60),
                "folder": d.get("folder", ""),
                "summary": d.get("summary", ""),
                "notes": d.get("notes", ""),
                "sound": self._sound_size(d),
                "soundPlace": self._sound_place(d),
                "driveOn": bool(c.drive.connected),
                "lines": [{"at": meeting.clock(l["at"]), "sec": l["at"], "who": l["who"], "text": l["text"]} for l in d["lines"]],
                "speakers": meeting.speakers(d),
                "running": self._meeting_running(d),
                "languages": list(meeting.LANGUAGES),
            }
        if key == "recordingMeeting":
            if getattr(c, "meeting_starting", False):
                return {"state": "starting", "seconds": 0, "id": "", "status": "Starting…", "problem": ""}
            m = c.meeting
            if m and getattr(m, "state", "") in ("listening", "finishing", "summing up"):
                secs = int(max(0, time.time() - m.began)) if hasattr(m, "began") else int(m.data.get("seconds", 0))
                problem = getattr(m, "problem", "") or ""
                if m.state == "listening":
                    sides = ["your microphone"] + (["the PC's sound"] if getattr(m, "loop", None) else [])
                    status = (
                        f"Listening to {' and '.join(sides)}: {meeting.clock(secs)}. "
                        f"You can close this window and use other apps."
                        + (f"  ({problem})" if problem else "")
                    )
                elif m.state == "finishing":
                    status = "Writing down the last words…"
                else:
                    status = "Writing the summary. A long meeting takes a few minutes; you can go on working."
                return {"state": m.state, "seconds": secs, "id": m.data["id"], "status": status, "problem": problem}
            return None
        if key == "meetingOptions":
            v, on = c.my_voice, bool(s["learn_voice"])
            detail = "" if not on else ": learned" if v.centre is not None else f": {min(v.heard, 4)} of 5 dictations so far"
            return {
                "canAsk": bool(c.engine.editor),
                "telegram": bool(c.engine.telegram),
                "drive": bool(c.drive.connected),
                "voice": "Know my voice, learned from my dictations and kept only on this PC" + detail,
                "voiceKnown": bool(on or v.heard > 0),
                "folder": s["copy_to"],
            }
        if key == "notes":
            return [{"id": n["id"], "text": n["text"], "time": n["time"]} for n in s.notes()]
        if key == "noteTalking":
            return bool(self._note_talking)
        if key == "words":
            return {
                "names": list(s["dictionary"]),
                "corrections": [list(x) for x in s["corrections"]],
                "snippets": [list(x) for x in s["snippets"]],
                "apart": [[w, ""] for w in s["leave_out"]],
                "noticed": [list(x) for x in s["noticed"][:12]],
                "learned": [list(x) for x in s["learned"][:30]],
            }
        if key == "styles":
            styles = s["styles"]
            return {k: styles.get(k, "") for k in APP_KINDS}
        if key == "styleChoices":
            return [dict(x) for x in STYLE_CHOICES]
        if key == "styleApps":
            return [dict(x) for x in STYLE_APPS]
        if key == "styleKinds":
            return [dict(x) for x in STYLE_KINDS]
        if key == "styleApart":
            own = s["apps"]
            names = list(dict.fromkeys((*getattr(c, "recent", ()), *own)))
            return [[p, win.kind_of(p, "", own)] for p in names]
        if key == "rewrites":
            return [list(x) for x in s["rewrites"]]
        if key == "numbers":
            stats = s.days()
            total_words = sum(v[0] for v in stats.values())
            total_seconds = sum(v[1] for v in stats.values())
            today = datetime.date.today()
            today_words = stats.get(str(today), [0, 0])[0]
            day = today
            if str(day) not in stats:
                day -= datetime.timedelta(1)
            streak = 0
            while str(day) in stats:
                streak += 1
                day -= datetime.timedelta(1)
            saved_min = max(0, total_words / 40 - total_seconds / 60)
            speed = round(total_words / max(total_seconds, 1) * 60) if stats else 0
            saved = f"{saved_min:.0f} min" if saved_min < 120 else f"{saved_min / 60:.1f} h"
            days = [
                {"day": str(today - datetime.timedelta(13 - i)), "words": int(stats.get(str(today - datetime.timedelta(13 - i)), [0, 0])[0])}
                for i in range(14)
            ]
            return {
                "words": total_words,
                "speed": speed,
                "saved": saved,
                "streak": streak,
                "days": days,
                "today": today_words,
                "total": total_words,
                "savedMinutes": round(saved_min, 1),
            }
        if key == "settings":
            out = {name: s[name] for name in SIMPLE_SETTINGS}
            out["startup"] = bool(self._startup)
            if out["command_key"] == s["key"]:
                out["command_key"] = ""  # dictating comes first
            return out
        if key == "lists":
            cur_key = s["key"]
            keys = list(win.KEYS)
            if cur_key and win.key_code(cur_key) is not None and cur_key not in keys:
                keys.append(cur_key)
            return {
                "keys": keys,
                "commandKeys": [k for k in win.COMMAND_KEYS if k != cur_key],
                "mics": self._mic_list(),
                "languages": list(meeting.LANGUAGES),
                "hasServer": self._has_server(),
                "strong": self._strong(),
            }
        if key == "shortcuts":
            out = []
            for action, what in SHORTCUT_LABELS:
                keys = win.shortcut(s, action)
                standard = win.SHORTCUTS[action]
                out.append({
                    "action": action,
                    "what": what,
                    "keys": keys,
                    "standard": standard,
                    "changed": keys != standard,
                    "taken": bool(c.keys.taken.get(action)),
                })
            return out
        if key == "fixedKeys":
            k = s["key"]
            return [
                {"keys": f"Hold {k}", "what": "Dictate"},
                {"keys": f"{k} twice", "what": "Hands-free; tap once to stop"},
                *([{"keys": f"Hold {s['command_key']}", "what": "Tell the PC what to do: open, play, search, click"}] if s["command_key"] not in ("", k) else []),
                {"keys": "Esc", "what": "Throw it away"},
                {"keys": "Ctrl + Shift + Alt + 1 to 4", "what": "Rewrite the selected text"},
            ]
        if key == "privacy":
            server = self._has_server() and not s["only_here"]
            if server:
                return (
                    "Your voice goes encrypted to your own server, which turns it into text and stores nothing. "
                    "English text, text you rewrite and meeting transcripts also go there. "
                    "Without internet, this PC does the speech part. Sound is dropped as soon as it is text."
                )
            if self._strong() and s["keep_history"]:
                return (
                    "Your voice is turned into text on this PC and sent nowhere. The last 20 recordings stay here, encrypted, for up to 7 days. "
                    "Try again also works on this PC, and deletes that recording once the new text is ready."
                )
            if self._has_server() and s["keep_history"]:
                return (
                    "Your voice is turned into text on this PC. The last 20 recordings stay here, encrypted, for up to 7 days. "
                    "Only when you press Try again does that one recording go to your own server. It is deleted here once the better text is ready."
                )
            return "Your voice is turned into text on this PC and sent nowhere. Sound is dropped as soon as it is text."
        if key == "credits":
            return [CREDITS_SERVER, CREDITS_LOCAL] if self._has_server() else [CREDITS_BIG, CREDITS_LOCAL] if self._strong() else [CREDITS_LOCAL]
        if key == "drive":
            connected = bool(c.drive.connected)
            text = "On this PC and in your notes folder in Google Drive." if connected else "On this PC. Google Drive isn't connected."
            return {"connected": connected, "text": text}
        if key == "mic":
            return {"testing": bool(self._mic_testing), "text": self._mic_text}
        return None

    # ---- controller signal slots

    def _on_changed(self):
        c, s = self.c, self.store
        if self._trying and not getattr(self._trying, "stream", None):
            self._stop_mic_test()
        if self.isVisible() and self._view is not None:
            live = getattr(c, "live_text", "") or ""
            if live != self._last_live:
                self._last_live = live
                self._send({"live": live})
        note = getattr(c, "note", "") or ""
        if note != self._last_note:
            self._last_note = note
            if note:
                self._tell(note)
        if c.phase in ("idle", "note") and self._note_talking:
            self._note_talking = False
            self._mark("noteTalking")
        self._update_clock()
        sig = (
            c.phase,
            s["mode"],
            bool(c.can_retry()),
            s["key"],
            s["keep_history"],
            bool(c.thinking),
            s["mic"],
            s["only_here"],
            bool(c.drive.connected),
            tuple(sorted(c.keys.taken.items())),
            str(c.speech_place()),
            getattr(c.my_voice, "heard", 0),
            getattr(c.my_voice, "centre", None) is not None,
            bool(getattr(c, "meeting_starting", False)),
            getattr(c.meeting, "state", None) if c.meeting else None,
            tuple(getattr(c, "recent", ())),
        )
        if sig != self._last_changed_sig:
            self._last_changed_sig = sig
            self._mark(
                "phase", "seconds", "mode", "canRetry", "place", "key", "keepHistory",
                "thinking", "recordingMeeting", "meetingOptions", "noteTalking",
                "settings", "lists", "shortcuts", "fixedKeys", "privacy", "credits",
                "drive", "styleApart",
            )
        else:
            self._mark("phase", "seconds")

    def _on_finished(self, *_):
        self._note_talking = False
        self._update_clock()
        self._mark("history", "numbers", "canRetry", "phase", "seconds", "noteTalking", "styleApart")

    def _on_retried(self, *_):
        self._mark("history", "canRetry", "phase", "seconds")

    def _on_history_changed(self):
        self._mark("history", "canRetry", "phase", "seconds")

    def _sound_folder(self):
        folder = os.path.dirname(meeting.sound_path(self.c.meetings_folder, "x"))
        os.makedirs(folder, exist_ok=True)
        return folder

    def _act_meeting_sound(self, data):
        d = self._find_meeting(data.get("id"))
        path = d and meeting.sound_path(self.c.meetings_folder, d["id"])
        if d and not os.path.exists(path) and d.get("sound_drive") and self.c.drive.connected:
            path = self.c.drive.sound_place(d["sound_drive"])
            if path.startswith("https://"):
                return webbrowser.open(path)
            if not os.path.exists(path):
                return self.c.show("It isn't in your Google Drive folder any more", 5)
        if path and os.path.exists(path):
            subprocess.Popen(f'explorer.exe /select,"{os.path.normpath(path)}"', close_fds=True)

    def _act_sound_to_drive(self, data):
        d = self._find_meeting(data.get("id"))
        if d is None or not self._sound_size(d):
            return
        if self.c.drive.connected:
            self.c.sound_to_drive(d)
            self._mark("meeting")
        else:
            DriveSetup(self).exec()

    def _sound_place(self, d):
        """One short line about where the sound is, or ""."""
        size, known = self._sound_size(d), d.get("sound_drive")
        if not size:
            return "The sound is in your Google Drive." if known else ""
        if known:
            return "Uploading to Google Drive. It stays on this PC until Google has all of it."
        if d.get("sound_now"):
            return "Waiting to go to Google Drive"
        if self.c.store["sound_to_drive"] and self.c.drive.connected:
            day = datetime.datetime.fromtimestamp(os.path.getmtime(meeting.sound_path(self.c.meetings_folder, d["id"])) + SOUND_DAYS * 86400)
            return f"On this PC. Moves to Google Drive on {day.day} {day:%B}."
        return "On this PC"

    def _sound_size(self, d):
        try:
            return 0 if self._meeting_running(d) else os.path.getsize(meeting.sound_path(self.c.meetings_folder, d["id"]))
        except OSError:
            return 0

    def _on_meeting_changed(self):
        m = self.c.meeting
        if m and m.state == "listening" and m is not self._seen_meeting:  # started from the pill or by a call: the page shows it when it is opened
            self._seen_meeting = m
            if not self.isVisible():
                self._open_meeting_id = m.data["id"]
        self._update_clock()
        self._mark("meetings", "meeting", "folders", "recordingMeeting", "meetingOptions", "lists")

    def _on_answered(self, d, text):
        about = d["id"] if isinstance(d, dict) and isinstance(d.get("id"), str) else ""
        self._send_answer(str(text), "", [], about)
        self._mark("thinking", "meeting", "meetings", "folders")

    def _on_meetings_answered(self, text, passages, sources):
        items = [
            {"id": str(src[0]), "title": str(src[1]), "date": str(src[2])}
            for src in (sources or ())
            if isinstance(src, (list, tuple)) and len(src) >= 3
        ]
        self._send_answer(str(text), str(passages or ""), items, "")
        self._mark("thinking")

    def _on_meeting_rewritten(self, *_):
        self._mark("thinking", "meeting", "meetings")

    def _on_drive_changed(self, problem):
        if problem:
            self._tell(str(problem), bad=True)
        self._mark("drive", "meetingOptions", "settings")

    def _on_inputs_changed(self):
        self._mark("lists")

    def _on_newer(self):
        self._update_ready = True
        self._mark("update")

    def _on_lesson(self):
        self._mark("words")

    def _on_level(self, v):
        if not self.isVisible() or self._view is None or not self.c.session:
            return
        self._send_level(v)

    def _on_loud(self, v):
        if not self.isVisible() or self._view is None or not self._trying:
            return
        self._send_level(v)

    def _send_level(self, v):
        now = time.monotonic()
        if now - self._last_level_at < LEVEL_INTERVAL_S:
            return
        self._last_level_at = now
        try:
            level = max(0.0, min(1.0, float(v)))
        except (TypeError, ValueError):
            return
        self._send({"level": level})

    # ---- incoming page messages

    def _on_message(self, data):
        if not isinstance(data, dict):
            _log("face: ignored non-dict message")
            return
        action = data.get("do")
        if type(action) is not str or action not in self._actions:
            _log("face: unknown action")
            return
        handler = self._actions[action]
        try:
            handler(data)
        except Exception as e:
            _log(f"face: action {action} failed ({type(e).__name__})")
            self._tell("That didn't work. Please try again.", bad=True)
            self._mark("phase", "thinking", "mic", "recordingMeeting")

    def _bad(self, action):
        _log(f"face: invalid payload for {action}")

    # ---- actions

    def _act_speak(self, _):
        if self.c.phase in ("idle", "note", "free"):
            self.c.keys.click()

    def _act_cancel(self, _):
        self.c.keys.reset()
        self.c.handle("discard")

    def _act_copy(self, data):
        text = data.get("text")
        if type(text) is not str:
            return self._bad("copy")
        copy(text)
        self._tell("Copied")

    def _act_copy_exact(self, data):
        entry_id = data.get("id")
        if type(entry_id) is not str:
            return self._bad("copyExact")
        _, entry = self._find_history(entry_id)
        if entry and entry.get("raw"):
            copy(entry["raw"])
            self._tell("Copied")

    def _act_mode(self, data):
        mode_id = data.get("id")
        if type(mode_id) is not str or mode_id not in self.modes:
            return self._bad("mode")
        self.change("mode", mode_id)

    def _act_retry(self, data):
        mode_id = data.get("mode")
        entry_id = data.get("id", "")
        if type(mode_id) is not str or mode_id not in self.modes or (entry_id is not None and type(entry_id) is not str):
            return self._bad("retry")
        if entry_id and self.store.history:
            index, entry = self._find_history(entry_id)
            if entry is None:
                return
            if entry.get("sound"):
                return self.c.retry_entry(entry, mode_id)
            if index == 0 and self.c.can_retry():
                self.c.retry(mode_id)
            return
        if self.c.can_retry():
            self.c.retry(mode_id)

    def _act_update(self, _):
        self.c.update_now()

    def _act_guide(self, _):
        self.show_guide()

    def _act_correct_entry(self, data):
        entry_id, text = data.get("id"), data.get("text")
        if type(entry_id) is not str or type(text) is not str:
            return self._bad("correctEntry")
        _, entry = self._find_history(entry_id)
        clean = text.strip()
        if entry and clean:
            self.c.fix_entry(entry, clean)
            self._mark("history")

    def _act_delete_entry(self, data):
        entry_id = data.get("id")
        if type(entry_id) is not str:
            return self._bad("deleteEntry")
        index, entry = self._find_history(entry_id)
        if entry is None:
            return
        self._deleted_history[entry_id] = (entry, index)
        while len(self._deleted_history) > DELETED_LIMIT:
            oldest = next(iter(self._deleted_history))
            self._deleted_history.pop(oldest)
        self.store.drop(entry, keep_sound=True)
        self._prune_history_ids()
        self._mark("history")

    def _act_restore_entry(self, data):
        payload = data.get("entry")
        if type(payload) is not dict:
            return self._bad("restoreEntry")
        entry_id = payload.get("id")
        restored = None
        at = 0
        if type(entry_id) is str and entry_id in self._deleted_history:
            restored, at = self._deleted_history.pop(entry_id)
        elif type(payload.get("text")) is str and payload["text"].strip():
            day = payload.get("day", "")
            hm = payload.get("time", "")
            stamp = f"{day} {hm}" if type(day) is str and type(hm) is str and DAY_TIME_RE.match(f"{day} {hm}") else time.strftime("%Y-%m-%d %H:%M")
            restored = {"time": stamp, "text": payload["text"]}
        else:
            return self._bad("restoreEntry")
        if any(h is restored for h in self.store.history):
            return
        at = max(0, min(at, len(self.store.history)))
        self.store.history = self.store.history[:at] + [restored] + self.store.history[at:]
        self.store._write("history.json", self.store.history)
        if not restored.get("failed"):
            self.store.to_send(restored["time"][:10])
        self._mark("history")

    def _act_to_notes(self, data):
        text = data.get("text")
        if type(text) is not str:
            return self._bad("toNotes")
        if not text.strip():
            return
        self.store.notes().insert(0, {"id": str(time.time_ns()), "time": time.strftime("%Y-%m-%d %H:%M"), "text": text})
        self.store.keep_notes()
        self._tell("Saved")
        self._mark("notes")

    def _act_forget_history(self, _):
        self.store.forget()
        self._deleted_history.clear()
        self._prune_history_ids()
        self._mark("history")

    def _act_keep_history(self, data):
        on = data.get("on")
        if type(on) is not bool:
            return self._bad("keepHistory")
        self.change("keep_history", on)

    def _act_meeting_start(self, _):
        if not (self.c.meeting and self.c.meeting.state == "listening"):
            self.c.start_meeting(self._meeting_started)
        self._mark("recordingMeeting", "meetings", "meeting")

    def _act_meeting_stop(self, _):
        if self.c.meeting and self.c.meeting.state == "listening":
            self.c.stop_meeting()
        self._mark("recordingMeeting")

    def _act_open_meeting(self, data):
        meeting_id = data.get("id")
        if type(meeting_id) is not str:
            return self._bad("openMeeting")
        if meeting_id == "":
            self._open_meeting_id = ""
            self._send_answer("", "", [], "")
            self._mark("meeting")
            return
        if self._find_meeting(meeting_id) is not None:
            self._open_meeting_id = meeting_id
            self._send_answer("", "", [], "")
            self._mark("meeting")

    def _act_save_meeting(self, data):
        mid, title, summary, notes = data.get("id"), data.get("title"), data.get("summary"), data.get("notes")
        if not all(type(x) is str for x in (mid, title, summary, notes)):
            return self._bad("saveMeeting")
        d = self._find_meeting(mid)
        if d is None:
            return
        d["title"] = title.strip() or d["title"]
        d["summary"] = summary
        d["notes"] = notes
        self.c.save_meeting(d)
        self._mark("meetings", "meeting", "folders")

    def _act_rename_speaker(self, data):
        mid, old, new = data.get("id"), data.get("old"), data.get("new")
        if not all(type(x) is str for x in (mid, old, new)):
            return self._bad("renameSpeaker")
        d = self._find_meeting(mid)
        if d is None or self._meeting_running(d):
            return
        if meeting.rename(d, old, new):
            self.c.save_meeting(d)
            self._mark("meeting", "meetings")

    def _act_meeting_folder(self, data):
        mid, name = data.get("id"), data.get("name")
        if type(mid) is not str or type(name) is not str:
            return self._bad("meetingFolder")
        d = self._find_meeting(mid)
        if d is None:
            return
        names = meeting.folders(self.c.meetings())
        clean = " ".join(name.split())[:40]
        d["folder"] = next((n for n in names if n.lower() == clean.lower()), clean)
        self.c.save_meeting(d)
        self._mark("meetings", "meeting", "folders")

    def _act_meeting_again(self, data):
        mid, language = data.get("id"), data.get("language", "")
        if type(mid) is not str or type(language) is not str or (language and language not in meeting.LANGUAGES):
            return self._bad("meetingAgain")
        d = self._find_meeting(mid)
        if d is None or self._meeting_running(d) or self.c.thinking or not self.c.engine.editor:
            return
        kind = d.get("kind", "meeting") if language else self.store["notes_kind"]
        self._send_answer("Writing the summary…", "", [], d["id"])
        self.c.rewrite_meeting(d, language or self.store["summary_language"], kind)
        self._mark("thinking")

    def _act_ask(self, data):
        mid, question = data.get("id"), data.get("question")
        if type(mid) is not str or type(question) is not str:
            return self._bad("ask")
        q = question.strip()
        d = self._find_meeting(mid)
        if not q or d is None or self._meeting_running(d) or self.c.thinking or not self.c.engine.editor:
            return
        self._send_answer("Reading the meeting…", "", [], d["id"])
        self.c.think(d, q)
        self._mark("thinking")

    def _act_ask_all(self, data):
        question, folder = data.get("question"), data.get("folder", "")
        if type(question) is not str or type(folder) is not str:
            return self._bad("askAll")
        q = question.strip()
        if not q or self.c.thinking:
            return
        self._send_answer("Looking through your meetings…", "", [], "")
        self.c.ask_all_meetings(q, folder)
        self._mark("thinking")

    def _act_missed(self, data):
        minutes = data.get("minutes")
        if type(minutes) is not int or minutes < 0 or minutes > 300:
            return self._bad("missed")
        m = self.c.meeting
        if not m or m.state != "listening" or self.c.thinking:
            return
        self._send_answer("Reading what was said…", "", [], m.data["id"])
        self.c.missed(minutes)
        self._mark("thinking")

    def _act_meeting_export(self, data):
        mid = data.get("id")
        if type(mid) is not str:
            return self._bad("meetingExport")
        d = self._find_meeting(mid)
        if d is None:
            return
        default = "".join(x for x in d["title"] if x.isalnum() or x in " -_").strip() + ".md"
        path, _ = QFileDialog.getSaveFileName(self, "Save meeting", default, "Text (*.md *.txt)")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as f:
                    f.write(meeting.markdown(d))
            except OSError as e:
                prompt(self, "Lekhani", f"Couldn't save it there: {e.strerror}")

    def _act_delete_meeting(self, data):
        mid = data.get("id")
        if type(mid) is not str:
            return self._bad("deleteMeeting")
        d = self._find_meeting(mid)
        if d is None or self._meeting_running(d) or self.c.thinking:
            return
        self.c.delete_meeting(d)
        if self._open_meeting_id == mid:
            self._open_meeting_id = ""
        self._mark("meetings", "meeting", "folders")

    def _act_meeting_copy(self, data):
        mid = data.get("id")
        if type(mid) is not str:
            return self._bad("meetingCopy")
        d = self._find_meeting(mid)
        if d is not None:
            copy(meeting.for_ai(d) if data.get("for") == "ai" else meeting.transcript(d) if data.get("for") == "text" else meeting.markdown(d))
            self._tell("Copied")

    def _act_meeting_telegram(self, data):
        mid = data.get("id")
        if type(mid) is not str:
            return self._bad("meetingTelegram")
        d = self._find_meeting(mid)
        if d is not None:
            self.c.telegram(d)

    def _act_meeting_drive(self, data):
        mid = data.get("id")
        if type(mid) is not str:
            return self._bad("meetingDrive")
        d = self._find_meeting(mid)
        if d is None:
            return
        if self.c.drive.connected:
            self.c.to_drive(d)
        else:
            DriveSetup(self).exec()

    def _act_search_meetings(self, data):
        text, folder = data.get("text", ""), data.get("folder", "")
        if type(text) is not str or type(folder) is not str:
            return self._bad("searchMeetings")
        self._meeting_search = text
        self._meeting_folder = folder
        self._mark("meetings")

    def _act_choose_folder(self, _):
        path = QFileDialog.getExistingDirectory(self, "Save a copy of every meeting in", self.store["copy_to"])
        if path and path != self.store["copy_to"]:
            self.change("copy_to", path)

    def _act_no_folder(self, _):
        if self.store["copy_to"]:
            self.change("copy_to", "")

    def _act_forget_voice(self, _):
        self.c.forget_voice()
        self._mark("meetingOptions", "settings")

    def _act_drive_setup(self, _):
        DriveSetup(self).exec()
        self._mark("drive", "meetingOptions", "settings")

    def _act_new_note(self, data):
        text = data.get("text", "")
        if type(text) is not str:
            return self._bad("newNote")
        if text.strip():
            note = {"id": str(time.time_ns()), "time": time.strftime("%Y-%m-%d %H:%M"), "text": text}
            self.store.notes().insert(0, note)
            self.store.keep_notes()
        else:
            empty_note = next((n for n in self.store.notes() if not n["text"].strip()), None)
            if not empty_note:
                empty_note = {"id": str(time.time_ns()), "time": time.strftime("%Y-%m-%d %H:%M"), "text": ""}
                self.store.notes().insert(0, empty_note)
        self._mark("notes")

    def _act_save_note(self, data):
        note_id, text = data.get("id"), data.get("text")
        if type(note_id) is not str or type(text) is not str:
            return self._bad("saveNote")
        note = next((n for n in self.store.notes() if n["id"] == note_id), None)
        if note is None:
            return
        note["text"] = text
        note["time"] = time.strftime("%Y-%m-%d %H:%M")
        self.store.notes().sort(key=lambda n: n["time"], reverse=True)
        self.store.keep_notes()
        self._mark("notes")

    def _act_delete_note(self, data):
        note_id = data.get("id")
        if type(note_id) is not str:
            return self._bad("deleteNote")
        note = next((n for n in self.store.notes() if n["id"] == note_id), None)
        if note is None:
            return
        self._deleted_notes[note_id] = note
        while len(self._deleted_notes) > DELETED_LIMIT:
            oldest = next(iter(self._deleted_notes))
            self._deleted_notes.pop(oldest)
        self.store.notes()[:] = [n for n in self.store.notes() if n is not note]
        self.store.keep_notes()
        self._mark("notes")

    def _act_restore_note(self, data):
        payload = data.get("note")
        if type(payload) is not dict:
            return self._bad("restoreNote")
        nid = payload.get("id")
        if type(nid) is str and nid in self._deleted_notes:
            note = self._deleted_notes.pop(nid)
        elif type(payload.get("text")) is str and payload["text"].strip():
            stamp = payload.get("time")
            stamp = stamp if type(stamp) is str and DAY_TIME_RE.match(stamp) else time.strftime("%Y-%m-%d %H:%M")
            note = {"id": nid if type(nid) is str and nid else str(time.time_ns()), "time": stamp, "text": payload["text"]}
        else:
            return self._bad("restoreNote")
        self.store.notes()[:] = [n for n in self.store.notes() if n["id"] != note["id"]]
        self.store.notes().insert(0, note)
        self.store.notes().sort(key=lambda n: n["time"], reverse=True)
        self.store.keep_notes()
        self._mark("notes")

    def _act_note_talk(self, data):
        note_id = data.get("id", "")
        if type(note_id) is not str:
            return self._bad("noteTalk")
        if self.c.phase in ("idle", "note", "free"):
            if self.c.phase in ("idle", "note"):
                self._note_talking = True
                self._note_talk_id = note_id
            self.c.keys.click()
            self._mark("noteTalking")

    def _act_save_words(self, data):
        kind, items = data.get("kind"), data.get("items")
        if type(kind) is not str or type(items) is not list:
            return self._bad("saveWords")
        if kind == "names":
            if not all(type(x) is str for x in items):
                return self._bad("saveWords")
            self.store["dictionary"] = _dedupe_words(items)
        elif kind == "corrections":
            if not _is_pair_list(items):
                return self._bad("saveWords")
            self.store["corrections"] = _dedupe_pairs(items)
        elif kind == "snippets":
            if not _is_pair_list(items):
                return self._bad("saveWords")
            self.store["snippets"] = _dedupe_pairs(items)
        elif kind == "apart":
            words = []
            for x in items:
                if type(x) is str:
                    words.append(x)
                elif type(x) is list and len(x) == 2 and type(x[0]) is str and type(x[1]) is str:
                    words.append(x[0])
                else:
                    return self._bad("saveWords")
            self.store["leave_out"] = _dedupe_words(words)
        else:
            return self._bad("saveWords")
        self._mark("words")

    def _act_accept_word(self, data):
        pair = data.get("pair")
        if not (type(pair) is list and len(pair) == 2 and type(pair[0]) is str and type(pair[1]) is str):
            return self._bad("acceptWord")
        if not pair[0].strip() or not pair[1].strip():
            return self._bad("acceptWord")
        self.store.accept(pair[0], pair[1])
        self._mark("words")

    def _act_unlearn_word(self, data):
        pair = data.get("pair")
        if not (type(pair) is list and len(pair) == 2 and type(pair[0]) is str and type(pair[1]) is str):
            return self._bad("unlearnWord")
        if not pair[0].strip() or not pair[1].strip():
            return self._bad("unlearnWord")
        self.store.unlearn([pair[0], pair[1]])
        self._mark("words")

    def _act_save_style(self, data):
        app_kind, style_id = data.get("app"), data.get("id")
        if type(app_kind) is not str or app_kind not in APP_KINDS or type(style_id) is not str or style_id not in STYLE_IDS:
            return self._bad("saveStyle")
        self.change("styles", {**self.store["styles"], app_kind: style_id})

    def _act_save_style_apart(self, data):
        items = data.get("items")
        if not _is_pair_list(items):
            return self._bad("saveStyleApart")
        apps = {}
        for program, kind in items:
            program = program.strip()
            if not program or kind not in win.KINDS:
                return self._bad("saveStyleApart")
            apps[program] = kind
        self.change("apps", apps)

    def _act_save_rewrites(self, data):
        items = data.get("items")
        if not _is_pair_list(items) or len(items) != 4:
            return self._bad("saveRewrites")
        self.store["rewrites"] = [[name.strip() or "Rewrite", order.strip()] for name, order in items]
        self._mark("rewrites")

    def _act_set(self, data):
        name = data.get("name")
        if type(name) is not str or name not in self._allowed_settings:
            _log("face: refused unknown setting")
            return
        value = data.get("value")
        if not self._allowed_settings[name](value):
            _log(f"face: refused invalid value for setting {name}")
            return
        if name == "my_name":
            value = value.strip()
        self.change(name, value)

    def _act_record_key(self, _):
        if self._recording_key:
            return
        self._recording_key = True
        self._mark("recordingKey")
        self.c.keys.capture(self._key_recorded.emit)

    def _act_record_key_stop(self, _):
        self._stop_recording_key()

    def _stop_recording_key(self):
        if not self._recording_key:
            return
        self._recording_key = False
        self._mark("recordingKey")
        self.c.keys.capture_stop()

    def _on_key_recorded(self, name, problem):
        self._recording_key = False
        self._mark("recordingKey")
        if name:
            code = win.key_code(name)
            if code is None:
                return
            self.change("key", name)
            msg = f"Your dictation key is now {name}"
            if win.is_mouse_key(code):
                msg += ". It also keeps its normal job, for example Back in a browser."
            self._tell(msg)
        elif problem:
            self._tell(problem, bad=True)

    def _act_startup(self, data):
        on = data.get("on")
        if type(on) is not bool:
            return self._bad("startup")
        try:
            win.start_with_windows(on)
            self._startup = bool(win.starts_with_windows())
        except OSError as e:
            self._tell(str(e) or "Couldn't change startup setting.", bad=True)
        self._mark("settings")

    def _act_set_shortcut(self, data):
        action, keys = data.get("action"), data.get("keys")
        if type(action) is not str or action not in win.SHORTCUTS or type(keys) is not str:
            return self._bad("setShortcut")
        old = win.shortcut(self.store, action)
        if keys == old:
            return
        parsed = win.parse_shortcut(keys) if keys else None
        if keys and not parsed:
            self._tell("Use at least two of Ctrl, Alt, Shift plus A-Z, 0-9 or F1-F12 (no Win, and not Ctrl+Shift+Alt+1 to 4).", bad=True)
            self._mark("shortcuts")
            return
        if parsed and any(a != action and win.parse_shortcut(win.shortcut(self.store, a)) == parsed for a in win.SHORTCUTS):
            self._tell(f"{keys} is already used by another Lekhani shortcut.", bad=True)
            self._mark("shortcuts")
            return
        d = dict(self.store["shortcuts"])
        d[action] = keys
        self.change("shortcuts", d)

    def _act_reset_shortcut(self, data):
        action = data.get("action")
        if type(action) is not str or action not in win.SHORTCUTS:
            return self._bad("resetShortcut")
        default = win.SHORTCUTS[action]
        if any(a != action and win.shortcut(self.store, a) == default for a in win.SHORTCUTS):
            self._tell(f"{default} is already used by another Lekhani shortcut.", bad=True)
            self._mark("shortcuts")
            return
        d = dict(self.store["shortcuts"])
        d.pop(action, None)
        self.change("shortcuts", d)

    # ---- microphone test

    def _act_mic_test(self, _):
        if self._trying:
            self._stop_mic_test()
            return
        if self.c.session:
            self._mic_testing = False
            self._mic_text = "Finish your dictation first."
            self._mark("mic")
            return
        self._mic_testing = True
        self._mic_text = "Starting the microphone…"
        self._mark("mic")
        try:
            self.c.opener.submit(self.c.test_microphone, self._loud.emit, self._test_started.emit)
        except RuntimeError:
            self._on_test_started(None)

    def _on_test_started(self, r):
        if r is None:
            self._mic_testing = False
            self._mic_text = "The microphone didn't start. Check Windows Settings > Privacy > Microphone."
            self._mark("mic")
            return
        self._trying = r
        if not getattr(r, "stream", None):
            self._stop_mic_test()
            return
        self._mic_testing = True
        self._mic_text = "Say something now, as loud as you normally speak\u2026"
        self._mic_timer.start()
        self._mark("mic", "lists")

    def _stop_mic_test(self):
        r, self._trying = self._trying, None
        self._mic_timer.stop()
        if r is None:
            self._mic_testing = False
            self._mark("mic")
            return
        try:
            self.c.opener.submit(self._finish_mic_test, r)
        except RuntimeError:
            self._on_test_stopped(None)

    def _finish_mic_test(self, r):
        try:
            self.c.inputs.close(r)
            top = float(max(loudness(r.take(True))))
        except Exception:
            top = None
        finally:
            if getattr(self.c, "test_mic", None) is r:
                self.c.test_mic = None
        self._test_stopped.emit(top)

    def _on_test_stopped(self, top):
        self._mic_timer.stop()
        self._mic_testing = False
        if top is None:
            self._mic_text = "The microphone test failed. Try again."
        elif top > -42:
            self._mic_text = "Good. I hear you well."
        elif top > -60:
            self._mic_text = "I hear you, but quietly. Speak closer to the microphone, or raise its volume in Windows."
        else:
            self._mic_text = "I hear almost nothing. Choose another microphone, or check that it isn't muted."
        self._mark("mic", "lists")

    # ---- backup save / load

    def _act_backup_save(self, _):
        if self._backup_busy:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save a backup", "Lekhani backup.json", "JSON files (*.json)")
        if not path:
            return
        snapshot = deepcopy(self.store.backup())

        def write():
            with open(path, "w", encoding="utf-8") as f:
                json.dump(snapshot, f, ensure_ascii=False, indent=1)

        self._run_backup("save", write)

    def _act_backup_load(self, _):
        if self._backup_busy:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Load a backup", "", "JSON files (*.json)")
        if not path:
            return

        def read():
            with open(path, encoding="utf-8") as f:
                return json.load(f)

        self._run_backup("load", read)

    def _run_backup(self, kind, work):
        self._backup_busy = True

        def run():
            result, error = None, ""
            try:
                result = work()
            except Exception as failure:
                error = str(failure) or type(failure).__name__
            self._backup_done.emit(kind, result, error)

        try:
            threading.Thread(target=run, daemon=True, name="backup file").start()
        except RuntimeError as failure:
            self._backup_done.emit(kind, None, str(failure))

    def _on_backup_done(self, kind, result, error):
        self._backup_busy = False
        loading = kind == "load"
        title = "Couldn't load backup" if loading else "Couldn't save backup"
        if error:
            prompt(self, title, error)
            return
        if loading:
            try:
                restored = self.store.restore(result)
            except (OSError, ValueError) as failure:
                prompt(self, title, str(failure))
                return
            if not restored:
                prompt(self, title, "This file is not a valid Lekhani backup.")
                return
            self._mark_all()
            prompt(self, "Backup loaded", "Restart Lekhani to see everything: right-click the pill, Quit Lekhani, then open it again.")
