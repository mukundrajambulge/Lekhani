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


if __name__ == "__main__":
    unittest.main()
