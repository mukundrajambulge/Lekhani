"""The pill, the tray icon, the settings window, and the dictation flow that connects them."""
import datetime
import json
import os
import re
import subprocess
import sys
import zlib
import threading
import time
import traceback
from collections import deque
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import sounddevice as sd
from math import cos, exp, tau

from PySide6.QtCore import QMimeData, QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QBrush, QColor, QCursor, QFont, QFontMetrics, QGuiApplication, QIcon, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap, QTextLayout, QTextOption
from PySide6.QtWidgets import QApplication, QKeySequenceEdit, QMenu, QSystemTrayIcon, QWidget

from . import calls, meeting, webview, win
from .again import KEEP_MOST, Kept
from .brain import Lekhni
from .commands import Hands, name_programs, quiet_since, understand
from .context import Context
from .myvoice import MyVoice
from .quiet import Quiet
from .drive import Drive, Problem, day_page, notes_page, page
from .core import enter_said, name_form, RATE, code_words, cut_long, cut_spoken, empty_reason, fit, for_chat, join, paragraphs, tidy, to_roman
from .own import replace_heard, split_at
from .engine import Engine
from .learn import Learner, fixes, judge
from .ear import Ear
from .place import WAIT, nowhere, place
from .live import Live
from .remote import Grammar, Upload, guess_names
from .recorder import Microphones, NO_MIC, Recorder
from .wake import Wake, called
from .window import (DEFAULT_THEME, GLYPHS, SPACE_4, SPACE_12, SPACE_16,
                     WAVE_TONES, Home, Window, capsule_radius, draw_glyph, font, look, tone)

FOLDER = os.path.join(os.environ.get("APPDATA", os.path.expanduser("~")), "BolType")
MODES = {"auto": "Auto (Hindi, Marathi, English and mixed)", "hi": "Hindi + English", "mr": "Marathi + English", "en": "English (still notices Marathi and Hindi)"}
DEFAULTS = {"mode": "auto", "key": "Right Ctrl", "command_key": "Right Alt", "wake": False, "roman": False, "marks": True, "show_pill": True, "sounds": False, "idle_minutes": 5,
            "keep_history": True, "dictionary": [], "corrections": [], "welcomed": False, "theme": DEFAULT_THEME, "startup_set": False, "pill_at": None, "clean": True, "fit": True, "leave_out": [],
            "styles": {}, "shortcuts": {}, "telegram": False, "drive": False, "drive_all": True, "drive_docs": {}, "drive_waiting": [], "copy_to": "", "apps": {}, "mic": "", "grammar": True, "guess_names": True, "snippets": [], "my_name": "", "learn": True, "learned": [], "noticed": [], "ignored": [], "meeting_pc": True, "meeting_sound": True, "sound_to_drive": None, "quick": False, "learn_voice": False, "auto_meeting": "start", "only_here": False, "say_enter": True, "live": True, "summary_language": "English", "notes_kind": "meeting", "paragraphs": True, "guided": False, "quiet": True, "screen_names": True, "code": True,
            "rewrites": [["Polish", "Improve the wording: clear, correct and natural. Keep the meaning and the language."], ["Shorter", "Make this shorter. Keep every fact."],
                         ["To English", "Translate to natural English."], ["AI prompt", "Turn this into a clear prompt for an AI assistant: the goal, the details, and what the result should look like."]]}
COMMAND_QUIET, COMMAND_LONGEST = 1.1, 15  # seconds: a voice command ends this long after its last word, and never runs longer
SOUND_DAYS = 3  # a meeting's sound stays on this PC this long before it moves to the user's Google Drive, if they want that
LONGEST = 600  # seconds, in case the key gets stuck
MOVED = "Click where the text should go, or press Ctrl+V"
FAILED = "Not written yet. Press Try again."


def _whole(s, audio):
    parts = [c for c in s.get("chunks", ()) if c is not None and len(c)]
    if audio is not None and len(audio):
        parts.append(audio)
    return np.concatenate(parts, dtype=np.float32) if parts else np.zeros(0, np.float32)


def _typing(text, spaced, edges, d):
    if not text:
        return "", False
    if d.get("fit") and edges is not None and None not in edges[:2]:
        before, after, names = edges
        keep = set(names if d["screen_names"] else ())
        keep.update(name.split()[0] for name in (*d["dictionary"], d["my_name"], *(b for _, b in d["corrections"])) if name.strip())
        return fit(text, before, after, keep), True
    return (" " + text if spaced and text[0] not in ",.?!\n" else text), False


class Store:
    def __init__(self, folder=FOLDER):
        self.folder, self.all_notes = folder, None
        self.kept = Kept(folder)
        os.makedirs(folder, exist_ok=True)
        saved = self._read("settings.json", {})
        self.data = {**DEFAULTS, **saved}
        if "live" not in saved:
            self.data["say_enter"] = True
            if saved:
                try:
                    self._write("settings.json", {**saved, "live": True, "say_enter": True})
                except OSError as e:
                    log(e)
        self.history = self._read("history.json", [])
        if win.key_code(self.data["key"]) is None:
            self.data["key"] = DEFAULTS["key"]
        if self.data["command_key"] and self.data["command_key"] not in win.COMMAND_KEYS:
            self.data["command_key"] = DEFAULTS["command_key"]
        for name, known in (("mode", MODES),):
            if self.data[name] not in known:
                self.data[name] = DEFAULTS[name]

        if not self.data["quick"]:  # the grammar check adds 1 to 4 s to every English sentence: only for those who ask for it
            self.data.update(quick=True, grammar=False)

        # formal in email and casual in chats, unless the user chose something else; "chat" is the setting from before there were four
        self.data["styles"] = {"email": "formal", "chat": self.data.pop("chat", "") or "light", "work": "", "other": "", **self.data["styles"]}

    def add_waiting(self):
        """Words put in add.json from outside, for example by an update, join the dictionary once. Called by the copy that runs."""
        new = self._read("add.json", {})
        for name in ("dictionary", "corrections"):
            self.data[name] = self.data[name] + [x for x in new.get(name, []) if x not in self.data[name]]
        if new.get("learn_voice"):  # the user agreed elsewhere
            self.data["learn_voice"] = True
        if new.get("only_here"):
            self.data["only_here"] = True
        if new.get("theme") in ("light", "dark"):
            self.data["theme"] = new["theme"]
        if new:
            self["dictionary"] = self.data["dictionary"]  # saves everything
            os.remove(os.path.join(self.folder, "add.json"))

    def _read(self, name, default):
        try:
            with open(os.path.join(self.folder, name), encoding="utf-8") as f:
                got = json.load(f)
            return got if isinstance(got, type(default)) else default
        except (OSError, ValueError):
            return default

    def _write(self, name, value):
        path = os.path.join(self.folder, name)
        with open(path + ".new", "w", encoding="utf-8") as f:
            json.dump(value, f, ensure_ascii=False, indent=1)
        os.replace(path + ".new", path)

    def __getitem__(self, k):
        return self.data[k]

    def __setitem__(self, k, v):
        self.data[k] = v
        self._write("settings.json", self.data)

    def backup(self):
        names = ("mode", "key", "roman", "marks", "clean", "fit", "leave_out", "dictionary", "corrections", "snippets", "rewrites", "styles", "apps", "my_name", "theme", "sounds", "show_pill", "live", "say_enter", "summary_language", "notes_kind", "auto_meeting", "grammar", "guess_names", "learn", "shortcuts")
        return {"boltype": 1, "settings": {k: self.data[k] for k in names if k in DEFAULTS and k in self.data}}

    def restore(self, d):
        if not isinstance(d, dict) or "boltype" not in d or not isinstance(d.get("settings"), dict):
            return False
        names = ("mode", "key", "roman", "marks", "clean", "fit", "leave_out", "dictionary", "corrections", "snippets", "rewrites", "styles", "apps", "my_name", "theme", "sounds", "show_pill", "live", "say_enter", "summary_language", "notes_kind", "auto_meeting", "grammar", "guess_names", "learn", "shortcuts")
        merge = ("dictionary", "corrections", "snippets", "leave_out")
        for k, v in d["settings"].items():
            if k not in names or k not in DEFAULTS or type(v) is not type(DEFAULTS[k]):
                continue
            if (k == "mode" and v not in MODES) or (k == "key" and win.key_code(v) is None) or (k == "command_key" and v and v not in win.COMMAND_KEYS) or (k == "summary_language" and v not in meeting.LANGUAGES):
                continue
            if k in ("corrections", "snippets", "rewrites") and not all(isinstance(x, list) and len(x) == 2 and all(isinstance(s, str) for s in x) for x in v):
                continue
            if k == "rewrites" and len(v) != len(DEFAULTS["rewrites"]):
                continue
            if k in ("dictionary", "leave_out") and not all(isinstance(x, str) for x in v):
                continue
            if isinstance(v, dict):
                if all(isinstance(x, str) for x in v.values()):
                    if k == "shortcuts":
                        v = {a: s for a, s in v.items() if a in win.SHORTCUTS and (s == "" or win.parse_shortcut(s) is not None)}
                    self.data[k] = {**self.data[k], **v}
                continue
            self.data[k] = (self.data[k] + [x for x in v if x not in self.data[k]]) if k in merge else v
        self._write("settings.json", self.data)
        return True

    def notes(self):
        """Every note, the last changed first: {"id", "time", "text"}. notes.json is from before there could be more than one."""
        if self.all_notes is None:
            first = self._read("notes.json", "")
            self.all_notes = self._read("all_notes.json", [{"id": "first", "time": time.strftime("%Y-%m-%d %H:%M"), "text": first}] if first.strip() else [])
        return self.all_notes

    def keep_notes(self):
        self._write("all_notes.json", [n for n in self.notes() if n["text"].strip()])
        self.to_send("notes")

    def to_send(self, what):
        """what: a day such as 2026-12-25, or "notes". Remembered until it is in Google Drive, also when BolType is closed before that."""
        if self.data["drive_all"] and what not in self.data["drive_waiting"]:
            self["drive_waiting"] = self.data["drive_waiting"] + [what]

    def remember(self, text, raw="", sound="", failed=False):
        if self["keep_history"]:
            entry = {"time": time.strftime("%Y-%m-%d %H:%M"), "text": text, **({"raw": raw} if raw and raw != text else {})}
            if sound:
                entry["sound"] = sound
            if failed:
                entry["failed"] = True
            self.history = ([entry] + self.history)[:50000]
            self._write("history.json", self.history)
            if not failed:
                self.to_send(entry["time"][:10])
            return entry
        return None

    def count(self, text, seconds):
        """Only numbers: words and seconds per day."""
        stats, day = self._read("stats.json", {}), str(datetime.date.today())
        words, before = stats.get(day, [0, 0])
        stats[day] = [words + len(text.split()), round(before + seconds, 1)]
        self._write("stats.json", stats)

    def learn(self, heard, written, real_word):
        """A fix the user made. -> "learn" (used from now on), "ask" (shown as a suggestion) or "" (nothing new)"""
        same = lambda a, b: a.lower() == b.lower()
        if [heard, written] in self["ignored"] or [heard, written] in self["corrections"]:
            return ""
        if any(same(a, written) and same(b, heard) for a, b in self["learned"]):  # changed back: the lesson was wrong
            self.unlearn([written, heard])
            return ""
        seen = 1 + sum(n for a, b, n in self["noticed"] if [a, b] == [heard, written])
        rest = [x for x in self["noticed"] if x[:2] != [heard, written]]
        if judge(heard, written, real_word, seen) == "learn":
            self.data["noticed"] = rest
            self.accept(heard, written)
            return "learn"
        self["noticed"] = ([[heard, written, seen]] + rest)[:30]
        return "ask"

    def accept(self, heard, written):
        self.data["noticed"] = [x for x in self["noticed"] if x[:2] != [heard, written]]
        self.data["learned"] = ([[heard, written]] + [x for x in self["learned"] if x[0].lower() != heard.lower()])[:500]
        self["corrections"] = [[heard, written]] + [x for x in self["corrections"] if x[0].lower() != heard.lower()]

    def unlearn(self, pair):
        """Undo, and never learn it again."""
        self.data["noticed"] = [x for x in self["noticed"] if x[:2] != pair]
        self.data["learned"] = [x for x in self["learned"] if x != pair]
        self.data["corrections"] = [x for x in self["corrections"] if x != pair]
        self["ignored"] = ([pair] + [x for x in self["ignored"] if x != pair])[:300]

    def _drop_sound(self, entry):
        sound = entry.pop("sound", None)
        if sound:
            self.kept.drop(sound)

    def rewrite(self, entry, text):
        entry["text"] = text
        self._drop_sound(entry)
        entry.pop("tries", None)
        entry.pop("failed", None)
        self._write("history.json", self.history)
        self.to_send(entry["time"][:10])

    def drop(self, entry, keep_sound=False):
        if not keep_sound:
            self._drop_sound(entry)
        self.history = [h for h in self.history if h is not entry]
        self._write("history.json", self.history)
        if not entry.get("failed"):
            self.to_send(entry["time"][:10])

    def days(self):
        return self._read("stats.json", {})

    def numbers(self):
        """[(number, what it is)] for the cards on Home and Insights."""
        stats = self.days()
        words, seconds = (sum(v[i] for v in stats.values()) for i in (0, 1))
        day = datetime.date.today()
        if str(day) not in stats:
            day -= datetime.timedelta(1)
        row = 0
        while str(day) in stats:
            row += 1; day -= datetime.timedelta(1)
        saved = max(0, words / 40 - seconds / 60)  # against typing 40 words a minute
        return [(f"{words:,}", "words dictated"), (f"{words / max(seconds, 1) * 60:.0f}", "words a minute"), (f"{saved:.0f} min" if saved < 120 else f"{saved / 60:.1f} h", "saved compared with typing"),
                (str(row), "day in a row" if row == 1 else "days in a row"), (f"{stats.get(str(datetime.date.today()), [0])[0]:,}", "words today"), (f"{max(v[0] for v in stats.values()) if stats else 0:,}", "words on your best day")]

    def forget(self):
        for h in self.history:
            self._drop_sound(h)
        self.history = []
        self._write("history.json", [])
        self.kept.tidy(())


