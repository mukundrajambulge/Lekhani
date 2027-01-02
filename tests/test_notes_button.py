import os
import threading
import time
import types
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import numpy as np
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, Qt, Signal
from PySide6.QtGui import QEnterEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu

from boltype import app as A
from boltype import meeting as M

S = 16000


class C(QObject):
    changed, meeting_changed, meeting_now = Signal(), Signal(), Signal(str)

    def __init__(self):
        super().__init__()
        self.phase, self.note, self.language_note, self.live_text, self.levels = "idle", "", "", "", [0.0] * 14
        self.store = {"show_pill": True, "pill_at": None, "key": "Right Ctrl"}
        self.meeting, self.meeting_starting, self.toggled = None, False, 0
        self.spoke = []
        self.keys = types.SimpleNamespace(click=lambda: self.spoke.append(1))

    taking_notes = A.Controller.taking_notes

    def toggle_meeting(self):
        self.toggled += 1


def click(w, name="notes"):
    at = w.boxes()[name].center()
    for kind, held in ((QEvent.MouseButtonPress, Qt.LeftButton), (QEvent.MouseButtonRelease, Qt.NoButton)):
        QApplication.sendEvent(w, QMouseEvent(kind, at, w.mapToGlobal(at), Qt.LeftButton, held, Qt.NoModifier))


class Button(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.c = C(); self.pill = A.Pill(self.c, QMenu()); self.b = self.pill.notes

    def tearDown(self):
        self.b.hide(); self.pill.hide()

    def enter(self, w):
        QApplication.sendEvent(w, QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))

    def test_start_and_stop(self):
        self.assertFalse(self.b.isVisible())
        self.enter(self.pill)
        self.assertTrue(self.b.isVisible()); self.assertEqual(self.b.label(), "Start note taker")
        self.assertTrue(self.b.geometry().intersects(self.pill.geometry()))  # no gap in which both lose the mouse
        click(self.b)
        self.assertEqual(self.c.toggled, 1); self.assertFalse(self.b.isVisible())
        self.c.meeting = types.SimpleNamespace(state="listening", began=time.time() - 125)
        self.enter(self.pill)
        self.assertEqual(self.b.label(), "Stop notes  2:05")
        self.b.grab()
        click(self.b); self.assertEqual(self.c.toggled, 2)

    def test_microphone_button(self):
        self.enter(self.pill); click(self.b, "speak")
        self.assertEqual((self.c.spoke, self.c.toggled), ([1], 0)); self.assertFalse(self.b.isVisible())

    def test_goes_away(self):
        self.enter(self.pill); QApplication.sendEvent(self.pill, QEvent(QEvent.Leave)); self.enter(self.b); self.b._leave()
        self.assertTrue(self.b.isVisible())  # the mouse moved from the pill to the button
        QApplication.sendEvent(self.b, QEvent(QEvent.Leave)); self.b._leave(); self.assertFalse(self.b.isVisible())
        self.enter(self.pill); self.c.phase = "recording"; self.c.changed.emit(); self.assertFalse(self.b.isVisible())

    def test_no_second_start(self):
        self.c.meeting_starting = True; self.enter(self.pill); click(self.b); self.assertEqual(self.c.toggled, 0)

    def test_top_of_the_screen(self):
        self.c.store["pill_at"] = [300, 0]; self.pill.refresh(); self.enter(self.pill)
        self.assertGreater(self.b.geometry().center().y(), self.pill.geometry().center().y())


class Waiting(unittest.TestCase):
    def wait(self, phase="idle", queue=0, **s):
        s = {"started": time.time(), **s} if s else None
        x = types.SimpleNamespace(session=s, phase=phase, worker=types.SimpleNamespace(_work_queue=types.SimpleNamespace(qsize=lambda: queue)))
        return A.Controller._notes_wait(x)

    def test_when_the_notes_wait(self):
        long = time.time() - 60
        self.assertFalse(self.wait())
        self.assertTrue(self.wait("recording", age=1))
        self.assertFalse(self.wait("recording", started=long))  # a long dictation no longer stops the notes
        self.assertTrue(self.wait("recording", 2, started=long))
        self.assertTrue(self.wait("recording", started=long, command=True))
        self.assertTrue(self.wait("working", started=long))

    def test_commands_stay_out(self):
        m = M.Meeting.__new__(M.Meeting); m.began = 1000.0; m.commands = [[1010.0, 1012.0], [1030.0, None]]
        x = m._without_commands(np.ones(40 * S, np.float32), 0)
        quiet = np.flatnonzero(x == 0) / S
        self.assertAlmostEqual(quiet[0], 9.7, 2); self.assertEqual(x[int(12.4 * S)], 1); self.assertEqual(x[int(29.6 * S)], 1); self.assertEqual(x[-1], 0)
        y = m._without_commands(np.ones(5 * S, np.float32), 11 * S)
        self.assertEqual(y[0], 0); self.assertEqual(y[-1], 1)
        self.assertEqual(m._without_commands(np.ones(S, np.float32), 20 * S).min(), 1)

    def test_clock_and_limit_while_writing(self):
        m = M.Meeting.__new__(M.Meeting); m.closed, m.recorder, m.data, m.ending = False, types.SimpleNamespace(lock=threading.Lock(), parts=[], lost=lambda: False), {"seconds": 0}, threading.Event()
        m.reopened = time.time(); m.began = time.time() - 90; m._listen()
        self.assertEqual(m.data["seconds"], 90); self.assertFalse(m.ending.is_set())
        m.spoke = 0.0; m.began = time.time() - 3 * 3600; m._listen(); self.assertFalse(m.ending.is_set())  # hours of silence are fine
        m.began = time.time() - M.LONGEST - 5; m._listen(); self.assertTrue(m.ending.is_set())


if __name__ == "__main__":
    unittest.main()
