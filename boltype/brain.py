"""Lekhni, our own small model, trained from zero: what does a spoken wish mean? "मला हिशोब करायचा आहे" -> a calculator.
Asked only after the command key or "Hey Lekhani", and only when the fixed rules in commands.py find nothing. It can only open, play, search and scroll:
what it may do is decided here and in commands.py, not by the model. When it isn't sure, nothing happens."""
import os
import re
import unicodedata
from urllib.parse import quote_plus

import numpy as np

from .commands import FILL, NOT, PAY, SITE, TOKEN, Action, _norm, _site, find_app, nearest

ACTS = ["open_app", "open_site", "youtube_play", "google_search", "click", "scroll_down", "scroll_up", "go_back", "close", "need", "none"]
NEEDS = ["", "calculator", "writing", "sheet", "slides", "browser", "chat", "ai", "music", "photos", "settings", "files", "notes", "mail", "camera", "code"]
LETTERS = {c: i + 2 for i, c in enumerate(" abcdefghijklmnopqrstuvwxyz0123456789'&+.-" + "".join(chr(c) for c in range(0x901, 0x970)))}
WORDS, LONG = 32, 14
SPLIT = re.compile(r"[^\s,;!?।\"()\[\]“”:]+")
SURE = 0.8  # on 200 exam sentences it was right in 126 of the 153 it was this sure about, and never did something when nothing was asked
# for "I want to …": programs in this order, then a web page
FOR = {"calculator": (("Calculator",), ""), "writing": (("Word", "WordPad", "LibreOffice Writer", "Notepad"), "https://docs.google.com/document/"),
       "sheet": (("Excel", "LibreOffice Calc"), "https://docs.google.com/spreadsheets/"), "slides": (("PowerPoint", "LibreOffice Impress"), "https://docs.google.com/presentation/"),
       "browser": (("Google Chrome", "Microsoft Edge", "Firefox", "Brave"), ""), "chat": (("WhatsApp", "Telegram"), "https://web.whatsapp.com/"),
       "ai": (("Claude", "ChatGPT"), "https://chatgpt.com/"), "music": (("Spotify",), "https://music.youtube.com/"), "photos": (("Photos",), "https://photos.google.com/"),
       "settings": (("Settings",), ""), "files": (("File Explorer",), ""), "notes": (("Sticky Notes", "Notepad"), ""), "mail": ((), "https://mail.google.com/"),
       "camera": (("Camera",), ""), "code": (("Visual Studio Code", "Antigravity", "Cursor"), "")}
SAY = {"scroll_down": ("down", "Scrolling down"), "scroll_up": ("up", "Scrolling up"), "go_back": ("back", "Going back")}


def _plain(text):
    return unicodedata.normalize("NFD", text.lower()).replace("\u093c", "").replace("\u200d", "").replace("\u200c", "")


class Lekhni:
    def __init__(self, path=os.path.join(os.path.dirname(os.path.abspath(__file__)), "lekhni.onnx")):
        self.path, self.model = path, None

    def think(self, text):
        """-> (action, name as it was said or the kind of program, how sure from 0 to 1)"""
        if not self.model:
            import onnxruntime as ort
            o = ort.SessionOptions()
            o.intra_op_num_threads, o.log_severity_level = 2, 3
            self.model = ort.InferenceSession(self.path, o, providers=["CPUExecutionProvider"])
        said = [(w, p) for w in SPLIT.findall(text) if (p := _plain(w).strip(".'-"))][:WORDS]
        if not said:
            return "none", "", 1.0
        x = [[LETTERS.get(c, 1) for c in p[:LONG]] + [0] * (LONG - len(p[:LONG])) for _, p in said]
        acts, needs, spans = self.model.run(None, {"x": np.array([x], np.int64)})
        p = np.exp(acts[0] - acts[0].max()); p /= p.sum()
        act, name = ACTS[int(p.argmax())], ""
        if act == "need":
            name = NEEDS[1 + int(needs[0][1:].argmax())]
        elif act in ACTS[:5]:
            first = int(spans[0][:, 0].argmax())
            last = first + int(spans[0][first:first + 10, 1].argmax())
            name = " ".join(w.strip(".'-") for w, _ in said[first:last + 1])
        return act, name, float(p.max())

    def understand(self, text, apps=()):
        """-> a list with one action, or [] """
        plain = {_norm(t) for t in TOKEN.findall(text)}
        if NOT & plain or PAY & plain:
            return []
        act, name, sure = self.think(text)
        if sure < SURE or act in ("none", "close"):  # closing something by mistake costs more than saying it again
            return []
        if act in SAY:
            return [Action(*SAY[act][:1], "", SAY[act][1])]
        if act == "need":
            programs, page = FOR[name]
            app = next((a for p in programs for a in apps if p.lower() == a.lower()), None) or next((a for p in programs for a in apps if p.lower() in a.lower().split()), None)
            return [Action("app", app, f"Opening {app}")] if app else [Action("page", (page, ""), f"Opening {page[8:].split('/')[0]}")] if page else []
        if not name or all(_norm(t) in FILL for t in TOKEN.findall(name)):
            return []
        if act in ("open_app", "open_site"):
            app, site = find_app(name, apps), _site([name]) or _site(name.split())
            if site and (act == "open_site" or not app):
                return [Action("page", (SITE[site][1], ""), f"Opening {site}")]
            if app:
                return [Action("app", app, f"Opening {app}")]
            near = nearest(name, apps)
            if near:
                return [Action("app", near[1], f"Opening {near[1]}") if near[0] == "app" else Action("page", (SITE[near[1]][1], ""), f"Opening {near[1]}")]
            return []
        if act == "youtube_play":
            return [Action("play", (name, ""), f"Playing “{name}” on YouTube")]
        if act == "google_search":
            return [Action("page", (SITE["Google"][2].format(quote_plus(name)), ""), f"Searching Google for “{name}”")]
        return [Action("click", name, f"Looking for “{name}”")]