class Controller(QObject):
    action, level, changed, finished, reopen = Signal(str), Signal(float), Signal(), Signal(object, str, str), Signal()
    mic_ready, mic_closed, inputs_changed = Signal(object, str), Signal(object, object), Signal()
    meeting_started = Signal(object, object)
    copied = Signal(object)  # the window the text was copied from, or None
    meeting_changed, answered = Signal(), Signal(object, str)
    meeting_now, opening = Signal(str), Signal(str)  # the words being said in a meeting; a meeting to open in the window
    meetings_answered, meeting_rewritten = Signal(str, str, list), Signal(object, object, object)
    fixed, lesson, said, drive_changed = Signal(str, str, bool), Signal(), Signal(str), Signal(str)
    sound_moved = Signal(object, str, str)  # a meeting, what happened to its sound, how to find it in the Drive
    unplaced, placed, told, named = Signal(str), Signal(), Signal(str), Signal(object, int, int)
    sent, called, signed_in, newer = Signal(str, str), Signal(str), Signal(), Signal()
    retried, name_undone = Signal(str, str, str), Signal(list)
    again_done, history_changed = Signal(object, str, str, str, bool), Signal()

    def __init__(self, store, engine):
        super().__init__()
        self.store, self.engine = store, engine
        if store["only_here"]:
            engine.only_here(True)
        engine.trouble = log
        try:
            if hasattr(engine, "remember"):
                engine.remember([h.get("raw") or h.get("text") or "" for h in store.history[:80]])
        except Exception as e:
            log(e)
        self.phase, self.note, self.levels, self.session = "idle", "", [0.0] * 14, None
        self.worker = ThreadPoolExecutor(1, "dictation")
        self.ear = None  # hears the live words, if its files are here; see ear.py
        if isinstance(getattr(engine, "folder", None), str):
            try:
                ear = Ear(engine.folder, os.path.join(store.folder, "ear"), log)
                self.ear = None if ear.broken else ear
            except Exception as e:
                log(e)
        self.last_window, self.last_text = None, ""
        self.recent, self.finished_meeting = [], None
        self.live_text, self.live_before = "", None
        self.drive, self.saving, self.drive_next, self.drive_told = Drive(store.folder), threading.Lock(), 0.0, False
        self.raw, self.order, self.meeting, self.thinking, self._meetings = "", "", None, False, None
        self.meeting_files = ThreadPoolExecutor(1, "meeting files")
        self.keys = win.KeyListener(win.key_code(store["key"]), self.action.emit, store["shortcuts"], win.key_code(store["command_key"]))
        self.action.connect(self.handle)
        self.fixed.connect(self._fixed)
        self.name_undone.connect(self._name_undone)
        self.said.connect(lambda text: self.show(text, 6))
        self.unplaced.connect(self._ask_where)
        self.placed.connect(self._was_placed)
        self.meeting_changed.connect(self._meeting_done)
        self.meeting_rewritten.connect(self._meeting_rewritten)
        self.sent.connect(self._sent)
        self.sound_moved.connect(self._sound_moved)
        self.sound_next, self.moving = 0.0, False
        if store["sound_to_drive"] is None:  # somebody new decides when they connect their Drive
            store["sound_to_drive"] = bool(self.drive.connected)
        self.called.connect(self._called)
        self.signed_in.connect(self._signed_in)
        self.updating, self.my_voice = False, MyVoice(store.folder)
        self.call, self.call_problem, self.watcher = None, False, ThreadPoolExecutor(1, "calls")
        self.call_timer = QTimer(self, interval=4000, timeout=lambda: self.store["auto_meeting"] != "off" and self.watcher.submit(self._look_for_call))
        self.call_timer.start()
        self.learner = Learner(win.front, lambda: self.keys.typed_since, lambda a, b, r: self.fixed.emit(a, b, self._not_a_word(a, r)), log, self.name_undone.emit)
        self.quiet = Quiet(os.path.join(store.folder, "quiet.json"), log=log, busy=self._mic_busy)
        self.context = Context(win.front, log=log)
        self.level.connect(self._level)
        self.copied.connect(self._edit)
        self.clipboard = self.editing = self.ahead = None
        self.commanding, self.hand = False, ThreadPoolExecutor(1, "commands")
        self.told.connect(self.show)
        self.hands = Hands(self.told.emit, log, diary)
        self.lekhni = Lekhni()  # our own model, for wishes the fixed rules don't know
        self.missing_mic = None
        self.inputs, self.test_mic = Microphones(sd, log), None
        self.opener = ThreadPoolExecutor(1, "microphone")
        self.wake = self.given = None
        self.named.connect(self._by_name)
        self.mic_ready.connect(self._mic_ready)
        self.mic_closed.connect(self._mic_closed)
        self.meeting_starting = False
        self.meeting_started.connect(self._meeting_started)
        self.opener.submit(self._open_ahead)
        self.finished.connect(self._deliver)
        self.retried.connect(self._deliver_retry)
        self.again_done.connect(self._deliver_again)
        self._again_busy = False
        self._finished_sounds = deque()
        self._pending_sounds = set()
        self._tidy_source = None
        self._tidy_next = 0.0
        self.note_timer = QTimer(self, singleShot=True, timeout=lambda: self.set("idle"))
        self.language_note, self.recording = "", None
        self.language_timer = QTimer(self, singleShot=True, timeout=self._clear_language)
        self.recording_timer = QTimer(self, singleShot=True, timerType=Qt.PreciseTimer, timeout=self.clear_recording)
        self.ticker = QTimer(self, interval=250, timerType=Qt.PreciseTimer, timeout=self._tick)
        self.idle = QTimer(self, interval=20000, timeout=self._idle)
        self.idle.start()

    @staticmethod
    def _mic_busy():
        me = {os.path.basename(sys.executable).lower(), "boltype.exe"}
        return bool(calls.listening() - me)

    @staticmethod
    def _not_a_word(heard, reader):
        """Asked in the learner's thread, which owns the spell checker."""
        return judge(heard, heard + "x", reader.real_word, 1) == "learn"

    def _fixed(self, heard, written, not_a_word):
        """The user changed a word BolType typed."""
        if not self.store["learn"]:
            return
        what = self.store.learn(heard, written, lambda _: False if not_a_word else None if not heard.isascii() else True)
        if what == "learn":
            self.show(f"Learned: {written}", 5)
        if what:
            self.lesson.emit()

    def _name_undone(self, pair):
        self.store.unlearn(pair)
        self.lesson.emit()

    def fix_entry(self, entry, text):
        """A dictation corrected on the Home page."""
        failed, old = bool(entry.get("failed")), entry["text"]
        got = [] if failed else fixes(old, old, text)
        self.store.rewrite(entry, text)
        if not got or text == old:
            return

        def work():  # not in the window's thread: Windows' spell checker needs one of its own
            try:
                from .learn import Reader
                reader = Reader()
                for heard, written in got:
                    self.fixed.emit(heard, written, self._not_a_word(heard, reader))
            except Exception as e:
                log(e)
        threading.Thread(target=work, daemon=True, name="correct").start()

    def send_waiting(self):
        """What was dictated, as one Google document per day, and the Notes page as another. At most once a minute; again later if it fails."""
        d = self.store.data
        if not (d["drive_all"] and d["drive_waiting"] and self.drive.connected and not self.session and time.time() > self.drive_next) or self.saving.locked():
            return
        self.drive_next = time.time() + 60
        what, d["drive_waiting"] = d["drive_waiting"][0], d["drive_waiting"][1:]  # first off the list, so what is said meanwhile puts it there again
        name, content = ("Notes", notes_page(self.store.notes())) if what == "notes" else (f"{what} Dictations", day_page(what, self.store.history))

        def work():
            try:
                with self.saving:
                    got = self.drive.save(name, content, d["drive_docs"].get(what, ""))
                self.drive_told = False
                self.sent.emit(what, got)
            except Exception as e:
                if not isinstance(e, Problem):
                    log(e)
                self.sent.emit(what, "")
                if not self.drive_told:  # say it once, not every five minutes
                    self.drive_told = True
                    self.said.emit(str(e) if isinstance(e, Problem) else "Google Drive: not saved yet. I'll try again")
        threading.Thread(target=work, daemon=True, name="drive").start()

    def move_sounds(self, now=False):
        """A meeting's sound goes to the user's Google Drive after SOUND_DAYS, or when they ask for it. One step at a time: first it is copied;
        in a later round, when Google says it has the whole file, the one on this PC is deleted. The text always stays here."""
        if self.moving or self.session or not self.drive.connected or time.time() < self.sound_next and not now or self.meeting and self.meeting.state != "done":
            return
        self.sound_next = time.time() + 60
        for d in self.meetings():
            path = meeting.sound_path(self.meetings_folder, d["id"])
            try:
                old = time.time() - os.path.getmtime(path) > SOUND_DAYS * 86400
            except OSError:
                continue
            if d.get("sound_now") or self.store["sound_to_drive"] and old:
                if time.time() > self.sound_wait.get(d["id"], 0):
                    break
        else:
            return
        self.moving, known = True, d.get("sound_drive", "")

        def work():
            did, where = "", known
            try:
                if not known:
                    where = self.drive.keep_sound(path, f"{d['id']} {d['title']}")
                    did = "copied"
                else:
                    there = self.drive.has_sound(known, path)
                    if there:
                        os.remove(path)
                    did = "moved" if there else "lost" if there is None else "waiting"
            except PermissionError:
                did = "waiting"  # it is being played
            except Exception as e:
                did = "failed"
                where = str(e) if isinstance(e, Problem) else "Google Drive: the sound isn't saved yet. I'll try again"
                if not isinstance(e, Problem):
                    log(e)
            self.sound_moved.emit(d, did, where)
        threading.Thread(target=work, daemon=True, name="sound to drive").start()

    sound_wait = {}  # meeting -> when to look again

    def _sound_moved(self, d, did, where):
        self.moving = False
        if did == "copied":
            d["sound_drive"] = where
        elif did == "moved":
            d.pop("sound_now", None)
        elif did == "lost":  # taken out of the Drive before Google had it: once more
            d.pop("sound_drive", None)
        self.sound_wait = {**self.sound_wait, d["id"]: time.time() + {"failed": 900, "waiting": 60}.get(did, 30)}
        if did == "failed" and d.get("sound_now"):
            self.show(where, 6)
        if did in ("copied", "moved", "lost"):
            self.save_meeting(d)
        self.meeting_changed.emit()

    def sound_to_drive(self, d):
        """The button: now, and not after some days."""
        d["sound_now"] = True
        self.sound_wait = {k: v for k, v in self.sound_wait.items() if k != d["id"]}
        self.save_meeting(d)
        self.move_sounds(True)

    def _sent(self, what, doc):
        if doc:
            self.store["drive_docs"] = {**self.store["drive_docs"], what: doc}
        else:
            self.drive_next = time.time() + 300
            self.store.to_send(what)

    def _update(self):
        """A newer version was installed: change to it while nobody uses this one. Tried once; a click on the icon always does it too."""
        busy = self.session or self.phase != "idle" or self.call or self.saving.locked() or (self.meeting and self.meeting.state != "done")
        if self.updating or not win.newer_installed():
            return
        self.newer.emit()  # the window shows a button
        if not busy and not any(x.isVisible() and not x.isMinimized() and not isinstance(x, Pill) for x in QApplication.topLevelWidgets()):
            self.update_now(False)

    def update_now(self, show=True):
        """show: the new version opens its window, because the user pressed the button."""
        if self.meeting and self.meeting.state != "done" or self.session:
            return self.show("I update when your notes are finished", 6)
        self.updating = True
        try:
            win.start_newer(show)
        except OSError as e:
            log(e)

    def _guessing_names(self):
        return self.store["guess_names"] and bool(self.store["dictionary"])

    def start_tidy(self, source=None):
        self._tidy_source = source
        self.tidy_sounds()

    def tidy_sounds(self):
        if self.session or self.phase == "working":
            return
        self._tidy_next = time.monotonic() + 3600
        with_sound = [h for h in self.store.history if h.get("sound")]
        gone = [h for i, h in enumerate(with_sound) if i >= KEEP_MOST or not self.store.kept.there(h["sound"])]
        for h in gone:  # too old: nothing left to try again
            del h["sound"]
        if gone:
            self.store._write("history.json", self.store.history)
            self.history_changed.emit()
        used = {h["sound"] for h in with_sound if h.get("sound")} | set(self._pending_sounds)
        if hasattr(self._tidy_source, "deleted_sounds"):
            used.update(self._tidy_source.deleted_sounds())
        threading.Thread(target=self.store.kept.tidy, args=(used,), daemon=True, name="tidy").start()

    def _strong(self):
        return getattr(self.engine, "strong", False) is True

    def _server(self):
        """The user's server, also when it is only used for Try again."""
        return (getattr(self.engine, "links", None) or (getattr(self.engine, "remote", None),))[0]

    def _idle(self):
        self._update()
        self.send_waiting()
        self.move_sounds()
        if time.monotonic() >= self._tidy_next:
            self.tidy_sounds()
        self.worker.submit(self.engine.unload_if_idle, self.store["idle_minutes"])
        if not self.session and (not self.hands.apps or time.monotonic() - self.hands.looked > 3600):
            self.hand.submit(self.hands.refresh)
        self.listen_for_name()
        if self.ear and not self.session and not self.store["wake"]:
            self.ear.rest_if_idle(self.store["idle_minutes"])
        if not self.store["idle_minutes"]:
            self.engine.keep_awake(self.store["grammar"] or self._guessing_names())
        if not self.session:
            self.opener.submit(self._open_ahead)

    def set(self, phase, note=""):
        self.note_timer.stop()
        self.phase, self.note = phase, note
        self.changed.emit()

    note_opens = ""  # a click on the note opens this meeting

    def show(self, note, seconds=4):
        self.note_opens = ""
        if not self.session:
            self.set("note", note)
            self.note_timer.start(int(seconds * 1000))

    def _level(self, v):
        if self.session:
            self.levels = self.levels[1:] + [v]
            self.changed.emit()

    def handle(self, action):
        if action in win.SHORTCUTS and isinstance(QApplication.focusWidget(), QKeySequenceEdit):
            return  # the user is choosing a shortcut
        if action == "start":
            self.begin()
        elif action == "keep" and self.session:
            self.set("free", self.note)
        elif action in ("stop", "stop_short"):
            if action == "stop_short" and self.session:
                self.session["short"] = True
            self.finish()
        elif action == "edit":
            self.edit()
        elif action == "meeting":
            self.toggle_meeting()
        elif action == "write":
            self.compose()
        elif action == "command":
            self.command()
        elif action.startswith("command_"):
            self._command_key(action[8:])
        elif action == "language":
            modes = list(Home.SPEAK)
            self.set_mode(modes[(modes.index(self.store["mode"]) + 1) % len(modes)], announce=True)
        elif action.startswith("rewrite"):
            i = int(action[7:])
            if i < len(self.store["rewrites"]) and self.store["rewrites"][i][1]:
                self.edit(self.store["rewrites"][i][1])
        elif action == "again":
            last = next((h for h in self.store.history if not h.get("failed")), None)
            if last and not self.session:
                self.worker.submit(self._again, last["text"])
        elif action == "shortcuts":
            self.changed.emit()
        elif action in ("discard", "tap") and self.session:
            self.session.update(cancelled=True, tap=action == "tap")
            s = self._end()
            self.set("idle")
            if s and s.get("live"):
                threading.Thread(target=self._take_back, args=(s["live"],), daemon=True, name="take back").start()
            if action == "tap":
                self.show(empty_reason((), short=True), 5)

    def _take_back(self, live):
        try:
            with live.lock:
                if live.started and not live.show(""):
                    self.said.emit("You clicked or typed meanwhile")
        finally:
            live.done.set()

    def hot(self, action):
        return win.shortcut(self.store, action)

    def set_mode(self, mode, announce=False):
        try:
            if mode != self.store["mode"]:
                self.store["mode"] = mode
        except Exception as e:
            log(e)
        if self.session and not self.session.get("ending"):
            self.session["mode"] = mode
        if announce:
            self.language_note = Home.SPEAK[mode]
            self.language_timer.start(2000)
        self.changed.emit()

    def _clear_language(self):
        self.language_note = ""
        self.changed.emit()

    def clear_recording(self):
        self.recording = None
        self.recording_timer.stop()
        self.changed.emit()

    def can_retry(self):
        return bool(self.recording and time.monotonic() < self.recording[0] and not self.session and self.phase != "working")

    def retry_choices(self, menu):
        for mode, text in Home.SPEAK.items():
            menu.addAction(text, lambda m=mode: self.retry(m))

    def _keep_recording(self, s, audio, short=False):
        left, parts = 120 * RATE, []
        for chunk in (*s.get("chunks", ()), audio):
            parts.append(chunk[:left])
            left -= len(parts[-1])
            if not left:
                break
        if left < 120 * RATE:
            self.recording = (time.monotonic() + 600, np.concatenate(parts, dtype=np.float32), short, s.setdefault("profile", {}))
            self.recording_timer.start(600000)
            self.changed.emit()
        else:
            self.clear_recording()

    def retry(self, mode):
        if not self.can_retry():
            return
        try:
            _, audio, short, profile = self.recording
            self.set("working")
            self.worker.submit(self._retry, audio, mode, short, profile)
        except Exception as e:
            log(e)
            self.finished.emit(e, "", "")

    def _retry(self, audio, mode, short, profile):
        s = {"mode": mode, "language": None, "texts": [], "cancelled": False, "edit": None, "retry": True, "short": short, "audio": audio, "profile": profile}
        try:
            if self.store["guess_names"] and self.store["dictionary"]:
                try:
                    self.engine.warm_editor()
                except Exception as e:
                    log(e)
            cut = cut_long if self._strong() else split_at  # all of it is there already: long pieces are understood best
            while (n := cut(audio)) is not None:
                self._piece(s, audio[:n])
                audio = audio[n:]
            self._last(s, audio)
        except Exception as e:
            log(e)
            self.finished.emit(e, "", "")

    def retry_entry(self, entry, mode):
        if not entry or not entry.get("sound") or self.session or self.phase == "working":
            return
        if self._again_busy:
            return self.show("Already trying again. Wait a moment", 4)
        self._again_busy = True
        self.set("working")
        job = {"entry": entry, "sound": entry["sound"], "old_text": entry["text"], "mode": mode}
        self.worker.submit(self._run_again, job)

    def _run_again(self, job):
        borrowed = False
        try:
            audio = self.store.kept.load(job["sound"])
            if audio is None:
                return self.again_done.emit(job, "", "", "The recording is no longer available", False)
            if self._server() and not self._strong():
                borrowed = self.store["only_here"]  # only this recording goes to the server
                self.engine.borrow()
            s = {"mode": job["mode"], "language": None, "texts": [], "cancelled": False, "edit": None,
                 "retry": True, "again_job": job, "short": False, "audio": audio, "profile": {}}
            rest = audio
            cut = cut_long if self._strong() else split_at
            while (n := cut(rest)) is not None:
                self._piece(s, rest[:n])
                rest = rest[n:]
            self._last(s, rest)
        except Exception as e:
            log(e)
            self.again_done.emit(job, "", "", "That didn't work. Please try again", False)
        finally:
            if borrowed:
                self.engine.only_here(True)

    def _save_sound(self, s, audio, text, failed_by_error=False):
        """Keep the whole recording when a dictation failed or used the laptop with a server set up."""
        if not self.store["keep_history"] or s.get("edit") or s.get("cancelled") or s.get("tap") or s.get("short") or s.get("retry") or s.get("again_job"):
            return ""
        kept = getattr(self.store, "kept", None)
        if kept is None:
            return ""
        whole = None
        keep = failed_by_error or (bool(text) and self.store["only_here"] and self._strong()) or (bool(text) and self._server() is not None and "laptop" in s.get("by", ()))
        if not keep and not text:
            whole = _whole(s, audio)
            try:
                keep = bool(len(whole)) and float(np.abs(whole).max()) > 1e-4 and not self.engine.silent(whole)
            except Exception as e:
                log(e)
        if not keep:
            return ""
        if whole is None:
            whole = _whole(s, audio)
        if not len(whole):
            return ""
        try:
            name = kept.save(whole)
            if hasattr(self, "_pending_sounds"):
                self._pending_sounds.add(name)
            return name
        except Exception as e:
            log(e)
            return ""

    def _push_sound(self, sound, failed=False):
        self._finished_sounds.append((sound, failed))

    def _kept_notice(self, why=""):
        self.show((f"{why}. " if why else "") + "I kept the recording. Try again in Today", 6)

    def compose(self):
        """Ctrl+Alt+W: listen to what is needed, then write it where the cursor is."""
        if self.session or self.phase == "working" or self.clipboard is not None:
            return
        if not self.engine.editor:
            return self.show("Writing for you needs your server")
        window, program, problem = win.target()
        if problem or program in win.TERMINALS:
            return self.show("Click where the text should go first" + (f", then press {self.hot('write')}" if self.hot("write") else ""))
        self.editing = ("", window)
        self.keys.reset()
        self.keys.click()

    def command(self):
        """Ctrl+Alt+C: listen for a command and carry it out. It stops listening by itself; pressing again stops it at once."""
        if self.session and self.session.get("command"):
            self.keys.reset()
            return self.finish()
        if self.session or self.phase == "working" or self.clipboard is not None:
            return
        self.hand.submit(self.hands.refresh)
        self.commanding = True
        self.keys.reset()
        self.keys.click()

    def listen_for_name(self):
        """Starts listening for "Hey Lekhani" if that is switched on; the thread pauses by itself otherwise."""
        if not self.store["wake"] or not self.ear:
            return
        if not self.ear.ready:
            self.ear.wake()
        if not self.wake:
            self.wake = Wake(self.inputs, self.ear, self._may_listen, lambda: self.store["mic"], self.level.emit, self.named.emit, log)
            self.wake.start()

    def _may_listen(self):
        return bool(self.store["wake"] and self.ear and self.ear.ready and not self.session and self.phase in ("idle", "note") and self.clipboard is None and not self.call
                    and not self.test_mic and not self.meeting_starting and not (self.meeting and self.meeting.state != "done"))

    def _by_name(self, r, samples, more):
        if self.session or self.phase == "working" or self.clipboard is not None or not self.store["wake"]:
            return self.opener.submit(self.inputs.close, r)
        self.hand.submit(self.hands.refresh)
        self.keys.reset()
        self.commanding, self.given = True, r
        self.begin()
        if self.session:
            self.session.update(woken=samples, spoke=bool(more), sure=more == 2)
            self.keys.click()  # so that Esc or the key can stop it

    def _command_key(self, what):
        """Held: listens until the key is let go. Tapped: listens until the command is over."""
        s = self.session if self.session and self.session.get("command") else None
        if what == "down":
            if s:
                return self.command()  # a second tap
            if self.session or self.phase == "working" or self.clipboard is not None:
                return
            self.hand.submit(self.hands.refresh)
            self.keys.reset()
            self.commanding = True
            self.begin()
            if self.session:
                self.session["held"] = True
        elif s and s.get("held") and not s.get("ending"):
            if what == "up":
                self.finish()
            elif what == "tap":
                s["held"] = False
                self.keys.click()
            else:
                self.handle("discard")

    def _obey(self, s):
        """Runs in the thread for commands."""
        try:
            d = self.store.data
            heard = tidy(join(s["texts"]), d["corrections"], d["dictionary"], marks=False, clean=False).strip()
            if s.get("woken"):
                rest = called(heard)
                heard = heard if rest is None else rest
                if not re.search(r"\w", heard):  # only its name: now the command
                    self.finished.emit(None, "", "entered")
                    return self.action.emit("command")
            actions = understand(heard, self.hands.refresh()) if heard else []
            if heard and (not actions or actions[0].kind == "unknown"):
                try:
                    meant = self.lekhni.understand(heard, self.hands.apps)
                except Exception as e:  # the rules still work without it
                    log(e)
                    meant = []
                if meant:
                    diary("voice command understood by Lekhni")
                actions = meant or actions
            if not actions and s.get("woken"):  # its name was written in some other way
                words = heard.split()
                actions = next((a for n in range(1, 5) if (a := understand(" ".join(words[n:]), self.hands.apps)) and a[0].kind != "unknown"), [])
                if not actions and len(words) <= 4:  # the name alone, heard as something else
                    self.finished.emit(None, "", "entered")
                    return self.action.emit("command")
            if not actions:
                return self.finished.emit(None, "", f"“{heard[:60]}” isn't a command I know" if heard else "")
            self.finished.emit(None, "", actions[0].say)
            self.hands.run(actions)
        except Exception as e:
            log(e)
            self.finished.emit(e, "", "")

    def _heard_command(self, s, r):
        """Ends a command by itself: a moment after the last word, or when nobody speaks."""
        if s.get("held"):
            if time.monotonic() - s["mic_started"] > 2 * COMMAND_LONGEST:  # the key got stuck
                self.finish()
                return True
            return
        now, woken = time.monotonic(), s.get("woken")
        sound = r.peek()[woken or 0:] if r else ()
        quiet = quiet_since(sound)
        if woken and quiet is None and s["spoke"]:
            quiet = len(sound) / RATE
        if woken and not s["sure"] and quiet is not None and len(sound) / RATE - quiet < 0.8:
            quiet -= 1.5  # perhaps only the end of "Hey Lekhani": leave time for a pause before the command
        if woken and not s["spoke"] and quiet is None and now - s["mic_started"] > 6:
            self.keys.reset()
            self.handle("discard")
            return True
        if quiet is not None and not (woken and s["spoke"]):
            s["spoke"] = True
        if s.get("spoke") and (quiet or 0) >= COMMAND_QUIET or now - s["mic_started"] > (COMMAND_LONGEST if s.get("spoke") else 7):
            self.keys.reset()
            self.finish()
            return True

    def edit(self, order=""):
        """Ctrl+Alt+X: copy the selected text, then listen to what should happen to it. With an order: do that."""
        if self.session or self.phase == "working" or self.clipboard is not None:
            return
        if not self.engine.editor:
            return self.show("Changing text needs your server")
        window, program, problem = win.target()
        if problem or program in win.TERMINALS:  # Ctrl+C stops programs there
            return self.show("Changing text doesn't work here")
        self.order = order
        old, self.clipboard = QGuiApplication.clipboard().mimeData(), QMimeData()
        for f in old.formats():
            self.clipboard.setData(f, old.data(f))
        self.worker.submit(lambda: self.copied.emit(window if win.copy_selection() else None))

    def _edit(self, window):
        text = QGuiApplication.clipboard().text().replace("\r\n", "\n") if window else ""
        if window:
            QGuiApplication.clipboard().setMimeData(self.clipboard)  # the user's own clipboard back
        self.clipboard = None
        if not text.strip() and not self.order:
            return self.compose()  # nothing selected: write something new
        if not text.strip():
            return self.show("Select some text first, then press the shortcut")
        if len(text) > 3000:
            return self.show("That's too much text. Select up to 3,000 characters")
        if self.order:
            self.set("working")
            return self.worker.submit(self._ordered, (text, window), self.order)
        self.editing = (text, window)
        self.keys.reset()
        self.keys.click()  # listens hands-free until the key is tapped

    def _drop_ahead(self):
        if self.ahead:
            self.inputs.close(self.ahead[1])
            self.ahead = None

    def _open_ahead(self):
        """Run on the microphone worker. Refresh the list when renewing the warm stream."""
        if self.session:
            return
        chosen = self.store["mic"]
        if self.ahead and self.ahead[0] == chosen and self.ahead[1].stream and time.monotonic() - self.ahead[2] < 60:
            return
        self._drop_ahead()
        try:
            r = self.inputs.open(Recorder(self.level.emit), chosen, start=False, refresh=True)
            self.ahead = (chosen, r, time.monotonic())
        except Exception as e:
            log(e)
        self.inputs_changed.emit()

    def _open_dictation(self, s, chosen):
        if s["cancelled"]:
            if s.get("given"):
                self.inputs.close(s["given"])
            return
        if s.get("given"):  # the one that heard "Hey Lekhani" goes on
            s["recorder"] = s["given"]
            return self.mic_ready.emit(s, "")
        if self.test_mic:
            self.inputs.close(self.test_mic)
            self.test_mic = None
        ready, self.ahead = self.ahead, None
        r = ready[1] if ready else Recorder(self.level.emit)
        started = False
        try:
            before = r.name
            remote = None if self.store["only_here"] else self.engine.remote  # Try again may be using it at this moment
            if remote:
                r.fresh = []
                s["upload"] = Upload(remote, r, lambda: self.engine.remote is remote and not s["cancelled"])
            r.cut = cut_spoken if not remote and self._strong() else split_at
            if ready and ready[0] == chosen and (not chosen or chosen == r.name):
                try:
                    started = self.inputs.start(r)
                except Exception as e:
                    log(e)
            if not started:
                self.inputs.close(r)
                self.inputs.open(r, chosen, refresh=True)
            s["recorder"] = r
            if remote:
                s["upload"].start()
            expected = chosen or (before if ready and ready[0] == chosen else "")
            changed = expected and expected != r.name
            missing = (chosen, r.name) if chosen and changed else None
            note = f"Microphone changed to {r.name}" if changed and (not missing or missing != self.missing_mic) else ""
            self.missing_mic = missing
        except Exception as e:
            log(e)
            note = s["mic_problem"] = NO_MIC
        self.mic_ready.emit(s, note)

    def _recover_mic(self, s):
        if not s["cancelled"] and not s.get("ending"):
            try:
                lost = s["recorder"].name
                r = self.inputs.recover(s["recorder"])
                if s.get("chosen_mic"):
                    self.missing_mic = (s["chosen_mic"], r.name)
                note = "" if r.name == lost else f"Microphone changed to {r.name}"
                diary(f"microphone stopped; now {r.name}")
            except Exception as e:
                log(e)
                note = s["mic_problem"] = NO_MIC
            self.mic_ready.emit(s, note)

    def _mic_ready(self, s, note):
        if self.session is not s:
            return
        s["recovering"] = False
        self.inputs_changed.emit()
        if note == NO_MIC:
            s["mic_problem"] = note
            self.keys.reset()
            if s.get("ending"):
                self.set("working", note)
            else:
                self.finish()
        elif note and not s.get("ending"):
            s["mic_notice"] = (note, time.monotonic() + 4)
            self.set(self.phase, note)

    def begin(self):
        editing, self.editing = self.editing, None
        command, self.commanding = self.commanding, False
        if self.session:
            return
        self.live_text = ""
        self.levels = [0.0] * 14
        s = self.session = {"recorder": None, "mode": self.store["mode"], "language": None, "texts": [], "chunks": [], "used_modes": [],
                            "cancelled": False, "started": time.time(), "mic_started": time.monotonic(), "edit": editing, "chosen_mic": self.store["mic"]}
        given, self.given = self.given, None
        if command:
            s["given"] = given
            s["command"], s["mic_notice"] = True, ("Say a command", time.monotonic() + 3)
            if self.meeting and self.meeting.state == "listening":  # spoken to the PC, not to the meeting
                s["not_notes"] = [time.time(), None]
                self.meeting.commands.append(s["not_notes"])
        self.opener.submit(self._open_dictation, s, s["chosen_mic"])
        self.set("recording")
        self._sound("begin")
        try:
            in_call = bool(self.call or (self.meeting and self.meeting.state == "listening"))
            if self.store["quiet"] and not in_call:
                self.quiet.hush()
        except Exception as e:
            log(e)
        try:
            scan = self.store["screen_names"] or self.store["code"]
            if (scan or self.store["fit"]) and not editing and not command:
                self.session["context"] = self.context.look(scan)
        except Exception as e:
            log(e)
        self.worker.submit(self.engine.prepare, self.store["mode"], not command and (bool(editing) or self.store["grammar"] or self._guessing_names()))  # so that it is ready when the sound comes
        notes = self.meeting_starting or self.meeting and self.meeting.state == "listening"  # then only the separate small listener may show words
        if self.store["live"] and not editing and not command and (not notes or self.ear and self.ear.usable):
            try:
                self._start_live(s)
            except Exception as e:
                log(e)
        self.ticker.start()

    def _start_live(self, s):
        """Words appear at the caret while the user speaks hands-free, and in the pill while the key is held (see win.type_live)."""
        window, program, problem = win.target()
        s["live_pill"] = bool(problem or not window or program in win.TERMINALS or program in win.EDITORS)
        ticket = s.get("context") or self.context.look(False)
        key, before = self.keys.vk, self.live_before
        around = lambda: self.context.around(ticket, window, same=bool(s["live"].shown))
        send = lambda text, n: win.type_live(text, n, window)
        s["live"] = live = self.live_before = Live(window, lambda: win.front()[0], lambda: self.keys.typed_since,
                                lambda: win.clicked(key), around, send, lambda v: setattr(self.keys, "typed_since", v), log, diary,
                                lambda tail, select=False: self.context.back(ticket, window, tail, select))
        s["live_keep"] = lambda: self.context.keep(ticket, window)
        s["live_audio"] = threading.Lock()
        s["live_program"] = program
        if self.ear:
            self.ear.wake()
        threading.Thread(target=self._live, args=(s, live, key, before), daemon=True, name="live").start()
        self.keys.live = True

    def _live(self, s, live, key, before):
        seen, began = None, time.monotonic()
        try:
            while not live.stop.wait(0.35):
                live.safe()  # notices a click while the mouse is still there
                if live.broken:
                    return
                with s["live_audio"]:
                    r, piece, mode = s["recorder"], len(live.pieces), s["mode"]
                    wav = r.peek() if r else ()
                stamp = (piece, mode, len(wav))
                got = None
                ear, heard = self.ear, None
                if ear and ear.usable:
                    if len(wav) >= RATE // 2:
                        heard = ear.hear(wav, (s["started"], piece, mode), mode, getattr(self.engine, "marathi", False))
                elif len(wav) >= RATE and stamp != seen and not live.stop.is_set():
                    if seen and seen[:2] != stamp[:2]:
                        live.previous, live.languages = [], []
                    seen = stamp
                    if not self.engine.silent(wav) and not live.stop.is_set():
                        got = self.engine.quick(wav, live.mode(mode))
                with live.lock:
                    if live.stop.is_set() or live.broken:
                        return
                    with s["live_audio"]:
                        if got is not None and piece == len(live.pieces) and mode == s["mode"]:
                            if len(wav) >= 2.5 * RATE:  # less says little about the language
                                live.languages.append(got[1])
                            live.hear(got[0])
                        if heard and piece == len(live.pieces) and mode == s["mode"]:
                            live.listen(heard[0], heard[1], 6 if live.started else 2)
                        d = self.store.data
                        target = live.target(s["texts"][:], d)
                    held = win.held_modifiers()
                    waiting = before and not before.done.is_set() and time.monotonic() - began < 30  # the last text isn't finished yet
                    if not live.started and (s["live_pill"] or waiting or win.key_held(key)):
                        if self.live_text != target:
                            self.live_text = target
                            self.changed.emit()
                        continue
                    if held or not target and not live.started or not live.safe():
                        continue
                    self.live_text = ""
                    if not live.started:
                        if win.target() != (live.window, s["live_program"], None):
                            return
                        s["live_edges"] = live.around()
                        s["live_keep"]()
                        s["live_spaced"] = live.window == self.last_window and not self.keys.typed_since and self.last_text[-1:] != "\n"
                    if not live.stop.is_set():
                        live.show(_typing(target, s["live_spaced"], s["live_edges"], d)[0], preview=True)
        except Exception as e:
            log(e)

    def _tick(self):
        s = self.session
        if not s or s.get("ending"):
            return
        r = s["recorder"]
        now = time.monotonic()
        notice, until = s.get("mic_notice", ("", 0))
        warning = r.warning(s["mic_started"]) if r else "Your microphone sends no sound" if now - s["mic_started"] >= 1.5 else ""
        note = notice if now < until else warning
        if note != self.note:
            self.set(self.phase, note)
        if r and not s.get("recovering") and r.lost():
            s["recovering"] = True
            self.opener.submit(self._recover_mic, s)
        if s.get("command") and self._heard_command(s, r):
            return
        enough = 60 if self.engine.remote else 100 if self._strong() else None  # 3 s, or the 5 s that engine.language() listens to
        if r and enough and s["mode"] == "auto" and not s.get("asked") and len(r.parts) >= enough:
            s["asked"] = True
            self.worker.submit(self._language, s, r.peek())
        live = s.get("live")
        if r and live:
            with s["live_audio"]:
                piece = r.take()
                if piece is not None:
                    live.cut()
        else:
            piece = r.take() if r else None
        if piece is not None:
            s["asked"] = False
            s["chunks"].append(piece)
            self.worker.submit(self._piece, s, piece, r.place)
        if s.get("again") and self.engine.remote:
            if self.engine.remote.failed:
                self.engine.remote.recover()
            elif self.engine.remote.ready and not self.engine.remote.loading and not s.get("catching_up"):
                s["catching_up"] = True
                self.worker.submit(catch_up, self, s)
        if time.time() - s["started"] > LONGEST:
            self.keys.reset()
            self.finish()

    def _language(self, s, audio):
        """Asks for the language early; the text needs it later."""
        try:
            language = None if s["cancelled"] or self.engine.silent(audio) else self.engine.language(audio)
            s["language"] = language if s["mode"] == "auto" else None
        except Exception as e:
            log(e)

    def _piece(self, s, audio, place=None):
        if not s["cancelled"]:
            mode = s["mode"]
            language, s["language"] = s["language"], None
            if mode != "auto" or s.get("before_mode", mode) != mode:
                language = None
            elif len(audio) < 3 * RATE:  # too short to hear the language in
                language = language or s.get("before")
            sent = {"sent": (s["upload"], *place)} if place and s.get("upload") else {}
            if s.get("recorder"):
                sent["until"] = lambda: s["stopped"] + SERVER_LAST if "stopped" in s else None
            text, language = self.engine.transcribe(audio, mode, language, **sent)
            s["before_last"] = audio, place, language, mode, text
            if text:
                s.setdefault("by", []).append(getattr(self.engine, "where", ""))
            if text and len(audio) > len(s.get("voice", ())):
                s["voice"] = audio
            s["before"] = language or (s.get("before") if s.get("before_mode") == mode else None)
            s["before_mode"] = mode
            s["texts"].append(text)
            if text and getattr(self.engine, "remote", None) and s["by"][-1] == "laptop" and not s.get("again_job"):
                s.setdefault("again", []).append((len(s["texts"]) - 1, len(s["by"]) - 1, audio, mode, language, place))
            if "used_modes" in s:
                s["used_modes"].append(mode)
            if s.get("recorder") and not s.get("ending"):
                grammar_early(self, s)

    def _words_first(self, s, live, text):
        try:
            if win.target() == (live.window, s["live_program"], None):
                d, window = self.store.data, live.window
                text = for_chat(text, self.style(window, s["live_program"])[1])
                live.show(_typing(text, s["live_spaced"], s["live_edges"], d)[0])
                s["shown"] = time.monotonic()
        except Exception as e:
            log(e)

    def _end(self):
        s, self.session = self.session, None
        if s.get("live"):
            s["live"].stop.set()
            self.keys.live, self.live_text = False, ""
        self.ticker.stop()
        try:
            self.quiet.back()
        except Exception as e:
            log(e)
        self.opener.submit(self._close_dictation, s)
        return s

    def finish(self):
        s = self.session
        if not s or s.get("ending"):
            return
        if s.get("not_notes"):
            s["not_notes"][1] = time.time() + 0.2
        s["ending"], s["seconds"], s["stopped"] = True, time.time() - s["started"], time.monotonic()
        if s.get("live"):
            s["live"].stop.set()
            s["live"].safe()  # while the mouse is still where it was clicked: the pill, or elsewhere
        self.set("working", s.get("mic_problem", ""))
        self._sound("end")
        QTimer.singleShot(200, lambda: self._finish(s))  # catches the end of the last word

    def _finish(self, s):
        if self.session is s:
            self._end()

    def _close_dictation(self, s):
        r = s["recorder"]
        if r:
            self.inputs.close(r)
        if s.get("upload"):
            s["upload"].stop.set()
        if not s.get("cancelled") or s.get("tap"):
            audio = r.take(True) if r else np.zeros(0, np.float32)
            s["place"] = r.place if r else None
            self.mic_closed.emit(s, audio)
        self.inputs_changed.emit()
        self._open_ahead()

    def _mic_closed(self, s, audio):
        if s.get("mic_problem") and not self.session and self.phase == "working":
            self.set("working", s["mic_problem"])
        if "chunks" in s and not s.get("command"):
            try:
                self._keep_recording(s, audio, s.get("tap") or s.get("short", False))
            except Exception as e:
                log(e)
        if not s["cancelled"]:
            self.worker.submit(self._last, s, audio)
            if s.get("live"):
                self.worker.submit(s["live"].done.set)

    def _last(self, s, audio):
        try:
            if s.get("cancelled"):
                return
            live = s.get("live")
            if live:
                live.stop.set()
                with live.lock:
                    if not live.started:
                        live = None
            if not last_together(self, s, audio):
                self._piece(s, audio, s.get("place"))
            if s.get("again") and not s.get("again_job"):
                catch_up_all(self, s, max(0, min(3, s["stopped"] + 3.5 - time.monotonic())) if "stopped" in s else 3)
            mode = s.get("mode")
            if any(used != mode for used in s.get("used_modes", ())):
                for i, (chunk, used) in enumerate(zip(s["chunks"], s["used_modes"])):
                    if used != mode:
                        try:
                            text, _ = self.engine.transcribe(chunk, mode)
                            if text.strip():
                                s["texts"][i] = text
                        except Exception as e:
                            log(e)
            d = self.store.data
            if s.get("command"):
                return self.hand.submit(self._obey, s)
            if s["edit"]:
                return self._change(s)
            raw, retry = join(s["texts"]), s.get("retry", False)
            s["heard"] = time.monotonic()
            guessing = d["guess_names"] and bool(d["dictionary"])
            text = tidy(raw, d["corrections"], d["dictionary"], d["roman"], d["marks"], d["clean"], d["leave_out"], defer_names=guessing)
            guesses = []
            if text and guessing:
                nonword = self.context.nonword if getattr(self, "context", None) else None
                text, guesses = guess_names(text, d, getattr(self.engine, "editor", None), nonword, log)
            if text and getattr(self, "hands", None) and d["guess_names"] and not getattr(self.engine, "editor", None):  # no model here that could read the sentence
                try:
                    text, programs = name_programs(text, self.hands.apps, {(name_form(a), name_form(b)) for a, b in d["ignored"]})
                    guesses = guesses + programs
                except Exception as e:
                    log(e)
            text, enter = enter_said(text) if d["say_enter"] else (text, False)
            if live and s.get("short"):
                text, enter = "", False
            if d["grammar"] and self.engine.editor and len(text.split()) >= 8 and "\n" not in text \
                    and not re.search(r"[\u0900-\u097F]", "".join(s["texts"])):  # English only: the model spoils mixed text
                early, editor = s.get("grammar"), self.engine.editor
                most = 0 if "laptop" in s.get("by", ())[-1:] else GRAMMAR_LAST  # the line is down: don't wait for it a second time
                fixed = Grammar(editor, diary) if not early or not early.jobs else early
                fixed = ThreadPoolExecutor(1, "grammar at the end").submit(fixed.finish, text, most)
                if live and not enter:  # the words first; the grammar follows
                    self._words_first(s, live, text)
                text = fixed.result()
            if retry:
                profile = s["profile"]
                window, program, problem = None, profile.get("program", ""), None
                kind, style = profile.get("style", ("other", ""))
            else:
                window, program, problem = win.target() if text else (None, "", None)
                if live:
                    problem = problem if window == live.window else None
                    window, program = live.window, s["live_program"]
                kind, style = self.style(window, program) if text else ("other", "")
                if text and "profile" in s:
                    s["profile"].update(program=program, style=(kind, style))
            ticket = s.get("context")
            if text and window and program not in win.TERMINALS and d["screen_names"]:
                try:
                    text = self.context.spell(text, ticket, window)
                except Exception as e:
                    log(e)
            if text and program in win.EDITORS and d["code"]:
                idents = []
                if window:
                    try:
                        idents = self.context.identifiers(ticket, window)
                    except Exception as e:
                        log(e)
                text = code_words(text, idents)
            if d["paragraphs"] and (window or retry) and program not in win.TERMINALS and program not in win.EDITORS and kind != "chat":
                text = paragraphs(text)
            text = replace_heard([[a, b.replace("\n", "\\n")] for a, b in d["snippets"]], text)
            if retry:
                text = for_chat(text, style) if text else ""
                reason = "" if text else empty_reason(s["audio"], s["short"])
                if s.get("again_job"):
                    by = s.get("by", ())
                    return self.again_done.emit(s["again_job"], text, raw, reason, bool(by) and all(b == "server" for b in by))
                return self.retried.emit(text, raw, reason)
            self.raw = raw
            typed, fitted, s["worded"] = "", False, time.monotonic()
            if text:
                self.store.count(text, s.get("seconds", 0))
                text = for_chat(text, style)
                edges = s["live_edges"] if live else None
                spaced = s["live_spaced"] if live else window == self.last_window and not self.keys.typed_since and self.last_text[-1:] != "\n"
                if not live and not problem and window and program not in win.TERMINALS and d.get("fit") and ticket:
                    try:
                        edges = self.context.around(ticket, window)
                    except Exception as e:
                        log(e)
                typed, fitted = _typing(text, spaced, edges, d)
            if live:
                if problem:
                    live.broken = True
                problem = None if live.show(typed) else "moved"
            elif text and not problem:
                options = {"window": window} if fitted else {}
                if getattr(self, "context", None) and "mic_started" in s and program not in win.TERMINALS and nowhere(self.context.field, window, s["mic_started"]):
                    problem = "nowhere"
                elif not win.type_text(typed, program, **options):
                    problem = "failed"
            if text and not problem and not (live and live.broken):
                self.last_window, self.last_text = window, text
                if not live:
                    self.keys.typed_since = False
                if (d["learn"] or guesses) and program not in win.TERMINALS and not enter:
                    self.learner.watch(typed.strip() if fitted else text, guesses)
            if enter and not problem:
                if live:
                    if not live.broken and win.press_enter(window, guard=live.safe):
                        self.last_window = None
                    if not text:
                        problem = "entered"
                elif not text:
                    window, program, problem = win.target()
                    problem = problem or "entered"
                if not live and problem in (None, "entered") and program not in win.TERMINALS:  # there it would run a command
                    win.press_enter(window)
                    self.last_window = None  # what comes next starts a new text
            if not text and not problem:
                try:
                    problem = s.get("mic_problem") or empty_reason(np.concatenate([*s.get("chunks", ()), audio]), s.get("short", False))
                except Exception as e:
                    log(e)
            if hasattr(self, "_save_sound"):
                sound = "" if problem == "password" or not text and (enter or s.get("mic_problem")) else self._save_sound(s, audio, text)
                self._push_sound(sound, bool(sound) and not text)
            if problem and text:
                self._unplaced = live, s.get("mic_started", time.monotonic())
            self.finished.emit(None, text, problem or "")
            if not retry and s.get("by") and hasattr(self, "engine"):
                note_dictation(self, s, live, problem)
            if text and d["learn_voice"] and self.my_voice.wants_more() and len(s.get("voice", ())) >= 3 * RATE:
                self.watcher.submit(self._learn_voice, s["voice"])
        except Exception as e:
            log(e)
            if s.get("again_job"):
                return self.again_done.emit(s["again_job"], "", "", "That didn't work. Please try again", False)
            if hasattr(self, "_save_sound"):
                sound = self._save_sound(s, audio, "", failed_by_error=True)
                self._push_sound(sound, bool(sound))
            self.finished.emit(e, "", "")

    def _learn_voice(self, audio):
        """After the text is typed, so nobody waits for it. Only a dictation in which one voice speaks counts."""
        try:
            turns = self.engine.turns(audio[:10 * RATE])
            if len(turns) == 1 and turns[0][2] is not None and turns[0][3] >= 2 and self.store["learn_voice"]:
                self.my_voice.add(turns[0][2], lambda: self.store["learn_voice"])
        except Exception as e:
            log(e)

    def only_here(self, on):
        """In turn with the dictations, so none is split between the two places."""
        self.worker.submit(self.engine.only_here, on)
        self.worker.submit(lambda: self.changed.emit())

    def speech_place(self):
        if self.store["only_here"] or not self.engine.remote:
            return "This laptop only"
        return "Server not reachable, using this laptop" if getattr(self.engine.remote, "failed", 0) else "Your server"

    def forget_voice(self):
        self.store["learn_voice"] = False
        self.my_voice.forget()

    def _change(self, s):
        """Puts the edited text in place of the selected one."""
        (text, window), order = s["edit"], join(s["texts"])
        if not text:
            return self._write(window, order, s.get("before"))
        new = self.engine.editor.edit(text.strip(), order) if order else ""
        if new is None:
            return self.finished.emit(None, "", "unedited")
        if new:
            new = text[:len(text) - len(text.lstrip())] + new + text[len(text.rstrip()):]
        now, program, problem = win.target()
        if new and not problem and (now != window or not win.type_text(new, program)):
            problem = "failed"
        self.finished.emit(None, new, problem or "")

    def style(self, window, program):
        """-> (kind of app, style for it)"""
        kind = win.kind_of(program, win.title_of(window), self.store["apps"])
        if program and program not in win.BROWSERS and "python" not in program:
            self.recent = [program] + [p for p in self.recent if p != program][:5]
        return kind, self.store["styles"][kind]

    def _write(self, window, order, spoken):
        """Types a new text made from what the user asked for. If they went to another window meanwhile, it goes to the clipboard."""
        d = self.store.data
        order = tidy(order, d["corrections"], d["dictionary"], False, False, d["clean"], d["leave_out"])
        kind, style = self.style(window, win.target()[1])
        text = self.engine.editor.compose(order, d["my_name"], spoken, kind, style) if order else ""
        if text and style in ("light", "small") and "\n" not in text:
            text = for_chat(text, style)
        if text is None:
            return self.finished.emit(None, "", "unwritten")
        if text and d["roman"]:
            text = to_roman(text)
        self.raw = order
        now, program, problem = win.target()
        if text and not problem and (now != window or not win.type_text(text, program)):
            problem = "failed"
        self.finished.emit(None, text, problem or "")

    def _ordered(self, what, order):
        try:
            self._change({"edit": what, "texts": [order]})
        except Exception as e:
            log(e)
            self.finished.emit(e, "", "")

    # ---- meetings

    @property
    def meetings_folder(self):
        return os.path.join(self.store.folder, "meetings")

    def meetings(self):
        if self._meetings is None:
            self._meetings = meeting.load(self.meetings_folder)
        return self._meetings

    def _notes_wait(self):
        """The notes stand still for short dictations and commands, and while words are being written; during a long dictation they go on."""
        s = self.session
        return self.phase == "working" or bool(s) and (bool(s.get("command")) or time.time() - s["started"] < 12 or self.worker._work_queue.qsize() > 0)

    def _dictating(self):
        return bool(self.session) or self.phase == "working"

    def test_microphone(self, on_level, done):
        r = None
        try:
            if not self.session:
                self._drop_ahead()
                r = self.inputs.open(Recorder(on_level), self.store["mic"], refresh=True)
                self.test_mic = r
        except Exception as e:
            log(e)
        done(r)
        self.inputs_changed.emit()

    def start_meeting(self, ready):
        if not self.meeting_starting and not (self.meeting and self.meeting.state == "listening"):
            self.meeting_starting = True
            if self.ear and self.store["live"]:
                self.ear.wake()
            self.opener.submit(self._start_meeting, ready)

    def _start_meeting(self, ready):
        def microphone(failed=""):
            r = self.inputs.open(Recorder(lambda v: None), self.store["mic"] if not failed else "",
                                 failed=failed, refresh=True)
            if failed:
                self.said.emit(f"Microphone changed to {r.name}")
            return r

        self._drop_ahead()
        try:
            m = meeting.Meeting(self.meetings_folder, self.engine, self.store, microphone, self.store["meeting_pc"], self._dictating, self.meeting_changed.emit,
                                close_mic=self.inputs.close, keep_sound=self.store["meeting_sound"], ear=self.ear if self.store["live"] else None, told=self.meeting_now.emit)
            m.give_way, m.commands = self._notes_wait, []
            m.me = self.my_voice.centre if self.store["learn_voice"] else None
        except Exception as e:
            log(e)
            m = None
        self.meeting_started.emit(m, ready)
        self._open_ahead()

    def _meeting_started(self, m, ready):
        self.meeting_starting = False
        if m is None:
            return self.show(NO_MIC, 6)
        self.meetings().insert(0, m.data)
        self.meeting = m
        self.worker.submit(self.engine.prepare, self.store["mode"])
        self.meeting_changed.emit()
        ready(m)

    def _look_for_call(self):
        try:
            using, call = calls.listening(), self.call  # the main thread may end the call meanwhile
            if call and call["program"] in using:  # another tab in front changes the title, not the call
                return self.called.emit(f"{call['name']}|{call['program']}")
            name, program = calls.meeting_in(using, calls.titles(using & win.BROWSERS)) if using else ("", "")
            self.called.emit(f"{name}|{program}" if name else "")
        except Exception as e:
            if not self.call_problem:  # once in the log, not every 4 seconds; it goes on looking
                self.call_problem = True
                log(e)

    def _called(self, what):
        """Every 4 seconds: which call is going on, or "". Notes start and stop with it."""
        now, c = time.time(), self.call
        if what:
            name, program = what.split("|")
            if not c:
                c = self.call = {"name": name, "program": program, "since": now, "done": False, "notes": None}
            c["last"] = now
            if not c["done"] and now - c["since"] >= (3 if name in calls.QUICK else 25):
                c["done"] = True
                if self.meeting and self.meeting.state == "listening":
                    return
                if self.store["auto_meeting"] == "ask":
                    self.show(f"{name} call. " + (f"{self.hot('meeting')} takes notes" if self.hot("meeting") else "Right-click me to take notes"), 12)
                else:
                    def taking_notes(m):
                        c["notes"] = m
                        self.show(f"{name}: taking notes" + (f". {self.hot('meeting')} stops" if self.hot("meeting") else ""), 8)
                    self.start_meeting(taking_notes)
        elif c and now - c["last"] > 40:  # long enough for a change of headset or a lost connection
            self.call = None
            if c["notes"] and c["notes"] is self.meeting and self.meeting.state == "listening":
                self.stop_meeting(c["last"] + 2)
                self.show("The call is over. Writing the summary…", 6)

    def taking_notes(self):
        return bool(self.meeting and self.meeting.state == "listening")

    def toggle_meeting(self):
        """Ctrl+Alt+N, in any app."""
        if self.meeting and self.meeting.state == "listening":
            self.stop_meeting()
            self.show("Notes stopped. Writing " + ("the summary…" if self.engine.editor else "down the last words…"), 6)
        else:
            self.start_meeting(lambda _: self.show("Taking notes" + (f". {self.hot('meeting')} stops" if self.hot("meeting") else ""), 5))

    def _meeting_done(self):
        m = self.meeting
        if not m or m.state != "done" or m is self.finished_meeting:
            return
        self.finished_meeting = m
        if m.failed:
            log(m.failed)
        if not m.data["lines"]:
            self.delete_meeting(m.data)
            self.meeting_changed.emit()
            return self.show("Nobody spoke, so there are no notes")
        self.show("Your notes are ready. Click here to read them", 12)
        self.note_opens = m.data["id"]
        if self.store["copy_to"]:
            try:
                name = "".join(x for x in m.data["title"] if x.isalnum() or x in " -_\u0900-\u097F" or "\u0900" <= x <= "\u097f").strip()
                with open(os.path.join(self.store["copy_to"], f"{m.data['id'][:10]} {name or 'Meeting'} {m.data['id'][11:]}.md"), "w", encoding="utf-8") as f:
                    f.write(meeting.markdown(m.data))
            except OSError as e:
                log(e)
                self.show("The copy couldn't be saved. Check the folder on the Meetings page", 8)
        if self.store["telegram"]:
            self.telegram(m.data)
        if self.store["drive"] and self.drive.connected:
            self.to_drive(m.data)

    def telegram(self, data=None, text=""):
        """A meeting, or a text, to the user's own Telegram chat."""
        if not self.engine.telegram:
            return self.show("Telegram needs your server")
        if data:
            message, name, file = f"Lekhani — {data['title']}\n{data['started']}\n\n{data['summary'] or 'No summary.'}", data["title"][:60] + ".txt", meeting.markdown(data)
        else:
            long = len(text) > 3900
            body = "Lekhani — Note\n\n"
            message, name, file = body + (text[:300] + "…" if long else text), "Note.txt", body + text if long else ""

        def work():
            try:
                done = self.engine.telegram.send(message, name, file)
            except Exception as e:
                log(e)
                done = False
            self.said.emit("Sent to Telegram" if done else "Telegram: not sent. Try again in a minute")
        threading.Thread(target=work, daemon=True, name="telegram").start()

    def to_drive(self, data=None, text=""):
        """A meeting, or a text, as a document in the user's Google Drive. A meeting sent again replaces its document."""
        name = f"{data['id'][:10]} {data['title']}" if data else time.strftime("%Y-%m-%d %H.%M ") + " ".join(text.split()[:6])[:60]
        content = page(data, text)

        def work():
            try:
                with self.saving:
                    got = self.drive.save(name, content, data.get("drive", "") if data else "")
                if data and data.get("drive") != got:
                    data["drive"] = got
                    if any(m["id"] == data["id"] for m in self.meetings()):  # not deleted meanwhile
                        self.save_meeting(data)
                said = "Saved in Google Drive"
            except Problem as e:
                said = str(e)
            except Exception as e:
                log(e)
                said = "Google Drive: not saved. Try again in a minute"
            self.said.emit(said)
        threading.Thread(target=work, daemon=True, name="drive").start()

    def _signed_in(self):
        """On the main thread, like every other change to these lists. Maybe another account: its documents start anew."""
        waiting = [x for x in self.store["drive_waiting"] if x in ("notes", str(datetime.date.today()))]
        self.store.data.update(drive=True, drive_all=True, drive_docs={}, drive_waiting=waiting)
        self.store["drive"] = True

    def use_drive_app(self, place):
        try:
            self.drive.use(place)
            there = os.listdir(self.drive.folder)  # from an earlier time: go on in the same documents
        except (Problem, OSError) as e:
            return self.drive_changed.emit(str(e) if isinstance(e, Problem) else "It did not work. Please try again")
        self._signed_in(); self.drive_next = 0.0
        self.store["drive_docs"] = {**{f[:10]: f for f in there if re.fullmatch(r"\d{4}-\d\d-\d\d Dictations\.docx", f)}, **({"notes": "Notes.docx"} if "Notes.docx" in there else {})}
        self.drive_changed.emit("")

    def connect_drive(self, path, stop):
        def work():
            try:
                self.drive.connect(path, stop=stop)
                self.signed_in.emit()
                self.drive_changed.emit("")
            except Problem as e:
                self.drive_changed.emit(str(e))
            except Exception as e:
                log(e)
                self.drive_changed.emit("It did not work. Please try again")
        threading.Thread(target=work, daemon=True, name="drive sign-in").start()

    def stop_meeting(self, last=None):
        if self.meeting:
            self.meeting.stop(last)

    def save_meeting(self, data):
        def write():
            try:
                if any(d is data for d in self.meetings()):
                    meeting.save(self.meetings_folder, data)
            except OSError as e:
                log(e)
        self.meeting_files.submit(write)

    def delete_meeting(self, data):
        self._meetings = [d for d in self.meetings() if d is not data]
        self.meeting_files.submit(meeting.delete, self.meetings_folder, data)

    def _think(self, work, ready, fallback):
        if self.thinking:
            return
        self.thinking = True

        def run():
            try:
                result = work()
            except Exception as e:
                log(e)
                result = fallback
            self.thinking = False
            ready(result)
        threading.Thread(target=run, daemon=True, name="thinking").start()

    def think(self, data, question):
        problem = "No answer. Your server may not be reachable; try again in a minute."
        self._think(lambda: meeting.answer(data.copy(), question, self.engine.editor, self._dictating) or problem,
                    lambda text: self.answered.emit(data, text), problem)

    def ask_all_meetings(self, question, folder):
        saved = tuple(self._meetings) if self._meetings is not None else None

        def work():
            every = meeting.load(self.meetings_folder) if saved is None else saved
            return meeting.ask_all((d.copy() for d in every), question, self.engine.editor, folder, self._dictating)
        self._think(work, lambda result: self.meetings_answered.emit(*result), ("Couldn't read your meetings. Try again.", "", []))

    def missed(self, minutes):
        m = self.meeting
        if not m or m.state != "listening":
            return
        lines, seconds = m.data["lines"], time.time() - m.began
        language = self.store["summary_language"]
        problem = "Couldn't catch you up. Try again when your server is reachable."
        self._think(lambda: meeting.catch_up(lines, seconds, minutes, self.engine.editor, language, self._dictating),
                    lambda text: self.answered.emit(m.data, text), problem)

    def rewrite_meeting(self, data, language, kind):
        before = data.copy()
        self._think(lambda: meeting.rewrite(before, self.engine.editor, language, kind, self._dictating),
                    lambda result: self.meeting_rewritten.emit(data, before, result), None)

    def _meeting_rewritten(self, data, before, result):
        if not any(d is data for d in self.meetings()):
            return
        if result is None:
            text = "Couldn't write a new summary. Check your server or try again."
        elif data["lines"] is not before["lines"] or any(data[key] != before[key] for key in ("title", "summary")):
            text = "The meeting changed while I was writing. Try again."
        else:
            data.update(result)
            self.save_meeting(data)
            text = ""
        self.answered.emit(data, text)

    def _again(self, text):
        """Ctrl+Alt+Z types the last dictation once more."""
        window, program, problem = win.target()
        if not problem:
            win.type_text(text, program)

    def _deliver(self, error, text, problem):
        sound, failed = self._finished_sounds.popleft() if self._finished_sounds else ("", False)
        try:
            mic_problem = ""
            if self.phase == "working" and not self.session:
                mic_problem = self.note
                self.set("idle")
            if error:
                if sound and failed:
                    self.store.remember(FAILED, sound=sound, failed=True)
                    self._kept_notice()
                else:
                    self.show("That didn't work. Please try again")
            elif problem == "unedited":
                self.show("The edit didn't work. Your text is unchanged")
            elif problem == "entered":
                pass
            elif problem == "unwritten":
                self.show("Couldn't write it. Your server may not be reachable; try again", 6)
            elif problem == "moved":
                if text:
                    self.store.remember(text, self.raw, sound=sound)
                    self._place(text)
                elif sound and failed:
                    self.store.remember(FAILED, sound=sound, failed=True)
                    self._kept_notice()
                else:
                    self.show("You clicked or typed meanwhile", 8)
                self.raw = ""
            elif not text:
                self.raw = ""
                if sound and failed:
                    self.store.remember(FAILED, sound=sound, failed=True)
                    self._kept_notice(problem)
                else:
                    self.show({"password": "Lekhani doesn't type into password fields", "admin": "That app runs as administrator", "nowhere": "No text field"}.get(problem, problem or "Didn't hear anything"), 5)
            elif problem == "password":
                if sound:
                    self.store.kept.drop(sound)
                self.show("Lekhani doesn't type into password fields")
                return
            else:
                self.store.remember(text, self.raw, sound=sound)
                self.raw = ""
                if problem:
                    self._place(text)
                elif mic_problem:
                    self.show(mic_problem, 6)
        finally:
            if sound:
                self._pending_sounds.discard(sound)

    def _place(self, text):
        """It couldn't go where the dictation began: into the text field the user clicks, now or within half a minute."""
        live, since = self.__dict__.pop("_unplaced", None) or (None, time.monotonic())
        threading.Thread(target=self._place_now, args=(text, live.shown if live and live.started else "", since), daemon=True, name="place").start()

    def _place_now(self, text, shown, since):
        def typed():
            was, self.keys.typed_since = self.keys.typed_since, False
            return was

        def write(got, window, program):
            words, fitted = _typing(text, False, got["edges"], self.store.data)
            if not win.type_text(words, program, window=window):
                return False
            self.last_window, self.last_text, self.keys.typed_since = window, text, False
            return True
        try:
            began = time.monotonic()
            how = place(shown, since, self.context.field, typed, lambda: bool(self.session), write, lambda: self.unplaced.emit(text))
            diary(f"text placed by a click: {how} after {time.monotonic() - began:.1f} s")
            if how == "written":
                self.placed.emit()
            elif how == "failed":
                self.unplaced.emit(text)
        except Exception as e:
            log(e)
            self.unplaced.emit(text)

    def _ask_where(self, text):
        QGuiApplication.clipboard().setText(text)
        self.show(MOVED, WAIT)

    def _was_placed(self):
        if self.phase == "note" and self.note == MOVED:
            self.set("idle")

    def _deliver_again(self, job, text, raw, problem, all_server):
        self._again_busy = False
        entry = job["entry"]
        if self.phase == "working" and not self.session:
            self.set("idle")
        if not any(h is entry for h in self.store.history) or entry.get("text") != job["old_text"] or entry.get("sound") != job["sound"]:
            return
        try:
            if not text:
                return self.show(problem or "Didn't hear anything", 5)
            entry["text"] = text
            if raw and raw != text:
                entry["raw"] = raw
            else:
                entry.pop("raw", None)
            entry.pop("failed", None)
            done = all_server or self._strong() or not self._server()
            if done:
                self.store.kept.drop(entry.pop("sound"))
            self.store._write("history.json", self.store.history)
            self.store.to_send(entry["time"][:10])
            QGuiApplication.clipboard().setText(text)
            self.show("Copied. Press Ctrl+V to insert it" if done else "Your server didn't answer, so this laptop did it again. I kept the recording", 5)
            self.history_changed.emit()
        except Exception as e:
            log(e)

    def _deliver_retry(self, text, raw, problem):
        if self.phase == "working" and not self.session:
            self.set("idle")
        try:
            if text:
                QGuiApplication.clipboard().setText(text)
                self.show("Copied. Press Ctrl+V to insert it")
                self.store.remember(text, raw)
            else:
                self.show(problem, 5)
        except Exception as e:
            log(e)

    def _sound(self, which):
        if self.store["sounds"]:
            import winsound
            threading.Thread(target=winsound.Beep, args=(880 if which == "begin" else 660, 60), daemon=True).start()


