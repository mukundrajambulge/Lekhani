import os
import tempfile
import threading
import time
import unittest

import numpy as np

from boltype.hearing import Mix, Now, _head, _small

S = 16000


def plain(b):
    """The other way round, by the book (ITU-T G.711)."""
    u = (~np.frombuffer(b, np.uint8)).astype(np.int32) & 255
    size = ((((u & 15) << 3) + 132) << ((u >> 4) & 7)) - 132
    return np.where(u & 128, -size, size) / 32768


def tone(seconds, size=.3):
    return (np.sin(np.arange(int(seconds * S)) * .2) * size).astype(np.float32)


class Ear:
    usable = True

    def __init__(self, text="some words"):
        self.text, self.keys, self.answer = text.split(), [], threading.Event(); self.answer.set()

    def hear(self, wav, key, mode, marathi):
        if key in self.keys[-1:] and len(wav) == self.n:
            return None
        self.keys.append(key); self.n = len(wav)
        return self.text[:max(1, len(wav) // S)], [], "en"


class Sound(unittest.TestCase):
    def setUp(self):
        self.path = os.path.join(tempfile.mkdtemp(), "sound", "a.wav")

    def read(self):
        with open(self.path, "rb") as f:
            raw = f.read()
        n = int.from_bytes(raw[54:58], "little")
        self.assertEqual(raw[:58], _head(n)); self.assertEqual(int.from_bytes(raw[4:8], "little") + 8, len(raw))
        return plain(raw[58:58 + n])

    def test_small_form(self):
        x = np.array([0, .5, -.5, .01, -.01, 1, -1, .3], np.float32)
        back = plain(_small(x).tobytes())
        self.assertLess(np.abs(back - x).max(), .03); self.assertLess(abs(back[3] - .01), .0006)

    def test_both_sides(self):
        m = Mix(self.path, ("You", "Others")); a, b = tone(6), np.zeros(6 * S, np.float32); b[3 * S:] = .2
        for i in range(0, 6 * S, 4000):
            m.add("You", a[i:i + 4000]); m.add("Others", b[i:i + 4000])
        m.close(); got = self.read()
        self.assertEqual(len(got), 6 * S); self.assertLess(np.abs(got - (a + b)).max(), .03)
        self.assertEqual((m.side(0, 3 * S), m.side(3 * S, 6 * S)), ("You", "Others"))

    def test_one_side_stops(self):
        m = Mix(self.path, ("You", "Others")); m.add("Others", tone(1)); m.add("You", tone(10)); m.add("Others", tone(3))  # late: most of it is over
        m.close(); self.assertEqual(len(self.read()), 10 * S)

    def test_end_of_the_call_and_power_cut(self):
        m = Mix(self.path); m.add("You", tone(5)); m.add("You", tone(6))
        self.assertGreaterEqual(len(self.read()), 5 * S)  # playable although it was never closed
        m.close(7 * S + 1); self.assertEqual(len(self.read()), 7 * S + 1)
        m.add("You", tone(1)); self.assertEqual(len(self.read()), 7 * S + 1)

    def test_disk_full(self):
        m = Mix(os.path.join(__file__, "x", "a.wav")); m.add("You", tone(1)); m.add("You", tone(1)); m.close()
        self.assertIsInstance(m.problem, OSError); self.assertEqual(len(m.take()[0]), 2 * S)


class Live(unittest.TestCase):
    def make(self, busy=lambda: False, ear=None):
        self.mix = Mix(); return Now(self.mix, ear or Ear("one two three four five six seven"), "auto", False, busy)

    def test_words_then_the_accurate_text(self):
        n = self.make(); self.mix.add("You", tone(2)); self.assertTrue(n.step()); self.assertEqual(n.text, "one two")
        self.mix.add("You", tone(3)); self.mix.add("You", np.zeros(S, np.float32)); n.step()
        self.assertEqual(len(n.pieces), 1); self.assertEqual(n.text, "one two three four five six")
        self.mix.add("You", tone(2)); n.step(); self.assertEqual(n.text, "one two three four five six one two")
        n.done["You"] = 6 * S; self.assertTrue(n.step()); self.assertEqual(n.text, "one two")

    def test_silence_costs_nothing(self):
        ear = Ear(); ear.text = []; n = self.make(ear=ear); ear.hear = lambda *a: ([], [], "en")
        for _ in range(60):
            self.mix.add("You", np.zeros(S, np.float32)); n.step()
        self.assertLess(len(n.sound), 4 * S); self.assertEqual(n.text, "")

    def test_waits_for_a_dictation(self):
        busy = [True]; ear = Ear(); n = self.make(lambda: busy[0], ear)
        for _ in range(20):
            self.mix.add("You", tone(1)); n.step()
        self.assertEqual(ear.keys, []); self.assertLessEqual(len(n.sound), 10 * S)
        busy[0] = False; n.step(); self.assertTrue(n.text); self.assertEqual(n.at if len(n.sound) else 20 * S - n.pieces[-1][1] + 10 * S, 10 * S)


class ToDrive(unittest.TestCase):
    """After some days a meeting's sound moves to the user's Drive, and nothing is deleted here before Google has all of it."""

    def setUp(self):
        from boltype import app, drive, meeting
        self.app, self.M, self.D = app, meeting, drive
        self.folder, self.place = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.drive = drive.Drive(self.folder); self.drive.keys = {"place": self.place}
        self.d = {"id": "2027-01-02_225805", "title": "Plan: A/B?", "lines": []}; self.events = []
        self.path = meeting.sound_path(self.folder, self.d["id"]); os.makedirs(os.path.dirname(self.path))
        with open(self.path, "wb") as f:
            f.write(os.urandom(50000))
        C = app.Controller; t = self

        class Stub:
            moving, sound_next, sound_wait, session, meeting, drive, store = False, 0, {}, None, None, t.drive, {"sound_to_drive": True}
            meetings_folder = t.folder
            move_sounds, _sound_moved, sound_to_drive = C.move_sounds, C._sound_moved, C.sound_to_drive
            meetings = lambda s: [t.d]
            save_meeting = lambda s, d: t.events.append("kept")
            show = lambda s, *a: t.events.append(a[0])

            class meeting_changed:
                emit = staticmethod(lambda: None)

            class sound_moved:
                emit = staticmethod(lambda *a: t.events.append(a))
        self.c = Stub()

    def round(self):
        self.c.sound_next, self.c.sound_wait, self.events[:] = 0, {}, []
        self.c.move_sounds()
        for _ in range(200):
            if self.events or not self.c.moving:
                break
            time.sleep(.01)
        if self.events:
            e = self.events[0]; self.c._sound_moved(*e); return e[1]

    def old(self, days):
        os.utime(self.path, (time.time() - days * 86400,) * 2)

    def mark(self, text):
        with open(self.drive.sound_place(self.d["sound_drive"]) + ":user.drive.id", "w") as f:
            f.write(text)

    def test_three_days_then_proof_then_deleted(self):
        self.old(2.9); self.assertIsNone(self.round())
        self.old(3.1); self.assertEqual(self.round(), "copied"); self.assertTrue(os.path.exists(self.path))
        self.assertEqual(self.round(), "waiting")  # Google's app says nothing about it
        self.mark("local-1234567890"); self.assertEqual(self.round(), "waiting"); self.assertTrue(os.path.exists(self.path))
        self.mark("1AbCdEfGhIjKlMnOpQrStUv"); self.assertEqual(self.round(), "moved"); self.assertFalse(os.path.exists(self.path))
        self.assertTrue(os.path.exists(self.drive.sound_place(self.d["sound_drive"]))); self.assertIsNone(self.round())

    def test_a_different_copy_or_none_deletes_nothing(self):
        self.old(4); self.round(); self.mark("1AbCdEfGhIjKlMnOpQrStUv")
        there = self.drive.sound_place(self.d["sound_drive"])
        with open(there, "r+b") as f:
            f.write(b"xxxx")
        self.assertEqual(self.round(), "waiting"); os.remove(there); self.assertEqual(self.round(), "lost")
        self.assertTrue(os.path.exists(self.path)); self.assertEqual(self.round(), "copied")

    def test_switched_off_and_the_button(self):
        self.old(9); self.c.store["sound_to_drive"] = False; self.assertIsNone(self.round())
        self.old(0); self.d["sound_now"] = True; self.assertEqual(self.round(), "copied"); self.mark("1AbCdEfGhIjKlMnOpQrStUv")
        self.assertEqual(self.round(), "moved"); self.assertNotIn("sound_now", self.d)

    def test_drive_closed_or_meeting_running(self):
        self.old(9); self.drive.keys = {"place": self.place + "x"}; self.assertEqual(self.round(), "failed"); self.assertTrue(os.path.exists(self.path))
        self.drive.keys = {}; self.assertIsNone(self.round()); self.drive.keys = {"place": self.place}
        self.c.meeting = type("M", (), {"state": "listening"}); self.assertIsNone(self.round())

    def test_by_google_sign_in(self):
        import hashlib
        import json
        from unittest.mock import patch
        calls = []; raw = np.fromfile(self.path, np.uint8).tobytes(); md5 = [hashlib.md5(raw).hexdigest()]

        class Answer:
            def __init__(self, got, place=""):
                self.got, self.headers = got, {"Location": place}
            read = lambda s: json.dumps(s.got).encode()
            __enter__ = lambda s: s
            __exit__ = lambda s, *a: None

        def web(q, timeout):
            calls.append((q.get_method(), q.full_url, q.data.read() if hasattr(q.data, "read") else q.data, dict(q.headers)))
            if q.get_method() == "POST":
                return Answer({}, self.D.API + "/upload/drive/v3/files?upload_id=7")
            return Answer({"files": [{"id": "dir"}]} if "files?q" in q.full_url else {"id": "abc"} if q.get_method() == "PUT" else {"md5Checksum": md5[0]})
        self.drive.keys, self.drive.access, self.drive.until = {"refresh": "r", "id": "i", "secret": "s"}, "a", time.time() + 999
        with patch.object(self.D.urllib.request, "urlopen", web):
            self.old(4); self.assertEqual(self.round(), "copied"); put = [c for c in calls if c[0] == "PUT"][0]
            self.assertEqual(put[2], raw); self.assertEqual(put[3]["Content-length"], str(len(raw))); self.assertEqual(self.d["sound_drive"], "abc")
            good, md5[0] = md5[0], "0"; self.assertEqual(self.round(), "waiting"); self.assertTrue(os.path.exists(self.path))
            md5[0] = good; self.assertEqual(self.round(), "moved"); self.assertFalse(os.path.exists(self.path))


if __name__ == "__main__":
    unittest.main()
