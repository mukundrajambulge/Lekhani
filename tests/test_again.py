import os
import re
import sys
import tempfile
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QWidget

from boltype import app as _app
from boltype import face as _face
from boltype.again import Kept, MAX_AGE
from boltype.core import RATE
from boltype.drive import day_page
from boltype.face import Face

_app.FOLDER = tempfile.mkdtemp()


def make_audio(seconds=1.0, value=0.25):
    t = np.arange(int(seconds * RATE), dtype=np.float32)
    return (np.sin(2 * np.pi * 440 * t / RATE) * value).astype(np.float32)


def make_controller(store, engine, worker=None):
    c = SimpleNamespace(
        store=store,
        engine=engine,
        phase="idle",
        note="",
        raw="",
        session=None,
        meeting=None,
        meeting_starting=False,
        keys=Mock(typed_since=False),
        learner=Mock(),
        context=Mock(),
        my_voice=Mock(wants_more=Mock(return_value=False)),
        last_window=None,
        last_text="",
        worker=worker or SimpleNamespace(submit=lambda fn, *args, **kwargs: fn(*args, **kwargs)),
        watcher=Mock(),
        finished=Mock(),
        retried=Mock(),
        again_done=Mock(),
        history_changed=Mock(),
        said=Mock(),
        style=Mock(return_value=("other", "")),
        show=Mock(),
        set=Mock(),
        _again_busy=False,
        _finished_sounds=deque(),
        _pending_sounds=set(),
        _tidy_source=None,
        _tidy_next=0.0,
    )
    c.set.side_effect = lambda phase, note="": (setattr(c, "phase", phase), setattr(c, "note", note))
    c._save_sound = lambda *a, **k: _app.Controller._save_sound(c, *a, **k)
    c._push_sound = lambda *a, **k: _app.Controller._push_sound(c, *a, **k)
    c._kept_notice = lambda *a: _app.Controller._kept_notice(c, *a)
    c._piece = lambda *a, **k: _app.Controller._piece(c, *a, **k)
    c._last = lambda *a, **k: _app.Controller._last(c, *a, **k)
    c._deliver = lambda *a, **k: _app.Controller._deliver(c, *a, **k)
    c._run_again = lambda *a, **k: _app.Controller._run_again(c, *a, **k)
    c._deliver_again = lambda *a, **k: _app.Controller._deliver_again(c, *a, **k)
    c._server = lambda: _app.Controller._server(c)
    c._strong = lambda: _app.Controller._strong(c)
    c._change = Mock()
    c.retry_entry = lambda *a, **k: _app.Controller.retry_entry(c, *a, **k)
    c.finished.emit.side_effect = c._deliver
    c.again_done.emit.side_effect = c._deliver_again
    return c


class KeptTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.kept = Kept(self.temp.name)

    def test_seal_load_and_drop_with_dpapi(self):
        audio = np.linspace(-0.8, 0.8, 1600, dtype=np.float32)
        name = self.kept.save(audio)
        self.assertRegex(name, r"^[0-9a-f]+$")
        path = os.path.join(self.temp.name, "again", name + ".dat")
        self.assertTrue(os.path.isfile(path))
        with open(path, "rb") as f:
            sealed = f.read()
        self.assertNotEqual(sealed, (np.clip(audio, -1.0, 1.0) * 32767.0).astype("<i2").tobytes())

        loaded = self.kept.load(name)
        self.assertEqual(loaded.dtype, np.float32)
        self.assertEqual(loaded.shape, audio.shape)
        self.assertLess(np.max(np.abs(loaded - audio)), 1e-4)

        self.kept.drop(name)
        self.assertFalse(os.path.exists(path))
        self.assertIsNone(self.kept.load(name))

    def test_refuses_bad_names_and_unreadable_files(self):
        audio = make_audio(0.1)
        good = self.kept.save(audio)
        for bad in ("", "../" + good, good + ".dat", "ABCDEF", good + "\n", "a/b", "a\\b", None, 123):
            self.assertIsNone(self.kept.load(bad))
            self.kept.drop(bad)
        self.assertIsNotNone(self.kept.load(good))
        self.assertIsNone(self.kept.load("0" * 32))

        with open(self.kept._path(good), "wb") as f:
            f.write(b"not valid dpapi")
        self.assertIsNone(self.kept.load(good))

    def test_tidy_removes_unused_old_and_excess_files(self):
        audio = make_audio(0.1)
        now = time.time()

        unused = self.kept.save(audio)
        old = self.kept.save(audio)
        os.utime(self.kept._path(old), (now - MAX_AGE - 60, now - MAX_AGE - 60))

        recent = []
        for i in range(25):
            name = self.kept.save(audio)
            os.utime(self.kept._path(name), (now - 100 + i, now - 100 + i))
            recent.append(name)

        self.kept.tidy([old, *recent])

        self.assertIsNone(self.kept.load(unused))
        self.assertIsNone(self.kept.load(old))
        for dropped in recent[:5]:
            self.assertIsNone(self.kept.load(dropped))
        for kept_name in recent[5:]:
            self.assertIsNotNone(self.kept.load(kept_name))


class KeepSoundRulesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = _app.Store(self.temp.name)
        self.store["grammar"] = False
        self.store["guess_names"] = False
        self.store["screen_names"] = False
        self.store["paragraphs"] = False
        self.store["fit"] = False
        self.store["learn"] = False
        self.store["learn_voice"] = False
        self.store["say_enter"] = False

    def _run_last(self, engine, s, audio):
        c = make_controller(self.store, engine)
        with patch.object(_app.win, "target", return_value=(1, "notepad.exe", None)), \
                patch.object(_app.win, "type_text", return_value=True):
            c._last(s, audio)
        return c

    def test_keeps_whole_sound_over_120s_when_server_fell_back_to_laptop(self):
        chunk = make_audio(65.0)
        tail = make_audio(65.0)
        engine = SimpleNamespace(remote=SimpleNamespace(ready=None, failed=1.0), where="laptop", editor=None,
                                 transcribe=lambda a, *args, **k: ("hello world", "en"),
                                 silent=lambda a: False)
        s = {"mode": "en", "language": None, "texts": ["first"], "by": ["laptop"],
             "chunks": [chunk], "cancelled": False, "edit": None, "seconds": 130.0}
        self._run_last(engine, s, tail)

        self.assertEqual(len(self.store.history), 1)
        entry = self.store.history[0]
        self.assertEqual(entry["text"], "First hello world")
        self.assertFalse(entry.get("failed", False))
        self.assertIn("sound", entry)
        loaded = self.store.kept.load(entry["sound"])
        self.assertEqual(len(loaded), len(chunk) + len(tail))
        self.assertIn(entry["time"][:10], self.store["drive_waiting"])

    def test_only_laptop_mode_does_not_keep_for_case_a(self):
        engine = SimpleNamespace(remote=None, where="laptop", editor=None,
                                 transcribe=lambda a, *args, **k: ("hello", "en"),
                                 silent=lambda a: False)
        s = {"mode": "en", "language": None, "texts": [], "by": [],
             "chunks": [], "cancelled": False, "edit": None, "seconds": 1.0}
        self._run_last(engine, s, make_audio(1.0))

        self.assertEqual(len(self.store.history), 1)
        self.assertNotIn("sound", self.store.history[0])

    def test_only_laptop_mode_keeps_it_when_a_server_can_do_better(self):
        engine = SimpleNamespace(remote=None, where="laptop", editor=None, links=(object(), None),
                                 transcribe=lambda a, *args, **k: ("hello", "en"), silent=lambda a: False)
        s = {"mode": "en", "language": None, "texts": [], "by": [], "chunks": [], "cancelled": False, "edit": None, "seconds": 1.0}
        self._run_last(engine, s, make_audio(1.0))
        self.assertIsNotNone(self.store.kept.load(self.store.history[0]["sound"]))

    def test_exception_creates_failed_entry_without_drive_or_word_count(self):
        def boom(*a, **k):
            raise RuntimeError("server exploded")

        for has_server, expected in (
            (SimpleNamespace(ready=None, failed=1.0), "I kept the recording. Try again in Today"),
            (None, "I kept the recording. Try again in Today"),
        ):
            with self.subTest(has_server=has_server is not None):
                self.store.forget()
                self.store["drive_waiting"] = []
                engine = SimpleNamespace(remote=has_server, where="laptop", editor=None,
                                         transcribe=boom, silent=lambda a: False)
                s = {"mode": "en", "language": None, "texts": [], "by": [],
                     "chunks": [make_audio(1.0)], "cancelled": False, "edit": None, "seconds": 2.0}
                c = self._run_last(engine, s, make_audio(1.0))

                self.assertEqual(len(self.store.history), 1)
                entry = self.store.history[0]
                self.assertEqual(entry["text"], _app.FAILED)
                self.assertTrue(entry["failed"])
                self.assertIn("sound", entry)
                self.assertEqual(self.store["drive_waiting"], [])
                self.assertEqual(self.store.days(), {})
                self.assertNotIn(_app.FAILED, day_page(entry["time"][:10], self.store.history))
                c.show.assert_called_with(expected, 6)

    def test_empty_non_silent_creates_failed_entry_but_silent_does_not(self):
        engine = SimpleNamespace(remote=SimpleNamespace(ready=True, failed=0.0), where="server", editor=None,
                                 transcribe=lambda a, *args, **k: ("", "en"),
                                 silent=lambda a: False)
        s = {"mode": "en", "language": None, "texts": [], "by": [],
             "chunks": [], "cancelled": False, "edit": None, "seconds": 1.0}
        c = self._run_last(engine, s, make_audio(1.0))
        self.assertEqual(len(self.store.history), 1)
        self.assertTrue(self.store.history[0]["failed"])
        self.assertIn("sound", self.store.history[0])
        c.show.assert_called_with("I heard sound but no words. I kept the recording. Try again in Today", 6)

        self.store.forget()
        engine.silent = lambda a: True
        self._run_last(engine, dict(s, texts=[], by=[]), make_audio(1.0))
        self.assertEqual(self.store.history, [])

    def test_skips_when_keep_history_off_or_edit_or_cancelled_or_tap_or_short(self):
        engine = SimpleNamespace(remote=SimpleNamespace(ready=None, failed=1.0), where="laptop", editor=None,
                                 transcribe=lambda a, *args, **k: ("", "en"),
                                 silent=lambda a: False)
        base = {"mode": "en", "language": None, "texts": [], "by": [],
                "chunks": [], "cancelled": False, "edit": None, "seconds": 1.0}
        for flag in ({"cancelled": True}, {"tap": True}, {"short": True}, {"edit": ("old", 1)}):
            s = {**base, **flag}
            self._run_last(engine, s, make_audio(1.0))
            self.assertEqual(self.store.history, [], flag)

        self.store["keep_history"] = False
        self._run_last(engine, dict(base), make_audio(1.0))
        self.assertEqual(self.store.history, [])
        again_dir = os.path.join(self.temp.name, "again")
        self.assertFalse(os.path.isdir(again_dir) and os.listdir(again_dir))

    def test_ctrl_alt_z_skips_failed_entries(self):
        self.store.history[:] = [
            {"time": "2026-12-31 19:52", "text": _app.FAILED, "failed": True, "sound": "a" * 32},
            {"time": "2026-12-31 19:50", "text": "Good earlier text"},
        ]
        c = SimpleNamespace(store=self.store, session=None, worker=Mock(), _again=object())
        _app.Controller.handle(c, "again")
        c.worker.submit.assert_called_once_with(c._again, "Good earlier text")

    def test_store_rewrite_drop_and_forget_delete_sounds(self):
        audio = make_audio(0.2)
        s1 = self.store.kept.save(audio)
        s2 = self.store.kept.save(audio)
        s3 = self.store.kept.save(audio)
        e1 = {"time": "2026-12-31 19:52", "text": _app.FAILED, "failed": True, "sound": s1, "tries": 2}
        e2 = {"time": "2026-12-31 19:51", "text": "Draft", "sound": s2}
        e3 = {"time": "2026-12-31 19:50", "text": "Other", "sound": s3}
        self.store.history[:] = [e1, e2, e3]

        c = make_controller(self.store, SimpleNamespace(remote=object()))
        with patch.object(_app, "fixes", return_value=[("wrong", "right")]) as fixes_mock:
            _app.Controller.fix_entry(c, e1, "Fixed text")
            fixes_mock.assert_not_called()
        self.assertIsNone(self.store.kept.load(s1))
        self.assertNotIn("sound", e1)
        self.assertNotIn("failed", e1)
        self.assertNotIn("tries", e1)

        self.store.drop(e2, keep_sound=True)
        self.assertIsNotNone(self.store.kept.load(s2))
        self.store.drop(e3)
        self.assertIsNone(self.store.kept.load(s3))

        self.store.forget()
        self.assertIsNone(self.store.kept.load(s2))


class RetryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = _app.Store(self.temp.name)
        self.store["mode"] = "en"
        self.store["grammar"] = False
        self.store["guess_names"] = False
        self.store["screen_names"] = False
        self.store["paragraphs"] = False
        self.store["fit"] = False
        self.store["learn"] = False
        self.store["say_enter"] = False

    def _entry(self, text="rough draft", seconds=1.0, stamp="2026-12-31 19:52", **extra):
        name = self.store.kept.save(make_audio(seconds))
        entry = {"time": stamp, "text": text, "sound": name, **extra}
        self.store.history.insert(0, entry)
        self.store._write("history.json", self.store.history)
        return entry, name

    def _borrowing(self, got, where):
        """An engine that works on this PC only, until Try again borrows the server."""
        remote = SimpleNamespace(ready=True, failed=0.0, loading=False)
        e = SimpleNamespace(remote=None, editor=None, links=(remote, None), where="laptop", places=[])

        def borrow():
            e.remote = remote

        def only_here(on):
            e.remote = None if on else remote

        def transcribe(a, *args, **k):
            e.places.append(e.remote is remote)
            e.where = where
            return got, "en"
        e.borrow, e.only_here, e.transcribe = borrow, only_here, transcribe
        return e

    def test_only_try_again_uses_the_server(self):
        self.store["only_here"] = True
        entry, name = self._entry("rough draft")
        e = self._borrowing("better server text", "server")
        c = make_controller(self.store, e)
        with patch.object(_app.QGuiApplication, "clipboard") as clip, patch.object(_app.win, "type_text") as typed:
            c.retry_entry(entry, "en")
            clip.return_value.setText.assert_called_with("Better server text")
            typed.assert_not_called()
        self.assertEqual(entry["text"], "Better server text")
        self.assertNotIn("sound", entry)
        self.assertIsNone(self.store.kept.load(name))  # deleted from this PC
        self.assertEqual(e.places, [True])
        self.assertIsNone(e.remote)  # and given back
        self.assertFalse(c._again_busy)

    def test_big_model_here_needs_no_server(self):
        self.store["only_here"] = True
        entry, name = self._entry("rough draft")
        e = self._borrowing("big text", "big")
        e.strong = True
        c = make_controller(self.store, e)
        with patch.object(_app.QGuiApplication, "clipboard"):
            c.retry_entry(entry, "en")
        self.assertEqual(e.places, [False])
        self.assertEqual(entry["text"], "Big text")
        self.assertIsNone(self.store.kept.load(name))

    def test_server_away_keeps_the_recording(self):
        self.store["only_here"] = True
        entry, name = self._entry("rough draft")
        e = self._borrowing("laptop text", "laptop")
        c = make_controller(self.store, e)
        with patch.object(_app.QGuiApplication, "clipboard"):
            c.retry_entry(entry, "en")
        self.assertEqual(entry["sound"], name)
        self.assertIsNotNone(self.store.kept.load(name))
        self.assertIn("I kept the recording", c.show.call_args[0][0])
        self.assertIsNone(e.remote)

    def test_server_is_given_back_after_an_error(self):
        self.store["only_here"] = True
        entry, name = self._entry("rough draft")
        e = self._borrowing("", "server")
        e.transcribe = Mock(side_effect=RuntimeError("broken"))
        c = make_controller(self.store, e)
        with patch.object(_app, "log"):
            c.retry_entry(entry, "en")
        self.assertIsNone(e.remote)
        self.assertEqual((entry["text"], entry["sound"]), ("rough draft", name))
        self.assertFalse(c._again_busy)

    def test_nothing_is_sent_by_itself(self):
        self._entry("rough draft")
        self.assertFalse(hasattr(_app.Controller, "_try_again"))

    def test_manual_retry_entry_server_laptop_and_empty(self):
        entry, name = self._entry(_app.FAILED, failed=True)
        clip = Mock()

        # No server at all: replaces text, removes failed, copies, deletes sound
        engine = SimpleNamespace(remote=None, where="laptop", editor=None,
                                 transcribe=lambda a, mode, *args, **k: (f"{mode} laptop text", "hi"))
        c = make_controller(self.store, engine)
        with patch.object(_app.QGuiApplication, "clipboard", return_value=clip):
            c.retry_entry(entry, "hi")
        self.assertEqual(entry["text"], "Hi laptop text")
        self.assertNotIn("failed", entry)
        self.assertNotIn("sound", entry)
        self.assertIsNone(self.store.kept.load(name))
        clip.setText.assert_called_with("Hi laptop text")
        c.show.assert_called_with("Copied. Press Ctrl+V to insert it", 5)

        # Empty result: keeps text and sound, says why
        entry["sound"] = name = self.store.kept.save(make_audio(1.0))
        engine.transcribe = lambda a, *args, **k: ("", "en")
        c.show.reset_mock()
        with patch.object(_app.QGuiApplication, "clipboard", return_value=clip):
            c.retry_entry(entry, "en")
        self.assertEqual(entry["text"], "Hi laptop text")
        self.assertEqual(entry["sound"], name)
        self.assertIsNotNone(self.store.kept.load(name))
        c.show.assert_called_once()

        # Server result: replaces text, copies, deletes sound
        engine.remote = SimpleNamespace(ready=None, failed=1.0)
        engine.links, engine.borrow = (engine.remote, None), Mock()
        engine.where = "server"
        engine.transcribe = lambda a, *args, **k: ("clean server text", "en")
        with patch.object(_app.QGuiApplication, "clipboard", return_value=clip):
            c.retry_entry(entry, "en")
        self.assertEqual(entry["text"], "Clean server text")
        self.assertNotIn("sound", entry)
        self.assertIsNone(self.store.kept.load(name))
        clip.setText.assert_called_with("Clean server text")