def log(e):
    try:
        path = os.path.join(FOLDER, "errors.log")
        os.makedirs(FOLDER, exist_ok=True)
        with open(path, "a" if not os.path.exists(path) or os.path.getsize(path) < 200000 else "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + "".join(traceback.format_exception(e)) + "\n")
    except OSError:
        pass


def catch_up(self, s, last=False):
    """The line broke and this PC wrote a piece: the server, which hears much better, does the oldest one again. -> did it?"""
    try:
        remote = self.engine.remote
        if s["cancelled"] or s.get("ending") and not last or not s.get("again") or not remote or remote.failed or remote.loading:
            return False
        i, by, audio, mode, language, place = s["again"][0]
        texts, done_by = s["texts"], s["by"]
        sent = {"sent": (s["upload"], *place)} if place and s.get("upload") else {}
        text, _ = self.engine.transcribe(audio, mode, language, **sent)
        if self.engine.where != "server":
            return False
        del s["again"][0]
        if text:
            texts[i], done_by[by] = text, "server"
            s["redone"] = s.get("redone", 0) + 1
        return True
    except Exception as e:
        log(e)
        s["again"] = []
        return False
    finally:
        s["catching_up"] = False


GRAMMAR_LAST = 2.5  # seconds
SERVER_LAST = 4.5  # seconds after the key: from then on this PC writes what the server hasn't


def last_together(self, s, audio):
    """A last piece of a word or two says little on its own: the big model hears it better together with the piece before. -> did it work?"""
    before, place = s.get("before_last"), s.get("place")
    if not before or len(audio) >= 3 * RATE or not s.get("by") or any(m != s["mode"] for m in s.get("used_modes", ())):
        return False
    by = s["by"][-1]
    if by != "big" and (by != "server" or not s.get("upload")):
        return False
    wav, where, language, mode, text = before
    if not text or not place or not where or where[1] != place[0] or mode != s["mode"] or len(wav) + len(audio) > (12 if by == "big" else 10) * RATE or self.engine.silent(audio):
        return False
    until = lambda: s["stopped"] + SERVER_LAST - 1.5 if "stopped" in s else None
    got, _ = self.engine.transcribe(np.concatenate([wav, audio]), mode, language, sent=(s["upload"], where[0], place[1]) if by == "server" else None, until=until)
    words, had = len(got.split()), len(text.split())
    if self.engine.where != by or words < 0.85 * had or words > had + 5 * len(audio) / RATE + 3:  # the model lost some, or says the same thing again and again
        return False
    s["texts"][-1:] = [got, ""]
    if "used_modes" in s:
        s["used_modes"].append(mode)
    return True


def catch_up_all(self, s, seconds=3):
    """At the end nobody should wait long for it: what isn't back in time stays as this PC heard it."""
    def run():
        while time.monotonic() < until and catch_up(self, s, True):
            pass
    until = time.monotonic() + seconds
    thread = threading.Thread(target=run, daemon=True, name="catch up")
    thread.start()
    thread.join(seconds)
    s["texts"], s["by"] = s["texts"][:], s["by"][:]  # an answer that comes later changes nothing


def grammar_early(self, s):
    """Sends each finished sentence to the grammar model at once."""
    try:
        d, editor = self.store.data, getattr(self.engine, "editor", None)
        if not d["grammar"] or not editor or s["edit"] or re.search(r"[\u0900-\u097F]", "".join(s["texts"])):
            return
        guessing = d["guess_names"] and bool(d["dictionary"])  # the same steps as in _last, or its parts won't be found again
        text = tidy(join(s["texts"]), d["corrections"], d["dictionary"], d["roman"], d["marks"], d["clean"], d["leave_out"], defer_names=guessing)
        if text and "\n" not in text:
            if "grammar" not in s:
                s["grammar"] = Grammar(editor, diary, lambda: s["cancelled"])
            s["grammar"].early(text)
    except Exception as e:
        log(e)


def diary(what):
    """What happened when, for finding problems: never what was said."""
    try:
        path = os.path.join(FOLDER, "diary.log")
        with open(path, "a" if not os.path.exists(path) or os.path.getsize(path) < 100000 else "w", encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + what + "\n")
    except OSError:
        pass


def note_dictation(c, s, live, problem):
    here, remote = s["by"].count("laptop"), getattr(c.engine, "remote", None)
    why = getattr(remote, "problem", "")
    diary(f"dictation {s.get('seconds', 0):.0f} s, microphone {getattr(s.get('recorder'), 'name', '')}, pieces {len(s['by'])}, by the laptop {here}"
          + (f" ({why})" if here and why else "") + (f", {s['redone']} done again by the server" if s.get("redone") else "") + (", live" if live else "")
          + (f", waited {time.monotonic() - s['stopped']:.1f} s" if "stopped" in s else "")
          + (f" (hearing {s['heard'] - s['stopped']:.1f}, wording {s['worded'] - s['heard']:.1f}, writing {time.monotonic() - s['worded']:.1f})" if "stopped" in s and "worded" in s else "")
          + (f", words there after {s['shown'] - s['stopped']:.1f} s" if "stopped" in s and "shown" in s else "") + (f", {problem}" if problem else ""))
    if here and remote and not problem:
        c.said.emit("Your server was too slow, so this laptop wrote part of it. Try again in Today makes it better" if c.store["keep_history"] else "Your server didn't answer in time, so this text is less accurate")


class Pill(QWidget):
    """The small button on the screen. It never gets the keyboard focus."""

    IDLE_SIZE = (38.0, 10.0)
    FADE_TIME = .16
    SIZE_TIME = .18

    def __init__(self, c, menu):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.c, self.menu, self.hover, self.shape, self.screen_ = c, menu, False, self.IDLE_SIZE, None
        self.pressed = self.moving = None
        self.target, self.origin, self.started = self.shape, self.shape, 0.0
        self.wave = self.wave_target = self.noise = self.peak = 0.0
        self.sample = None
        self.sample_time = self.frame = time.monotonic()
        self.mix = self.mix_origin = self.mix_target = (1., 0., 0.)
        self.mix_started = self.frame
        self.listening_phase = "recording"
        self.live_words = ""
        self.wave_colours = tuple(tone(name) for name in WAVE_TONES)
        self.glow_level = 0.
        self.body_cache = self.words_cache = None
        self.motion, self.glass = win.animations_enabled(), win.transparency_enabled()
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setMouseTracking(True)
        self.setAccessibleName("Lekhani")
        self.font_ = font(10, QFont.DemiBold)
        self.anim = QTimer(self, interval=16, timerType=Qt.PreciseTimer, timeout=self._step)
        c.changed.connect(self.refresh)
        c.meeting_changed.connect(self.update)
        self.notes = NoteButton(self)
        win.never_take_focus(int(self.winId()))
        self.refresh()

    def goal(self):
        p = self.c.phase
        note = self.c.note or self.c.language_note
        if note:
            return min(470.0, max(110.0, QFontMetrics(self.font_).horizontalAdvance(note) + 36.0)), 48.0
        if p == "idle":
            return self.IDLE_SIZE
        if p == "recording":
            return (340.0, 43.0) if self.c.live_text else (104.0, 32.0)
        return (156.0, 34.0) if p == "free" else (92.0, 32.0)

    def refresh(self):
        goal, now = self.goal(), time.monotonic()
        if self.c.phase == "idle" and not self.c.language_note and not self.c.store["show_pill"]:
            self.anim.stop()
            self.shape = self.target = self.IDLE_SIZE
            self.mix = self.mix_target = (1., 0., 0.)
            self.sample = None
            self.hide()
            return
        if goal != self.target:
            self.target, self.origin, self.started = goal, self.shape, now
        listening = self.c.phase in ("recording", "free")
        working = self.c.phase == "working"
        mix = (float(not listening and not working), float(listening), float(working))
        if mix != self.mix_target:
            self.mix_origin, self.mix_target, self.mix_started = self.mix, mix, now
        name = "Lekhani – Writing…" if working else "Lekhani"
        if self.accessibleName() != name:
            self.setAccessibleName(name)
        if listening:
            self.listening_phase = self.c.phase
            self.live_words = self.c.live_text if self.c.phase == "recording" else ""
            self._sample_levels(now)
        else:
            self.sample = None
            self.wave_target = 0.
        if not self.motion:
            self.shape = goal
            self.mix = self.mix_target
            self.wave = self.glow_level = self.wave_target
        self.refresh_size()
        if not self.isVisible():
            self.show()
        if self.motion and (self.shape != goal or self.mix != self.mix_target or self.active_motion()):
            if not self.anim.isActive():
                self.frame = now
                self.anim.start()
        else:
            self.anim.stop()
        self.update()

    def _sample_levels(self, now):
        levels = self.c.levels
        if levels is self.sample:
            return
        if self.sample is None:
            self.peak = self.noise = self.wave = self.glow_level = 0.
        elapsed = min(.2, max(.04, now - self.sample_time))
        self.sample, self.sample_time = levels, now
        # A low percentile follows steady background noise and ignores syllable peaks.
        floor = sorted(levels)[len(levels) // 5]
        self.noise += (floor - self.noise) * (1 - exp(-elapsed / .45))
        voice = max(0., levels[-1] - 1.25 * self.noise - .006)
        self.peak = max(voice, self.peak * exp(-elapsed / 1.25))
        self.wave_target = min(1., voice / max(.014, .85 * self.peak))

    def preferences(self):
        self.motion, self.glass = win.animations_enabled(), win.transparency_enabled()
        self.wave_colours = tuple(tone(name) for name in WAVE_TONES)
        self.refresh()

    def refresh_size(self):
        spring = .05 if self.shape != self.target else 0.
        width = int(max(self.target[0], self.shape[0], 72) + spring * abs(self.target[0] - self.origin[0])) + 12
        height = int(max(self.target[1], self.shape[1], 30) + spring * abs(self.target[1] - self.origin[1])) + 10
        mid = self.place(width, height)
        want = (mid.x() - width // 2, mid.y() - height // 2, width, height)
        if self.geometry().getRect() != want:
            self.setGeometry(*want)

    def place(self, width, height=46):
        """Middle of the pill: where the user dragged it, or the bottom of the screen the mouse is on."""
        at = self.moving or self.c.store["pill_at"]
        screen = QGuiApplication.screenAt(QPoint(*at)) if at else None
        if self.moving and not screen:  # dragged past the edge: stay on the screen it is on
            screen = self.screen()
        if screen:
            area, (x, y) = screen.availableGeometry(), at
        else:  # never moved, or that monitor is gone
            if self.screen_ not in QGuiApplication.screens() or self.c.phase == "recording" and self.shape[1] < 30:
                self.screen_ = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
            area = self.screen_.availableGeometry()
            x, y = area.center().x(), area.bottom() - 29
        half, vertical = width // 2, height // 2
        return QPoint(max(area.left() + half, min(area.right() - half, x)), max(area.top() + vertical, min(area.bottom() + 1 - (height - vertical), y)))

    def back_to_bottom(self):
        self.c.store["pill_at"] = None
        self.refresh()

    def _step(self):
        now = time.monotonic()
        if self.shape != self.target:
            self.shape = self.transition(self.origin, self.target, (now - self.started) / self.SIZE_TIME)
            if self.shape == self.target:
                self.refresh_size()
        elapsed = now - self.frame
        if self.mix != self.mix_target:
            progress = min(1., (now - self.mix_started) / self.FADE_TIME)
            remaining = (1 - progress) ** 2
            self.mix = tuple(end + (start - end) * remaining
                             for start, end in zip(self.mix_origin, self.mix_target))
        level = self.wave_target if now - self.sample_time < .25 else 0.
        # Limit catch-up after a stalled frame so resuming still looks smooth.
        elapsed = min(elapsed, .024)
        speed = .120 if level > self.wave else .450
        self.wave += (level - self.wave) * (1 - exp(-elapsed / speed))
        self.glow_level += (self.wave - self.glow_level) * (1 - exp(-elapsed / .65))
        self.frame = now
        if self.shape == self.target and self.mix == self.mix_target and not self.active_motion():
            self.anim.stop()
        self.update()

    def active_motion(self):
        return self.c.phase in ("recording", "free", "working") and not (self.c.note or self.c.language_note)

    def hideEvent(self, event):
        self.anim.stop()
        self.notes.hide()
        super().hideEvent(event)

    @staticmethod
    def transition(origin, target, progress):
        if progress >= 1:
            return target
        remaining = (1 - progress) ** 3 * cos(5.5 * progress)
        return tuple(max(1., end + (start - end) * remaining) for start, end in zip(origin, target))

    def draw_words(self, painter, rect, text, recent=False):
        if rect.width() < 24 or rect.height() < QFontMetrics(self.font_).height():
            return
        key = text, int(rect.width()), recent
        if not self.words_cache or key != self.words_cache[0]:
            # Bound layout work for long transcripts and keep the newest words in view.
            if recent and len(text) > 400:
                text = "…" + text[-400:]
            layout = QTextLayout(" ".join(text.split()), self.font_)
            options = QTextOption()
            options.setWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
            layout.setTextOption(options)
            lines = []
            layout.beginLayout()
            while (line := layout.createLine()).isValid():
                line.setLineWidth(key[1])
                lines.append(line)
                if not recent and len(lines) == 3:
                    break
            layout.endLayout()
            self.words_cache = key, layout, lines
        _, layout, lines = self.words_cache
        if not lines:
            return
        count = min(2, max(1, int(rect.height() / lines[0].height())))
        visible = lines[-count:] if recent else lines[:count]
        y = rect.center().y() - len(visible) * lines[0].height() / 2
        for i, line in enumerate(visible):
            start = line.textStart()
            left = i == 0 and recent and len(lines) > count
            right = i == count - 1 and not recent and len(lines) > count
            if left or right:
                words = layout.text()[start:start + line.textLength()].strip()
                words = "…" + words if left else words + "…"
                words = QFontMetrics(self.font_).elidedText(words, Qt.ElideLeft if left else Qt.ElideRight, key[1])
                painter.drawText(QRectF(rect.x(), y, rect.width(), line.height()), Qt.AlignHCenter if recent else Qt.AlignLeft, words)
            else:
                line.draw(painter, QPointF(rect.center().x() - line.naturalTextWidth() / 2 if recent else rect.x(), y))
            y += line.height()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), tone("pill_hit"))  # so the thin idle line is easy to click
        box = self.body_rect()
        mid = box.center()
        idle, listening, working = self.mix
        path, body, edge, _, shadows = self._body(box)
        for shadow, brush in shadows:
            p.fillPath(shadow, brush)
        p.fillPath(path, body)
        p.strokePath(path, edge)
        p.setClipPath(path)
        p.setFont(self.font_)
        p.setPen(tone("ink"))
        note = self.c.note or self.c.language_note
        if note:
            self.draw_words(p, box.adjusted(SPACE_12, 2, -SPACE_12, -2), note)
            return
        if idle:
            p.setOpacity(idle)
            meeting = self.c.meeting and self.c.meeting.state == "listening"
            p.setPen(Qt.NoPen); p.setBrush(tone("pressed" if self.pressed else "fill" if meeting or self.hover else "track"))
            width = 6 if meeting or self.hover else 16
            p.drawRoundedRect(QRectF(mid.x() - width / 2, mid.y() - 1.5, width, 3), 1.25, 1.25)
        if working:
            p.setOpacity(working)
            self.draw_working(p, mid)
        if listening:
            p.setOpacity(listening)
            live = self.live_words and box.width() > 130
            if live:
                p.setPen(tone("ink"))
                self.draw_words(p, box.adjusted(56, 2, -SPACE_16, -2), self.live_words, recent=True)
            self.draw_levels(p, box.left() + 29 if live else mid.x(), mid.y(),
                             5 if live else 13, min(22., box.height() * .68))
            if self.listening_phase == "free" and self.has_controls():
                cancel, stop = self.control_rects()
                p.setPen(Qt.NoPen)
                p.setBrush(tone("field")); p.drawEllipse(cancel)
                p.setBrush(tone("fill_hover" if self.hover else "fill")); p.drawEllipse(stop)
                if self.pressed:
                    point = QPointF(self.mapFromGlobal(self.pressed[0]))
                    p.setBrush(tone("down" if cancel.contains(point) else "pressed"))
                    p.drawEllipse(cancel if cancel.contains(point) else stop)
                draw_glyph(p, cancel, GLYPHS["close"], size=12)
                p.setBrush(tone("on_fill")); p.drawRoundedRect(stop.adjusted(7, 7, -7, -7), 1.5, 1.5)

    def _body(self, box):
        key = (box, look["dark"], self.glass, self.hover, bool(self.pressed))
        if self.body_cache and key == self.body_cache[0]:
            return self.body_cache[1]
        body = tone("down" if self.pressed else "hover" if self.hover else "field")
        body.setAlpha(245 if self.glass else 255)
        edge = QPen(tone("line"), 1)
        path = QPainterPath()
        radius = capsule_radius(box.height()) - .5
        path.addRoundedRect(box, radius, radius)
        shadows = []
        for grow, alpha in ((4, 7), (3, 10), (2, 14), (1, 22)):
            shadow = box.adjusted(-grow, -grow, grow, grow).translated(0, 1)
            outline = QPainterPath()
            outline.addRoundedRect(shadow, radius + grow, radius + grow)
            shade = tone("shadow")
            shade.setAlpha(alpha)
            shadows.append((outline, QBrush(shade)))
        self.body_cache = key, (path, QBrush(body), edge, (), shadows)
        return self.body_cache[1]

    def body_rect(self):
        width, height = self.shape
        return QRectF((self.width() - width) / 2, (self.height() - height) / 2, width, height)

    def has_controls(self):
        return self.shape[0] >= 120 and self.shape[1] >= 26 and not (self.c.note or self.c.language_note)

    def control_rects(self):
        box = self.body_rect()
        top = box.center().y() - 11
        return QRectF(box.left() + 6, top, 22, 22), QRectF(box.right() - 28, top, 22, 22)

    def bar_heights(self, count, height):
        breath = (1 + cos(tau * self.frame / 3)) / 2 if self.motion else 0.
        amplitude = max(0., height - 3) * self.wave + 2.4 * (1 - self.wave) * breath
        half = count // 2
        return tuple(3 + amplitude * (.28 + .72 * cos(tau * i / (4 * half)) ** 2)
                     for i in range(-half, half + 1))

    def draw_levels(self, painter, x, y, count, height):
        step = 6 if count == 13 else 7
        left = x - step * (count // 2)
        gradient = QLinearGradient(left, y, 2 * x - left, y)
        for position, colour in zip((0, .5, 1), self.wave_colours):
            gradient.setColorAt(position, colour.lighter(140) if look["dark"] else colour)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QBrush(gradient))
        for i, bar in enumerate(self.bar_heights(count, height)):
            painter.drawRoundedRect(QRectF(left + i * step - 1.5, y - bar / 2, 3, bar), 1.5, 1.5)

    def draw_working(self, painter, mid):
        painter.setPen(Qt.NoPen)
        for i, hue in enumerate(self.wave_colours):
            pulse = (1 + cos(tau * (self.frame * 1.4 - i * .18))) / 2 if self.motion else .5
            colour = QColor(hue)
            colour.setAlpha(int(145 + 110 * pulse))
            radius = 2.5 + .8 * pulse
            painter.setBrush(colour)
            painter.drawEllipse(QPointF(mid.x() + (i - 1) * 11, mid.y()), radius, radius)

    def enterEvent(self, _):
        self.hover = True
        self.notes.offer()
        self.setToolTip(f"Click to dictate, or hold {self.c.store['key']}. Drag to move." if self.c.phase == "idle" else "")
        self.refresh()

    def leaveEvent(self, _):
        self.hover = False
        self.notes.later()
        self.refresh()

    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.menu.popup(e.globalPosition().toPoint())
        elif e.button() == Qt.LeftButton:
            self.pressed = e.globalPosition().toPoint(), self.geometry().center()
            self.update()

    def mouseMoveEvent(self, e):
        if self.pressed and e.buttons() & Qt.LeftButton:
            start, middle = self.pressed
            by = e.globalPosition().toPoint() - start
            if self.moving or by.manhattanLength() > 6:  # a shaky click is still a click
                self.moving = [middle.x() + by.x(), middle.y() + by.y()]
                self.notes.hide()
                self.refresh()

    def mouseReleaseEvent(self, e):
        if e.button() != Qt.LeftButton or not self.pressed:
            return
        self.pressed = None
        self.update()
        if self.moving:
            mid = self.place(80)
            self.moving = None
            self.c.store["pill_at"] = [mid.x(), mid.y()]
            self.refresh()
        elif self.c.phase == "note":
            opens, self.c.note_opens = self.c.note_opens, ""
            self.c.set("idle")
            if opens:
                self.c.opening.emit(opens)
        elif self.c.phase == "free" and self.hits_cancel(e.position()):
            self.c.keys.reset(); self.c.handle("discard")
        elif self.c.phase in ("idle", "free"):
            self.c.keys.click()

    def hits_cancel(self, point):
        if not self.has_controls():
            return False
        cancel, _ = self.control_rects()
        offset = point - cancel.center()
        return offset.x() ** 2 + offset.y() ** 2 <= (cancel.width() / 2) ** 2


class NoteButton(QWidget):
    """Two buttons that appear beside the pill while the mouse is on it: dictate, and start or stop the meeting notes."""

    def __init__(self, pill):
        super().__init__(None, Qt.FramelessWindowHint | Qt.Tool | Qt.WindowStaysOnTopHint | Qt.WindowDoesNotAcceptFocus | Qt.NoDropShadowWindowHint)
        self.pill, self.c, self.hover, self.over, self.pressed, self.row = pill, pill.c, False, "", "", 200
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setCursor(Qt.PointingHandCursor)
        self.setMouseTracking(True)
        self.font_ = font(10, QFont.DemiBold)
        self.gone = QTimer(self, interval=450, singleShot=True, timeout=self._leave)
        self.clock = QTimer(self, interval=1000, timeout=self.refresh)
        self.c.meeting_changed.connect(self.refresh)
        self.c.meeting_now.connect(self._heard)
        self.words, self.under = "", False
        self.c.changed.connect(self._busy)
        win.never_take_focus(int(self.winId()))

    def label(self):
        if self.c.taking_notes():
            return f"Stop notes  {meeting.clock(int(time.time() - self.c.meeting.began))}"
        return "Starting…" if self.c.meeting_starting else "Start note taker"

    def _heard(self, text):
        self.words = text
        self.refresh()

    def boxes(self):
        whole = QRectF(0, 0 if self.under else self.height() - 40, self.row, 40).translated((self.width() - self.row) / 2, 0).adjusted(4.5, 4.5, -4.5, -4.5)
        speak = QRectF(whole.left(), whole.top(), whole.height(), whole.height())
        return {"speak": speak, "notes": whole.adjusted(speak.width() + 7, 0, 0, 0)}

    def _at(self, point):
        return next((name for name, box in self.boxes().items() if box.contains(point)), "")

    def offer(self):
        self.gone.stop()
        if self.c.phase == "idle" and not self.pill.moving:
            self.refresh(True)
            self.show()
            self.clock.start()

    def later(self):
        self.gone.start()

    def _leave(self):
        if not self.hover and not self.pill.hover:
            self.hide()

    def _busy(self):
        if self.c.phase != "idle":
            self.hide()

    def refresh(self, place=False):
        if not place and not self.isVisible():
            return
        text = self.label()
        self.setAccessibleName(text)
        self.row = width = QFontMetrics(self.font_).horizontalAdvance(text) + 92
        height = 40
        if self.words and self.c.taking_notes():
            width, height = max(width, 380), 40 + 54
        pill = self.pill.geometry()
        area = (self.pill.screen() or QGuiApplication.primaryScreen()).availableGeometry()
        x = max(area.left(), min(area.right() + 1 - width, pill.center().x() - width // 2))
        y = pill.top() - height + 4
        self.under = y < area.top()
        if self.under:
            y = pill.bottom() - 3
        self.setGeometry(x, y, width, height)
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.fillRect(self.rect(), tone("pill_hit"))  # no gap on the way from the pill to the button
        if self.height() > 40:
            box = QRectF(4.5, 40.5 if self.under else 2.5, self.width() - 9, 50)
            p.setPen(QPen(tone("line"), 1)); p.setBrush(tone("field")); p.drawRoundedRect(box, 12, 12)
            p.setPen(tone("ink")); p.setFont(self.font_)
            self.pill.draw_words(p, box.adjusted(14, 4, -14, -4), self.words, recent=True)
        for name, box in self.boxes().items():
            radius = capsule_radius(box.height()) - .5
            p.setPen(QPen(tone("line"), 1))
            p.setBrush(tone("down" if self.pressed == name else "hover" if self.over == name else "field"))
            p.drawRoundedRect(box, radius, radius)
        draw_glyph(p, self.boxes()["speak"], GLYPHS["mic"], size=15)
        spot = QRectF(box.left() + 11, box.center().y() - 5, 10, 10)
        p.setPen(Qt.NoPen); p.setBrush(tone("fill"))
        if self.c.taking_notes():
            p.drawRoundedRect(spot, 2, 2)
        else:
            p.drawEllipse(spot)
        p.setPen(tone("ink")); p.setFont(self.font_)
        p.drawText(box.adjusted(29, 0, -8, 0), Qt.AlignVCenter | Qt.AlignLeft, self.label())

    def enterEvent(self, _):
        self.hover = True
        self.gone.stop()
        self.update()

    def leaveEvent(self, _):
        self.hover, self.over, self.pressed = False, "", ""
        self.gone.start()
        self.update()

    def hideEvent(self, event):
        self.hover, self.over, self.pressed = False, "", ""
        self.clock.stop()
        super().hideEvent(event)

    def mouseMoveEvent(self, e):
        over = self._at(e.position())
        if over != self.over:
            self.over = over
            self.setToolTip(f"Dictate, or hold {self.c.store['key']}" if over == "speak" else "")
            self.update()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self.pressed = self._at(e.position())
            self.update()

    def mouseReleaseEvent(self, e):
        pressed, self.pressed = self.pressed, ""
        self.update()
        if e.button() != Qt.LeftButton or not pressed or pressed != self._at(e.position()):
            return
        if pressed == "speak":
            self.hide()
            self.c.keys.click()
        elif not self.c.meeting_starting:
            self.hide()
            self.c.toggle_meeting()


LOGO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "logo.ico")


def icon():
    if os.path.exists(LOGO):
        return QIcon(LOGO)
    pm = QPixmap(64, 64); pm.fill(Qt.transparent)
    p = QPainter(pm); p.setRenderHint(QPainter.Antialiasing); p.setPen(Qt.NoPen)
    p.setBrush(tone("fill")); p.drawRoundedRect(2, 14, 60, 36, 17, 17)
    p.setBrush(tone("on_fill"))
    for i, h in enumerate((8, 18, 26, 14, 20, 8)):
        p.drawRoundedRect(QRectF(13 + i * 7, 32 - h / 2, 4, h), 1.75, 1.75)
    p.end()
    return QIcon(pm)


class App:
    def __init__(self, store=None, engine=None):
        try:
            win.own_app()
        except OSError as e:
            log(e)
        self.qt = QApplication.instance() or QApplication(sys.argv)
        self.qt.setApplicationDisplayName("Lekhani")
        self.qt.setQuitOnLastWindowClosed(False)
        self.qt.setWindowIcon(icon())
        self.store = store or Store()
        self.c = Controller(self.store, engine or Engine())
        self._swapped = False
        if webview.engine() is not None and self.store.data.get("old_window") is not True:
            from .face import Face
            self.settings = Face(self.c, MODES)
            self.settings.failed_before_ready.connect(self._fallback_window)
        else:
            self.settings = Window(self.c, MODES)
        self.menu = QMenu()
        group = QActionGroup(self.menu)
        for mode, text in MODES.items():
            a = QAction(text, self.menu, checkable=True); group.addAction(a); self.menu.addAction(a)
            a.triggered.connect(lambda _=False, m=mode: self.c.set_mode(m))
            a.setData(mode)
        def follow_mode():
            for a in group.actions():
                a.setChecked(a.data() == self.store["mode"])
        self.c.changed.connect(follow_mode)
        follow_mode()
        self.menu.addSeparator()
        self.note_taker = self.menu.addAction("", self._meeting)
        self.menu.aboutToShow.connect(lambda: self.note_taker.setText("Stop the meeting and summarise" if self._listening() else "Take meeting notes"))
        self.menu.addAction("Copy the last dictation", lambda: (last := next((h for h in self.store.history if not h.get("failed")), None)) and QGuiApplication.clipboard().setText(last["text"]))
        retry = self.menu.addMenu("Try the last recording again")
        self.c.retry_choices(retry)
        self.menu.aboutToShow.connect(lambda: retry.setEnabled(self.c.can_retry()))
        self.menu.addAction("Move the pill back to the bottom", lambda: self.pill.back_to_bottom())
        self.menu.addAction("Open Lekhani", self.open_settings)
        self.menu.addAction("Quit Lekhani", self.qt.quit)
        self.pill = Pill(self.c, self.menu)
        self.c.opening.connect(self._open_meeting)
        self.settings.system_look_changed.connect(self.pill.preferences)
        self.tray = QSystemTrayIcon(icon(), self.qt)
        self.tray.setToolTip("Lekhani"); self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(lambda why: self.open_settings() if why == QSystemTrayIcon.Trigger else None)
        self.tray.show()
        self.qt.aboutToQuit.connect(self.c.clear_recording)
        if self.c.ear:
            self.qt.aboutToQuit.connect(self.c.ear.rest)
        self.qt.aboutToQuit.connect(lambda: self.c.quiet.close(2))
        self.c.start_tidy(self.settings)

    def _fallback_window(self, reason):
        if self._swapped:
            return
        self._swapped = True
        log(RuntimeError(f"Face view failed before ready: {reason}"))
        old = self.settings
        was_visible = old.isVisible()
        try:
            old.system_look_changed.disconnect(self.pill.preferences)
        except (RuntimeError, TypeError):
            pass
        old.shutdown()
        self.settings = Window(self.c, MODES)
        self.settings.system_look_changed.connect(self.pill.preferences)
        if was_visible:
            self.open_settings()

    def _listening(self):
        return self.c.meeting and self.c.meeting.state == "listening"

    def _meeting(self):
        if hasattr(self.settings, "toggle_meeting"):
            self.settings.toggle_meeting()
        else:
            self.settings.pages["Meetings"].toggle()
        self.settings.go("Meetings")
        self.open_settings()

    def _open_meeting(self, name):
        self.open_settings()
        if hasattr(self.settings, "toggle_meeting"):
            self.settings.go("Meetings", name)
        else:
            self.settings.go("Meetings")

    def open_settings(self):
        self.settings.showNormal(); self.settings.raise_(); self.settings.activateWindow()


def migrate_windows_names(store, fresh):
    marker = os.path.join(store.folder, "lekhani-windows")
    if os.path.exists(marker):
        return
    ok = True
    for shell_folder in ("Desktop", "Programs"):
        try:
            win.migrate_shortcut(shell_folder)
        except Exception as e:
            ok = False
            log(e)
    try:
        has_startup = win.migrate_autostart()
        if fresh and not has_startup:
            win.start_with_windows(True)
    except Exception as e:
        ok = False
        log(e)
    if not ok:
        return
    try:
        store["startup_set"] = True
        with open(marker, "a"):
            pass
    except OSError as e:
        log(e)


def show_logo():
    """Windows remembers pictures by file name. So every logo gets a name of its own, and the shortcuts are pointed to it."""
    try:
        folder = os.path.dirname(os.path.dirname(LOGO))
        with open(LOGO, "rb") as f:
            logo = f.read()
        new = os.path.join(folder, f"Lekhani-{zlib.crc32(logo):08x}.ico")
        links = win.shortcuts()
        if not os.path.exists(new):
            with open(new, "wb") as f:
                f.write(logo)
            win.picture_shortcuts(links, new)
            for name in os.listdir(folder):
                if re.fullmatch(r"Lekhani-[0-9a-f]{8}\.ico", name) and name != os.path.basename(new):
                    os.remove(os.path.join(folder, name))
            changed = True
        else:
            changed = False
        if any([win.name_shortcut(path) for path in links]) or changed:
            win.icons_changed()
    except (OSError, subprocess.SubprocessError) as e:
        log(e)


def main():
    if not win.only_copy():
        return 0
    sys.excepthook = lambda t, e, tb: log(e)
    fresh = not os.path.isdir(FOLDER)
    try:
        win.full_speed()
    except Exception as e:  # an older Windows
        log(e)
    store = Store()
    store.add_waiting()
    if "BOLTYPE_NAME" not in os.environ:
        migrate_windows_names(store, fresh)
    app = App(store)
    app.c.reopen.connect(lambda: (app.open_settings(), win.answer()))
    win.when_opened_again(app.c.reopen.emit)
    if not app.store["welcomed"] or "--hidden" not in sys.argv:
        app.store["welcomed"] = True
        app.open_settings()
    if "BOLTYPE_NAME" not in os.environ:
        threading.Thread(target=show_logo, daemon=True, name="logo").start()
    app.c.worker.submit(app.c.engine.prepare, app.store["mode"], app.store["grammar"] or app.c._guessing_names())
    if app.c.ear and app.store["live"]:
        app.c.ear.wake()
    code = app.qt.exec()
    try:
        app.c.quiet.close(2)
    except Exception as e:
        log(e)
    os._exit(code)  # don't wait for a transcription nobody needs any more
