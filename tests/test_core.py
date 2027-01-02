import os, re, sys, unittest
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import tempfile, time
import numpy as np
from boltype import app as _app
from boltype.core import *
from boltype.own import KeyGestures, split_at

_app.FOLDER = tempfile.mkdtemp()  # tests never write to the real logs


def fake_windows_storage(name, raw):
    import zlib
    try:
        return zlib.compress(raw) if name == "CryptProtectData" else zlib.decompress(raw)
    except zlib.error as e:
        raise OSError("Invalid test data") from e


class WindowDesignTests(unittest.TestCase):
    def test_every_theme_colour_can_be_painted(self):
        from boltype import window
        before = window.look["dark"]
        try:
            for window.look["dark"] in (False, True):
                for name in window.colours():
                    self.assertTrue(window.tone(name).isValid(), name)
                for _, name in window.TINT_STOPS:
                    self.assertLess(window.tone(name).alpha(), 255, name)
        finally:
            window.look["dark"] = before

    def test_theme_contrast_over_extreme_wallpapers(self):
        import re
        from PySide6.QtGui import QColor
        from boltype.window import DARK, ICON_COLOURS, LIGHT, TINT_STOPS

        def rgb(value):
            if value.startswith("#"):
                return (*QColor(value).getRgbF()[:3], 1)
            return tuple(int(n) / 255 for n in re.findall(r"\d+", value))

        def over(value, background):
            *channels, alpha = rgb(value)
            return tuple(a * alpha + b * (1 - alpha) for a, b in zip(channels, background))

        def contrast(a, b):
            def luminance(colour):
                linear = (v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in colour)
                return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))

            low, high = sorted((luminance(a), luminance(b)))
            return (high + .05) / (low + .05)

        for theme in (LIGHT, DARK):
            stops = [name for _, name in TINT_STOPS]
            solid = [(name, rgb(theme[name])[:3]) for name in ["base", *stops]]
            for wallpaper in ((0, 0, 0), (1, 1, 1)):
                acrylic = [(name, over(theme[name], wallpaper)) for name in stops]
                for stop, base in solid + acrylic:
                    for surface in ("page", "card", "side", "field", "quiet", "hover", "selected", "down"):
                        bg = base if surface == "page" else over(theme[surface], base)
                        for text in ("ink", "soft", "muted", "link"):
                            with self.subTest(theme=theme["base"], wallpaper=wallpaper, stop=stop, surface=surface, text=text):
                                self.assertGreaterEqual(contrast(rgb(theme[text])[:3], bg), 4.5)
                for surface in ("fill", "fill_hover", "pressed"):
                    self.assertGreaterEqual(contrast((1, 1, 1), rgb(theme[surface])[:3]), 4.5)
        for colour in ICON_COLOURS:
            with self.subTest(icon=colour):
                self.assertGreaterEqual(contrast((1, 1, 1), rgb(colour)[:3]), 3)

    def test_page_spacing_radii_and_pinned_actions(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication, QPushButton
        from boltype import window

        qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        previous = qt.styleSheet()
        qt.setStyleSheet(window.style())
        self.addCleanup(qt.setStyleSheet, previous)
        self.assertEqual((window.SPACE_4, window.SPACE_8, window.SPACE_12,
                          window.SPACE_16, window.SPACE_24), (4, 8, 12, 16, 24))
        self.assertEqual((window.CARD_RADIUS, window.CONTROL_RADIUS, window.SMALL_RADIUS), (16, 10, 6))
        self.assertIn(f"border-radius: {window.CARD_RADIUS}px", qt.styleSheet())
        self.assertIn(f"border-radius: {window.CONTROL_RADIUS}px", qt.styleSheet())
        panel = window.card(window.label("Names", "head"))
        self.addCleanup(panel.close)
        self.assertEqual(panel.layout().contentsMargins().left(), window.CARD_PADDING)
        with tempfile.TemporaryDirectory() as folder:
            c = SimpleNamespace(store=_app.Store(folder), engine=SimpleNamespace(telegram=False),
                                changed=Mock(), drive_changed=Mock(), lesson=Mock())
            for cls, action in ((window.Home, "Start talking"), (window.Notes, "New note"),
                                (window.Dictionary, "Add"), (window.Snippets, "Add snippet")):
                page = cls(SimpleNamespace(c=c))
                try:
                    page.resize(568, 240)
                    page.show()
                    qt.processEvents()
                    self.assertEqual(page.box.contentsMargins().left(), window.PAGE_MARGIN)
                    button = next(b for b in page.toolbar.findChildren(QPushButton) if b.text() == action)
                    at = button.mapTo(page, QPoint()).y()
                    page.verticalScrollBar().setValue(page.verticalScrollBar().maximum())
                    self.assertEqual(button.mapTo(page, QPoint()).y(), at)
                    self.assertTrue(button.isVisible())
                    self.assertLess(at + button.height(), 240)
                    self.assertEqual(page.horizontalScrollBar().maximum(), 0)
                finally:
                    page.close()

    def test_minimum_window_fits_meetings_and_settings_in_both_themes(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtCore import QPoint
        from PySide6.QtWidgets import QApplication
        from boltype import window

        qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        previous, dark = qt.styleSheet(), window.look["dark"]
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(window.win, "starts_with_windows", return_value=False), \
                patch.object(window.win, "animations_enabled", return_value=False):
            store = _app.Store(folder)
            store["guided"] = True
            saved = {"id": "lecture", "title": "Physics lecture", "started": "2026-01-01 11:00", "seconds": 60,
                     "summary": "Review the lab notes.", "notes": "", "folder": "Semester 2",
                     "lines": [{"who": "Speaker 1", "text": "Lab starts at ten.", "at": 0}]}
            c = Mock(store=store, phase="idle", session=None, meeting=None, meeting_starting=False,
                     engine=SimpleNamespace(editor=True, remote=True, telegram=True), recent=[],
                     drive=SimpleNamespace(connected=True, folder=folder), thinking=False,
                     my_voice=SimpleNamespace(centre=None, heard=0), keys=SimpleNamespace(taken={}, rewrites=range(4)),
                     inputs=SimpleNamespace(names=["USB Microphone"]), meetings=Mock(return_value=[saved]),
                     hot=Mock(return_value="Ctrl+Alt+M"), speech_place=Mock(return_value="Your server"),
                     can_retry=Mock(return_value=False))
            app = window.Window(c, _app.MODES)
            try:
                app.resize(760, 480)
                app.show()
                for theme in ("light", "dark"):
                    store["theme"] = theme
                    app.dress()
                    app.go("Meetings")
                    meetings = app.pages["Meetings"]
                    if meetings.extra.isHidden():
                        meetings.options()
                    qt.processEvents()
                    self.assertEqual(meetings.horizontalScrollBar().maximum(), 0)
                    self.assertEqual(meetings.shown, saved)
                    self.assertLess(meetings.go.mapTo(app, QPoint()).y() + meetings.go.height(), 240)
                    app.go("Settings", "Shortcuts")
                    page = app.pages["Settings"].groups["Shortcuts"]
                    qt.processEvents()
                    self.assertEqual(page.horizontalScrollBar().maximum(), 0)
                    self.assertLess(page.back_button.mapTo(app, QPoint()).y() + page.back_button.height(), 240)
                    self.assertFalse(page.back_button.icon().isNull())
            finally:
                app.close()
                qt.setStyleSheet(previous)
                window.look["dark"] = dark

    def test_focused_field_scrolls_into_view(self):
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication, QLineEdit, QWidget
        from boltype import window

        qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        page = window.Page(SimpleNamespace(c=SimpleNamespace(store={})), "Notes", "Type a note.")
        try:
            spacer = QWidget()
            spacer.setFixedHeight(380)
            edit = QLineEdit()
            page.box.addWidget(spacer)
            page.box.addWidget(edit)
            page.resize(560, 200)
            page.show()
            page.activateWindow()
            qt.processEvents()
            page.verticalScrollBar().setValue(0)
            edit.clearFocus()
            edit.setFocus()
            qt.processEvents()
            self.assertGreater(page.verticalScrollBar().value(), 0)
            self.assertTrue(page.viewport().rect().contains(edit.mapTo(page.viewport(), edit.rect().center())))
        finally:
            page.close()

    def test_headings_and_icons_use_text_and_glyphs_separately(self):
        import ast
        import inspect
        from types import SimpleNamespace
        from PySide6.QtWidgets import QApplication, QLabel
        from boltype import window

        qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        tree = ast.parse(inspect.getsource(window))
        for call in (node for node in ast.walk(tree) if isinstance(node, ast.Call)):
            if not isinstance(call.func, ast.Name) or call.func.id not in {"button", "label", "Button", "NavButton"}:
                continue
            if not call.args or not isinstance(call.args[0], ast.Constant) or not isinstance(call.args[0].value, str):
                continue
            text = call.args[0].value
            self.assertNotRegex(text, r"[←-↿✓✔✗✕\ue000-\uf8ff]")
            if call.func.id == "label" and len(call.args) > 1 and getattr(call.args[1], "value", None) in {"title", "head"}:
                self.assertLessEqual(len(text.split()), 4, text)
        with tempfile.TemporaryDirectory() as folder:
            store = _app.Store(folder)
            store["snippets"] = [["my address", "Flat 4, Sample Residency, Kothrud, Pune"]]
            page = window.Snippets(SimpleNamespace(c=SimpleNamespace(store=store)))
            self.addCleanup(page.close)
            self.assertEqual(page.title.text(), "Snippets")
            texts = [label.text() for label in page.findChildren(QLabel)]
            self.assertIn("my address", texts)
            self.assertIn("Flat 4, Sample Residency, Kothrud, Pune", texts)
            self.assertTrue(all("→" not in text for text in texts))
            self.assertEqual(len(page.findChildren(window.GlyphLabel)), 1)

    def test_drive_connection_button_recovers_after_error(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtWidgets import QApplication, QWidget
        from boltype import window

        qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        parent = QWidget()
        self.addCleanup(parent.close)
        controller = SimpleNamespace(drive=SimpleNamespace(connected=False), drive_changed=Mock(),
                                     connect_drive=Mock())
        with patch.object(window.drive, "drive_app", return_value=""), \
                patch.object(window.QFileDialog, "getOpenFileName", return_value=("client.json", "")):
            dialog = window.DriveSetup(SimpleNamespace(c=controller, window=lambda: parent))
            self.addCleanup(dialog.close)
            original = dialog.go.text()
            dialog.sign_in()
            self.assertFalse(dialog.go.isEnabled())
            self.assertEqual(dialog.go.text(), "Connecting…")
            dialog.done_("Sign-in failed.")
            self.assertTrue(dialog.go.isEnabled())
            self.assertEqual(dialog.go.text(), original)
            self.assertEqual(dialog.note.text(), "Sign-in failed.")

    def test_history_more_menu_and_row_actions(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest
        from PySide6.QtWidgets import QApplication, QPushButton
        from boltype.window import Home

        qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        with tempfile.TemporaryDirectory() as folder:
            store = _app.Store(folder)
            entry = {"text": "Clean words", "raw": "My exact words", "time": "2026-01-01 12:00"}
            older = {"text": "Older dictation", "time": "2026-01-01 11:00"}
            store.history[:] = [entry, older]
            controller = SimpleNamespace(store=store, changed=Mock(), drive_changed=Mock(),
                                         retry_choices=Mock(), can_retry=lambda: False)
            home = Home(SimpleNamespace(c=controller))
            try:
                home.resize(550, 440)
                home.history()
                home.show()
                qt.processEvents()
                more, older_more = [b for b in home.findChildren(QPushButton) if b.text() == "More"]
                exact, notes, delete = more.menu().actions()
                self.assertEqual([a.text() for a in (exact, notes, delete)], ["Copy my exact words", "To notes", "Delete"])
                self.assertEqual([a.text() for a in older_more.menu().actions()], ["To notes", "Delete"])
                self.assertEqual(len([b for b in home.findChildren(QPushButton) if b.text() == "Copy" and b.isVisible()]), 2)
                self.assertEqual(len([b for b in home.findChildren(QPushButton) if b.text() == "Correct" and b.isVisible()]), 2)
                more.setFocus()
                self.assertTrue(more.hasFocus())
                QTest.keyClick(more, Qt.Key_Space)
                self.assertTrue(more.menu().isVisible())
                QTest.keyClick(more.menu(), Qt.Key_Escape)
                with patch("boltype.window.copy") as copy:
                    exact.trigger()
                    copy.assert_called_once_with(entry["raw"])
                notes.trigger()
                self.assertEqual(store.notes()[0]["text"], entry["text"])
                self.assertFalse(notes.isEnabled())
                delete.trigger()
                self.assertEqual(store.history, [older])
            finally:
                home.close()


class PillDesignTests(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from PySide6.QtWidgets import QApplication

        self.qt = QApplication.instance() or QApplication(["test_core", "-platform", "offscreen"])
        self.clock = self.enterContext(patch("boltype.app.time.monotonic", return_value=100.))
        self.motion = self.enterContext(patch("boltype.app.win.animations_enabled", return_value=True))
        self.enterContext(patch("boltype.app.win.transparency_enabled", return_value=True))
        self.enterContext(patch("boltype.app.win.never_take_focus"))
        self.controller = SimpleNamespace(phase="idle", note="", language_note="", live_text="", meeting=None,
                                          levels=[0.] * 14, changed=Mock(), meeting_changed=Mock(), meeting_now=Mock(),
                                          store={"show_pill": True, "pill_at": None, "key": "Right Ctrl"})
        self.pill = _app.Pill(self.controller, None)
        self.addCleanup(self.pill.close)
        self.addCleanup(self.pill.anim.stop)

    def advance(self, seconds):
        for _ in range(round(seconds / .01)):
            self.clock.return_value += .01
            self.pill._step()

    def sample(self, level):
        self.controller.levels = self.controller.levels[1:] + [level]
        before = self.pill.wave
        self.pill.refresh()
        self.assertEqual(self.pill.wave, before)
        self.advance(.07)

    def test_quiet_and_loud_speech_use_most_of_the_height(self):
        self.controller.phase = "recording"
        self.pill.refresh()
        for volume in (.80, .035):
            for _ in range(12):
                self.sample(.012)
            for _ in range(24):
                for fraction in (.60, .85, 1., .65, 0., 0.):
                    self.sample(.012 + volume * fraction)
            self.sample(.012 + volume)
            self.sample(.012 + volume)
            self.assertGreater(self.pill.wave, .85)

    def test_room_noise_stays_low_after_adaptation(self):
        self.controller.phase = "recording"
        self.pill.refresh()
        background = (.022, .025, .023, .024)
        for level in background * 14:
            self.sample(level)
        for level in background * 4:
            self.sample(level)
            self.assertLess(self.pill.wave, .08)

    def test_timer_stops_after_idle_transition_and_with_reduced_motion(self):
        self.assertFalse(self.pill.anim.isActive())
        for phase in ("recording", "working", "idle"):
            self.controller.phase = phase
            self.pill.refresh()
            self.assertTrue(self.pill.anim.isActive())
            self.advance(.30)
        self.assertEqual(self.pill.shape, self.pill.IDLE_SIZE)
        self.assertFalse(self.pill.anim.isActive())
        self.motion.return_value = False
        self.controller.phase = "free"
        self.pill.preferences()
        self.controller.levels = [0.] * 13 + [.04]
        self.pill.refresh()
        self.assertGreater(self.pill.wave, .85)
        self.assertFalse(self.pill.anim.isActive())


class LiveTests(unittest.TestCase):
    def setUp(self):
        from unittest.mock import Mock
        from boltype.live import Live
        self.screen, self.sent = "User: ", []
        self.front = Mock(return_value=7)
        self.typed = Mock(return_value=False)
        self.clicked = Mock(return_value=False)
        self.around = Mock(side_effect=lambda: (self.screen, "", []))
        self.reset = Mock(side_effect=lambda v: setattr(self.typed, "return_value", v))
        self.live = Live(7, self.front, self.typed, self.clicked, self.around, self.send, self.reset, Mock())

    def send(self, text, n):
        self.sent.append((text, n))
        self.screen = self.screen[:len(self.screen) - n] + text
        return True

    def test_rewrite(self):
        for target in ("say किरण 😀\n", "say किरण", "say किसन", ""):
            self.assertTrue(self.live.show(target))
            self.assertEqual(self.screen, "User: " + target)
        self.assertTrue(all(len(text) <= 20 and n <= 20 and not (text and n) for text, n in self.sent))
        self.assertEqual(sum(n for _, n in self.sent), 3 + 4 + 8)  # "किरण" goes as a whole word
        self.reset.assert_called_once_with(False)

    def test_agreement_and_handover(self):
        from boltype.app import DEFAULTS
        for raw, words in (("hello there now", []), ("Hello, there NOW friend", ["Hello,", "there"]),
                           ("hello again", ["Hello,", "there"]), ("hello there now press", ["Hello,", "there"])):
            self.live.hear(raw)
            self.assertEqual(self.live.current, words)
        before = self.live.target([], DEFAULTS)
        self.assertEqual(before, "Hello, there")
        self.live.cut()
        self.assertEqual(self.live.target([], DEFAULTS), before)
        self.live.hear("my friend press enter")
        self.live.hear("my friend press enter now")
        self.assertEqual(self.live.target([], DEFAULTS), "Hello, there my friend")
        self.assertEqual(self.live.target(["hi there"], DEFAULTS), "Hi there my friend")
        self.assertEqual(self.live.target(["hi there प्रेस"], DEFAULTS), "Hi there my friend")

    def test_goes_on_after_words_it_now_hears_differently(self):
        for raw in ("polix chief said that x", "polix chief said that we x", "the police chief said that we go home x", "the police chief said that we go home now x"):
            self.live.hear(raw)
        self.assertEqual(self.live.current, "polix chief said that we go home".split())
        self.live.hear("the the police chief said that we go home now okay x")
        self.assertEqual(self.live.current, "polix chief said that we go home now".split())

    def test_one_model_once_the_language_is_clear(self):
        for heard, mode in ((None, "auto"), ("hi", "auto"), ("mr", "auto"), ("mr", "mr"), ("en", "auto"), ("en", "hi")):
            self.live.languages += [heard] if heard else []
            self.assertEqual(self.live.mode("auto"), mode)
        self.assertEqual(self.live.mode("mr"), "mr")
        self.live.cut()
        self.assertEqual(self.live.mode("auto"), "auto")

    def test_changed_window(self):
        self.assertTrue(self.live.show("hello"))
        self.front.return_value = 8
        self.blocked()
        self.front.return_value = 7
        self.blocked()

    def test_typed(self):
        self.typed.return_value = True
        self.assertTrue(self.live.show("hello"))
        self.typed.return_value = True
        self.blocked()

    def blocked(self):
        self.around.side_effect = lambda: None  # the app does not say where the caret is
        before, sent = self.screen, self.sent[:]
        self.assertFalse(self.live.show(""))
        self.assertFalse(self.live.show("hello again"))
        self.assertTrue(self.live.broken)
        self.assertEqual((self.screen, self.sent), (before, sent))

    def test_click_elsewhere_is_put_right_for_the_final_text(self):
        self.live.show("hello")
        self.around.side_effect = lambda: ("Another part of the page", "", [])
        self.clicked.side_effect = [True] + [False] * 200
        def back(tail):
            self.assertEqual(tail, "hello")
            self.around.side_effect = lambda: (self.screen, "", [])
        self.live.back = Mock(side_effect=back)
        self.assertFalse(self.live.show("hello there", preview=True))
        self.live.back.assert_not_called()  # the user may be reading or copying something
        self.assertTrue(self.live.show("Hello there."))
        self.assertEqual((self.screen, self.live.broken), ("User: Hello there.", False))

    def test_never_puts_the_caret_back_after_typing_or_in_another_window(self):
        self.live.show("hello")
        self.live.back = Mock()
        self.typed.return_value = True
        self.blocked()
        self.live.back.assert_not_called()

    def test_normalized_or_unreadable_caret(self):
        for edges in (("User: a\xa0b\r\n", "", []), None, (None, "", [])):
            self.assertTrue(self.live.show("a b\n"))
            self.around.side_effect = None
            self.around.return_value = edges
            self.assertTrue(self.live.show(""))
            self.assertEqual(self.screen, "User: ")

    def test_nothing_is_sent_while_a_modifier_is_held(self):
        from unittest.mock import patch
        from boltype import win
        with patch.object(win.user32, "GetForegroundWindow", return_value=7), patch.object(win.user32, "SendInput", side_effect=lambda n, *_: n) as send:
            with patch.object(win.user32, "GetAsyncKeyState", side_effect=lambda vk: 0x8000 if vk == 0xA3 else 0):
                self.assertIsNone(win.type_live("abc", 0, 7))
                self.assertIsNone(win.type_live("", 3, 7))
            send.assert_not_called()
            with patch.object(win.user32, "GetAsyncKeyState", return_value=0):
                self.assertFalse(win.type_live("abc", 0, 8))
                send.assert_not_called()
                self.assertTrue(win.type_live("", 3, 7))
                self.assertEqual([(e.u.ki.wVk, e.u.ki.dwFlags) for e in send.call_args[0][1]], [(8, 0), (8, 2)] * 3)

    def test_held_key_delays_only_the_final_text(self):
        self.live.show("hello")
        real, answers = self.live.send, [None, None]
        self.live.send = lambda text, n: answers.pop() if answers else real(text, n)
        self.assertFalse(self.live.show("hello there", preview=True))
        self.assertTrue(self.live.show("hi"))
        self.assertEqual((self.screen, self.live.broken), ("User: hi", False))

    def test_first_words_refused_leave_no_trace(self):
        self.typed.return_value = True
        self.live.send = lambda text, n: None
        self.assertFalse(self.live.show("hello", preview=True))
        self.assertTrue(self.typed())
        self.assertFalse(self.live.started)

    def test_slow_app_is_not_a_moved_caret(self):
        self.live.show("hello")
        reads = ["User: hel", "User: hello"]
        self.around.side_effect = lambda: (reads.pop(0) if reads else self.screen, "", [])
        self.assertTrue(self.live.show("help"))
        self.assertEqual(self.screen, "User: help")

    def test_app_that_deletes_whole_syllables_still_ends_right(self):
        self.live.show("hello there my old friend")
        send, more = self.live.send, [3]
        self.live.send = lambda text, n: send(text, n + (more.pop() if n and more else 0))
        self.assertTrue(self.live.show("hello you"))
        self.assertEqual(self.screen, "User: hello you")

    def test_click_in_an_app_that_cannot_be_read(self):
        self.clicked.assert_called_once_with()
        self.live.show("hello")
        self.clicked.return_value = True
        self.blocked()
        self.clicked.return_value = False
        self.blocked()

    def test_click_that_left_the_caret_there(self):
        self.live.show("hello")
        self.clicked.return_value = True
        self.assertTrue(self.live.show("hello you"))
        self.typed.return_value = True
        self.assertTrue(self.live.show("hi"))
        self.assertEqual(self.screen, "User: hi")

    def test_click_away_and_back_goes_on(self):
        self.live.show("hello")
        good = self.around.side_effect
        self.around.side_effect = lambda: ("other box", "", [])
        self.clicked.return_value = True
        self.assertFalse(self.live.show("hello you", preview=True))
        self.clicked.return_value = False
        self.assertFalse(self.live.show("hello you", preview=True))
        self.assertEqual((self.screen, self.live.broken), ("User: hello", False))
        self.around.side_effect = good  # clicked back behind the text
        self.assertTrue(self.live.show("hello you", preview=True))
        self.front.return_value = 8
        self.assertFalse(self.live.show("hello you there", preview=True))
        self.front.return_value = 7
        self.assertTrue(self.live.show("hello you there"))
        self.assertEqual(self.screen, "User: hello you there")

    def test_final_text_waits_for_a_slow_app(self):
        self.live.show("hello")
        good, late = self.around.side_effect, [None] * 5
        self.around.side_effect = lambda: late.pop() if late else good()
        self.clicked.side_effect = lambda: bool(late) and len(late) == 5
        self.assertTrue(self.live.show("goodbye"))
        self.assertEqual(self.screen, "User: goodbye")

    def test_caret_moved_into_the_text(self):
        self.live.show("hello there")
        self.around.side_effect = lambda: ("User: hello", " there", [])
        self.assertFalse(self.live.show("bye"))
        self.assertEqual((self.screen, self.live.broken), ("User: hello there", True))

    def test_text_that_stops_matching_halfway_is_still_finished(self):
        self.live.show("hello there my friend")
        reads = [("User: hello there my friend", "", [])]
        self.around.side_effect = lambda: reads.pop() if reads else ("something else", "", [])
        self.assertTrue(self.live.show("Goodbye"))
        self.assertEqual(self.screen, "User: Goodbye")

    def test_chat_box_with_invisible_characters(self):
        self.around.side_effect = lambda: (self.screen.rstrip() + "\ufffc", "", [])
        for text in ("hello there ", "hello there you", "Hello you"):
            self.assertTrue(self.live.show(text))
        self.assertEqual(self.screen, "User: Hello you")

    def test_app_that_reports_the_caret_wrongly(self):
        self.around.side_effect = lambda: ("the whole page", "", [])
        for text in ("hello", "hello there", "Hi there"):
            self.assertTrue(self.live.show(text))
        self.assertEqual(self.screen, "User: Hi there")

    def test_preview_has_no_emoji(self):
        from boltype.app import DEFAULTS
        from boltype.live import provisional
        self.assertEqual(provisional("hello smile", dict(DEFAULTS, corrections=[["smile", "👍🏽 ok"]])), "Hello  ok")

    def test_mouse_state_polls_all_buttons(self):
        from unittest.mock import call, patch
        from boltype import win
        for owner, moved in ((1, True), (os.getpid(), False)):  # a click on the pill leaves the caret alone
            def process(hwnd, pid):
                pid._obj.value = owner
            with patch.object(win.user32, "GetAsyncKeyState", side_effect=[1, 0x8000, 0]) as state, patch.object(win.user32, "GetWindowThreadProcessId", side_effect=process):
                self.assertEqual(win.clicked(), moved)
                self.assertEqual(state.call_args_list, [call(1), call(2), call(4)])

    def test_settings_migration(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from boltype.app import Store
        with TemporaryDirectory(dir=".") as folder:
            path = Path(folder) / "settings.json"
            self.assertTrue(Store(folder)["say_enter"])
            path.write_text('{"say_enter": false}', encoding="utf-8")
            store = Store(folder)
            self.assertTrue(store["live"])
            self.assertTrue(store["say_enter"])
            self.assertTrue(Store(folder)["say_enter"])
            store["say_enter"] = False
            store["live"] = False
            store = Store(folder)
            self.assertFalse(store["live"])
            self.assertFalse(store["say_enter"])

    def test_controller_final_uses_original_edges(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import app
        d = dict(app.DEFAULTS, screen_names=False, paragraphs=False, grammar=False)
        c = SimpleNamespace(store=Mock(data=d), keys=Mock(), learner=Mock(), style=Mock(return_value=("other", "")),
                            _piece=Mock(), last_window=None, finished=Mock(), context=Mock())
        self.screen = "User:"
        self.live.show(" hello there")
        s = {"live": self.live, "live_program": "notepad.exe", "live_edges": ("User:", "", []),
             "live_spaced": False, "context": object(), "edit": None, "texts": ["hello world press inter"]}
        with patch.object(app.win, "target", return_value=(7, "notepad.exe", None)), \
                patch.object(app.win, "type_text") as normal, patch.object(app, "log") as log, \
                patch.object(app.win, "press_enter", side_effect=lambda window, guard: guard()) as enter:
            app.Controller._last(c, s, np.zeros(0, np.float32))
        c.context.around.assert_not_called()
        normal.assert_not_called()
        log.assert_not_called()
        enter.assert_called_once()
        self.assertEqual(self.screen, "User: Hello world")
        c.finished.emit.assert_called_once_with(None, "Hello world", "")

    def test_controller_moved_preserves_final_text(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import app
        d = dict(app.DEFAULTS, screen_names=False, paragraphs=False, grammar=False)
        c = SimpleNamespace(store=Mock(data=d), keys=Mock(), learner=Mock(), style=Mock(return_value=("other", "")),
                            _piece=Mock(), last_window=None, finished=Mock())
        self.live.show("hello")
        self.clicked.return_value = True
        self.around.side_effect = lambda: None
        s = {"live": self.live, "live_program": "notepad.exe", "live_edges": None,
             "live_spaced": False, "edit": None, "texts": ["hi press enter"]}
        with patch.object(app.win, "target", return_value=(7, "notepad.exe", None)), \
                patch.object(app.win, "type_text") as normal, patch.object(app.win, "press_enter") as enter, \
                patch.object(app, "log") as log:
            app.Controller._last(c, s, np.zeros(0, np.float32))
        normal.assert_not_called()
        log.assert_not_called()
        enter.assert_not_called()
        c.finished.emit.assert_called_once_with(None, "Hi", "moved")
        self.assertEqual(self.screen, "User: hello")


@unittest.skipUnless(sys.platform == "win32", "Windows integration")
class WindowsRenameTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        from boltype import win

        self.win = win
        self.folder = Path(self.enterContext(TemporaryDirectory()))
        self.script = str(self.folder / "BolType.py")
        self.python = str(self.folder / "pythonw.exe")
        self.enterContext(patch.object(sys, "argv", [self.script]))
        self.enterContext(patch.object(sys, "executable", self.python))

    def test_shortcut_migration(self):
        from unittest.mock import patch

        old, new = self.folder / "BolType.lnk", self.folder / "Lekhani.lnk"
        target = (self.python, 'BolType.py', str(self.folder))
        info = {"folder": str(self.folder)}
        with patch.object(self.win, "_shortcut_info", return_value=info):
            self.win.migrate_shortcut("Desktop")
            self.assertEqual(list(self.folder.iterdir()), [])
            old.touch()
            info["BolType"] = (self.python, "BolType.py", str(self.folder / "other"))
            self.win.migrate_shortcut("Desktop")
            self.assertTrue(old.is_file())
            self.assertFalse(new.exists())
            info["BolType"] = target
            self.win.migrate_shortcut("Desktop")
            self.assertFalse(old.exists())
            self.assertTrue(new.is_file())
            old.touch()
            info["Lekhani"] = (self.python, "other.py", str(self.folder))
            with self.assertRaises(FileExistsError):
                self.win.migrate_shortcut("Desktop")
            self.assertTrue(old.is_file())
            info["Lekhani"] = target
            self.win.migrate_shortcut("Desktop")
            self.assertEqual(list(self.folder.iterdir()), [new])

    def test_autostart_migration(self):
        from contextlib import nullcontext
        from unittest.mock import patch

        win = self.win
        run, approved = {}, {}
        keys = {win._RUN: run, win._APPROVED: approved}

        def query(key, name):
            if name not in key:
                raise FileNotFoundError(name)
            return key[name]

        def write(key, name, reserved, kind, value):
            if key is run:
                self.assertFalse("BolType" in key and name == "Lekhani")
            key[name] = (value, kind)

        registry = win.winreg
        self.enterContext(patch.object(registry, "OpenKey", side_effect=lambda root, path, *args: nullcontext(keys[path])))
        self.enterContext(patch.object(registry, "CreateKeyEx", side_effect=registry.OpenKey))
        self.enterContext(patch.object(registry, "QueryValueEx", side_effect=query))
        set_value = self.enterContext(patch.object(registry, "SetValueEx", side_effect=write))
        self.enterContext(patch.object(registry, "DeleteValue", side_effect=lambda key, name: key.pop(name)))
        entry = (win._command(), win.winreg.REG_SZ)
        disabled = (b"\x03" + b"\0" * 11, win.winreg.REG_BINARY)
        win.migrate_autostart()
        self.assertEqual(run, {})
        run["BolType"] = ("other.exe", entry[1])
        win.migrate_autostart()
        self.assertEqual(run, {"BolType": ("other.exe", entry[1])})
        run["BolType"] = entry

        def fail_rename(key, name, reserved, kind, value):
            if name == "Lekhani":
                raise PermissionError(name)
            write(key, name, reserved, kind, value)

        set_value.side_effect = fail_rename
        with self.assertRaises(PermissionError):
            win.migrate_autostart()
        self.assertEqual(run, {"BolType": entry})
        set_value.side_effect = write
        win.migrate_autostart()
        self.assertEqual(run, {"Lekhani": entry})
        self.assertTrue(win.starts_with_windows())
        win.start_with_windows(False)
        self.assertFalse(win.starts_with_windows())
        run["BolType"], approved["BolType"] = entry, disabled
        win.migrate_autostart()
        self.assertEqual(run, {"Lekhani": entry})
        self.assertEqual(approved, {"Lekhani": disabled})
        self.assertFalse(win.starts_with_windows())
        win.start_with_windows(True)
        self.assertTrue(win.starts_with_windows())


class WrongWordTests(unittest.TestCase):
    def test_pieces_go_on_in_small_letters(self):
        self.assertEqual(join(["prepare an application like", "It is taking", "You need to", "Work on the UI"]), "prepare an application like it is taking you need to work on the UI")
        self.assertEqual(join(["Done.", "It works", "Kaggle is good", "I think", "IT too"]), "Done. It works Kaggle is good I think IT too")

    def test_english_setting_notices_marathi(self):
        from boltype.engine import Engine
        e = Engine.__new__(Engine); e.spoken = None
        for heard, want in (("mr", "mr"), ("en", "en"), ("hi", "hi")):
            e._here = lambda wav, mode, *a, heard=heard: ("x", heard)
            self.assertEqual(e.language(np.ones(16000 * 4, np.float32), "en"), want)
        self.assertEqual(e.language(np.ones(16000, np.float32), "en"), "en")  # too short to tell

    def test_cleanup_never_waits_long_and_says_why(self):
        from boltype.remote import Editor
        e, said = Editor("h", "k"), []
        e.clean = lambda t: "Better."
        self.assertEqual(e.clean_soon("worse", said.append), "Better."); self.assertEqual(said, [])
        def broken(t): e.problem = "the connection ended"; return t
        e.clean = broken
        self.assertEqual(e.clean_soon("worse", said.append), "worse"); self.assertEqual(said, ["grammar skipped: the connection ended"])

    def test_a_repeated_long_word_may_go(self):
        from boltype.remote import only_corrected
        self.assertTrue(only_corrected("after that we will discuss it. discuss", "After that, we will discuss it."))
        self.assertFalse(only_corrected("after that we will discuss the hospital", "After that, we will discuss the plan."))


class SettingsGroupTests(unittest.TestCase):
    def test_rows_are_high_enough_for_two_lines(self):
        from PySide6.QtWidgets import QApplication
        from boltype import window
        qt = QApplication.instance() or QApplication([])
        self.assertIn("QPushButton#setting {{ min-height: 56px".replace("{{", "{"), window.style_sheet(window.LIGHT) if hasattr(window, "style_sheet") else open(window.__file__, encoding="utf8").read().replace("{{", "{"))

    def test_every_setting_is_in_one_group_and_back_works(self):
        import inspect
        from boltype import window
        source = inspect.getsource(window.Settings)
        for key in ("mode", "mic", "live", "say_enter", "quiet", "only_here", "idle_minutes", "theme", "show_pill", "sounds", "key"):
            self.assertEqual(len(re.findall(rf"""\.(?:check|combo|choices)\((?:.*?, )?"{key}\"""", source)), 1, key)


class ServerLinkTests(unittest.TestCase):
    def test_tag_and_waiting(self):
        import threading
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import remote
        self.assertRegex(remote._tag(), r"^[0-9a-f]{12}$")
        self.assertTrue(remote.Remote.COMMAND.endswith("worker.py " + remote._tag()))
        self.assertTrue(remote.Editor.COMMAND.endswith("editor.py " + remote._tag()))
        r = remote.Remote("nobody@nowhere", "key")
        r._connect, r._close = Mock(), Mock()
        r.process = Mock(poll=lambda: None)
        waits = []
        r._answer = lambda seconds: waits.append(seconds) or {"text": "hello"}
        r.warm(False)
        send, r._send = r._send, Mock()
        self.assertEqual(r.transcribe(np.zeros(RATE, np.float32), "en", False), "hello")
        self.assertEqual(waits, [90, 6.5])  # loading may take long, an answer may not
        # a line that is stuck while writing is hung up, not waited for
        dead = threading.Event()

        def write(_):
            if not dead.wait(5):
                raise AssertionError("waited too long")
            raise OSError("pipe")

        r.process = Mock(poll=lambda: None, kill=dead.set, stdin=Mock(write=write))
        with patch.object(remote, "threading", SimpleNamespace(Timer=lambda s, f: threading.Timer(.05, f))), self.assertRaisesRegex(OSError, "stuck"):
            send({"ack": True}, b"123")
        r.lock.acquire()
        r.warm(False)  # busy means it is awake: no queue
        r.loading = True
        self.assertIsNone(r.transcribe(np.zeros(RATE, np.float32), "en", False))  # this laptop does it meanwhile
        self.assertEqual((len(waits), r.failed), (2, 0.0))


class FakeMicrophones:
    def __init__(self, names, default=0):
        from types import SimpleNamespace
        self.default = SimpleNamespace(hostapi=0)
        self.devices, self.default_input = names, default
        self.streams, self.attempts, self.fail, self.refreshes = [], [], set(), 0

    def query_hostapis(self):
        return [{"name": "Windows WASAPI", "devices": range(len(self.devices)), "default_input_device": self.default_input}]

    def query_devices(self):
        return [{"name": name, "max_input_channels": 1} for name in self.devices]

    def _terminate(self):
        assert all(stream.closed for stream in self.streams)
        self.refreshes += 1

    def _initialize(self):
        pass

    def InputStream(self, *, device, callback, finished_callback, **kwargs):
        name = self.devices[device]
        self.attempts.append(name)

        class Stream:
            closed = False

            def start(stream):
                if name in self.fail:
                    raise OSError(name)

            def close(stream):
                stream.closed = True

            def feed(stream, value, size=800):
                assert not stream.closed
                callback(np.full((size, 1), value, np.float32), size, None, None)

            def fail(stream):
                finished_callback()

        stream = Stream()
        self.streams.append(stream)
        return stream


class MicrophoneChoice(unittest.TestCase):
    def test_no_bare_sockets_and_the_good_one_again(self):
        from types import SimpleNamespace
        from boltype.recorder import Microphones, Recorder
        apis = [{"name": "MME", "devices": [0], "default_input_device": 0}, {"name": "Windows WASAPI", "devices": [1], "default_input_device": 1},
                {"name": "Windows WDM-KS", "devices": [2, 3], "default_input_device": 2}]
        tried = []

        def stream(device, **options):
            tried.append((device, "extra_settings" in options))
            return SimpleNamespace(start=lambda: None, close=lambda: None)

        audio = SimpleNamespace(query_hostapis=lambda: apis, default=SimpleNamespace(hostapi=0), InputStream=stream, _terminate=lambda: None, _initialize=lambda: None,
                                query_devices=lambda: [{"name": n, "max_input_channels": 1} for n in ("Array (Intel", "Array (Intel Smart Sound)", "Microphone 2 (Realtek)", "Stereo Mix")],
                                WasapiSettings=lambda auto_convert: auto_convert)
        inputs, r = Microphones(audio, lambda e: None), Recorder(lambda v: None)
        inputs.open(r)
        for _ in range(3):
            inputs.recover(r)
        self.assertEqual(tried, [(0, False), (1, True), (0, False), (0, False)])
        apis[:] = apis[2:]  # nothing else: better than nothing
        inputs.open(Recorder(lambda v: None))
        self.assertEqual(tried[-1][0], 2)


class MicrophoneTests(unittest.TestCase):
    def setUp(self):
        from boltype.recorder import Microphones, Recorder
        self.now = 0
        self.audio = FakeMicrophones(["Built in", "Headset", "Stereo Mix"])
        self.inputs = Microphones(self.audio, self.fail)
        self.r = Recorder(lambda _: None, clock=lambda: self.now)
        self.inputs.open(self.r, "Headset")

    def test_silent_or_no_frames_from_start(self):
        self.now = 1.49
        self.assertEqual(self.r.warning(), "")
        self.now = 1.5
        self.assertEqual(self.r.warning(), "Your microphone sends no sound")
        self.r.stream.feed(0)
        self.assertEqual(self.r.warning(), "Your microphone sends no sound")
        self.r.stream.feed(0.001)
        self.assertEqual(self.r.warning(), "")

    def test_pauses_after_speech(self):
        self.r.stream.feed(0.1)
        self.now = 8
        self.r.stream.feed(0, 8 * RATE)
        self.assertEqual(self.r.warning(), "")
        self.r.stream.feed(0.001, 4 * RATE)
        self.assertEqual(self.r.warning(), "")

    def test_quiet_sound(self):
        for _ in range(79):
            self.now += .05
            self.r.stream.feed(0.001)
        self.assertEqual(self.r.warning(), "")
        self.now += .05
        self.r.stream.feed(0.001)
        self.assertEqual(self.r.warning(), "I can hardly hear you")
        self.r.stream.feed(0.1)
        self.assertEqual(self.r.warning(), "")

    def test_disconnect_keeps_each_sample_once(self):
        old = self.r.stream
        old.feed(0.1, 11 * RATE)
        first = self.r.take()
        old.fail()
        self.assertTrue(self.r.lost())
        self.audio.devices = ["Built in", "Stereo Mix"]
        self.inputs.recover(self.r)
        self.assertTrue(old.closed)
        self.assertEqual(self.r.name, "Built in")
        self.assertFalse(self.r.lost())
        self.r.stream.feed(0.2, RATE)
        tail = self.r.take(True)
        np.testing.assert_array_equal(np.concatenate([first, tail]),
                                      np.repeat(np.array([0.1, 0.2], np.float32), [11 * RATE, RATE]))

    def test_missing_choice_and_return(self):
        self.inputs.close(self.r)
        self.audio.devices = ["Stereo Mix", "Built in", "Microsoft Sound Mapper", "Primary Sound Capture Driver"]
        self.inputs.open(self.r, "Headset", refresh=True)
        self.assertEqual(self.r.name, "Built in")
        self.assertEqual(self.audio.attempts, ["Headset", "Built in"])
        self.inputs.close(self.r)
        self.audio.devices.append("Headset")
        self.inputs.open(self.r, "Headset", refresh=True)
        self.assertEqual(self.r.name, "Headset")

    def test_no_real_input_keeps_recorded_audio(self):
        self.r.stream.feed(.1, RATE)
        self.r.stream.fail()
        self.audio.devices = ["Stereo Mix", "Microsoft Sound Mapper", "Primary Sound Capture Driver"]
        with self.assertRaisesRegex(OSError, "No working microphone"):
            self.inputs.recover(self.r)
        self.assertEqual(self.audio.attempts, ["Headset"])
        np.testing.assert_array_equal(self.r.take(True), np.full(RATE, .1, np.float32))
        self.assertEqual(len(self.r.take(True)), 0)

    def test_failed_default_tries_next_real_input(self):
        self.inputs.close(self.r)
        self.inputs.log = lambda _: None
        self.audio.devices = ["Built in", "Stereo Mix", "Other"]
        self.audio.fail.add("Built in")
        self.inputs.open(self.r, "Headset", refresh=True)
        self.assertEqual(self.r.name, "Other")
        self.assertEqual(self.audio.attempts, ["Headset", "Built in", "Other"])
        self.assertTrue(self.audio.streams[1].closed)

    def test_refresh_leaves_live_recording_open(self):
        from boltype.recorder import Recorder
        other = self.inputs.open(Recorder(lambda _: None), refresh=True)
        self.assertFalse(self.r.stream.closed)
        self.assertEqual(self.audio.refreshes, 0)
        self.inputs.close(other)

    def test_meeting_keeps_sound_before_and_after_switch(self):
        import time
        from boltype.meeting import Meeting, Track
        from boltype.recorder import Recorder

        m = Meeting.__new__(Meeting)
        m.recorder, m.mic, m.closed = self.r, Track(), False
        m.data = {}
        m.began, m.reopened = time.time() - 7, 0
        m.changed = lambda: None
        m.close_mic = self.inputs.close
        m.microphone = lambda failed: self.inputs.open(Recorder(lambda _: None), failed=failed, refresh=True)
        self.r.stream.feed(.1)
        self.r.stream.fail()
        self.audio.devices = ["Built in", "Stereo Mix"]
        m._listen()
        self.assertEqual(m.recorder.name, "Built in")
        m.recorder.stream.feed(.2)
        m._listen()
        sound = np.concatenate(m.mic.parts)
        np.testing.assert_array_equal(sound[sound != 0], np.repeat(np.array([.1, .2], np.float32), 800))
        self.assertGreater(len(sound), 1600)  # preserve the gap in meeting timestamps

    def test_no_input_left_still_types_captured_speech(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        try:
            from boltype import app
        except ModuleNotFoundError as e:
            self.skipTest(f"Missing {e.name}")

        self.r.stream.feed(.1, RATE)
        self.r.stream.fail()
        self.audio.devices = []
        state = dict(recorder=self.r, cancelled=False, mode="en", language=None, texts=[], edit=None)
        settings = dict(app.DEFAULTS, grammar=False, screen_names=False, code=False, learn=False)
        c = SimpleNamespace(session=state, phase="recording", inputs=self.inputs, mic_ready=Mock(),
                            inputs_changed=Mock(), keys=Mock(typed_since=True), finished=Mock(),
                            finish=Mock(), store=Mock(data=settings), last_window=None,
                            style=Mock(return_value=("other", "")))
        c.engine = Mock(editor=None)
        c.engine.transcribe.return_value = ("Words so far.", "en")
        c._piece = lambda *args: app.Controller._piece(c, *args)
        with (
            patch.object(app, "log"),
            patch.object(app.win, "target", return_value=(1, "app", None)),
            patch.object(app.win, "type_text", return_value=True) as typed,
        ):
            app.Controller._recover_mic(c, state)
            c.mic_ready.emit.assert_called_once_with(state, "No working microphone")
            app.Controller._mic_ready(c, state, "No working microphone")
            c.finish.assert_called_once_with()
            app.Controller._last(c, state, self.r.take(True))
            typed.assert_called_once_with("Words so far.", "app")
            c.finished.emit.assert_called_once_with(None, "Words so far.", "")


class Keys(unittest.TestCase):
    def test_hold(self):
        m = KeyGestures()
        self.assertEqual(m.press(True, 0), ["start"])
        self.assertEqual(m.press(True, .2), [])  # key repeat
        self.assertEqual(m.press(False, 1), ["stop"])
    def test_double_tap(self):
        m = KeyGestures()
        m.press(True, 0); self.assertEqual(m.press(False, .1), ["discard"])
        self.assertEqual(m.press(True, .3), ["start", "keep"]); self.assertEqual(m.press(False, .4), [])
        self.assertEqual(m.other_key(65, True), [])  # typing while hands-free is fine
        self.assertEqual(m.press(True, 5), ["stop"])
    def test_shortcut_and_escape(self):
        m = KeyGestures(); m.press(True, 0)
        self.assertEqual(m.other_key(67, True), ["discard"]); self.assertEqual(m.press(False, 1), [])
        m.button(); self.assertEqual(m.other_key(0x1B, True), ["discard"]); self.assertEqual(m.other_key(0x1B, True), [])
    def test_fluent(self):
        from boltype.core import fluent, join, scratched
        for said, want in (("Okay, uh, I think um it works", "Okay, I think it works"), ("मी अं उद्या येतो.", "मी उद्या येतो."), ("Um, send it", "send it"), ("I I think my my file", "I think my file"),
                           ("मी मी उद्या येतो आणि आणि बोलतो", "मी उद्या येतो आणि बोलतो"), ("हळू हळू चल, कभी कभी", "हळू हळू चल, कभी कभी"), ("he is in the ER now", "he is in the ER now"), ("Hmm", "Hmm"),
                           ("It works, um.", "It works."), ("uh um okay", "okay"), ("the umbrella and an error", "the umbrella and an error"), ("आंबा आणि अंडी", "आंबा आणि अंडी"), ("अ ब क", "अ ब क")):
            self.assertEqual(fluent(said), want)
        self.assertEqual(fluent("मी यानी आज येतो, यांनी सांगितले", ["yaani"]), "मी आज येतो, यांनी सांगितले")
        self.assertEqual(scratched("Send it at 5. Call him now, scratch that. Call her"), "Send it at 5. Call her")
        self.assertEqual(tidy("it s fine, don t get .tech REDACTED"), "It's fine, don't get .tech")
        self.assertEqual(fluent("Okay. Uh, so. Is it? अं, no"), "Okay. so. Is it? no")
        self.assertEqual(join(["मी उद्या.", "", "येतो."]), "मी उद्या येतो."); self.assertEqual(join(["It works.", "Call me."]), "It works. Call me.")
    def test_corrected(self):
        from boltype.core import corrected
        for said, want in (("Meet at 2, actually 3", "Meet at 3"), ("It's Lasona, जिल्हा Maharashtra, sorry, जिल्हा Latur, राज्य Maharashtra.", "It's Lasona, जिल्हा Latur, राज्य Maharashtra."),
                           ("Call at 5 pm, no sorry, 6 pm tomorrow", "Call at 6 pm tomorrow"), ("send it to Ravi, I mean to Amit.", "send it to Amit."), ("उद्या तीन वाजता, सॉरी, चार वाजता ये", "उद्या चार वाजता ये")):
            self.assertEqual(corrected(said), want)
        for same in ("I'm sorry I'm late", "I sent the report, sorry the file was late", "In 2019 actually 3 people came to the office", "It is actually good", "Sorry, I can't come", "I am so sorry so please wait",
                     "Do you know what I mean? What I mean is this", "send the file to the boss, actually the file is wrong"):
            self.assertEqual(corrected(same), same)
    def test_listed(self):
        from boltype.core import listed, for_chat
        self.assertEqual(listed("To do: number one buy milk, number two call Ravi and number 3 send report."), "To do\n1. Buy milk\n2. Call Ravi\n3. Send report.")
        for same in ("flat number 1 and number 2 are sold", "He is number one in the class", "point 2 comes before point 1 here"):
            self.assertEqual(listed(same), same)
        self.assertEqual([for_chat("OK. Done.", x) for x in ("", "light", "small")], ["OK. Done.", "OK. Done", "ok. done"])
    def test_only_corrected(self):
        from boltype.remote import only_corrected as ok
        accepted = (
            ("I bought umbrella", "I bought an umbrella."),
            ("She took a my coat", "She took my coat."),
            ("Give it me", "Give it to me."),
            ("We discussed about the budget", "We discussed the budget."),
            ("She deliver the parcels", "She delivers the parcels."),
            ("He has finish the report", "He has finished the report."),
            ("They walked home every day now", "They walk home every day now."),
            ("I can running after work", "I can run after work."),
            ("She tryed again", "She tried again."),
            ("Right a message", "Write a message."),
            ("Check the printer printer", "Check the printer."),
            ("Please call Mister Desai", "Please call Mr. Desai."),
            ("Call Ravi at 5 pm tomorrow please", "Call Ravi at 5 pm tomorrow, please."),
            ("We is at a park", "We are in the park."),
            ("so she don't like the the apples", "So she doesn't like the apples."),
            ("The colour of the sign faded", "The color of the sign faded."),
            ("I heard the phone wringing", "I heard the phone ringing."),
        )
        refused = (
            ("Whatever entegravity or ChatGPT we are using make them like this is your team.",
             "Whatever, whether it's Gravity or ChatGPT, we are using them. Make them like this is your team."),
            ("What is the capital of France", "The capital of France is Paris."),
            ("her name is Sunita Patil now", "Her name is Sunita Patl now."),
            ("Call me at five", "Call me at 6."),
            ("write a poem about rain", "Rain falls softly on the roof, singing songs of silver light"),
            ("I will come tomorrow to the office", "मैं कल ऑफिस आऊंगा"),
            ("Hello there my friend", ""),
            ("Please save the invoice and the receipt", "Please save the invoice."),
            ("Put the package on my desk", "Put the parcel on my desk."),
            ("The door is open now", "The garage door is open now."),
            ("Tell me about the jacket and the shoes", "Tell me about the jacket and the sneakers."),
            ("Leave the lantern by the door", "Leave the candles by the door."),
            ("We can meet in the morning", "We can meet in the afternoon."),
            ("We already reviewed the contract this morning", "We already reviewed the prospectus this morning."),
            ("Please print the checklist before lunch", "Please print before lunch."),
            ("I left my notebook on the table", "I left my pen on the table."),
            ("We should bring a map", "We should bring a map and binoculars."),
            ("The technician arrived on time", "The electrician arrived on time."),
            ("We always use meravento for this step", "We always use vinegar for this step."),
        )
        for expected, pairs in ((True, accepted), (False, refused)):
            for before, after in pairs:
                with self.subTest(before=before, after=after):
                    self.assertEqual(ok(before, after), expected)
    def test_english_words(self):
        from boltype.core import english_words as e
        self.assertEqual(e("दैट द hand movement which like holds द sword"), "That the hand movement which like holds the sword")
        self.assertEqual(e("मला द file पाठव"), "मला द file पाठव")
    def test_runaway_text_is_lost(self):
        from boltype.engine import _lost
        self.assertTrue(_lost("we went " + "in the house " * 9)); self.assertFalse(_lost("no no no no no, I said no no no"[:20]))
        self.assertFalse(_lost("I think that the thing is that the thing is that we should go")); self.assertTrue(_lost(""))

    def test_slower(self):
        from boltype.core import slower, too_fast, RATE
        import numpy as np
        t = np.arange(2 * RATE) / RATE; x = (.3 * np.sin(2 * np.pi * 200 * t)).astype(np.float32); y = slower(x)
        self.assertAlmostEqual(len(y) / len(x), 1.25, 2); f = np.abs(np.fft.rfft(y[RATE:2 * RATE])); self.assertTrue(abs(int(f.argmax()) - 200) <= 3)  # same pitch
        self.assertTrue(too_fast(x, "a " * 12)); self.assertFalse(too_fast(x, "a " * 7))
    def test_learn(self):
        from boltype.learn import fixes, judge
        f = lambda a, b: fixes(a, "Before. " + a, "Before. " + b)
        self.assertEqual(f("Call Santole today", "Call Suntode today"), [("Santole", "Suntode")]); self.assertEqual(f("Push it to git hub now", "Push it to GitHub now"), [("git hub", "GitHub")])
        for a, b in (("He go home", "He goes home"), ("I will come tomorrow", "I will come on Monday"), ("We meet at 5 pm", "We meet at 6 pm"), ("Hello Santole", ""), ("मी गाव जातो", "मी गावात जातो")):
            self.assertFalse(f(a, b))
        self.assertIsNone(f("Call Santole today", "")); self.assertIsNone(fixes("Call Santole today", "Call Santole today", "Type a message")); self.assertEqual(f("Call me today", "Call me today please"), [])
        real = lambda w: w in ("cloud", "git", "hub")
        self.assertEqual([judge("cloud", "Claude", real, 5), judge("Santole", "Suntode", real, 1), judge("git hub", "GitHub", real, 1), judge("उदगिर", "उदगीर", lambda w: None, 1), judge("उदगिर", "उदगीर", lambda w: None, 2)], ["ask", "learn", "learn", "ask", "learn"])
    def test_lessons(self):
        import tempfile
        from boltype.app import Store
        s, no, yes = Store(tempfile.mkdtemp()), lambda w: False, lambda w: True
        self.assertEqual(s.learn("Santole", "Suntode", no), "learn"); self.assertEqual(s["corrections"], [["Santole", "Suntode"]])
        self.assertEqual(s.learn("Suntode", "Santole", no), ""); self.assertEqual(s["corrections"], []); self.assertEqual(s.learn("Santole", "Suntode", no), "")  # changed back: forgotten for good
        self.assertEqual(s.learn("cloud", "Claude", yes), "ask"); self.assertEqual(s["corrections"], []); s.accept("cloud", "Claude"); self.assertEqual((s["corrections"], s["noticed"]), ([["cloud", "Claude"]], []))
    def test_language_for(self):
        from boltype.remote import language_for as f
        self.assertEqual([f("write to Ravi that the English class is off", "en"), f("राहुलला message लिही", "mr"), f("राहुल को message लिखो", "hi"), f("राहुलला इंग्रजीत email लिही", "mr"), f("write it in Marathi", "en")], ["English", "Marathi", "Hindi", "English", "Marathi"])
    def test_kinds(self):
        from boltype.win import kind_of as k
        for want, program, title in (("email", "chrome.exe", "Inbox (3) - me@x.com - Gmail - Google Chrome"), ("email", "msedge.exe", "Mail - Asha - Outlook and 4 more pages - Personal - Microsoft\u200b Edge"), ("chat", "chrome.exe", "(2) WhatsApp - Google Chrome"),
                                     ("chat", "firefox.exe", "Telegram Web — Mozilla Firefox"), ("other", "chrome.exe", "How to use WhatsApp on a PC - Google Search - Google Chrome"), ("work", "chrome.exe", "Plan - Google Docs - Google Chrome"),
                                     ("work", "winword.exe", "Gmail - Word"), ("chat", "whatsapp.root.exe", "WhatsApp"), ("other", "notepad.exe", "WhatsApp - Notepad"), ("email", "olk.exe", "")):
            self.assertEqual(k(program, title), want, title)
        self.assertEqual(k("notepad.exe", "", {"notepad.exe": "work"}), "work")
    def test_formal(self):
        from boltype.core import for_chat as f
        for a, b in (("I can't come and I'm sorry", "I cannot come and I am sorry."), ("Don't you think it's late?", "Don't you think it is late?"), ("It's been a long day, we're gonna stop!", "It has been a long day, we are going to stop."),
                     ("Thanks for the help. Let's meet tomorrow", "Thank you for the help. Let us meet tomorrow."), ("Yeah, they don't know what's happening", "Yes, they do not know what is happening."), ("Asha's brother won't pay.", "Asha's brother will not pay."),
                     ("मी उद्या येणार आहे", "मी उद्या येणार आहे."), ("Dear Sir", "Dear Sir")):
            self.assertEqual(f(a, "formal"), b)
        self.assertEqual([f("I can't come today.", s) for s in ("", "light", "small")], ["I can't come today.", "I can't come today", "i can't come today"])
    def test_styles_kept(self):
        import json, os, tempfile
        from boltype.app import Store
        d = tempfile.mkdtemp(); self.assertEqual(Store(d)["styles"], {"email": "formal", "chat": "light", "work": "", "other": ""})
        json.dump({"chat": "small"}, open(os.path.join(d, "settings.json"), "w")); s = Store(d); self.assertEqual(s["styles"]["chat"], "small"); s["styles"] = {**s["styles"], "chat": ""}; self.assertEqual(Store(d)["styles"]["chat"], "")
    def test_drive(self):
        """The Drive flow with in-process HTTP stand-ins."""
        import io, json, tempfile, urllib.error, urllib.parse
        from contextlib import nullcontext
        from unittest.mock import Mock, patch
        from boltype import drive as D
        files, seen = {}, {"grants": [], "revoked": 0, "scope": D.SCOPE, "refresh_ok": True}
        def reply(d):
            return io.BytesIO(json.dumps(d).encode())
        def request(req, timeout):
            url, method, raw = req.full_url, req.get_method(), req.data
            if url == D.TOKEN:
                seen["grants"].append(dict(urllib.parse.parse_qsl(raw.decode())))
                if not seen["refresh_ok"]:
                    raise urllib.error.HTTPError(url, 400, "", None, reply({"error": "invalid_grant"}))
                return reply({"access_token": "A", "refresh_token": "R", "scope": seen["scope"], "expires_in": 3600})
            if url == D.REVOKE:
                seen["revoked"] += 1
                return reply({})
            self.assertTrue(url.startswith(D.API + "/"))
            self.assertEqual(req.get_header("Authorization"), "Bearer A")
            if method == "GET":
                query = urllib.parse.parse_qs(urllib.parse.urlparse(url).query)["q"][0]
                return reply({"files": [{"id": k} for k, v in files.items() if v["mimeType"] == D.DIR and not v.get("trashed") and f"name='{v['name']}'" in query]})
            i = urllib.parse.urlparse(url).path.split("/files")[1].strip("/")
            if method == "PATCH" and i not in files:
                raise urllib.error.HTTPError(url, 404, "", None, reply({}))
            raw = raw.decode()
            about = json.loads(raw if "json" in req.get_header("Content-type") else raw.split("\r\n\r\n")[1].split("\r\n")[0])
            i = i or f"f{len(files)}"; files[i] = {**files.get(i, {}), **about, "raw": raw}
            return reply({"id": i, "trashed": files[i].get("trashed", False)})
        server = Mock(server_port=12345)
        def listen(address, handler):
            server.get = handler.do_GET
            return nullcontext(server)
        d = tempfile.mkdtemp(); key = os.path.join(d, "k.json")
        with open(key, "w") as f: json.dump({"installed": {"client_id": "me", "client_secret": "hush"}}, f)
        def browser(url, bad=False):
            q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query)); self.assertEqual((q["scope"], q["code_challenge_method"]), (D.SCOPE, "S256"))
            def go():
                incoming = Mock(path="/?code=evil&state=wrong")
                server.get(incoming); incoming.send_response.assert_called_once_with(404)
                if not bad:
                    incoming = Mock(path="/?code=C&state=" + q["state"])
                    server.get(incoming); incoming.send_response.assert_called_once_with(200)
            server.handle_request.side_effect = go
        with patch.object(D.http.server, "HTTPServer", side_effect=listen), patch.object(D.urllib.request, "urlopen", side_effect=request), patch.object(D, "_windows", fake_windows_storage):
            x = D.Drive(d)
            with self.assertRaises(D.Problem):
                x.connect(key, lambda url: browser(url, True), stop=lambda: server.handle_request.called)
            self.assertEqual(seen["grants"], [])
            seen["scope"] = "other"
            with self.assertRaises(D.Problem): x.connect(key, browser)
            self.assertFalse(x.connected); seen["scope"] = D.SCOPE; x.connect(key, browser)
            self.assertEqual(seen["grants"][-1]["code"], "C")
            with open(x.path) as f: kept = f.read()
            self.assertNotIn("hush", kept); x = D.Drive(d); self.assertTrue(x.connected)
            m = {"title": "बैठक <1>", "started": "today", "summary": "एक\nदोन", "notes": "", "lines": []}
            a = x.save("बैठक", D.page(m)); self.assertIn("<p>एक</p><p>दोन</p>", files[a]["raw"]); self.assertIn("&lt;1&gt;", files[a]["raw"])
            self.assertEqual(files[a]["parents"], ["f0"]); self.assertEqual(x.save("again", D.page(m), a), a); self.assertEqual(files[a]["name"], "again")
            self.assertEqual(files["f0"]["name"], "Lekhani notes")
            files[a]["trashed"] = True; b = x.save("new", D.page(None, "x"), a); self.assertNotEqual(a, b); self.assertNotIn("gone", (x.save("n", "x", "gone"),))
            self.assertEqual(sum(v["mimeType"] == D.DIR for v in files.values()), 1)
            files["legacy"] = {"name": "BolType notes", "mimeType": D.DIR}
            self.assertEqual(files[x.save("legacy", "x")]["parents"], ["legacy"])
            seen["refresh_ok"] = False; y = D.Drive(d)
            with self.assertRaisesRegex(D.Problem, "sign in again"): y.save("n", "x")
            x.disconnect(); self.assertEqual(seen["revoked"], 1); self.assertFalse(os.path.exists(x.path) or x.connected)
            with self.assertRaises(D.Problem): x.read_key(__file__)
    def test_speakers(self):
        from boltype import meeting as M
        from boltype.voices import group
        rng = np.random.default_rng(0); base = [v / np.linalg.norm(v) for v in rng.normal(size=(3, 512))]
        def v(k): x = base[k] + rng.normal(0, .02, 512); return x / np.linalg.norm(x)
        self.assertEqual(group([v(1), v(0), None, v(1), v(0), v(2)], [3, 3, 0, 1, 4, .9])[:5], [0, 1, 1, 0, 1]); self.assertEqual(group([None, None], [0, 0]), [0, 0])
        def names(h):
            l = [{"at": i, "text": "x"} for i in range(len(h))]; M.name_voices(l, h); return [x["who"] for x in l]
        self.assertEqual(names([("pc", v(0), 3), ("mic", v(1), 3), ("pc", v(0), 3)]), ["Others", "You", "Others"])
        self.assertEqual(names([("mic", v(1), 9), ("pc", v(0), 4), ("pc", v(2), 4), ("mic", None, 0)]), ["You", "Speaker 1", "Speaker 2", "You"])
        self.assertEqual(names([("mic", v(1), 9), ("mic", v(0), 4), ("mic", v(1), 4)]), ["Speaker 1", "Speaker 2", "Speaker 1"])
        d = {"lines": [{"who": "Speaker 1", "at": 0, "text": "Speaker 1"}, {"who": "Speaker 10", "at": 1, "text": "b"}], "summary": "Speaker 1 calls Speaker 10", "title": "T", "parts": []}
        self.assertTrue(M.rename(d, "Speaker 1", " Rahul: ")); self.assertEqual((d["summary"], M.speakers(d)), ("Rahul calls Speaker 10", ["Rahul", "Speaker 10"])); self.assertFalse(M.rename(d, "Rahul", " "))
    def test_quiet(self):
        from boltype.engine import Engine
        e = Engine(); e.remote = None; rng = np.random.default_rng(1)
        self.assertTrue(e.silent(np.zeros(32000, np.float32))); self.assertTrue(e.silent(rng.normal(0, .001, 48000).astype(np.float32)))
    def test_day_page(self):
        import tempfile
        from boltype.app import Store
        from boltype.drive import day_page
        s = Store(tempfile.mkdtemp()); s.remember("एक <b>"); s.remember("two\nlines"); day = s.history[0]["time"][:10]
        self.assertEqual(s["drive_waiting"], [day]); h = day_page(day, s.history); self.assertLess(h.index("एक &lt;b&gt;"), h.index("two<br>lines")); self.assertNotIn("two", day_page("2000-01-01", s.history))
        s.notes().append({"id": "1", "time": "", "text": "x"}); s.keep_notes(); self.assertEqual(s["drive_waiting"], [day, "notes"]); s["drive_all"], s["drive_waiting"] = False, []; s.remember("off"); self.assertEqual(s["drive_waiting"], [])
    def test_calls(self):
        from boltype.calls import listening, meeting_in as m
        self.assertIsInstance(listening(), set)
        self.assertEqual(m({"chrome.exe"}, ["Meet - abc-defg-hij - Google Chrome"])[0], "Google Meet"); self.assertEqual(m({"chrome.exe"}, ["(1) Meet – Team - Google Chrome"])[0], "Google Meet")
        self.assertEqual(m({"chrome.exe"}, ["How to Meet people - Google Search", "ChatGPT"]), ("", "")); self.assertEqual(m({"zoom.exe", "obs64.exe"}, []), ("Zoom", "zoom.exe")); self.assertEqual(m({"wispr flow.exe"}, []), ("", ""))
    def test_lost_sentence(self):
        from boltype.engine import Engine
        e = Engine(); e._voices = type("V", (), {"speech": lambda s, x: np.ones(30, bool)})(); asked = []
        class R:
            failed = 0; process = None
            def transcribe(self, x, l, r): asked.append(len(x)); return "REDACTED" if len(asked) == 1 else "the words"
        e.remote = R(); x = (np.sin(np.arange(48000) / 20) * np.repeat([.01, .3], 24000)).astype(np.float32)
        self.assertEqual(e.transcribe(x, "en", "en"), ("the words", "en")); self.assertEqual(len(asked), 2)
    def test_notes_of_a_call(self):
        import tempfile, time
        from boltype import meeting as M
        a, b = np.eye(4, dtype=np.float32)[:2]
        got = M.one_by_one([(0, 32000, a, 2.0), (33000, 40000, a, .4), (41000, 80000, b, 2.4), (81000, 90000, None, .5)])
        self.assertEqual([t[:2] for t in got], [(0, 40000), (41000, 90000)]); self.assertEqual(M.one_by_one([]), [])
        class E:
            editor = None; asked = []
            def silent(self, x): return False
            def turns(self, x): return [(0, len(x), a, len(x) / 16000)]
            def transcribe(self, x, mode, language=None): self.asked.append((round(len(x) / 16000, 1), language)); return "शब्द %d" % len(self.asked), language or "mr"
        class R:
            lock = __import__("threading").Lock(); parts = []; heard = time.time() + 99
            def stop(self): pass
        s = {"mode": "auto", "leave_out": [], "corrections": [], "dictionary": [], "roman": False, "summary_language": "English", "notes_kind": "meeting"}; r = R(); r.parts = [np.random.default_rng(1).normal(0, .1, 16000 * 14).astype(np.float32)]
        m = M.Meeting(tempfile.mkdtemp(), E(), s, lambda: r, False, lambda: False, lambda: None, R.stop); m.stop(m.began + 12); m.thread.join(10)
        self.assertEqual((m.state, m.problem, m.data["seconds"]), ("done", "", 12)); self.assertAlmostEqual(sum(q[0] for q in E.asked), 12, delta=.2); self.assertTrue(all(l["at"] < 12 for l in m.data["lines"]))
        self.assertEqual(E.asked[-1][1], "mr" if E.asked[-1][0] < 3 else None)
    def test_talk_after_a_call(self):
        """The end is noticed late: later lines go, the piece it ended in is done again, and a later talker doesn't become "You"."""
        import tempfile, threading, time
        from boltype import meeting as M
        a, b = np.eye(4, dtype=np.float32)[:2]
        class E:
            editor = None
            def silent(self, x): return False
            def turns(self, x): return [(0, len(x), a if x[0] < .5 else b, len(x) / 16000)]
            def transcribe(self, x, mode, language=None): return ("me" if x[0] < .5 else "guest") + " %.0f" % (len(x) / 16000), "en"
        class R:
            lock = threading.Lock(); parts = []; heard = time.time() + 99
            def stop(self): pass
        m = M.Meeting.__new__(M.Meeting); m.engine, m.settings, m.busy, m.changed = E(), {"mode": "auto", "leave_out": [], "corrections": [], "dictionary": [], "roman": False, "summary_language": "English", "notes_kind": "meeting"}, lambda: False, lambda: None
        m.folder, m.data, m.heard, m.loop, m.language, m.recent = tempfile.mkdtemp(), {"id": "x", "lines": []}, [], None, {}, []
        S = 16000; me, guest = np.full(8 * S, .1, np.float32), np.full(40 * S, .9, np.float32)
        for at, x in ((0, me), (8 * S, guest[:4 * S]), (12 * S, me), (20 * S, guest)): m.recent.append(("You", at, x)); m._piece("You", at, x, True)
        self.assertEqual(m.data["lines"][0]["text"], "Me 8"); m.until = 15 * S; m._leave_out_later()
        self.assertEqual([(l["at"], l["text"]) for l in m.data["lines"]], [(0, "Me 8"), (8, "Guest 4"), (12, "Me 3")])
        self.assertEqual(M.one_by_one([(0, S, None, 0), (15 * S, 16 * S, None, 0)]), [(0, S, None, 0), (15 * S, 16 * S, None, 0)])
    def test_microphone_stays_closed(self):
        """After the end the slow transcription goes on, but the microphone must never be opened again."""
        import tempfile, threading, time
        from boltype import meeting as M
        opened = []
        class R:
            def __init__(self): self.lock, self.parts, self.heard, self.on = threading.Lock(), [np.full(16000 * 30, .1, np.float32)], time.time() - 60, True; opened.append(self)
            def stop(self): self.on = False
        class E:
            editor = None
            def silent(self, x): return False
            def turns(self, x): return []
            def transcribe(self, x, mode, language=None): time.sleep(.3); m.reopened = 0; return "word", "en"
        m = M.Meeting.__new__(M.Meeting); m.__init__(tempfile.mkdtemp(), E(), {"mode": "auto", "leave_out": [], "corrections": [], "dictionary": [], "roman": False, "summary_language": "English", "notes_kind": "meeting"}, R, False, lambda: False, lambda: None, R.stop)
        m.stop(m.began + 25); m.thread.join(15); self.assertEqual((m.state, m.problem, len(opened)), ("done", "", 1)); self.assertFalse(opened[0].on); self.assertTrue(m.data["lines"])
    def test_my_voice(self):
        import tempfile
        from unittest.mock import patch
        self.enterContext(patch("boltype.myvoice._windows", fake_windows_storage))
        from boltype.app import Store
        from boltype.meeting import name_voices
        from boltype.myvoice import MyVoice
        rng = np.random.default_rng(3); unit = lambda v: (v / np.linalg.norm(v)).astype(np.float32)
        a, b = unit(rng.normal(size=512)), unit(rng.normal(size=512)); like = lambda v: unit(v + rng.normal(0, .03, 512))
        d = tempfile.mkdtemp(); v = MyVoice(d); v.add(like(b))
        for _ in range(4): v.add(like(a))
        self.assertIsNone(v.centre); v.add(like(a)); self.assertGreater(float(v.centre @ a), .9); n = v.heard; v.add(like(b)); self.assertEqual(v.heard, n)
        path = os.path.join(d, "voice.dat"); again = MyVoice(d); self.assertGreater(float(again.centre @ a), .9); self.assertNotIn(again.prints[0].tobytes(), open(path, "rb").read())
        lines = lambda: [{"at": i, "who": "", "text": "x"} for i in range(3)]
        guest = [("mic", b, 30.0), ("mic", a, 3.0), ("mic", b, 9.0)]; who = lambda *q: (lambda l: (name_voices(l, *q), [x["who"] for x in l])[1])(lines())
        self.assertEqual(who(guest, v.centre), ["Speaker 1", "You", "Speaker 1"]); self.assertEqual(who(guest), ["Speaker 1", "Speaker 2", "Speaker 1"])
        self.assertEqual(who([("mic", b, 30.0), ("mic", a, 3.0), ("pc", b, 9.0)], v.centre), ["Speaker 1", "You", "Others"])
        again.forget(); self.assertFalse(os.path.exists(path)); self.assertIsNone(MyVoice(d).centre); open(path, "wb").write(b"broken"); self.assertEqual(MyVoice(d).heard, 0)
        v = MyVoice(tempfile.mkdtemp()); v.add(a, lambda: False); v.add(a * np.nan); self.assertEqual((v.heard, os.path.exists(v.path)), (0, False))
        s = Store(d); self.assertFalse(s["learn_voice"]); s._write("add.json", {"learn_voice": True}); s.add_waiting(); self.assertTrue(Store(d)["learn_voice"])
    def test_marathi_letters(self):
        from boltype.core import to_roman
        self.assertEqual([to_roman(w) for w in "दिसतं दुसरं खरंच पंच असं मैं संत".split()], ["dista", "dusra", "kharach", "panch", "asa", "main", "sant"])
    def test_pause_cut(self):
        from boltype.own import split_at, RATE
        import numpy as np
        rng = np.random.default_rng(1); talk = lambda s: (rng.normal(0, .1, int(s * RATE))).astype(np.float32); rest = lambda s: talk(s) * .01
        n = split_at(np.concatenate([talk(7), rest(1), talk(1)])); self.assertTrue(7 * RATE < n < 8 * RATE)
        self.assertIsNone(split_at(np.concatenate([talk(4), rest(.6), talk(4)]))); self.assertIsNone(split_at(np.concatenate([talk(6), rest(.3), talk(3)])))
    def test_sides(self):
        from boltype.win import KeyListener, KEYS
        self.assertEqual([KeyListener.sided(0x11, 0x1D, 2), KeyListener.sided(0x11, 0x1D, 0), KeyListener.sided(0x12, 0x38, 2), KeyListener.sided(0x77, 0x42, 0)],
                         [KEYS["Right Ctrl"], 0xA2, KEYS["Right Alt"], KEYS["F8"]])
        self.assertNotIn("Right Shift", KEYS)  # holding it for 8 seconds turns on Filter Keys, which makes keyboards seem dead
    def test_click(self):
        m = KeyGestures(); self.assertEqual(m.button(), ["start", "keep"]); self.assertEqual(m.button(), ["stop"])


class Audio(unittest.TestCase):
    def test_cut_at_pause(self):
        x = np.random.default_rng(0).normal(0, .1, 20 * RATE).astype(np.float32); x[9 * RATE:9 * RATE + 4000] = 0
        self.assertTrue(9 * RATE <= split_at(x) <= 9 * RATE + 4000); self.assertIsNone(split_at(x[:6 * RATE]))
    def test_silence(self):
        self.assertTrue(is_silent(np.zeros(RATE))); self.assertFalse(is_silent(np.full(RATE, .1)))
        noise = np.random.default_rng(1).normal(0, .001, 3 * RATE)
        self.assertTrue(is_silent(noise))  # a quiet room
        noise[RATE:2 * RATE] *= 5  # someone speaks into a quiet microphone
        self.assertFalse(is_silent(noise))


class Text(unittest.TestCase):
    def test_roman(self):
        for a, b in {"उद्या meeting आहे": "udya meeting aahe", "मला report पाठव": "mala report pathav", "करना": "karna", "घर": "ghar", "मेरा order कब आएगा": "mera order kab aaega",
                     "नमस्ते": "namaste", "फ़ोन": "fon", "समझ": "samajh"}.items():
            self.assertEqual(to_roman(a), b)
    def test_marks(self):
        self.assertEqual(tidy("hello full stop how are you question mark"), "Hello. How are you?")
        self.assertEqual(tidy("उद्या ये comma मग बोलू पूर्णविराम"), "उद्या ये, मग बोलू.")
        self.assertEqual(tidy("first new line second"), "First\nSecond")
        self.assertEqual(tidy("i think i'm late"), "I think I'm late")
    def test_enter(self):
        from boltype.core import enter_said
        for a, b in {"I'm coming, press enter": "I'm coming", "Send it. Press Enter.": "Send it", "मी येतो press enter": "मी येतो", "मी येतो एंटर दाबा": "मी येतो", "मैं आ रहा हूँ एंटर दबाओ।": "मैं आ रहा हूँ", "press enter": ""}.items():
            self.assertEqual(enter_said(a), (b, True))
        for a in ("press enter to start", "the enterprise", "please enter", "compress enter", "you press entering"):
            self.assertEqual(enter_said(a), (a, False))
        for word in ("inter", "entre", "एंतर", "इंतर", "अंटर", "ॲंटर", "अँटर"):
            self.assertEqual(enter_said(f"Ready hit {word}"), ("Ready", True))
            self.assertEqual(enter_said(f"Ready {word} दाब"), ("Ready", True))
            self.assertEqual(enter_said(word), (word, False))
        self.assertEqual(enter_said("Ready, press enter. Press enter!"), ("Ready", True))
        for a in ("hello present her", "press the center", "enter", "he told me to press enter and wait"):
            self.assertEqual(enter_said(a), (a, False))
    def test_shortcuts(self):
        from boltype.win import parse_shortcut
        self.assertEqual([parse_shortcut(x) for x in ("Ctrl+Alt+Z", "Ctrl+Shift+F9", "Alt+Shift+5")], [(3, 0x5A), (6, 0x78), (5, 0x35)])
        for x in ("", "Z", "Ctrl+Z", "Win+Ctrl+Z", "Ctrl+Alt", "Ctrl+Shift+Alt+2", "Ctrl+Alt+F13", "Ctrl+Alt+Del", "Ctrl+Alt+Z, Ctrl+Alt+X", "Ctrl+Alt+é"):
            self.assertIsNone(parse_shortcut(x), x)
    def test_backup(self):
        import json, tempfile
        from boltype.app import Store
        a, b = Store(tempfile.mkdtemp()), Store(tempfile.mkdtemp())
        a.data.update(dictionary=["Pune"], corrections=[["git hub", "GitHub"]], theme="dark", shortcuts={"again": "Ctrl+Shift+Q"}, copy_to="C:/secret", drive=True); b.data["dictionary"] = ["Latur"]
        d = json.loads(json.dumps(a.backup())); self.assertNotIn("secret", json.dumps(d)); self.assertTrue(b.restore(d))
        self.assertEqual((b["dictionary"], b["corrections"], b["theme"], b["shortcuts"]), (["Latur", "Pune"], [["git hub", "GitHub"]], "dark", {"again": "Ctrl+Shift+Q"}))
        for bad in ([], {}, {"boltype": 1}, {"boltype": 1, "settings": []}):
            self.assertFalse(b.restore(bad))
        before = json.dumps(b.data); b.restore({"boltype": 1, "settings": {"mode": "xx", "key": "Q", "dictionary": [1], "corrections": [["a"]], "shortcuts": {"again": 5}, "styles": {"chat": None}, "roman": "yes", "drive": True}}); self.assertEqual(json.dumps(b.data), before)
    def test_find_meetings(self):
        from boltype.meeting import folders, search
        d = lambda t, f, s: {"title": t, "folder": f, "summary": "", "notes": "", "lines": [{"who": "You", "text": s}]}
        a, b, c = d("One", "College", "exam on Friday"), d("Two", "work", "बजेट पाच हजार"), {k: v for k, v in d("Three", "", "friday lunch").items() if k != "folder"}
        self.assertEqual(folders([a, b, c]), ["College", "work"])
        self.assertEqual(search([a, b, c], "friday"), [a, c]); self.assertEqual(search([a, b, c], "FRIDAY exam"), [a]); self.assertEqual(search([a, b, c], "बजेट"), [b])
        self.assertEqual(search([a, b, c], "", "work"), [b]); self.assertEqual(search([a, b, c]), [a, b, c])

    def test_ask_all_meetings(self):
        from boltype import meeting as M
        from unittest.mock import Mock
        def saved(i, title, notes="", lines=(), folder="Work"):
            return {"id": str(i), "started": f"2025-01-{i:02d} 12:00", "title": title,
                    "notes": notes, "summary": "", "lines": [{"who": "You", "text": line} for line in lines], "folder": folder}
        common = [saved(i, "Review", lines=["budget " + "draft " * 100] * 4) for i in range(1, 8)]
        match = saved(8, "Review", notes="पुणे budget approved")
        other = saved(9, "Pune", notes="Pune budget rejected", folder="Other")
        editor = Mock()
        editor.write.return_value = "Approved in Review (2025-01-08)."
        reply, passages, sources = M.ask_all([*common, match, other], "What about the Pune budget?", editor, "Work")
        self.assertEqual((reply, passages), (editor.write.return_value, ""))
        self.assertEqual([source[0] for source in sources], ["8", "7", "6", "5", "4"])
        prompt, evidence, _ = editor.write.call_args.args
        self.assertIn("only from the supplied passages", prompt)
        self.assertIn("पुणे budget approved", evidence)
        self.assertNotIn("rejected", evidence)
        self.assertLessEqual(len(evidence.split("\n\nQUESTION:", 1)[0].split()) - 1, 1100)
        editor.reset_mock()
        self.assertEqual(M.ask_all(common, "What did they say?", editor), (M.NOT_FOUND, "", []))
        editor.write.assert_not_called()
        for unavailable in (None, Mock(**{"write.return_value": None})):
            reply, passages, sources = M.ask_all([match], "पुणे बद्दल काय?", unavailable)
            self.assertEqual(reply, M.NEEDS_SERVER)
            self.assertIn("2025-01-08", passages)
            self.assertEqual(len(sources), 1)

    def test_meeting_catch_up(self):
        from boltype import meeting as M
        from unittest.mock import Mock
        editor = Mock(**{"write.return_value": "- A\n- B\n- C"})
        lines = [{"at": at, "who": "Speaker 1", "text": f"{word} " + "test " * 12}
                 for at, word in ((100, "old"), (500, "middle"), (800, "recent"), (901, "future"))]
        for minutes, expected in ((5, ("recent",)), (15, ("old", "middle", "recent")), (0, ("old", "middle", "recent"))):
            self.assertEqual(M.catch_up(lines, 900, minutes, editor, "Hindi"), editor.write.return_value)
            prompt, evidence, _ = editor.write.call_args.args
            self.assertIn("3 to 5 short bullet points in Hindi", prompt)
            self.assertEqual(tuple(w for w in ("old", "middle", "recent", "future") if w in evidence), expected)
        editor.reset_mock()
        self.assertIn("isn't enough text", M.catch_up(lines[:1], 900, 5, editor, "Hindi"))
        editor.write.assert_not_called()

    def test_meeting_editor_waits_for_dictation(self):
        from boltype.remote import Editor
        from unittest.mock import Mock, patch
        editor = Editor("fake", "fake")
        editor.process = Mock()
        editor.process.poll.return_value = None
        editor._answer = Mock(side_effect=[{"text": "dictation"}, {"text": "meeting"}])
        dictating = True

        def finish_dictation(_):
            nonlocal dictating
            self.assertTrue(dictating)
            self.assertEqual(editor.ask({"dictation": True}, wait=0), "dictation")
            dictating = False

        with patch("boltype.remote.time.sleep", finish_dictation):
            self.assertEqual(editor.write("Task", "Passages", 10, busy=lambda: dictating), "meeting")
        calls = editor.process.stdin.write.call_args_list
        self.assertIn(b"dictation", calls[0].args[0])
        self.assertIn(b"Passages", calls[1].args[0])

    def test_rewrite_meeting_keeps_completed_items(self):
        from boltype import meeting as M
        from unittest.mock import Mock
        data = {"title": "Old", "summary": "SUMMARY\nOld notes\n\nTO DO\n- [x] Review the draft", "notes": "Own notes",
                "lines": [{"who": "Speaker 3", "at": 10, "text": "test " * 15}]}
        before = data.copy()
        valid = "TITLE: बैठक\n\nSUMMARY\nमसुदा तयार आहे.\n\nTO DO\n- [x:1] मसुदा तपासा\nEND OF SUMMARY"
        for broken in (None, valid.split("\nEND")[0], valid.replace("[x:1]", "[x:2]"), valid.replace("मसुदा तयार आहे.", "The draft is ready.")):
            self.assertIsNone(M.rewrite(data, Mock(**{"write.return_value": broken}), "Marathi"))
        editor = Mock(**{"write.return_value": valid})
        updated = M.rewrite(data, editor, "Marathi")
        self.assertEqual(updated["title"], "बैठक")
        self.assertIn("- [x] मसुदा तपासा", updated["summary"])
        prompt, evidence, _ = editor.write.call_args.args
        self.assertIn("Marathi", prompt)
        self.assertIn("Speaker 3", evidence)
        self.assertIn("1. Review the draft", evidence)
        self.assertNotIn(data["notes"], evidence)
        self.assertEqual(data, before)
    def test_words(self):
        import time
        self.assertEqual(replace_heard([("git hub", "GitHub")], "open Git Hub now"), "open GitHub now")
        self.assertEqual(apply_dictionary(["Pune"], "मी पुणे ला जातो"), "मी Pune ला जातो")
        self.assertEqual(apply_dictionary(["Kubernetes"], "use kubernetis here"), "use Kubernetes here")
        self.assertEqual(apply_dictionary(["Claude"], "the cloud is big"), "the cloud is big")
        self.assertEqual(apply_dictionary(["Anna"], "and I ran"), "and I ran")
        names = ["Wispr Flow", "BolType", "GitHub", "Pune University"]
        for said, want in (
            ("use whisper flow today", "use Wispr Flow today"),
            ("try wisper flo now", "try Wispr Flow now"),
            ("open bol type, please", "open BolType, please"),
            ("bowl type's window", "BolType's window"),
            ("push to git hub\nand test गिट हब", "push to GitHub\nand test GitHub"),
            ("studying at पुणे युनिव्हर्सिटी.", "studying at Pune University."),
        ):
            self.assertEqual(apply_dictionary(names, said), want)
        for stay in ("whisper to me", "the flow is good", "what type of ball", "git, hub"):
            self.assertEqual(apply_dictionary(names, stay), stay)
        extra = ["Wispr Flow", "Antigravity", "Hanumantrao"]
        for said, want in (
            ("whisper flow or not", "Wispr Flow or not"),
            ("whisperflow", "Wispr Flow"),
            ("open anti gravity so we can", "open Antigravity so we can"),
            ("AntiGravity ला सांग", "Antigravity ला सांग"),
            ("Hanuman that day", "Hanuman that day"),
        ):
            self.assertEqual(apply_dictionary(extra, said), want)
        entries = names + [f"ProjectName{i}" for i in range(56)]
        text = " ".join(["this is an ordinary sentence with whisper flow and git hub today."] * 18)
        took = []
        for _ in range(5):  # the best of five: other programs may be busy
            t0 = time.perf_counter(); apply_dictionary(entries, text); took.append((time.perf_counter() - t0) * 1000)
        ms = min(took)
        self.assertLess(ms, 20.0, f"apply_dictionary took {ms:.1f} ms")

    def test_dictionary_keeps_neighbours(self):
        names = ["Antigravity"]
        self.assertEqual(apply_dictionary(names, "ChatGPT as well as Anti-Gravity do it"),
                         "ChatGPT as well as Antigravity do it")
        for word in ("or", "the", "a", "ला", "आणि"):
            with self.subTest(word=word):
                self.assertEqual(apply_dictionary(names, f"{word} anti gravity {word}"),
                                 f"{word} Antigravity {word}")
        self.assertEqual(apply_dictionary(names, "use a enti-gravity i think"),
                         "use a Antigravity i think")
        self.assertEqual(apply_dictionary(names, "use anti gravit o please"),
                         "use Antigravity o please")

    def test_dictionary_initial_vowels(self):
        names = ["Antigravity", "Anthropic", "ElevenLabs", "Indrajit"]
        for heard in ("entegravity", "एंटिग्रैविटी"):
            self.assertEqual(apply_dictionary(names, f"use {heard} now"), "use Antigravity now")
        for entries, said in ((names, "use bntigravity now"), (["Anther"], "ether"),
                              (["Antigen"], "entigen")):
            self.assertEqual(apply_dictionary(entries, said), said)
        for said in (
            "an apple and an orange are alongside each other under the umbrella",
            "ordinary everyday evening early elegant immense integrity electric attractive",
            "atmosphere alligator alternative energetic enough elephant eleven laboratory",
            "आज अभी आओ और अपने आप अंदर इधर उधर अपना आम अनार अच्छा इंसान अधिकार उत्तर",
            "आई आज आणि उद्या इकडे तिकडे अंतर अंगण आठवण अकरा इंद्रधनुष्य उत्कृष्ट अभ्यास उपयोग",
        ):
            self.assertEqual(apply_dictionary(names, said), said)

    def test_english_stretch_in_a_mixed_sentence(self):
        for a, b in (("नहीं हां एवढी तीन Audio there इज no cinematography there इज नो camera angles", "नहीं हां एवढी तीन Audio there is no cinematography there is no camera angles"),
                     ("हे बघ fair bro Iट should बी automatically done", "हे बघ fair bro it should be automatically done")):
            self.assertEqual(english_words(a), b)
        for a in ("मी meeting attend करतो आहे", "आता Google Meet मी use करतो", "ही video बघ", "हे काम मी बी करतो", "मला हा नो entry चा board दिसला"):
            self.assertEqual(english_words(a), a)

    def test_english_in_devanagari(self):
        from boltype.core import english_words as e
        for a, b in (("Also one more thing इज दैट द movement शुड बी like real", "Also one more thing is that the movement should be like real"),
                     ("इट शुड बी real life", "It should be real life"), ("शी is also a doctor", "She is also a doctor"),
                     ("they already told मी that you have to pay", "they already told me that you have to pay"), ("Make it yourself just tell मी", "Make it yourself just tell me"),
                     ("वी यू नीड टू work on द movement", "We you need to work on the movement")):
            self.assertEqual(e(a), b)
        for a in ("मी meeting attend करतो आहे", "आता मी 1 meeting चालू केली", "Google Meet मी use करतो", "मी will do it आणि सांगतो", "Okay mi kay kartoy", "ही बघ video", "मी ready",
                  "वी आर", "हा दोन्ही model download कर", "जो collar है हा collar नहीं", "त्याच्या through आपण"):
            self.assertEqual(e(a), a)

    def test_short_marathi_clause_in_english_dictation(self):
        self.assertEqual(english_words("Everything is set up. मी ready."), "Everything is set up. मी ready.")
        self.assertEqual(english_words("मी ready."), "मी ready.")

    def test_dictionary_initial(self):
        self.assertEqual(apply_dictionary(["Robert K"], "talk to Robert K today"), "talk to Robert K today")

    def test_numbered_labels(self):
        for said in ("room number one is upstairs room number two is downstairs",
                     "ticket number one is open ticket number two is closed",
                     "platform number one is closed number two is open",
                     "खोली नंबर एक इथे आहे नंबर दोन तिथे आहे"):
            self.assertEqual(listed(said), said)
        self.assertEqual(listed("shopping list number one buy milk number two call Ravi"),
                         "shopping list\n1. Buy milk\n2. Call Ravi")

    def test_paragraphs_and_ordinals(self):
        from boltype.core import listed, paragraphs
        self.assertEqual(paragraphs("Short text. Just two sentences."), "Short text. Just two sentences.")
        already = "Word " * 70 + "\nNext line."
        self.assertEqual(paragraphs(already), already)
        no_marks = " ".join(["word"] * 80)
        self.assertEqual(paragraphs(no_marks), no_marks)
        long_text = (
            "Dr. Sharma arrived at 9 in the morning and checked the server version 3.5 carefully. "
            "He asked about e.g. the logs from yesterday and the response times during lunch. "
            "Everyone agreed the update ran smoothly across the main office and the lab machines. "
            "However, the backup job took longer than expected when three large folders synced at once. "
            "We need to inspect the disk speed and clean out old temporary files before Friday. "
            "Finally, the team scheduled a short review next Monday to confirm everything stays steady."
        )
        out = paragraphs(long_text)
        self.assertIn("\n\n", out)
        self.assertEqual(out.split(), long_text.split())
        self.assertNotIn("Dr.\n", out); self.assertNotIn("e.g.\n", out); self.assertNotIn("3.\n", out)
        self.assertEqual(listed("First open the app, second pick your language, third start speaking."), "1. Open the app\n2. Pick your language\n3. Start speaking.")
        self.assertEqual(listed("Firstly check the mic. Secondly set the mode. Thirdly tap the key."), "1. Check the mic.\n2. Set the mode.\n3. Tap the key.")
        self.assertEqual(listed("पहिलं पाणी गरम करा, दुसरं चहा पावडर टाका, तिसरं दूध घाला."), "1. पाणी गरम करा\n2. चहा पावडर टाका\n3. दूध घाला.")
        self.assertEqual(listed("पहिला मुद्दा वेळ पाळा, दुसरा मुद्दा नीट ऐका, तिसरा मुद्दा नोंद घ्या."), "1. मुद्दा वेळ पाळा\n2. मुद्दा नीट ऐका\n3. मुद्दा नोंद घ्या.")
        self.assertEqual(listed("पहला काम रिपोर्ट भेजो, दूसरा काम मेल चेक करो, तीसरा काम कॉल करो."), "1. काम रिपोर्ट भेजो\n2. काम मेल चेक करो\n3. काम कॉल करो.")
        self.assertEqual(listed("पहली बात समय पर आओ, दूसरी बात ध्यान से सुनो, तीसरी बात नोट्स बनाओ."), "1. बात समय पर आओ\n2. बात ध्यान से सुनो\n3. बात नोट्स बनाओ.")
        for stay in ("First open it, second close it.", "He was the first person and the second person and the third person."):
            self.assertEqual(listed(stay), stay)

    def test_screen_names_and_code_words(self):
        from boltype.context import identifiers_in, names_in
        from boltype.core import apply_names, code_words
        real = lambda w: w.lower() in {"hello", "today", "cloud", "will", "mark", "may", "rose", "street", "camel", "main", "meet"}
        found = names_in("Hello today Rahul Deshmukh works at GitHub with iPhone. WARNING CONSTANT 12345 a@b.com https://example.com/FooBar", real)
        self.assertIn("Rahul", found); self.assertIn("Deshmukh", found); self.assertIn("Rahul Deshmukh", found)
        self.assertIn("GitHub", found); self.assertIn("iPhone", found)
        self.assertNotIn("Hello", found); self.assertNotIn("WARNING", found); self.assertNotIn("CONSTANT", found)
        self.assertNotIn("FooBar", found); self.assertNotIn("12345", found)
        self.assertEqual(names_in("Santole arrived today.", real), ["Santole"])
        self.assertEqual(names_in("Settings Project Timeline Main Monday", lambda w: w.lower() in {"settings", "project", "timeline", "main", "monday"}), [])
        self.assertEqual(names_in("Santole arrived today."), [])
        self.assertEqual(names_in("Santole arrived today.", lambda w: None), [])
        self.assertEqual(apply_names(["Will", "Mark", "May", "Rose"], "I will meet mark in may", real), "I will meet mark in may")
        self.assertEqual(apply_names(["Rahul", "GitHub"], "call rahul on github", real), "call Rahul on GitHub")
        self.assertEqual(apply_names(["Claude"], "the cloud is big", real), "the cloud is big")
        self.assertEqual(apply_names(["Rahul"], "call rahul today", real), "call Rahul today")
        self.assertEqual(apply_names(["Santole"], "call santol today", real), "call Santole today")
        self.assertEqual(apply_names(["Cat"], "the cat sat", real), "the cat sat")
        self.assertEqual(apply_names(["Rahul Deshmukh"], "call rahul deshmukh today", real), "call Rahul Deshmukh today")
        self.assertEqual(apply_names(["Rahul"], "call rahul deshmukh today", real), "call Rahul deshmukh today")
        self.assertEqual(code_words("camel case user name"), "userName")
        self.assertEqual(code_words("snake case total price"), "total_price")
        self.assertEqual(code_words("pascal case order list"), "OrderList")
        self.assertEqual(code_words("kebab case main menu"), "main-menu")
        self.assertEqual(code_words("dash case main menu"), "main-menu")
        self.assertEqual(code_words("constant case max size"), "MAX_SIZE")
        self.assertEqual(code_words("all caps max size"), "MAX_SIZE")
        self.assertEqual(code_words("camel case user name is empty"), "userName is empty")
        self.assertEqual(code_words("at main dot py"), "@main.py")
        self.assertEqual(code_words("tag main dot py"), "@main.py")
        self.assertEqual(code_words("main dot py"), "main.py")
        for stay in ("the camel is big", "look at main street", "at 3 dot 5"):
            self.assertEqual(code_words(stay), stay)
        idents = identifiers_in("def calc(userName, total_price):\n    return userName + total_price")
        self.assertIn("userName", idents); self.assertIn("total_price", idents)
        self.assertEqual(code_words("set user name to total price", idents), "set userName to total_price")
        self.assertEqual(code_words("set user name", ["userName", "user_name"]), "set user name")

    def test_period_after_identifier(self):
        self.assertEqual(code_words("set user name. Then save.", ["userName"]), "set userName. Then save.")
        self.assertEqual(code_words("set user name.other", ["userName"]), "set user name.other")

    def test_context_matches_dictation_and_window(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import app
        front = (11, 3)
        reader = Mock(read=Mock(return_value="call Santole and set userName"), real_word=Mock(return_value=False))
        with patch("boltype.learn.Reader", return_value=reader), patch.object(app.win, "title_of", return_value=""):
            context = app.Context(lambda: front)
            ticket = context.look()
            self.assertEqual(context.identifiers(ticket, 11, timeout=2), ["userName"])
            self.assertEqual(context.spell("call santol", ticket, 11), "call Santole")
            front = (12, 3)  # another window of the same program
            self.assertEqual(context.spell("call santol", ticket, 12), "call santol")
            self.assertEqual(context.identifiers(ticket, 12), [])
            d = dict(app.DEFAULTS, code=True, screen_names=True, grammar=False, learn=False, learn_voice=False)
            c = SimpleNamespace(_piece=Mock(), store=Mock(data=d), context=context, style=Mock(return_value=("work", "")),
                                last_window=None, keys=Mock(), finished=Mock())
            with patch.object(app.win, "target", return_value=(12, "code.exe", None)), patch.object(app.win, "type_text", return_value=True) as paste:
                app.Controller._last(c, {"context": ticket, "edit": None, "texts": ["set user name to snake case total price."]}, None)
                paste.assert_called_once_with("Set user name to total_price.", "code.exe")
            current = context.look()
            self.assertEqual(context.identifiers(current, 12, timeout=2), ["userName"])
            front = (11, 3)
            self.assertEqual(context.identifiers(ticket, 11), [])

            def read_after_switch(_):
                nonlocal front
                front = (12, 3)
                return "call Santole and set userName"

            reader.read.side_effect = read_after_switch
            switched = context.look()
            self.assertTrue(context._done.wait(2))
            front = (11, 3)
            self.assertEqual(context.identifiers(switched, 11), [])
            self.assertEqual(context.spell("call santol", switched, 11), "call santol")

    def test_dictation_errors_do_not_restore_audio_again(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import app
        error = RuntimeError("transcription failed")
        s = {"recorder": Mock(), "cancelled": False}
        c = SimpleNamespace(session=s, quiet=Mock(), ticker=Mock(), _open_ahead=Mock(), inputs=Mock(),
                            inputs_changed=Mock(), _piece=Mock(side_effect=error), _change=Mock(side_effect=error), finished=Mock())
        c._end = lambda: app.Controller._end(c)
        c._close_dictation = lambda state: app.Controller._close_dictation(c, state)
        c._last = lambda *args: app.Controller._last(c, *args)
        c.mic_closed = SimpleNamespace(emit=lambda *args: app.Controller._mic_closed(c, *args))
        c.opener = c.worker = SimpleNamespace(submit=lambda fn, *args: fn(*args))
        with patch.object(app, "log"):
            app.Controller._finish(c, s)
            c.quiet.back.assert_called_once_with()
            c.finished.emit.assert_called_once_with(error, "", "")
            c.finished.reset_mock()
            app.Controller._ordered(c, ("old text", 11), "rewrite it")
            c.quiet.back.assert_called_once_with()
            c.finished.emit.assert_called_once_with(error, "", "")

    def test_quiet_retries_only_failed_sessions(self):
        import json, tempfile, threading
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import quiet

        exhausted = threading.Event()
        stuck = Mock()

        def fail(on):
            if not on:
                if stuck.call_count == 7:  # one mute, one restore, five retries
                    exhausted.set()
                raise OSError("unmute failed")

        stuck.side_effect = fail
        flaky = Mock(side_effect=[None, OSError("unmute failed"), None])
        gone, replacement, other = Mock(), Mock(), Mock()

        def session(sid, mute, app=""):
            return SimpleNamespace(id=sid, pid=2, active=True, muted=False, app=app, mute=mute)

        a, b, c = session("stuck", stuck), session("flaky", flaky), session("gone", gone, "player")
        cur = [a, b, c]
        sessions = Mock(side_effect=lambda: list(cur))
        self.assertEqual(quiet.RETRY_EVERY, 1)
        with tempfile.TemporaryDirectory() as folder, patch.object(quiet, "RETRY_EVERY", 0.025):
            path = os.path.join(folder, "quiet.json")
            q = quiet.Quiet(path, sessions=sessions, pid=99)
            try:
                q.hush(); q._jobs.join()
                cur[:] = [a, b, session("other", other)]
                q.back(); q._jobs.join()
                cur.append(session("reopened", replacement, "player"))
                self.assertTrue(exhausted.wait(3))
                self.assertFalse(threading.Event().wait(0.1))
                self.assertEqual([call.args for call in stuck.call_args_list], [(True,)] + [(False,)] * 6)
                self.assertEqual([call.args for call in flaky.call_args_list], [(True,), (False,), (False,)])
                self.assertEqual(sessions.call_count, 7)
                gone.assert_called_once_with(True)
                other.assert_not_called()
                replacement.assert_not_called()
                with open(path) as f:
                    self.assertEqual(set(json.load(f)), {"stuck", "gone"})
            finally:
                q.close()

    def test_quiet_restore(self):
        import json, tempfile
        from boltype.quiet import Quiet
        class Fake:
            def __init__(self, sid, muted, active, pid, app="", fail=0):
                self.id, self.muted, self.active, self.pid, self.app = sid, muted, active, pid, app
                self.fail, self.calls = fail, []
            def mute(self, on):
                if not on and self.fail > 0:
                    self.fail -= 1
                    raise OSError("unmute failed")
                self.muted = bool(on); self.calls.append(bool(on))
        s1, s2, s3, s4 = Fake("a", False, True, 2, "chrome"), Fake("b", True, True, 3, "spotify"), Fake("c", False, False, 4, "vlc"), Fake("self", False, True, 99, "boltype")
        path = os.path.join(tempfile.mkdtemp(), "quiet.json")
        q = Quiet(path, sessions=lambda: [s1, s2, s3, s4], pid=99)
        q.hush(); q.hush(); q._jobs.join()
        self.assertEqual((s1.muted, s2.muted, s3.muted, s4.muted), (True, True, False, False))
        saved = json.load(open(path))
        self.assertIsInstance(saved, dict); self.assertEqual(saved["a"]["app"], "chrome")
        s1.active = False  # still unmuted on back()
        q.back(); q._jobs.join()
        self.assertEqual((s1.muted, s2.muted), (False, True))
        self.assertFalse(os.path.exists(path))
        q.close(2)
        # Program closed while muted and started again with a new id gets its sound back; hush() still works with leftovers
        old = Fake("a1", False, True, 2, "chrome")
        other = Fake("o1", False, True, 5, "player")
        cur = [old, other]
        path2 = os.path.join(tempfile.mkdtemp(), "quiet.json")
        q2 = Quiet(path2, sessions=lambda: list(cur), pid=99)
        q2.hush(); q2._jobs.join()
        self.assertEqual((old.muted, other.muted), (True, True))
        cur[:] = [other]  # chrome closed while muted
        q2.back(); q2._jobs.join()
        self.assertFalse(other.muted)
        self.assertIn("a1", json.load(open(path2)))  # kept as leftover
        # hush() while leftover exists still mutes other active programs
        q2.hush(); q2._jobs.join()
        self.assertTrue(other.muted)
        self.assertIn("a1", json.load(open(path2)))
        q2.back(); q2._jobs.join()
        self.assertFalse(other.muted)
        # chrome restarted with a new session id (same app)
        restarted = Fake("a2", True, True, 12, "chrome")
        cur[:] = [restarted, s2]  # s2 was muted by the user
        q2.back(); q2._jobs.join()
        self.assertEqual((restarted.muted, s2.muted), (False, True))
        self.assertFalse(os.path.exists(path2))
        q2.close(2)
        # Unmute fails first and works the second time
        flaky = Fake("f1", False, True, 8, "appf", fail=1)
        path3 = os.path.join(tempfile.mkdtemp(), "quiet.json")
        q3 = Quiet(path3, sessions=lambda: [flaky, s2], pid=99)
        q3.hush(); q3._jobs.join()
        self.assertTrue(flaky.muted)
        q3.back(); q3._jobs.join()
        self.assertTrue(flaky.muted)
        self.assertIn("f1", json.load(open(path3)))
        q3.back(); q3._jobs.join()
        self.assertEqual((flaky.muted, s2.muted), (False, True))
        self.assertFalse(os.path.exists(path3))
        q3.close(2)
        # Busy means no muting (both True and raising)
        m1 = Fake("m1", False, True, 10, "music")
        path4 = os.path.join(tempfile.mkdtemp(), "quiet.json")
        q4 = Quiet(path4, sessions=lambda: [m1], pid=99, busy=lambda: True)
        q4.hush(); q4._jobs.join()
        self.assertFalse(m1.muted)
        q4.close(2)
        def boom():
            raise RuntimeError("mic check failed")
        q5 = Quiet(path4, sessions=lambda: [m1], pid=99, busy=boom)
        q5.hush(); q5._jobs.join()
        self.assertFalse(m1.muted)
        q5.close(2)
        # Crash recovery with old list file format
        s5 = Fake("z", True, False, 7, "appz")
        with open(path, "w") as f:
            json.dump(["z"], f)
        q6 = Quiet(path, sessions=lambda: [s5, s2], pid=99)
        q6.close(2)
        self.assertEqual((s5.muted, s2.muted), (False, True))
        self.assertFalse(os.path.exists(path))


class DictationFeatures(unittest.TestCase):
    def test_sentence_fit(self):
        examples = [
            ("Bring it.", "Please", " tomorrow", " bring it"),
            ("Bring it.", "", "", "Bring it."),
            ("Bring it.", "Thanks. ", "", "Bring it."),
            ("Bring it.", "Thanks? ", "", "Bring it."),
            ("Bring it.", "Thanks! ", "", "Bring it."),
            ("Bring it.", "धन्यवाद। ", "", "Bring it."),
            ("Bring it.", "Thanks\n  ", "", "Bring it."),
            ("Some tea.", "(", ")", "Some tea."),
            ("Some tea.", "“", "”", "Some tea."),
            ("Some tea.", "–", "", "Some tea."),
            ("Some tea.", "/", "", "Some tea."),
            ("Some tea.", "@", "", "Some tea."),
            ("Some tea.", "#", "", "Some tea."),
            ("Bring it.", "Please ", " , then leave", "bring it"),
            ("Bring it...", "Please ", " then leave", "bring it..."),
            ("Bring it.", "Please ", "Then leave", "bring it. "),
            ("Bring it.", "Please;", "tomorrow", " bring it "),
            ("Bring it.", "Please,", "", " bring it."),
            ("Bring it.", "Please (now)", "", " bring it."),
            ("Bring it.", "At 42", "17", " bring it. "),
            ("1. Bring it.\n2. Leave.", "Please ", "", "1. Bring it.\n2. Leave."),
            ("अगदी लवकर।", "मी येईन", "उद्या", " अगदी लवकर "),
            ("पुन्हा भेटू.", "आज", " , मग जाऊ", " पुन्हा भेटू"),
            ("हिंदी में।", "बोलो ", "फिर से", "हिंदी में "),
            ("हाँ।", "ठीक है। ", "", "हाँ।"),
            ("Keep मराठी.", "Please ", " tomorrow", "Keep मराठी"),
        ]
        for said, before, after, expected in examples:
            with self.subTest(said=said, before=before, after=after):
                self.assertEqual(fit(said, before, after), expected)
        for word in ("I", "I'm", "I’ll", "I've", "I'd", "GitHub", "NASA", "Pune", "Rahul Deshmukh"):
            self.assertEqual(fit(word, "and ", "", {"Pune", "Rahul Deshmukh"}), word)
        for mark in ",.?!;:)":
            self.assertEqual(fit(mark, "word", ""), mark)
        for before, after in ((None, "word"), ("word", None), (None, None)):
            self.assertEqual(fit("Keep this.", before, after), "Keep this.")
        expected = fit("Bring it.", "Please", "tomorrow")
        self.assertEqual(fit(" Bring it.", "Please", "tomorrow"), expected)
        self.assertEqual(fit(expected, "Please", "tomorrow"), expected)
        self.assertEqual(fit("Bring it. ", "Please ", " tomorrow"), "bring it ")

    def test_empty_reason(self):
        self.assertEqual(empty_reason(np.zeros(RATE), short=True), "Hold the key while you speak")
        self.assertEqual(empty_reason(np.zeros(RATE)), "The microphone sends no sound")
        self.assertEqual(empty_reason(np.full(RATE, .001)), "I couldn't hear you. Speak a little closer")
        self.assertEqual(empty_reason(np.full(RATE, .2)), "I heard sound but no words")
        self.assertEqual(empty_reason(np.array([])), "Didn't hear anything")

    def test_language_shortcut_sequences(self):
        from threading import RLock
        from unittest.mock import patch
        from boltype import win
        ctrl, left_ctrl, alt, altgr, shift = 0xA3, 0xA2, 0xA4, 0xA5, 0xA0
        f8, c, l, z = 0x77, ord("C"), ord("L"), ord("Z")

        def replay(events, trigger=ctrl, shortcut="Ctrl+Alt+L"):
            actions = []
            k = win.KeyListener.__new__(win.KeyListener)
            k.vk, k.on_action, k.machine, k.lock = trigger, actions.append, KeyGestures(), RLock()
            k.mods, k.language_key = set(), win.parse_shortcut(shortcut)
            k.held_mods, k._capture, k._ignore_until_up, k._pair_active = set(), None, set(), False
            k.language_down, k.stop_on_release, k.typed_since = None, False, False
            for at, vk, down in events:
                with patch.object(win.time, "monotonic", return_value=at):
                    k.hotkey(vk) if down is None else k.handle(vk, down)
            return actions

        self.assertEqual(replay([(0, ctrl, True), (1, ctrl, False)]), ["start", "stop"])
        self.assertEqual(replay([(0, ctrl, True), (.38, ctrl, False)]), ["start", "stop_short"])
        self.assertEqual(replay([(0, ctrl, True), (.1, ctrl, False), (.2, ctrl, True), (.3, ctrl, False),
                                 (2, ctrl, True), (2.1, ctrl, False)]), ["start", "tap", "start", "keep", "stop"])
        self.assertEqual(replay([(0, ctrl, True), (.1, c, True), (.2, c, False), (.3, ctrl, False)]), ["start", "discard"])
        self.assertEqual(replay([(0, left_ctrl, True), (.1, alt, True), (.2, z, True),
                                 (.2, win.HOTKEYS["again"], None), (.3, z, False), (.4, alt, False), (.5, left_ctrl, False)]), ["again"])
        change = [(0, ctrl, True), (.2, alt, True), (.3, l, True), (.3, win.HOTKEYS["language"], None),
                  (.4, l, True), (.5, l, False), (.6, alt, False), (1, ctrl, False)]
        self.assertEqual(replay(change), ["start", "language", "stop"])
        self.assertEqual(replay(change, shortcut=""), ["start", "discard"])
        self.assertEqual(replay([(0, ctrl, True), (.1, ctrl, False), (.2, ctrl, True), (.3, ctrl, False),
                                 (1, ctrl, True), (1.1, alt, True), (1.2, l, True), (1.3, l, False),
                                 (1.4, alt, False), (1.5, ctrl, False), (2, ctrl, True), (2.1, ctrl, False)]),
                         ["start", "tap", "start", "keep", "language", "stop"])
        german = [(0, ctrl, True), (.1, left_ctrl, True), (.2, altgr, True), (.3, l, True),
                  (.3, win.HOTKEYS["language"], None), (.4, l, False), (.5, altgr, False), (.6, left_ctrl, False), (1, ctrl, False)]
        self.assertEqual(replay(german), ["start", "stop"])
        self.assertEqual(replay(german, shortcut=""), ["start", "stop"])
        self.assertEqual(replay([(0, f8, True), (.1, left_ctrl, True), (.2, shift, True), (.3, l, True),
                                 (.4, l, False), (.5, shift, False), (.6, left_ctrl, False), (1, f8, False)],
                                trigger=f8, shortcut="Ctrl+Shift+L"), ["start", "language", "stop"])

    def test_cancel_is_silent_and_keeps_no_cancelled_audio(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from boltype.app import Controller
        s = {"recorder": Mock()}
        c = SimpleNamespace(session=s, _end=Mock(return_value=s), set=Mock(), _keep_recording=Mock(), show=Mock())
        Controller.handle(c, "discard")
        self.assertTrue(s["cancelled"])
        c._end.assert_called_once_with()
        c.set.assert_called_once_with("idle")
        c._keep_recording.assert_not_called()
        c.show.assert_not_called()

    def test_surrounding_text_is_read_only_for_the_matching_window(self):
        from unittest.mock import Mock, patch
        from boltype.context import Context
        start = (11, 3)
        front = start
        reader = Mock(around=Mock(return_value=("Please ", " tomorrow")))
        with patch("boltype.learn.Reader", return_value=reader):
            context = Context(lambda: front)
            ticket = context.look(scan=False)
            self.assertEqual(context.around(ticket, 11), ("Please ", " tomorrow", []))
            front = (12, 3)
            self.assertIsNone(context.around(ticket, 11))
            reader.around.assert_called_once()
            front = start

            def read_then_switch(*_):
                nonlocal front
                front = (12, 3)
                return "", ""

            reader.around.side_effect = read_then_switch
            self.assertIsNone(context.around(ticket, 11))

    def test_fit_and_language_backup(self):
        from tempfile import TemporaryDirectory
        from boltype import app, win
        with TemporaryDirectory() as a, TemporaryDirectory() as b:
            old, new = app.Store(a), app.Store(b)
            old["shortcuts"] = {"again": ""}
            self.assertEqual(win.shortcut(old, "language"), "Ctrl+Alt+L")
            for key in ("Ctrl+Shift+L", ""):
                old["fit"], old["shortcuts"] = False, {"language": key}
                self.assertTrue(new.restore(old.backup()))
                self.assertFalse(new["fit"])
                self.assertEqual(win.shortcut(new, "language"), key)

    def test_retry_and_expiry(self):
        from tempfile import TemporaryDirectory
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import app

        with TemporaryDirectory() as folder:
            store = app.Store(folder)
            store["dictionary"] = ["Claude"]
            clipboard = Mock()
            engine = SimpleNamespace(transcribe=Mock(return_value=("मी येईन.", "mr")))
            c = SimpleNamespace(store=store, engine=engine, phase="idle", session=None, changed=Mock(),
                                recording_timer=Mock(), show=Mock(), retried=Mock(), finished=Mock())
            for name in ("_keep_recording", "can_retry", "retry", "_retry", "_strong", "_piece", "_last", "_deliver_retry", "clear_recording"):
                setattr(c, name, getattr(app.Controller, name).__get__(c))
            c.set = lambda phase: setattr(c, "phase", phase)
            c.worker = SimpleNamespace(submit=lambda fn, *args: fn(*args))
            c.retried.emit.side_effect = c._deliver_retry
            head = np.full(RATE, .2, dtype=np.float32)
            tail = np.zeros(RATE, dtype=np.float32)
            with patch.object(app.time, "monotonic", return_value=10), patch.object(app.win, "type_text") as paste, patch.object(app, "log") as log, \
                    patch.object(app.QGuiApplication, "clipboard", return_value=clipboard):
                c._keep_recording({"chunks": [head]}, tail)
                c.recording_timer.start.assert_called_once_with(600000)
                self.assertTrue(c.can_retry())
                engine.transcribe.return_value = "", None
                c.retry("hi")
                c.retried.emit.assert_called_with("", "", "I heard sound but no words")
                self.assertTrue(c.can_retry())
                engine.transcribe.return_value = "मी येईन.", "mr"
                c.retry("mr")
                audio, mode, hint = engine.transcribe.call_args.args
                np.testing.assert_array_equal(audio, np.concatenate([head, tail]))
                self.assertEqual((audio.dtype, mode, hint), (np.float32, "mr", None))
                clipboard.setText.assert_called_with("मी येईन.")
                c.show.assert_called_with("Copied. Press Ctrl+V to insert it")
                self.assertEqual(store.history[0]["text"], "मी येईन.")
                self.assertEqual(store["drive_waiting"], [store.history[0]["time"][:10]])
                self.assertIsInstance(log.call_args.args[0], AttributeError)
                engine.warm_editor = Mock(side_effect=RuntimeError("warm failed"))
                store["keep_history"] = False
                engine.transcribe.return_value = "मैं आऊँगा।", "hi"
                c.retry("hi")
                clipboard.setText.assert_called_with("मैं आऊँगा।")
                engine.warm_editor.assert_called_once_with()
                self.assertIsInstance(log.call_args.args[0], RuntimeError)
                self.assertEqual(len(store.history), 1)
                paste.assert_not_called()
                c.finished.emit.assert_not_called()
            with patch.object(app.time, "monotonic", return_value=609.99):
                self.assertTrue(c.can_retry())
            with patch.object(app.time, "monotonic", return_value=610):
                self.assertFalse(c.can_retry())
                c.clear_recording()
                self.assertIsNone(c.recording)
                c.recording_timer.stop.assert_called_once_with()
            with patch.object(app.time, "monotonic", return_value=620):
                c._keep_recording({"chunks": [np.zeros(121 * RATE, np.float32)]}, head)
                self.assertEqual(len(c.recording[1]), 120 * RATE)
                self.assertFalse(np.any(c.recording[1]))

    def test_language_switch_retries_only_other_modes(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from boltype import app
        c = SimpleNamespace(engine=SimpleNamespace(editor=None, transcribe=Mock(side_effect=[("अंत.", "mr"), ("", None), ("तिसरा.", "mr")])),
                            store=SimpleNamespace(data=dict(app.DEFAULTS)), style=Mock(return_value=("work", "")), retried=Mock(), finished=Mock())
        c._piece = app.Controller._piece.__get__(c)
        pieces = [np.zeros(i, np.float32) for i in (2, 3, 4, 5)]
        s = {"mode": "mr", "language": None, "cancelled": False, "edit": None, "retry": True, "profile": {},
             "texts": ["पहला.", "दुसरा.", "तीसरा."], "used_modes": ["hi", "mr", "hi"], "chunks": pieces[:3]}
        app.Controller._last(c, s, pieces[3])
        self.assertEqual(s["texts"], ["पहला.", "दुसरा.", "तिसरा.", "अंत."])
        calls = c.engine.transcribe.call_args_list
        self.assertEqual([len(call.args[0]) for call in calls], [5, 2, 4])
        self.assertTrue(all(call.args[1] == "mr" and not call.kwargs for call in calls))
        self.assertIn("तिसरा", c.retried.emit.call_args.args[0])
        s["cancelled"] = True
        app.Controller._last(c, s, pieces[3])
        self.assertEqual(c.engine.transcribe.call_count, 3)
        c.finished.emit.assert_not_called()


from unittest.mock import Mock

from boltype import remote


class GrammarWhileTalking(unittest.TestCase):
    ONE = "so we we should meet tomorrow morning and finish the report before the class."
    TWO = "then we can also check the budget and decide who presents the slides."

    def editor(self, clean=None):
        return Mock(problem="", clean=Mock(side_effect=clean or (lambda text, wait=1: text.replace("we we", "we").capitalize())))

    def test_only_the_rest_waits(self):
        e = self.editor(); g = remote.Grammar(e)
        g.early(self.ONE)  # it may still go on
        self.assertEqual(g.jobs, {})
        g.early(self.ONE + " " + self.TWO[:20])
        g.early(self.ONE + " " + self.TWO)
        self.assertEqual(list(g.jobs), [self.ONE])
        g.jobs[self.ONE].result(2)
        self.assertEqual(g.finish(self.ONE + " " + self.TWO + " Thank you."),
                         "So we should meet tomorrow morning and finish the report before the class. Then we can also check the budget and decide who presents the slides. Thank you.")
        self.assertEqual([c[0][0] for c in e.clean.call_args_list], [self.ONE, self.TWO])

    def test_changed_sentence_is_fixed_again(self):
        g = remote.Grammar(self.editor()); g.early(self.ONE + " And"); g.jobs[self.ONE].result(2)
        self.assertIn("exam", g.finish(self.ONE.replace("report", "exam")))

    def test_failed_part_is_tried_again_and_then_kept_as_said(self):
        said = []; e = self.editor()
        def fails(text, wait=1):
            e.problem = "the connection ended"
            return text
        e.clean.side_effect = fails
        g = remote.Grammar(e, said.append); g.early(self.ONE + " And"); g.jobs[self.ONE].result(2)
        self.assertEqual(g.finish(self.ONE), self.ONE)
        self.assertEqual(e.clean.call_count, 2)
        self.assertEqual(said, ["grammar skipped: the connection ended"])

    def test_cancelled_asks_nothing(self):
        e = self.editor(); g = remote.Grammar(e, cancelled=lambda: True); g.early(self.ONE + " And"); g.jobs[self.ONE].result(2)
        e.clean.assert_not_called()

    def test_whole_dictation(self):
        from types import SimpleNamespace
        from unittest.mock import patch
        e = self.editor(); e.clean_soon = Mock(side_effect=AssertionError("everything at once"))
        said = iter([self.ONE[:30], self.ONE[31:] + " Then", self.TWO[5:]])
        s = dict(recorder=Mock(), cancelled=False, mode="en", language=None, texts=[], chunks=[], used_modes=[], edit=None)
        c = SimpleNamespace(session=s, keys=Mock(typed_since=True), finished=Mock(), last_window=None, style=Mock(return_value=("other", "")),
                            store=Mock(data=dict(_app.DEFAULTS, grammar=True, screen_names=False, code=False, learn=False, learn_voice=False, fit=False)))
        c.engine = Mock(editor=e, transcribe=lambda *a, **k: (next(said), "en"))
        c._piece = lambda *a: _app.Controller._piece(c, *a)
        errors = []
        with patch.object(_app, "log", errors.append), patch.object(_app, "diary"), patch.object(_app.win, "target", return_value=(1, "app", None)), \
                patch.object(_app.win, "type_text", return_value=True) as typed:
            c._piece(s, np.zeros(RATE)); c._piece(s, np.zeros(RATE))
            self.assertEqual(len(s["grammar"].jobs), 1)  # corrected while the last sentence is still spoken
            s["ending"] = True
            _app.Controller._last(c, s, np.zeros(RATE))
        self.assertEqual(errors, [])
        self.assertIn("So we should meet", typed.call_args[0][0])
        self.assertEqual(e.clean.call_count, 2)

    def test_no_word_is_ever_lost(self):
        for text in (self.ONE, "Hi.", "Yes. " + self.TWO, " ".join([self.ONE, self.TWO] * 5) + " and then"):
            g = remote.Grammar(self.editor(lambda t, wait=1: t)); g.early(text)
            self.assertEqual(g.finish(text), text)


class ShortWait(unittest.TestCase):
    ONE = GrammarWhileTalking.ONE

    def test_grammar_that_would_be_late_is_not_waited_for(self):
        e = Mock(problem="", clean=Mock(side_effect=lambda text, wait=1: text.upper())); g = remote.Grammar(e)
        began = time.monotonic()
        self.assertEqual(g.finish(self.ONE, 0), self.ONE)
        self.assertLess(time.monotonic() - began, 0.3)
        e.clean.assert_not_called()

    def test_server_answer_that_comes_too_late(self):
        from boltype.engine import Engine
        stop = time.monotonic() + 0.2
        self.assertIsNone(Engine._until(lambda: time.sleep(2) or "late", lambda: stop))
        self.assertEqual(Engine._until(lambda: "soon", lambda: None), "soon")
        self.assertIsNone(Engine._until(lambda: 1 / 0, lambda: None))

    def together(self, got, seconds=1, by="server"):
        s = dict(before_last=(np.zeros(6 * RATE), (0, 6 * RATE), "en", "auto", "we should meet to"), place=(6 * RATE, 7 * RATE), by=[by], upload="up",
                 used_modes=["auto"], mode="auto", texts=["we should meet to"], stopped=time.monotonic())
        c = Mock(); c.engine.silent.return_value = False; c.engine.where = by; c.engine.transcribe.return_value = (got, "en")
        return _app.last_together(c, s, np.zeros(int(seconds * RATE))), s["texts"], c.engine.transcribe

    def test_meetings_are_cut_in_long_pieces(self):
        from boltype.core import cut_long, RATE
        talk, rest = lambda s: (np.random.default_rng(1).normal(0, .1, int(s * RATE))).astype(np.float32), lambda s: np.zeros(int(s * RATE), np.float32)
        self.assertIsNone(cut_long(np.concatenate([talk(8), rest(1), talk(8)])))  # the pause comes too early
        self.assertTrue(17 * RATE < cut_long(np.concatenate([talk(17), rest(1), talk(2)])) < 18 * RATE)
        self.assertIsNone(cut_long(talk(27))); self.assertTrue(15 * RATE < cut_long(talk(40)) <= 28 * RATE)

    def test_long_pieces_are_split_by_voice_ten_seconds_at_a_time(self):
        from boltype.core import RATE
        from boltype.meeting import turns
        x, asked = np.random.default_rng(1).normal(0, .1, 25 * RATE).astype(np.float32), []
        got = turns(x, lambda part: asked.append(len(part)) or [(0, len(part), None, 1)])
        self.assertLessEqual(max(asked), 10 * RATE); self.assertEqual(sum(asked), len(x))
        self.assertEqual((got[0][0], got[-1][1]), (0, len(x))); self.assertTrue(all(a[1] == b[0] for a, b in zip(got, got[1:])))

    def test_a_recorder_cuts_the_way_it_is_told(self):
        from boltype.core import cut_spoken, RATE
        from boltype.recorder import Recorder
        talk, rest = np.random.default_rng(1).normal(0, .1, 7 * RATE).astype(np.float32), np.zeros(RATE, np.float32)
        for cut, expected in ((None, 7.5), (cut_spoken, 15.5)):
            r = Recorder(lambda v: None); r.cut = cut or r.cut; r.parts = [talk, rest, talk, rest, talk[:RATE]]
            self.assertAlmostEqual(len(r.take()) / RATE, expected, delta=.3)

    def test_the_transcript_is_ready_for_another_ai(self):
        from boltype.meeting import for_ai
        text = for_ai({"title": "Budget", "started": "2027-01-01 10:00", "notes": "ask Asha", "lines": [{"at": 65, "who": "You", "text": "नमस्ते everyone"}]})
        self.assertIn("[1:05] You: नमस्ते everyone", text); self.assertIn("ask Asha", text); self.assertIn("to-dos", text)

    def test_short_lines_in_a_meeting_keep_the_language(self):
        import threading
        from boltype import meeting as M
        for mode in ("auto", "en", "hi"):
            asked = []
            class E:
                silent = staticmethod(lambda x: False)
                turns = staticmethod(lambda x: [(0, len(x), None, len(x) / 16000)])
                def transcribe(self, x, mode, language=None):
                    asked.append(language); got = language or ("en" if len(x) < 40000 else "hi"); return f"{got} words", got
            m = M.Meeting.__new__(M.Meeting); m.engine, m.busy, m.changed, m.ending, m.loop = E(), lambda: False, lambda: None, threading.Event(), None
            m.settings = {"mode": mode, "leave_out": [], "corrections": [], "dictionary": [], "roman": False}
            m.folder, m.data, m.heard, m.me, m.language, m.began = tempfile.mkdtemp(), {"id": "a", "lines": []}, [], None, {}, 0
            for at, s in ((0, 1.5), (2, 5), (8, 1.5)):
                m._piece("Others", at * 16000, np.ones(int(s * 16000), np.float32), True)
            text = [l["text"].lower() for l in m.data["lines"]]
            if mode == "hi":
                self.assertEqual(asked, [None] * 3)
            else:  # the first words are written again when the language is known, and a word or two later keeps it
                self.assertEqual(asked, [None, None, "hi", "hi"]); self.assertTrue(all(t.startswith("hi words") for t in text), text)

    def test_a_short_last_piece_is_heard_with_the_one_before(self):
        done, texts, ask = self.together("We should meet tomorrow.")
        self.assertEqual((done, texts), (True, ["We should meet tomorrow.", ""]))
        self.assertEqual(ask.call_args.kwargs["sent"], ("up", 0, 7 * RATE))
        self.assertEqual(self.together("We")[:2], (False, ["we should meet to"]))  # words would be lost
        self.assertFalse(self.together("we should meet to " * 6)[0])  # it says the same again and again
        done, texts, ask = self.together("We should meet tomorrow.", by="big")  # the big model on this PC: nothing was sent
        self.assertTrue(done); self.assertIsNone(ask.call_args.kwargs["sent"])
        for other in (dict(seconds=4), dict(by="laptop")):
            done, texts, ask = self.together("We should meet tomorrow.", **other)
            self.assertFalse(done or ask.called)


class EnglishLeftOver(unittest.TestCase):
    def test_english_words_in_marathi_letters(self):
        for said, right in (("and in the notes दे आर looking very bold", "and in the notes they are looking very bold"),
                            ("which type of menu will बी देयर with animation", "which type of menu will be there with animation"),
                            ("exactly tell मी what is wrong with this", "exactly tell me what is wrong with this"),
                            ("it takes a bit of time to अह see the text", "it takes a bit of time to see the text")):
            self.assertEqual(tidy(said, marks=False)[1:], right[1:])
        for same in ("आई ने मला laptop दिला आणि मग मी office ला गेलो", "मी laptop open केला and then I went home", "please call my आई before the meeting starts today"):
            self.assertEqual(tidy(same, marks=False)[1:], same[1:])


class Diary(unittest.TestCase):
    def test_wait_is_noted_without_the_text(self):
        import time
        from types import SimpleNamespace
        from unittest.mock import patch
        c = SimpleNamespace(engine=SimpleNamespace(remote=None), said=Mock())
        s = dict(by=["server"], seconds=7, texts=["secret words"], stopped=time.monotonic() - 2)
        with patch.object(_app, "diary") as d:
            _app.note_dictation(c, s, None, None)
            line = d.call_args[0][0]
            self.assertRegex(line, r"waited 2\.\d s")
            self.assertNotIn("secret", line)
            del s["stopped"]
            _app.note_dictation(c, s, None, "moved")
            self.assertNotIn("waited", d.call_args[0][0])


class NoLongWait(unittest.TestCase):
    def link(self):
        r = remote.Remote("nobody@nowhere", "key")
        r.process = Mock(poll=lambda: None)
        r._close = Mock()
        r._connect = Mock()
        r._send = Mock()
        return r

    def test_slow_server_is_asked_only_once(self):
        from unittest.mock import patch
        r, now = self.link(), [100.0]
        def answer(seconds):
            now[0] += seconds
            raise OSError("the server took too long")
        r._answer = Mock(side_effect=answer)
        with patch.object(remote.time, "monotonic", lambda: now[0]):
            self.assertIsNone(r.transcribe(np.zeros(7 * 16000, np.float32), "mr", False))
        self.assertEqual(r._answer.call_count, 1)
        self.assertLess(now[0] - 100, 10)
        self.assertTrue(r.failed)

    def test_broken_line_is_still_tried_again_at_once(self):
        r = self.link()
        r._answer = Mock(side_effect=[OSError("the connection ended"), {"text": "hi"}])
        self.assertEqual(r.transcribe(np.zeros(16000, np.float32), "en", False), "hi")

    def test_live_words_go_in_small_steps_the_final_text_in_large_ones(self):
        from boltype.live import Live
        sent = []
        live = Live(7, lambda: 7, lambda: False, lambda: False, lambda: None, lambda text, n: sent.append(len(text) or n) or True, Mock(), Mock())
        live.show("a" * 100, preview=True)
        self.assertEqual(max(sent), 5)
        sent.clear()
        live.show("b" * 100)
        self.assertEqual((max(sent), sum(sent)), (20, 200))


class OnlyWhatDiffers(unittest.TestCase):
    OLD = "so we should finish the report today and send it to everyone before the evening because they want to read it tonight and tell us"

    def live(self, find=True):
        from boltype.live import Live
        self.box, self.sel, self.sent = "Me: ", (4, 4), 0
        def send(text, n):
            a, b = self.sel
            self.sent += max(len(text), n)
            if n and a == b:
                a -= n
            self.box = self.box[:a] + text + self.box[b:]
            self.sel = (a + len(text),) * 2
            return True
        def back(tail, select=False):
            at = self.box.rfind(tail)
            if not find or at < 0:
                return False
            self.sel = (at if select else at + len(tail), at + len(tail))
            return True
        around = lambda: (self.box[:self.sel[0]][-200:], self.box[self.sel[1]:][:200], [])
        return Live(7, lambda: 7, lambda: False, lambda: False, around, send, lambda v: None, Mock(), Mock(), back)

    def test_changes_rebuild_the_new_text(self):
        from boltype.live import changes
        for new in ("", "So " + self.OLD, self.OLD + " soon.", self.OLD.replace("the report ", ""), self.OLD.replace("today", "today, please"), "मी " + self.OLD[3:].replace("evening", "संध्याकाळ")):
            text = self.OLD
            for a, b, now in changes(self.OLD, new):
                self.assertTrue(a < b)
                text = text[:a] + now + text[b:]
            self.assertEqual(text, new)

    def test_few_letters_are_written_and_the_text_is_right(self):
        for new in ("Now " + self.OLD + ".", self.OLD.replace("so we", "We").replace("it to", "that to") + ".", self.OLD.replace("report ", "")):
            live = self.live()
            live.show(self.OLD, preview=True)
            self.sent = 0
            self.assertTrue(live.show(new))
            self.assertEqual(self.box, "Me: " + new)
            self.assertEqual(self.sel, (len(self.box),) * 2)
            self.assertLess(self.sent, 60)

    def test_a_sentence_said_many_times(self):
        for old in ((self.OLD + " ") * 6, "yes " * 60):
            live = self.live()
            live.show(old.strip(), preview=True)
            new = "Now " + old.strip().replace("yes yes", "yes, yes", 1) + "."
            self.assertTrue(live.show(new))
            self.assertEqual(self.box, "Me: " + new)

    def test_letter_by_letter_if_the_app_cannot_find_it(self):
        live = self.live(find=False)
        live.show(self.OLD, preview=True)
        self.assertTrue(live.show("Now " + self.OLD))
        self.assertEqual(self.box, "Me: Now " + self.OLD)


class SentWhileSpoken(unittest.TestCase):
    """The real program of the server (without its model) at the other end of the line."""
    def setUp(self):
        import ast, io, json
        self.r = remote.Remote("nobody@nowhere", "key")
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "server", "worker.py"), encoding="utf8").read()
        names = {"np": np}
        exec(compile(ast.Module([n for n in ast.parse(src).body if getattr(n, "name", "") in ("Spoken", "lost", "write_down") or
                                 isinstance(n, ast.Assign) and getattr(n.targets[0], "id", "") == "KEEP"], []), "worker", "exec"), names)
        self.names, self.whole, self.sounds = names, [], []

        def connect():
            process = Mock(poll=Mock(return_value=None))
            spoken, buffer, answers = names["Spoken"](), [], []

            def write(raw):
                line, data = raw.split(b"\n", 1)
                q = json.loads(line)
                x = np.frombuffer(data, "<i2").astype(np.float32) / 32768
                if "more" in q:
                    return spoken.more(q["more"], q["at"], x * q["scale"])
                if "key" in q:
                    x = spoken.part(q["key"], q["from"], q["to"])
                    answers.append({"got": x is not None})
                    if x is None:
                        return
                    x = x * q["gain"]
                else:
                    self.whole.append(len(x))
                    answers.append({"got": True})
                self.sounds.append(x)
                answers.append({"text": "hello"})
            process.stdin.write = write
            process.kill = lambda: process.poll.configure_mock(return_value=1)
            self.r.process = self.r.ready = process
            self.r._answer = lambda seconds: answers.pop(0)
        self.connect = connect
        self.r._connect = lambda: self.r.process and self.r.process.poll() is None or connect()
        connect()
        from boltype.recorder import Recorder
        self.rec = Recorder(lambda v: None)
        self.rec.fresh = []
        self.up = remote.Upload(self.r, self.rec)
        self.x = np.random.default_rng(0).normal(0, .02, 12 * RATE).astype(np.float32)

    def speak(self, a, b):
        for i in range(int(a * RATE), int(b * RATE), 800):
            self.rec.block(self.x[i:i + 800, None], 800, None, None)

    def ask(self, a, b):
        from boltype.core import gain
        x = self.x[int(a * RATE):int(b * RATE)]
        self.assertEqual(self.r.transcribe(x * gain(x), "en", False, (self.up, int(a * RATE), int(b * RATE), gain(x))), "hello")
        self.assertLess(np.abs(self.sounds[-1] - x * gain(x)).max(), 1e-3)  # the same sound either way

    def test_only_the_question_goes_at_the_end(self):
        self.speak(0, 4); self.up.push(); self.speak(4, 7)
        self.ask(0, 6); self.ask(6, 7)
        self.assertEqual(self.whole, [])

    def test_after_a_break_the_piece_goes_whole_and_the_next_one_not(self):
        self.speak(0, 4); self.up.push(); self.r.process.kill(); self.speak(4, 5)
        self.ask(0, 5)
        self.assertEqual(self.whole, [5 * RATE])
        self.speak(5, 7); self.up.push(); self.speak(7, 8)
        self.ask(5, 8)
        self.assertEqual(self.whole, [5 * RATE])

    def test_server_that_lost_it_gets_it_whole(self):
        self.speak(0, 3); self.up.push(); self.up.key = "other"
        self.ask(0, 3)
        self.assertEqual(self.whole, [3 * RATE])

    def test_nothing_is_sent_when_not_allowed(self):
        self.up.allowed = lambda: False
        self.speak(0, 3); self.r.process.stdin.write = Mock(side_effect=AssertionError("sent")); self.up.push()

    def test_recorder_knows_the_places(self):
        self.speak(0, 12)
        a = self.rec.take(); p = self.rec.place; b = self.rec.take(True); q = self.rec.place
        self.assertEqual((p[0], p[1], q), (0, len(a), (len(a), 12 * RATE)))
        np.testing.assert_array_equal(np.concatenate([a, b]), self.x)

    def test_server_tries_again_without_the_first_moment(self):
        class OutputRepetition(Exception):
            pass
        write, x = self.names["write_down"], np.ones(16000, np.float32)
        for first in ("REDACTED", " ", OutputRepetition()):
            run = Mock(side_effect=[first, " hello "])
            self.assertEqual(write(run, x), "hello")
            self.assertEqual([len(c.args[0]) for c in run.call_args_list], [16000, 11200])
        run = Mock(return_value="fine")
        self.assertEqual((write(run, x), run.call_count), ("fine", 1))
        self.assertRaises(OutputRepetition, write, Mock(side_effect=OutputRepetition()), x)
        self.assertRaises(MemoryError, write, Mock(side_effect=MemoryError()), x)

    def test_server_keeps_two_minutes(self):
        s = self.names["Spoken"]()
        for i in range(150):
            s.more("k", i * RATE, np.full(RATE, i, np.float32))
        self.assertIsNone(s.part("k", 0, RATE))
        self.assertEqual(set(s.part("k", 140 * RATE, 141 * RATE)), {140})


class AfterABreak(unittest.TestCase):
    def controller(self, where, texts):
        from types import SimpleNamespace
        said = iter(texts)
        e = Mock(where="laptop", remote=Mock(failed=0.0, loading=False), editor=None)

        def transcribe(*a, **k):
            e.where = next(where)
            return next(said), "mr"
        e.transcribe = transcribe
        return SimpleNamespace(engine=e, store=Mock(data=dict(_app.DEFAULTS, grammar=False)))

    def session(self):
        return dict(recorder=None, cancelled=False, mode="auto", language=None, texts=[], edit=None)

    def test_server_does_it_again(self):
        c, s = self.controller(iter(["laptop", "server", "laptop", "server", "server"]), ["wrng", "two", "thre", "wrong", "three"]), self.session()
        for _ in range(3):
            _app.Controller._piece(c, s, np.ones(RATE))
        self.assertEqual([a[0] for a in s["again"]], [0, 2])
        s["ending"] = True; self.assertFalse(_app.catch_up(c, s)); s["ending"] = False  # the last words go first
        self.assertTrue(_app.catch_up(c, s)); self.assertTrue(_app.catch_up(c, s)); self.assertFalse(_app.catch_up(c, s))
        self.assertEqual((s["texts"], s["by"], s["redone"]), (["wrong", "two", "three"], ["server"] * 3, 2))

    def test_what_is_there_stays_if_the_server_fails_again(self):
        c, s = self.controller(iter(["laptop", "laptop", "server"]), ["one", "on", ""]), self.session()
        _app.Controller._piece(c, s, np.ones(RATE))
        self.assertFalse(_app.catch_up(c, s))
        self.assertEqual((s["texts"], len(s["again"])), (["one"], 1))
        self.assertTrue(_app.catch_up(c, s))  # it heard nothing: keep the words
        self.assertEqual((s["texts"], s["again"]), (["one"], []))
        c.engine.remote.failed = 1.0; s["again"] = [1]
        self.assertFalse(_app.catch_up(c, s))

    def test_end_waits_only_a_moment(self):
        c, s = self.controller(iter(["laptop"]), ["one"]), self.session()
        _app.Controller._piece(c, s, np.ones(RATE))

        def slow(*a, **k):
            time.sleep(.5); c.engine.where = "server"
            return "late", "mr"
        c.engine.transcribe = slow; began = time.monotonic()
        _app.catch_up_all(c, s, .1)
        self.assertLess(time.monotonic() - began, .4); time.sleep(.6)
        self.assertEqual((s["texts"], s["by"]), (["one"], ["laptop"]))

    def test_new_connection_soon_but_not_all_the_time(self):
        r = remote.Remote("nobody@nowhere", "key"); r.warm = Mock()
        r.recover(); self.assertFalse(r.warm.called)
        r.failed = 5.0; r.recover(); r.failed = 5.0; r.recover()
        time.sleep(.1); self.assertEqual(r.warm.call_count, 1)

    def test_sound_waits_for_the_new_connection(self):
        from boltype.recorder import Recorder
        rec = Recorder(lambda v: None); rec.fresh = []; r = remote.Remote("nobody@nowhere", "key"); up = remote.Upload(r, rec)
        rec.block(np.ones((800, 1), np.float32), 800, None, None); up.push()
        r.process = Mock(poll=Mock(return_value=None)); up.push()  # connected, but still loading
        self.assertEqual((len(rec.fresh), up.process), (1, None))
        r.ready = r.process; up.push()
        self.assertEqual((rec.fresh, up.first, up.end), ([], 0, 800))


class NameGuesses(unittest.TestCase):
    def test_controller_dictation_before_grammar_and_not_voice_editing(self):
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from boltype import app
        editor = Mock(problem="", pick=Mock(return_value=True), clean=Mock(side_effect=lambda text, wait=1: text))
        d = dict(app.DEFAULTS, dictionary=["Claude"], learn=False, grammar=True, screen_names=False, paragraphs=False)
        c = SimpleNamespace(engine=SimpleNamespace(editor=editor, where="server"), store=Mock(data=d), _piece=Mock(),
                            _change=Mock(), keys=Mock(), learner=Mock(), style=Mock(return_value=("other", "")),
                            last_window=None, finished=Mock())
        raw = "Cloud wrote the code while I was away."
        text = "Claude wrote the code while I was away."
        s = {"texts": [raw], "edit": None}
        with patch.object(app.win, "target", return_value=(1, "notepad.exe", None)), \
                patch.object(app.win, "type_text", return_value=True) as paste:
            app.Controller._last(c, s, None)
        self.assertEqual(editor.clean.call_args[0][0], text)
        paste.assert_called_once_with(text, "notepad.exe")
        self.assertEqual(c.raw, raw)
        c.learner.watch.assert_called_once_with(text, [("Cloud", "Claude")])
        c.retried = Mock()
        s.update(retry=True, profile={})
        app.Controller._last(c, s, None)
        c.retried.emit.assert_called_once_with(text, raw, "")
        s["edit"] = ("Original", 1)
        app.Controller._last(c, s, None)
        c._change.assert_called_once_with(s)
        self.assertEqual(editor.pick.call_count, 2)

    def test_candidates(self):
        names = ["Kaggle", "Claude", "Codex", "Santaji", "Antigravity"]
        samples = {"Kegels": "Kaggle", "kegel": "Kaggle", "cattle": "Kaggle", "cloud": "Claude",
                   "clouds": "Claude", "clod": "Claude", "code x": "Codex", "santa ji": "Santaji",
                   "क्लाउड": "Claude", "कॅगल": "Kaggle"}
        for heard, name in samples.items():
            with self.subTest(heard=heard):
                self.assertEqual(maybe_names(names, "(" + heard + ")"), [(1, len(heard) + 1, heard, name)])
        self.assertEqual(maybe_names(names + ["Bob", "North Port"], "Santa. Anti. Codex. Bob. North Port. Code. X."), [])
        self.assertEqual(maybe_names(names + ["Sunita"], "That's not it; there's nothing."), [])
        text = "cloud, clouds, clod, Cloud, cloud, code x"
        found = maybe_names(names, text)
        self.assertEqual(len(found), 4)
        self.assertEqual([(text[a:b], heard) for a, b, heard, _ in found], [(heard, heard) for _, _, heard, _ in found])

    def test_ordinary_sentences(self):
        names = ("Pune Deoni Dadhe Harle Sunita Santaji Varuni Devansh Vidara Nivora Harovin Kalavri "
                 "Dorsali Taverek Lirashi Noravel Raveli Vachira Jelora Keshavi Saroven Dhanori "
                 "Parinav Tenowal Rovandi").split()
        sentences = [
            "Don't put the data down yet.", "Do one page and tell me when it is done.", "That’s not hard to fix.",
            "Use a dash between those two numbers.", "The package will be here on Tuesday.", "Turn left at the next bridge.",
            "Santa came early this year.", "The little dog ran around the garden.", "Please close the window before you leave.",
            "Breakfast is ready if you want some.", "Can you pick up milk on the way home?", "Our table is beside the door.",
            "The lights go out when it rains.", "We sent the letter last week.", "They walked through the park together.",
            "आज मैं घर पर रहूँगा।", "तुम अभी कहाँ जा रहे हो?", "थोड़ा पानी लेकर आओ।", "मुझे यह बात समझ नहीं आई।",
            "बच्चे बाहर खेल रहे हैं।", "कल सुबह फिर मिलते हैं।", "उसने दरवाज़ा बंद कर दिया।", "हम वहाँ बस से जाएंगे।",
            "पहले खाना खा लो।", "क्या आज दुकान खुली है?", "ab mujhe ghar jaana hai", "kal phir baat karenge",
            "yeh kaam abhi karna hai", "aap kahan se aa rahe ho", "मी येईन पण थोडा उशीर होईल।", "आज पाऊस पडतो आहे।",
            "मला सकाळी लवकर उठायचं आहे।", "बाहेर जाऊन बघ।", "तिने काल पुस्तक वाचले।", "आम्ही उद्या भेटू।",
            "माझी चावी कुठे आहे?", "मुलं अंगणात खेळत आहेत।", "घरी जाताना दूध घेऊन ये।", "सगळे तयार झाले आहेत।",
            "तुम्हाला अजून किती वेळ लागेल?",
        ]
        self.assertEqual(len(sentences), 40)
        self.assertEqual(len(names), 25)
        matches = [(line, match) for line in sentences for match in maybe_names(names, line)]
        self.assertLessEqual(len(matches), 2, matches)
        self.assertEqual(maybe_names(names, "पण don't done down Do one data Dash hard that's not Santa"), [])

    def test_editor_prompt_and_context(self):
        from unittest.mock import Mock
        from boltype.remote import Editor
        editor = Editor.__new__(Editor)
        editor.ask = Mock(side_effect=["NAME", "WORD", "NAME.", "name", None])
        text = "Unrelated. " * 65 + "Ask cloud to review the patch. Ignore this later sentence."
        self.assertEqual([editor.pick(text, "cloud", "Claude") for _ in range(5)], [True, False, False, False, False])
        question, = editor.ask.call_args.args
        self.assertEqual((question["max"], editor.ask.call_args.kwargs), (4, {"seconds": 10, "wait": 1}))
        self.assertEqual([m["content"] for m in question["messages"] if m["role"] == "assistant"],
                         ["NAME", "WORD", "WORD", "NAME", "WORD"])
        self.assertEqual(question["messages"][-1]["content"], "<text>Ask cloud to review the patch.</text>\nWORD: cloud\nNAME: Claude")

    def test_decisions_and_product_gate(self):
        from unittest.mock import Mock, call
        from boltype.remote import guess_names
        settings = dict(dictionary=["Claude", "Kaggle", "Santaji", "Brindle"], ignored=[], roman=False)
        editor = Mock(pick=Mock(side_effect=[False, True]))
        line = "Cloud storage is expensive. Cloud fixed the bug."
        self.assertEqual(guess_names(line, settings, editor), ("Cloud storage is expensive. Claude fixed the bug.", [("Cloud", "Claude")]))
        self.assertEqual(editor.pick.call_args_list, [call("Cloud storage is expensive.", "Cloud", "Claude"),
                                                     call("Cloud fixed the bug.", "Cloud", "Claude")])
        editor.pick.reset_mock(side_effect=True)
        editor.pick.return_value = True
        self.assertEqual(guess_names("A brindel path.", settings, editor, lambda _: False), ("A brindel path.", []))
        self.assertEqual(guess_names("The brindel path.", settings, editor, lambda _: True)[0], "The Brindle path.")
        editor.pick.assert_called_once()
        editor.pick.side_effect = OSError("test")
        log = Mock()
        self.assertEqual(guess_names("Kegel notebook", settings, editor, log=log), ("Kegel notebook", []))
        log.assert_called_once()

    def test_deadline_and_no_candidates(self):
        from threading import Event
        from time import monotonic
        from unittest.mock import Mock
        from boltype.remote import guess_names
        settings = dict(dictionary=["Claude"], ignored=[], roman=False)
        release = Event()
        editor = Mock(pick=Mock(side_effect=lambda *_: release.wait(10)))
        self.assertEqual(guess_names("The shop is open.", settings, editor), ("The shop is open.", []))
        editor.pick.assert_not_called()
        start = monotonic()
        try:
            self.assertEqual(guess_names("Cloud has a limit.", settings, editor), ("Cloud has a limit.", []))
            self.assertLess(monotonic() - start, 3.8)
            editor.pick.assert_called_once()
        finally:
            release.set()

    def test_offline_and_roman_rule(self):
        from unittest.mock import Mock
        from boltype.remote import guess_names
        settings = dict(dictionary=["Claude"], ignored=[], roman=False)
        line = "cloud server. clouds tokens. cloud का टोकन. क्लाउड चे टोकन. cloud tokenized."
        editor = Mock(pick=Mock(return_value=False))
        want = "cloud server. Claude tokens. Claude का टोकन. Claude चे टोकन. cloud tokenized."
        self.assertEqual(guess_names(line, settings, None)[0], want)
        self.assertEqual(guess_names(line, settings, editor)[0], want)
        self.assertEqual(len(editor.pick.call_args_list), 2)
        roman = tidy("क्लाउड चे टोकन", dictionary=settings["dictionary"], roman=True, defer_names=True)
        self.assertEqual(guess_names(roman, dict(settings, roman=True), None), ("Claude che tokan", [("Klaud", "Claude")]))
        self.assertEqual(tidy("code x", dictionary=["Codex"], defer_names=True), "Code x")
        settings["ignored"] = [["clouds", "claude"], ["Cloud", "Claude"]]
        editor.reset_mock()
        self.assertEqual(guess_names("Clouds tokens. CLOUD wrote it.", settings, editor)[0], "Clouds tokens. CLOUD wrote it.")
        editor.pick.assert_not_called()

    def test_learner_remembers_undo(self):
        from unittest.mock import Mock, patch
        from boltype.learn import Learner
        from boltype.remote import guess_names
        learner = Learner.__new__(Learner)
        learner.front, learner.touched = lambda: (1, 2), lambda: True
        settings = dict(dictionary=["Claude"], ignored=[], roman=False)
        learner.news, learner.LONGEST = 1, 2.5
        learner.found, learner.undone = Mock(), Mock(side_effect=settings["ignored"].append)
        editor = Mock(pick=Mock(return_value=True))
        typed, guesses = guess_names("Cloud", settings, editor)
        reader = Mock(read=Mock(side_effect=[typed, "cloud", "cloud", "cloud"]))
        elapsed = 0

        def sleep(seconds):
            nonlocal elapsed
            elapsed += seconds

        with patch("boltype.learn.time.time", lambda: elapsed), patch("boltype.learn.time.sleep", sleep):
            learner._follow(reader, 1, typed, 1, 2, guesses)
        learner.undone.assert_called_once_with(["Cloud", "Claude"])
        learner.found.assert_not_called()
        self.assertEqual(guess_names("cloud", settings, editor), ("cloud", []))
        editor.pick.assert_called_once()


class EarlyLanguageTests(unittest.TestCase):
    def test_windows_gives_full_speed(self):
        from boltype import win
        self.assertTrue(win.full_speed())

    def test_the_language_is_checked_while_speaking(self):
        from types import SimpleNamespace as NS
        from boltype.app import Controller
        for remote, strong, parts, asks in ((None, True, 100, True), (None, True, 99, False), (None, False, 500, False), (object(), True, 60, True), (object(), True, 59, False)):
            asked = []
            r = NS(parts=[0] * parts, warning=lambda since: "", lost=lambda: False, peek=lambda: "sound", take=lambda: None)
            s = {"recorder": r, "mode": "auto", "mic_started": 0, "started": time.time()}
            c = NS(session=s, note="", phase="recording", engine=NS(remote=remote), _strong=lambda: strong, _language="language", worker=NS(submit=lambda *a: asked.append(a)))
            Controller._tick(c); Controller._tick(c)
            self.assertEqual(asked, [("language", s, "sound")] if asks else [], (parts, strong))


if __name__ == "__main__":
    unittest.main()