class FakeView(QWidget):
    message = Signal(object)
    ready = Signal()
    failed = Signal(str)

    def __init__(self, folder, data, page="index.html", parent=None, more=None):
        super().__init__(parent)
        self.sent = []

    def send(self, data):
        self.sent.append(data)

    def moved(self):
        pass

    def close_engine(self):
        pass


class StubController(QObject):
    changed = Signal()
    finished = Signal(object, str, str)
    retried = Signal(str, str, str)
    history_changed = Signal()
    meeting_changed = Signal()
    meeting_now = Signal(str)
    opening = Signal(str)
    meetings_folder = os.path.join(tempfile.gettempdir(), "lekhani test meetings")
    answered = Signal(object, str)
    meetings_answered = Signal(str, str, list)
    meeting_rewritten = Signal(object, object, object)
    drive_changed = Signal(str)
    inputs_changed = Signal()
    newer = Signal()
    level = Signal(float)

    def __init__(self, store):
        super().__init__()
        self.store = store
        self.engine = SimpleNamespace(editor=False, remote=True, telegram=False, links=(True, False))
        self.phase = "idle"
        self.note = ""
        self.live_text = ""
        self.session = None
        self.meeting = None
        self.meeting_starting = False
        self.thinking = False
        self.recent = []
        self.drive = SimpleNamespace(connected=False, folder="")
        self.my_voice = SimpleNamespace(centre=None, heard=0)
        self.inputs = SimpleNamespace(names=[])
        self.keys = SimpleNamespace(taken={})
        self._can_retry = False
        self.retry = Mock()
        self.retry_entry = Mock()

    def can_retry(self):
        return self._can_retry

    def meetings(self):
        return []

    def speech_place(self):
        return "Your server"


