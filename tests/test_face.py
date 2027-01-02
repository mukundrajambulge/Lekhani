import json
import os
import sys
import tempfile
import time
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QObject, QPoint, Signal
from PySide6.QtGui import QMoveEvent
from PySide6.QtWidgets import QApplication, QWidget

from boltype import app as _app
from boltype import face as _face
from boltype import win
from boltype.face import Face

_app.FOLDER = tempfile.mkdtemp()

PROTOCOL_STATE_KEYS = {
    "phase", "seconds", "mode", "modes", "canRetry", "update", "version", "place", "key", "recordingKey",
    "history", "keepHistory", "today", "meetings", "folders", "thinking", "meeting",
    "recordingMeeting", "meetingOptions", "notes", "noteTalking", "words", "styles",
    "styleChoices", "styleApps", "styleKinds", "styleApart", "rewrites", "numbers", "settings",
    "lists", "shortcuts", "fixedKeys", "privacy", "credits", "drive", "mic",
}


class FakeView(QWidget):
    message = Signal(object)
    ready = Signal()
    failed = Signal(str)

    def __init__(self, folder, data, page="index.html", parent=None, more=None):
        super().__init__(parent)
        self.folder, self.data, self.page = folder, data, page
        self.sent = []
        self.moved_calls = 0
        self.closed = False

    def send(self, data):
        self.sent.append(data)

    def moved(self):
        self.moved_calls += 1

    def close_engine(self):
        self.closed = True


class StubController(QObject):
    start_tidy = Mock()
    changed = Signal()
    finished = Signal(object, str, str)
    retried = Signal(str, str, str)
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
    lesson = Signal()
    said = Signal(str)

    def __init__(self, store):
        self.ear = None
        super().__init__()
        self.store = store
        self.engine = SimpleNamespace(editor=True, remote=True, telegram=True, links=(True, True))
        self.phase = "idle"
        self.note = ""
        self.language_note = ""
        self.live_text = ""
        self.levels = [0.0] * 14
        self.session = None
        self.meeting = None
        self.meeting_starting = False
        self.thinking = False
        self.recent = []
        self.drive = SimpleNamespace(connected=False, folder="")
        self.my_voice = SimpleNamespace(centre=None, heard=0)
        self.inputs = SimpleNamespace(names=["USB Mic", "Headset"], close=Mock())
        self.keys = SimpleNamespace(click=Mock(), reset=Mock(), set_key=Mock(), set_shortcuts=Mock(), capture=Mock(), capture_stop=Mock(), taken={}, rewrites=[0, 1, 2, 3])
        self.opener = SimpleNamespace(submit=Mock())
        self._meetings = []
        self.test_mic = None
        self._can_retry = False

        self.set_mode = Mock(side_effect=self._set_mode)
        self.set = Mock()
        self.retry_choices = Mock()
        self.retry = Mock()
        self.update_now = Mock()
        self.handle = Mock()
        self.fix_entry = Mock(side_effect=lambda entry, text: self.store.rewrite(entry, text))
        self.start_meeting = Mock()
        self.stop_meeting = Mock()
        self.save_meeting = Mock()
        self.delete_meeting = Mock(side_effect=self._delete_meeting)
        self.rewrite_meeting = Mock()
        self.think = Mock()
        self.ask_all_meetings = Mock()
        self.missed = Mock()
        self.telegram = Mock()
        self.to_drive = Mock()
        self.forget_voice = Mock(side_effect=self._forget_voice)
        self.only_here = Mock()
        self._open_ahead = Mock()
        self.test_microphone = Mock()
        self.clear_recording = Mock()
        self.quiet = SimpleNamespace(close=Mock())

    def _set_mode(self, mode):
        self.store["mode"] = mode
        self.changed.emit()

    def _delete_meeting(self, data):
        self._meetings = [d for d in self._meetings if d is not data]

    def _forget_voice(self):
        self.store["learn_voice"] = False
        self.my_voice.heard = 0
        self.my_voice.centre = None

    def can_retry(self):
        return self._can_retry

    def meetings(self):
        return self._meetings

    def speech_place(self):
        if self.store["only_here"] or not self.engine.remote:
            return "This laptop only"
        return "Your server"

    def hot(self, action):
        return win.shortcut(self.store, action)


def _sample_meeting(mid="2026-01-01_100000", title="Team sync", folder="Work"):
    return {
        "id": mid,
        "title": title,
        "started": "2026-01-01 10:00",
        "seconds": 300,
        "folder": folder,
        "summary": "We agreed on the plan.",
        "notes": "Bring slides.",
        "parts": [],
        "kind": "meeting",
        "lines": [
            {"at": 0, "who": "You", "text": "Hello everyone."},
            {"at": 15, "who": "Speaker 1", "text": "Hi, let us start."},
        ],
    }


