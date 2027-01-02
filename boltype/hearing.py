"""The sound of a meeting: both sides on one time line, kept as one file on this PC, and the words shown while people still speak."""
import os
import struct
import threading
import time
from collections import deque

import numpy as np

from .own import RATE, loudness

MU = 255.0


def _small(x):
    """Samples as 8-bit mu-law (ITU-T G.711), half the size of a plain recording: about 58 MB an hour."""
    x = (np.clip(x, -1, 1) * 32635).astype(np.int32)
    size = np.abs(x) + 132
    step = np.floor(np.log2(size)).astype(np.int32) - 7
    return (~(((x < 0) << 7) | (step << 4) | ((size >> (step + 3)) & 15)) & 255).astype(np.uint8)


def _head(n):
    return (b"RIFF" + struct.pack("<I", 50 + n + n % 2) + b"WAVEfmt " + struct.pack("<IHHIIHHH", 18, 7, 1, RATE, RATE, 1, 8, 0)
            + b"fact" + struct.pack("<II", 4, n) + b"data" + struct.pack("<I", n))


class Mix:
    """add() may be called from several threads. One side can be late; what comes after its moment was written is left out."""
    LATE = 2 * RATE

    def __init__(self, path="", sides=("You",)):
        self.lock, self.at, self.start, self.wait = threading.Lock(), {s: 0 for s in sides}, 0, np.zeros(0, np.float32)
        self.path, self.file, self.written, self.problem, self.ready, self.open = path, None, 0, None, [], True
        self.loud = {s: deque(maxlen=3000) for s in sides}

    def add(self, side, x):
        x = np.asarray(x, np.float32).reshape(-1)
        with self.lock:
            if not len(x) or not self.open:
                return
            at, self.at[side] = self.at[side], self.at[side] + len(x)
            self.loud[side].append((at, float(np.sqrt(np.mean(x * x)))))
            if at < self.start:
                x, at = x[self.start - at:], self.start
            end = at + len(x) - self.start
            if end > len(self.wait):
                self.wait = np.concatenate([self.wait, np.zeros(end - len(self.wait), np.float32)])
            self.wait[at - self.start:end] += x
            self._pass_on(max(min(self.at.values()), max(self.at.values()) - self.LATE))

    def _pass_on(self, until):
        n = until - self.start
        if n <= 0:
            return
        x, self.wait, self.start = self.wait[:n], self.wait[n:], until
        self.ready.append(x)
        if len(self.ready) > 400:  # nobody listens
            del self.ready[:200]
        if self.path:
            try:
                if not self.file:
                    os.makedirs(os.path.dirname(self.path), exist_ok=True)
                    self.file = open(self.path, "wb")
                    self.file.write(_head(0))
                self.file.write(_small(x).tobytes())
                self.written += n
                if self.written // (5 * RATE) != (self.written - n) // (5 * RATE):  # it can be played even if the PC goes off now
                    self._finish_head()
            except OSError as e:
                self.problem, self.path = e, ""

    def _finish_head(self):
        self.file.seek(0); self.file.write(_head(self.written)); self.file.seek(0, 2); self.file.flush()

    def take(self):
        """-> new sound for the live words, and where it begins"""
        with self.lock:
            x, self.ready = np.concatenate(self.ready) if self.ready else np.zeros(0, np.float32), []
            return x, self.start - len(x)

    def side(self, a, b):
        """Who was louder between two moments: the PC also comes in through the microphone, so it wins when it plays."""
        loud = {s: sum(v for at, v in list(rows) if a <= at < b) for s, rows in self.loud.items()}
        others = loud.get("Others", 0)
        return "Others" if others > .2 * loud.get("You", 0) and others > 0 else "You"

    def close(self, until=None):
        with self.lock:
            self._pass_on(max(self.at.values()))
            self.open = False
            if self.file:
                try:
                    if until is not None and until < self.written:
                        self.written = until
                        self.file.truncate(len(_head(0)) + until)
                    self._finish_head()
                    if self.written % 2:
                        self.file.write(b"\xff")
                    self.file.close()
                except OSError as e:
                    self.problem = e
                self.file = None


class Now:
    """What is being said at this moment, by the quick listener. The accurate text takes its place half a minute later."""

    def __init__(self, mix, ear, mode, marathi, busy):
        self.mix, self.ear, self.mode, self.marathi, self.busy = mix, ear, mode, marathi, busy
        self.sound, self.at, self.words, self.pieces, self.done = np.zeros(0, np.float32), 0, "", [], {}
        self.text = ""

    def step(self):
        """-> has the text changed?"""
        new, at = self.mix.take()
        if not len(self.sound):
            self.at = at
        self.sound = np.concatenate([self.sound, new])
        if self.busy():  # a dictation uses the listener now
            self._keep_last(10)
        elif self.ear.usable:
            self._hear()
        else:
            self._keep_last(10)
        self.pieces = [p for p in self.pieces if (p[0] + p[1]) / 2 > self.done.get(p[2], 0)]
        text = " ".join(filter(None, [*(p[3] for p in self.pieces), self.words])).strip()
        changed, self.text = text != self.text, text
        return changed

    def _keep_last(self, seconds):
        more = len(self.sound) - int(seconds * RATE)
        if more > 0:
            self.sound, self.at, self.words = self.sound[more:], self.at + more, ""

    def _hear(self):
        if len(self.sound) < RATE // 2:
            return
        key = ("meeting", self.at)
        self._put(self.ear.hear(self.sound, key, self.mode, self.marathi))
        db = loudness(self.sound)
        quiet = len(db) >= 7 and db[-7:].max() < max(np.percentile(db, 95) - 15, -62)
        seconds = len(self.sound) / RATE
        if not self.words:
            if seconds > 3 and quiet:
                self._keep_last(.5)
        elif seconds > 4 and quiet or seconds > 15:
            until = time.monotonic() + 1.5
            while time.monotonic() < until and not self.busy():  # the last words of this piece
                got = self.ear.hear(self.sound, key, self.mode, self.marathi)
                self._put(got)
                if got is None and self.ear.answer.is_set():
                    break
                time.sleep(.02)
            end = self.at + len(self.sound)
            self.pieces.append((self.at, end, self.mix.side(self.at, end), self.words))
            self.sound, self.at, self.words = self.sound[:0], end, ""

    def _put(self, got):
        if got:
            self.words = " ".join([*got[0], *got[1]])