class FaceAgainTests(unittest.TestCase):
    def setUp(self):
        self.qt = QApplication.instance() or QApplication(["test_again", "-platform", "offscreen"])
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = _app.Store(self.temp.name)
        self.store["guided"] = True
        self.c = StubController(self.store)
        self.old_view = Face.VIEW
        Face.VIEW = FakeView
        self.addCleanup(setattr, Face, "VIEW", self.old_view)
        self.enterContext(patch.object(_face.win, "starts_with_windows", return_value=False))
        self.face = Face(self.c, _app.MODES)
        self.addCleanup(self.face.shutdown)

    def show_face(self):
        self.face.show()
        self.face.view.ready.emit()
        self.qt.processEvents()

    def latest_history(self):
        out = []
        for msg in self.face.view.sent:
            if "state" in msg and "history" in msg["state"]:
                out = msg["state"]["history"]
        return out

    def test_history_flags_and_retry_routing_and_undo_keeps_sound(self):
        sound_name = self.store.kept.save(make_audio(0.2))
        newest = {"time": "2026-12-31 19:52", "text": "Newest"}
        older_sound = {"time": "2026-12-31 19:50", "text": _app.FAILED, "failed": True, "sound": sound_name}
        older_plain = {"time": "2026-12-31 19:40", "text": "Plain older"}
        self.store.history[:] = [newest, older_sound, older_plain]

        self.c._can_retry = False
        self.show_face()
        hist = self.latest_history()
        self.assertEqual([h["again"] for h in hist], [False, True, False])
        self.assertEqual([h["failed"] for h in hist], [False, True, False])
        self.assertEqual([h["sound"] for h in hist], [False, True, False])
        self.assertTrue(all(not re.search(r"[0-9a-f]{32}", str(h)) for h in hist))

        self.c._can_retry = True
        self.face._mark("history", "canRetry")
        self.face._flush_state()
        hist = self.latest_history()
        self.assertEqual([h["again"] for h in hist], [True, True, False])

        id_newest, id_sound, id_plain = (h["id"] for h in hist)
        self.face.view.message.emit({"do": "retry", "id": id_plain, "mode": "en"})
        self.c.retry.assert_not_called()
        self.c.retry_entry.assert_not_called()

        self.face.view.message.emit({"do": "retry", "id": id_newest, "mode": "en"})
        self.c.retry.assert_called_once_with("en")
        self.c.retry_entry.assert_not_called()

        self.face.view.message.emit({"do": "retry", "id": id_sound, "mode": "hi"})
        self.c.retry_entry.assert_called_once_with(older_sound, "hi")

        # Deleting in the page keeps the sound while undo is possible
        self.face.view.message.emit({"do": "deleteEntry", "id": id_sound})
        self.assertIn(sound_name, self.face.deleted_sounds())
        self.assertIsNotNone(self.store.kept.load(sound_name))
        self.store.kept.tidy(self.face.deleted_sounds())
        self.assertIsNotNone(self.store.kept.load(sound_name))

        self.face.view.message.emit({"do": "restoreEntry", "entry": hist[1]})
        self.assertIn(older_sound, self.store.history)
        self.assertNotIn(sound_name, self.face.deleted_sounds())
        self.assertEqual(self.store["drive_waiting"], [])


if __name__ == "__main__":
    unittest.main()