class FaceTests(unittest.TestCase):
    def setUp(self):
        self.qt = QApplication.instance() or QApplication(["test_face", "-platform", "offscreen"])
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = _app.Store(self.temp.name)
        self.store["guided"] = True
        self.c = StubController(self.store)
        self.old_view = Face.VIEW
        Face.VIEW = FakeView
        self.addCleanup(setattr, Face, "VIEW", self.old_view)
        self.enterContext(patch.object(_face.win, "starts_with_windows", return_value=False))
        self.startup_mock = self.enterContext(patch.object(_face.win, "start_with_windows"))
        self.copy_mock = self.enterContext(patch.object(_face, "copy"))
        self.face = Face(self.c, _app.MODES)
        self.addCleanup(self.face.shutdown)

    def show_face(self):
        self.face.show()
        self.face.view.ready.emit()
        self.qt.processEvents()

    def send_action(self, payload):
        self.face.view.message.emit(payload)
        self.qt.processEvents()
        self.face._flush_state()

    def merged_state(self, view=None):
        out = {}
        for msg in (view or self.face.view).sent:
            if "state" in msg:
                out.update(msg["state"])
        return out

    def new_errors(self):
        path = os.path.join(_app.FOLDER, "errors.log")
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                before = f.read()
        else:
            before = ""
        return path, len(before)

    def read_new_errors(self, info):
        path, offset = info
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8") as f:
            return f.read()[offset:]

    def test_window_properties_and_data_folder(self):
        self.assertEqual(self.face.windowTitle(), "Lekhani")
        self.assertEqual(self.face.minimumWidth(), 760)
        self.assertEqual(self.face.minimumHeight(), 480)
        self.assertIsNone(self.face.view)
        self.assertIs(self.face.w, self.face)
        self.assertIs(self.face.store, self.store)
        self.assertIs(self.face.c, self.c)
        self.show_face()
        self.assertIsNotNone(self.face.view)
        self.assertEqual(self.face.view.data, os.path.join(self.temp.name, "view"))
        self.assertTrue(self.face.view.folder.endswith(os.path.join("boltype", "page")))

    def test_state_has_every_protocol_key(self):
        self.c._meetings = [_sample_meeting()]
        self.face._open_meeting_id = "2026-01-01_100000"
        self.store.history[:] = [{"time": "2026-01-01 12:30", "text": "Clean", "raw": "Raw"}]
        self.store.count("one two three four", 6.0)
        self.show_face()
        state = self.merged_state()
        self.assertEqual(set(state.keys()), PROTOCOL_STATE_KEYS)
        self.assertEqual(state["modes"], [
            {"id": "auto", "name": "Auto"},
            {"id": "mr", "name": "Marathi + English"},
            {"id": "hi", "name": "Hindi + English"},
            {"id": "en", "name": "English"},
        ])
        self.assertEqual(state["version"], str(win.VERSION))
        self.assertEqual(state["meeting"]["id"], "2026-01-01_100000")
        self.assertEqual(state["meeting"]["speakers"], ["You", "Speaker 1"])
        self.assertEqual(state["meeting"]["languages"], list(_face.meeting.LANGUAGES))
        self.assertEqual(len(state["rewrites"]), 4)
        self.assertEqual(len(state["numbers"]["days"]), 14)
        self.assertEqual(state["numbers"]["today"], 4)
        self.assertEqual(state["numbers"]["total"], 4)
        self.assertIn("startup", state["settings"])
        self.assertIn("hasServer", state["lists"])
        self.assertEqual(state["styleKinds"], [
            {"id": "email", "name": "Email"},
            {"id": "chat", "name": "Chat"},
            {"id": "work", "name": "Work"},
            {"id": "other", "name": "Everywhere else"},
        ])
        self.assertIn("noticed", state["words"])
        self.assertIn("learned", state["words"])
        self.assertTrue(state["history"][0]["exact"])
        self.assertEqual(state["history"][0]["day"], "2026-01-01")
        self.assertEqual(state["history"][0]["time"], "12:30")

    def test_nothing_sent_while_hidden_and_sent_on_show(self):
        self.assertFalse(self.face.isVisible())
        self.assertIsNone(self.face.view)
        self.c.phase = "recording"
        self.c.live_text = "hello"
        self.c.note = "Notice"
        self.c.changed.emit()
        self.c.level.emit(0.5)
        self.face._flush_state()
        self.assertIsNone(self.face.view)

        self.show_face()
        state = self.merged_state()
        self.assertEqual(state["phase"], "recording")
        self.assertTrue(any(msg == {"live": "hello"} for msg in self.face.view.sent))

        self.face.view.sent.clear()
        self.face.hide()
        self.c.store["mode"] = "hi"
        self.c.changed.emit()
        self.face._flush_state()
        self.assertEqual(self.face.view.sent, [])

        self.face.show()
        self.qt.processEvents()
        self.assertEqual(len(self.face.view.sent), 1)
        self.assertEqual(self.face.view.sent[0]["state"]["mode"], "hi")
        self.assertNotIn("credits", self.face.view.sent[0]["state"])

    def test_close_hides_and_release_recreates_view_with_full_state(self):
        self.show_face()
        first = self.face.view
        self.assertTrue(self.face.close())  # a refused close would also stop "Quit" and updates
        self.assertFalse(self.face.isVisible())
        self.assertTrue(self.face._release_timer.isActive())

        self.face._release_view()
        self.assertTrue(first.closed)
        self.assertIsNone(self.face.view)

        self.show_face()
        second = self.face.view
        self.assertIsNotNone(second)
        self.assertIsNot(second, first)
        self.assertEqual(set(self.merged_state(second).keys()), PROTOCOL_STATE_KEYS)

    def test_move_event_calls_view_moved(self):
        self.show_face()
        self.face.moveEvent(QMoveEvent(QPoint(10, 10), QPoint(0, 0)))
        self.assertGreaterEqual(self.face.view.moved_calls, 1)

    def test_unknown_actions_and_wrong_types_ignored_without_leaking_text(self):
        self.show_face()
        err = self.new_errors()
        self.send_action("not a dict")
        self.send_action({"do": "runShell", "cmd": "SECRET_PAYLOAD"})
        self.send_action({"do": "copy", "text": 123})
        self.send_action({"do": "mode", "id": "klingon"})
        self.send_action({"do": "keepHistory", "on": 1})
        self.send_action({"do": "missed", "minutes": True})
        self.send_action({"do": "saveWords", "kind": "names", "items": [1, 2]})
        self.send_action({"do": "saveRewrites", "items": [["only", "one"]]})
        logged = self.read_new_errors(err)
        self.assertIn("unknown action", logged)
        self.assertNotIn("SECRET_PAYLOAD", logged)
        self.assertNotIn("runShell", logged)
        self.copy_mock.assert_not_called()

    def test_set_refuses_unknown_names_and_bad_types(self):
        self.show_face()
        err = self.new_errors()
        self.send_action({"do": "set", "name": "SECRET_KEY", "value": "SECRET_VAL"})
        self.send_action({"do": "set", "name": "copy_to", "value": r"C:\Windows"})
        self.send_action({"do": "set", "name": "live", "value": 1})
        self.send_action({"do": "set", "name": "idle_minutes", "value": True})
        self.send_action({"do": "set", "name": "idle_minutes", "value": 99})
        self.send_action({"do": "set", "name": "auto_meeting", "value": "maybe"})
        self.send_action({"do": "set", "name": "theme", "value": "neon"})
        self.send_action({"do": "set", "name": "mic", "value": "Unknown Evil Mic"})
        logged = self.read_new_errors(err)
        self.assertIn("refused unknown setting", logged)
        self.assertNotIn("SECRET_KEY", logged)
        self.assertNotIn("SECRET_VAL", logged)
        self.assertEqual(self.store["copy_to"], "")
        self.assertEqual(self.store["idle_minutes"], 5)

        self.send_action({"do": "set", "name": "live", "value": False})
        self.send_action({"do": "set", "name": "idle_minutes", "value": 30})
        self.send_action({"do": "set", "name": "auto_meeting", "value": "ask"})
        self.send_action({"do": "set", "name": "theme", "value": "dark"})
        self.send_action({"do": "set", "name": "mic", "value": "USB Mic"})
        self.send_action({"do": "set", "name": "key", "value": "F8"})
        self.send_action({"do": "set", "name": "only_here", "value": True})
        self.send_action({"do": "set", "name": "my_name", "value": "  Sayali  "})
        self.send_action({"do": "set", "name": "mode", "value": "mr"})
        self.assertFalse(self.store["live"])
        self.assertEqual(self.store["idle_minutes"], 30)
        self.assertEqual(self.store["auto_meeting"], "ask")
        self.assertEqual(self.store["theme"], "dark")
        self.assertEqual(self.store["mic"], "USB Mic")
        self.assertEqual(self.store["key"], "F8")
        self.c.keys.set_key.assert_called_once_with(win.KEYS["F8"])
        self.c.only_here.assert_called_once_with(True)
        self.c.opener.submit.assert_called_once_with(self.c._open_ahead)
        self.assertEqual(self.store["my_name"], "Sayali")
        self.c.set_mode.assert_called_with("mr")

        self.send_action({"do": "set", "name": "key", "value": "Ctrl+Win"})
        self.assertEqual(self.store["key"], "Ctrl+Win")
        self.c.keys.set_key.assert_called_with(win.key_code("Ctrl+Win"))
        self.assertEqual(self.merged_state()["lists"]["keys"], [*win.KEYS, "Ctrl+Win"])

        self.send_action({"do": "set", "name": "key", "value": "F1"})
        self.assertEqual(self.store["key"], "Ctrl+Win")
        self.send_action({"do": "set", "name": "key", "value": "Ctrl+Alt"})
        self.assertEqual(self.store["key"], "Ctrl+Win")

    def test_record_key_actions(self):
        self.show_face()
        self.assertFalse(self.merged_state()["recordingKey"])
        self.assertEqual(self.merged_state()["lists"]["keys"], list(win.KEYS))

        self.send_action({"do": "recordKey"})
        self.assertTrue(self.merged_state()["recordingKey"])
        self.c.keys.capture.assert_called_once()
        done = self.c.keys.capture.call_args[0][0]

        # Calling recordKey again while already recording is a no-op
        self.send_action({"do": "recordKey"})
        self.assertEqual(self.c.keys.capture.call_count, 1)

        # Problem message from another thread is sent with bad=True
        self.face.view.sent.clear()
        done("", "Shift alone switches on Filter Keys in Windows. Try Right Ctrl or a function key.")
        self.qt.processEvents()
        self.face._flush_state()
        self.assertFalse(self.merged_state()["recordingKey"])
        self.assertIn({"tell": "Shift alone switches on Filter Keys in Windows. Try Right Ctrl or a function key.", "bad": True}, self.face.view.sent)

        # Esc (empty name and empty problem) ends recording quietly
        self.send_action({"do": "recordKey"})
        done = self.c.keys.capture.call_args[0][0]
        self.face.view.sent.clear()
        done("", "")
        self.qt.processEvents()
        self.face._flush_state()
        self.assertFalse(self.merged_state()["recordingKey"])
        self.assertFalse(any("tell" in m for m in self.face.view.sent))

        # Allowed pair stores key, updates key list and tells user
        self.send_action({"do": "recordKey"})
        done = self.c.keys.capture.call_args[0][0]
        self.face.view.sent.clear()
        done("Ctrl+Win", "")
        self.qt.processEvents()
        self.face._flush_state()
        self.assertFalse(self.merged_state()["recordingKey"])
        self.assertEqual(self.store["key"], "Ctrl+Win")
        self.c.keys.set_key.assert_called_with(win.key_code("Ctrl+Win"))
        self.assertEqual(self.merged_state()["lists"]["keys"], [*win.KEYS, "Ctrl+Win"])
        self.assertIn({"tell": "Your dictation key is now Ctrl+Win", "bad": False}, self.face.view.sent)

        # Mouse button adds the extra note
        self.send_action({"do": "recordKey"})
        done = self.c.keys.capture.call_args[0][0]
        self.face.view.sent.clear()
        done("Mouse button 4", "")
        self.qt.processEvents()
        self.face._flush_state()
        self.assertEqual(self.store["key"], "Mouse button 4")
        self.c.keys.set_key.assert_called_with(5)
        self.assertIn({"tell": "Your dictation key is now Mouse button 4. It also keeps its normal job, for example Back in a browser.", "bad": False}, self.face.view.sent)

        # recordKeyStop stops recording
        self.send_action({"do": "recordKey"})
        self.assertTrue(self.merged_state()["recordingKey"])
        self.send_action({"do": "recordKeyStop"})
        self.assertFalse(self.merged_state()["recordingKey"])
        self.c.keys.capture_stop.assert_called_once()

        # Hiding/closing the window stops recording
        self.c.keys.capture_stop.reset_mock()
        self.send_action({"do": "recordKey"})
        self.assertTrue(self.merged_state()["recordingKey"])
        self.face.close()
        self.qt.processEvents()
        self.c.keys.capture_stop.assert_called_once()
        self.assertFalse(self.face._recording_key)

    def test_history_ids_stable_and_not_saved_to_disk(self):
        first = {"time": "2026-01-01 10:00", "text": "First", "raw": "First raw"}
        second = {"time": "2026-01-01 09:00", "text": "Second"}
        self.store.history[:] = [first, second]
        self.store._write("history.json", self.store.history)
        self.show_face()
        hist = self.merged_state()["history"]
        id1, id2 = hist[0]["id"], hist[1]["id"]
        self.assertNotEqual(id1, id2)

        # Prepend a new entry and correct an existing one
        newest = {"time": "2026-01-01 11:00", "text": "Newest"}
        self.store.history.insert(0, newest)
        self.send_action({"do": "correctEntry", "id": id1, "text": "First fixed"})
        hist2 = self.merged_state()["history"]
        by_text = {h["text"]: h["id"] for h in hist2}
        self.assertEqual(by_text["First fixed"], id1)
        self.assertEqual(by_text["Second"], id2)
        self.assertNotIn(by_text["Newest"], (id1, id2))

        # Copy exact words, delete, and restore keeping the same id and raw text
        self.send_action({"do": "copyExact", "id": id1})
        self.copy_mock.assert_called_once_with("First raw")
        entry_snapshot = next(h for h in hist2 if h["id"] == id1)
        self.send_action({"do": "deleteEntry", "id": id1})
        self.assertNotIn(id1, [h["id"] for h in self.merged_state()["history"]])
        self.send_action({"do": "restoreEntry", "entry": entry_snapshot})
        hist3 = self.merged_state()["history"]
        restored = next(h for h in hist3 if h["id"] == id1)
        self.assertTrue(restored["exact"])
        self.assertEqual(restored["text"], "First fixed")

        # Verify history.json never contains "id"
        with open(os.path.join(self.temp.name, "history.json"), encoding="utf-8") as f:
            saved = json.load(f)
        self.assertTrue(all("id" not in item for item in saved))

    def test_dictation_history_and_app_actions(self):
        self.show_face()
        self.send_action({"do": "speak"})
        self.c.keys.click.assert_called_once()
        self.send_action({"do": "cancel"})
        self.c.keys.reset.assert_called_once()
        self.c.handle.assert_called_once_with("discard")
        self.send_action({"do": "copy", "text": "hello"})
        self.copy_mock.assert_called_with("hello")
        self.send_action({"do": "mode", "id": "hi"})
        self.c.set_mode.assert_called_with("hi")
        self.c._can_retry = True
        self.send_action({"do": "retry", "id": "1", "mode": "en"})
        self.c.retry.assert_called_once_with("en")
        self.send_action({"do": "update"})
        self.c.update_now.assert_called_once()
        with patch.object(_face, "Guide") as guide_cls:
            self.send_action({"do": "guide"})
            guide_cls.assert_called_once_with(self.face)
            guide_cls.return_value.show.assert_called_once()
        self.send_action({"do": "toNotes", "text": "Saved note"})
        self.assertEqual(self.store.notes()[0]["text"], "Saved note")
        self.store.history[:] = [{"time": "2026-01-01 10:00", "text": "Gone"}]
        self.send_action({"do": "forgetHistory"})
        self.assertEqual(self.store.history, [])
        self.store.history[:] = [{"time": "2026-01-01 10:00", "text": "Also gone"}]
        self.send_action({"do": "keepHistory", "on": False})
        self.assertFalse(self.store["keep_history"])
        self.assertEqual(self.store.history, [])

    def test_meeting_actions_and_running_edge_cases(self):
        d = _sample_meeting()
        self.c._meetings = [d]
        self.show_face()

        self.send_action({"do": "meetingStart"})
        self.c.start_meeting.assert_called_once()

        self.send_action({"do": "openMeeting", "id": d["id"]})
        self.assertEqual(self.merged_state()["meeting"]["id"], d["id"])

        self.send_action({"do": "saveMeeting", "id": d["id"], "title": "Renamed", "summary": "New sum", "notes": "New note"})
        self.assertEqual((d["title"], d["summary"], d["notes"]), ("Renamed", "New sum", "New note"))
        self.c.save_meeting.assert_called_with(d)

        self.send_action({"do": "renameSpeaker", "id": d["id"], "old": "Speaker 1", "new": "Rahul"})
        self.assertEqual(d["lines"][1]["who"], "Rahul")

        self.send_action({"do": "meetingFolder", "id": d["id"], "name": "work"})
        self.assertEqual(d["folder"], "Work")

        self.send_action({"do": "meetingAgain", "id": d["id"], "language": "Hindi"})
        self.c.rewrite_meeting.assert_called_once_with(d, "Hindi", "meeting")

        self.send_action({"do": "ask", "id": d["id"], "question": "What was decided?"})
        self.c.think.assert_called_once_with(d, "What was decided?")

        self.send_action({"do": "askAll", "question": "Slides?", "folder": "Work"})
        self.c.ask_all_meetings.assert_called_once_with("Slides?", "Work")

        self.send_action({"do": "meetingCopy", "id": d["id"]})
        self.copy_mock.assert_called()

        self.send_action({"do": "meetingTelegram", "id": d["id"]})
        self.c.telegram.assert_called_once_with(d)

        with patch.object(_face, "DriveSetup") as drive_cls:
            self.send_action({"do": "meetingDrive", "id": d["id"]})
            drive_cls.assert_called_once_with(self.face)
            self.send_action({"do": "driveSetup"})
            self.assertEqual(drive_cls.call_count, 2)

        self.c.drive.connected = True
        self.send_action({"do": "meetingDrive", "id": d["id"]})
        self.c.to_drive.assert_called_once_with(d)

        export_path = os.path.join(self.temp.name, "out.md")
        with patch.object(_face.QFileDialog, "getSaveFileName", return_value=(export_path, "")):
            self.send_action({"do": "meetingExport", "id": d["id"]})
        self.assertTrue(os.path.exists(export_path))

        self.send_action({"do": "searchMeetings", "text": "nomatch", "folder": ""})
        self.assertEqual(self.merged_state()["meetings"], [])
        self.send_action({"do": "searchMeetings", "text": "", "folder": ""})
        self.assertEqual(len(self.merged_state()["meetings"]), 1)

        with patch.object(_face.QFileDialog, "getExistingDirectory", return_value=self.temp.name):
            self.send_action({"do": "chooseFolder"})
        self.assertEqual(self.store["copy_to"], self.temp.name)
        self.send_action({"do": "noFolder"})
        self.assertEqual(self.store["copy_to"], "")

        self.store["learn_voice"] = True
        self.c.my_voice.heard = 3
        self.send_action({"do": "forgetVoice"})
        self.c.forget_voice.assert_called_once()

        # In-progress meeting cannot be deleted, rewritten or asked, but supports missed & stop
        self.c.meeting = SimpleNamespace(data=d, state="listening", began=time.time() - 5, loop=True, problem="", recorder=SimpleNamespace(name="Headset", stream=object()))
        self.c.meeting_changed.emit()
        self.face._flush_state()
        mics = self.merged_state()["lists"]["mics"]
        self.assertTrue(any(m["name"] == "Headset (in use)" for m in mics))
        self.c.rewrite_meeting.reset_mock()
        self.c.think.reset_mock()
        self.send_action({"do": "deleteMeeting", "id": d["id"]})
        self.assertIn(d, self.c._meetings)
        self.send_action({"do": "meetingAgain", "id": d["id"], "language": ""})
        self.c.rewrite_meeting.assert_not_called()
        self.send_action({"do": "ask", "id": d["id"], "question": "When?"})
        self.c.think.assert_not_called()
        self.send_action({"do": "missed", "minutes": 5})
        self.c.missed.assert_called_once_with(5)
        self.send_action({"do": "meetingStop"})
        self.c.stop_meeting.assert_called_once()

        # Finished meeting without editor blocks summary/ask; delete succeeds
        self.c.meeting.state = "done"
        self.c.engine.editor = False
        self.send_action({"do": "meetingAgain", "id": d["id"], "language": ""})
        self.c.rewrite_meeting.assert_not_called()
        self.send_action({"do": "ask", "id": d["id"], "question": "When?"})
        self.c.think.assert_not_called()
        self.send_action({"do": "deleteMeeting", "id": d["id"]})
        self.assertEqual(self.c._meetings, [])
        self.assertIsNone(self.merged_state()["meeting"])

    def test_open_meeting_empty_clears(self):
        d = _sample_meeting()
        self.c._meetings = [d]
        self.show_face()
        self.send_action({"do": "openMeeting", "id": d["id"]})
        self.assertIsNotNone(self.merged_state()["meeting"])
        self.send_action({"do": "openMeeting", "id": ""})
        self.assertIsNone(self.merged_state()["meeting"])

    def test_note_actions(self):
        self.show_face()
        self.send_action({"do": "newNote", "text": "Title\nBody"})
        notes = self.merged_state()["notes"]
        self.assertEqual(len(notes), 1)
        nid = notes[0]["id"]
        self.send_action({"do": "saveNote", "id": nid, "text": "Updated\nBody"})
        self.assertEqual(self.merged_state()["notes"][0]["text"], "Updated\nBody")
        self.send_action({"do": "noteTalk", "id": nid})
        self.c.keys.click.assert_called()
        self.assertTrue(self.merged_state()["noteTalking"])
        self.send_action({"do": "deleteNote", "id": nid})
        self.assertEqual(self.merged_state()["notes"], [])
        self.send_action({"do": "restoreNote", "note": {"id": nid, "text": "Updated\nBody"}})
        self.assertEqual(self.merged_state()["notes"][0]["id"], nid)

    def test_words_style_rewrites_shortcuts_and_startup(self):
        self.show_face()
        self.send_action({"do": "saveWords", "kind": "names", "items": ["Sayali", "sayali", "Pune"]})
        self.assertEqual(self.store["dictionary"], ["Sayali", "Pune"])
        self.send_action({"do": "saveWords", "kind": "corrections", "items": [["say lee", "Sayali"], ["", "x"]]})
        self.assertEqual(self.store["corrections"], [["say lee", "Sayali"]])
        self.send_action({"do": "saveWords", "kind": "snippets", "items": [["addr", "Pune"]]})
        self.assertEqual(self.store["snippets"], [["addr", "Pune"]])
        self.send_action({"do": "saveWords", "kind": "apart", "items": [["yaani", ""], ["um", ""]]})
        self.assertEqual(self.store["leave_out"], ["yaani", "um"])

        # Learned and noticed words
        self.store["noticed"] = [["say lee", "Sayali", 2]] + [[f"h{i}", f"w{i}", 1] for i in range(15)]
        self.store["learned"] = [[f"lh{i}", f"lw{i}"] for i in range(35)]
        self.c.lesson.emit()
        self.face._flush_state()
        words = self.merged_state()["words"]
        self.assertEqual(len(words["noticed"]), 12)
        self.assertEqual(len(words["learned"]), 30)
        self.send_action({"do": "acceptWord", "pair": ["say lee", "Sayali"]})
        self.assertIn(["say lee", "Sayali"], self.store["learned"])
        self.assertIn(["say lee", "Sayali"], self.store["corrections"])
        self.assertFalse(any(x[:2] == ["say lee", "Sayali"] for x in self.store["noticed"]))
        self.send_action({"do": "unlearnWord", "pair": ["say lee", "Sayali"]})
        self.assertNotIn(["say lee", "Sayali"], self.store["learned"])
        self.assertNotIn(["say lee", "Sayali"], self.store["corrections"])
        self.assertIn(["say lee", "Sayali"], self.store["ignored"])
        # Rejecting a noticed word removes it and ignores it
        self.send_action({"do": "unlearnWord", "pair": ["h0", "w0"]})
        self.assertFalse(any(x[:2] == ["h0", "w0"] for x in self.store["noticed"]))
        self.assertIn(["h0", "w0"], self.store["ignored"])
        # Invalid pair is ignored
        self.send_action({"do": "acceptWord", "pair": ["only"]})
        self.send_action({"do": "unlearnWord", "pair": [1, 2]})

        self.send_action({"do": "saveStyle", "app": "email", "id": "small"})
        self.assertEqual(self.store["styles"]["email"], "small")
        self.send_action({"do": "saveStyleApart", "items": [["code.exe", "work"]]})
        self.assertEqual(self.store["apps"], {"code.exe": "work"})
        rewrites = [["A", "1"], ["B", "2"], ["C", "3"], ["", "4"]]
        self.send_action({"do": "saveRewrites", "items": rewrites})
        self.assertEqual(self.store["rewrites"], [["A", "1"], ["B", "2"], ["C", "3"], ["Rewrite", "4"]])

        self.send_action({"do": "startup", "on": True})
        self.startup_mock.assert_called_once_with(True)

        # Shortcuts validation
        self.send_action({"do": "setShortcut", "action": "meeting", "keys": "Ctrl+M"})
        self.assertNotEqual(win.shortcut(self.store, "meeting"), "Ctrl+M")
        self.send_action({"do": "setShortcut", "action": "meeting", "keys": "Ctrl+Alt+Z"})
        self.assertNotEqual(win.shortcut(self.store, "meeting"), "Ctrl+Alt+Z")
        self.send_action({"do": "setShortcut", "action": "meeting", "keys": "Ctrl+Alt+M"})
        self.assertEqual(win.shortcut(self.store, "meeting"), "Ctrl+Alt+M")
        self.send_action({"do": "resetShortcut", "action": "meeting"})
        self.assertEqual(win.shortcut(self.store, "meeting"), win.SHORTCUTS["meeting"])

    def test_mic_test_and_backup_actions(self):
        self.show_face()
        self.c.session = {"started": time.time()}
        self.send_action({"do": "micTest"})
        self.assertEqual(self.merged_state()["mic"]["text"], "Finish your dictation first.")

        self.c.session = None
        self.send_action({"do": "micTest"})
        self.assertTrue(self.merged_state()["mic"]["testing"])
        self.c.opener.submit.assert_called()
        rec = SimpleNamespace(name="USB Mic", stream=object(), take=lambda all=False: np.zeros(1600, np.float32))
        self.face._test_started.emit(rec)
        self.qt.processEvents()
        self.face._flush_state()
        self.assertIn("Say something", self.merged_state()["mic"]["text"])
        self.face._test_stopped.emit(-30.0)
        self.qt.processEvents()
        self.face._flush_state()
        self.assertEqual(self.merged_state()["mic"], {"testing": False, "text": "Good. I hear you well."})

        backup_path = os.path.join(self.temp.name, "backup.json")
        with patch.object(_face.QFileDialog, "getSaveFileName", return_value=(backup_path, "")), \
                patch.object(_face, "prompt") as prompt_mock:
            self.send_action({"do": "backupSave"})
            deadline = time.time() + 5
            while self.face._backup_busy and time.time() < deadline:
                self.qt.processEvents()
                time.sleep(0.01)
            self.assertTrue(os.path.exists(backup_path))
            self.store["my_name"] = "Changed"
            with patch.object(_face.QFileDialog, "getOpenFileName", return_value=(backup_path, "")):
                self.send_action({"do": "backupLoad"})
                deadline = time.time() + 5
                while self.face._backup_busy and time.time() < deadline:
                    self.qt.processEvents()
                    time.sleep(0.01)
            self.assertEqual(self.store["my_name"], "")
            prompt_mock.assert_called()

    def test_go_maps_old_and_new_names_and_signals(self):
        self.show_face()
        mapping = {
            "Home": "home", "Meetings": "meetings", "Notes": "notes",
            "Dictionary": "words", "Snippets": "words", "Style": "style",
            "AI writing": "style", "Insights": "insights", "Settings": "settings",
        }
        for old, new in mapping.items():
            self.face.view.sent.clear()
            self.face.go(old)
            self.assertEqual(self.face.view.sent[-1], {"go": new})
        self.face.view.sent.clear()
        self.face.go("Settings", "Speaking")
        self.assertEqual(self.face.view.sent[-1], {"go": "settings", "id": "Speaking"})

        self.face.view.sent.clear()
        self.c.answered.emit({"id": "m1"}, "Yes")
        self.assertIn({"answer": "Yes", "passages": "", "sources": [], "about": "m1"}, self.face.view.sent)
        self.c.meetings_answered.emit("Found", "p1", [("m1", "Sync", "2026-01-01")])
        self.assertIn({"answer": "Found", "passages": "p1", "sources": [{"id": "m1", "title": "Sync", "date": "2026-01-01"}], "about": ""}, self.face.view.sent)
        self.c.newer.emit()
        self.face._flush_state()
        self.assertEqual(self.merged_state()["update"], True)

    def test_view_crash_after_ready_recovers_three_times_then_falls_back(self):
        self.show_face()
        fallback = Mock()
        self.face.failed_before_ready.connect(fallback)
        views = [self.face.view]
        for _ in range(3):
            old = self.face.view
            old.failed.emit("renderer crashed")
            self.qt.processEvents()
            self.assertTrue(old.closed)
            self.assertIsNotNone(self.face.view)
            self.assertIsNot(self.face.view, old)
            self.assertEqual(set(self.merged_state().keys()), PROTOCOL_STATE_KEYS)
            views.append(self.face.view)
            fallback.assert_not_called()
        # 4th crash within 10 minutes emits failed_before_ready
        self.face.view.failed.emit("renderer crashed again")
        self.qt.processEvents()
        fallback.assert_called_once_with("renderer crashed again")

        # When hidden, crash releases view without creating a new one until next show
        self.face._crash_times.clear()
        self.face.hide()
        old = self.face.view
        old.failed.emit("crashed while hidden")
        self.qt.processEvents()
        self.assertTrue(old.closed)
        self.assertIsNone(self.face.view)
        self.show_face()
        self.assertIsNotNone(self.face.view)
        self.assertEqual(set(self.merged_state().keys()), PROTOCOL_STATE_KEYS)

    def test_action_exception_logs_without_text_and_tells_user(self):
        self.show_face()
        err = self.new_errors()
        self.face.view.sent.clear()
        self.c.fix_entry.side_effect = RuntimeError("SECRET_EXCEPTION_TEXT")
        self.store.history[:] = [{"time": "2026-01-01 10:00", "text": "Hello"}]
        self.face._mark("history")
        self.face._flush_state()
        entry_id = self.merged_state()["history"][0]["id"]
        self.face.view.sent.clear()
        self.send_action({"do": "correctEntry", "id": entry_id, "text": "SECRET_USER_TEXT"})
        logged = self.read_new_errors(err)
        self.assertIn("correctEntry failed", logged)
        self.assertNotIn("SECRET_EXCEPTION_TEXT", logged)
        self.assertNotIn("SECRET_USER_TEXT", logged)
        self.assertIn({"tell": "That didn't work. Please try again.", "bad": True}, self.face.view.sent)

    def test_guide_and_drive_setup_adapter(self):
        self.face.mode.setCurrentIndex(self.face.mode.findData("hi"))
        self.assertEqual(self.store["mode"], "hi")
        self.face.toggle_meeting()
        self.c.start_meeting.assert_called_once()
        self.c.meeting = SimpleNamespace(state="listening", data=_sample_meeting())
        self.face.toggle_meeting()
        self.c.stop_meeting.assert_called_once()

    def test_app_selects_face_and_falls_back_to_window(self):
        fake_window = Mock()
        fake_window.system_look_changed = Mock()
        with patch.object(_app.webview, "engine", return_value="fake.dll"), \
                patch.object(_app, "Controller", return_value=self.c), \
                patch.object(_app, "Window", return_value=fake_window) as win_cls, \
                patch.object(_app, "Pill", return_value=Mock(preferences=Mock())), \
                patch.object(_app, "QSystemTrayIcon", return_value=Mock()):
            a = _app.App(self.store, engine=Mock())
            try:
                self.assertIsInstance(a.settings, Face)
                self.assertIsNone(a.settings.view)
                win_cls.assert_not_called()
                a.settings.show()
                self.qt.processEvents()
                self.assertIsNotNone(a.settings.view)
                a.settings.view.failed.emit("boom")
                self.qt.processEvents()
                win_cls.assert_called_once()
                self.assertIs(a.settings, fake_window)
                fake_window.showNormal.assert_called_once()
            finally:
                if isinstance(a.settings, Face):
                    a.settings.shutdown()

        # No engine uses Window directly
        with patch.object(_app.webview, "engine", return_value=None), \
                patch.object(_app, "Controller", return_value=self.c), \
                patch.object(_app, "Window", return_value=fake_window) as win_cls, \
                patch.object(_app, "Pill", return_value=Mock(preferences=Mock())), \
                patch.object(_app, "QSystemTrayIcon", return_value=Mock()):
            a = _app.App(self.store, engine=Mock())
            win_cls.assert_called_once()
            self.assertIs(a.settings, fake_window)

        # old_window=True uses Window directly
        self.store["old_window"] = True
        with patch.object(_app.webview, "engine", return_value="fake.dll"), \
                patch.object(_app, "Controller", return_value=self.c), \
                patch.object(_app, "Window", return_value=fake_window) as win_cls, \
                patch.object(_app, "Pill", return_value=Mock(preferences=Mock())), \
                patch.object(_app, "QSystemTrayIcon", return_value=Mock()):
            a = _app.App(self.store, engine=Mock())
            win_cls.assert_called_once()
            self.assertIs(a.settings, fake_window)


class DeadEngine(unittest.TestCase):
    def test_a_dead_engine_is_reported_once_and_raises_nothing(self):
        from PySide6.QtWidgets import QApplication
        from boltype import webview
        qt = QApplication.instance() or QApplication([])
        with patch.object(webview, "engine", return_value=None), patch.object(webview.View, "log"):
            view = webview.View("folder", "data")
            told = []
            view.failed.connect(told.append)
            view._start = lambda: None
            qt.processEvents()
            told.clear()
            view.waiting, view.controller, view.web = None, object(), object()
            with patch.object(webview, "_call", side_effect=OSError("dead")):
                view.fit()
                view.moved()
                view.send({"state": {}})
                view.close_engine()
            qt.processEvents()
            self.assertEqual(told, ["dead"])
            view.deleteLater()

if __name__ == "__main__":
    unittest.main()
