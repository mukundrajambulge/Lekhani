import unittest

from boltype.brain import Lekhni
from boltype.commands import understand

APPS = {a: a for a in ("Google Chrome", "Calculator", "Word", "Notepad", "WhatsApp", "Claude", "PowerPoint", "Camera")}


class Brain(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.brain = Lekhni()

    def first(self, text):
        got = self.brain.understand(text, APPS)
        return (got[0].kind, got[0].what) if got else None

    def test_wishes_the_rules_do_not_know(self):
        for text, want in (("मुझे पावरपॉइंट खोलना है, वहीं से पिछली प्रस्तुति देखूँगा।", ("app", "PowerPoint")),
                           ("I need to work out what eighteen percent of this bill comes to.", ("app", "Calculator")),
                           ("आधीचं पान परत दाखव ना.", ("back", "")), ("Scroll down until I can see the comments.", ("down", ""))):
            self.assertFalse([a for a in understand(text, APPS) if a.kind != "unknown"], text)
            self.assertEqual(self.first(text), want, text)

    def test_plain_talk_does_nothing(self):
        for text in ("The meeting was really long today", "मला आज खूप कंटाळा आला आहे", "मैं कल घर जा रहा हूँ", "", "...", "हे"):
            self.assertIsNone(self.first(text), text)

    def test_never_pays_closes_or_does_what_was_forbidden(self):
        self.brain, kept = Lekhni(), self.brain
        try:
            for act, name in (("open_app", "Word"), ("click", "Pay"), ("close", "")):
                self.brain.think = lambda t, a=act, n=name: (a, n, 1.0)
                self.assertIsNone(self.first("make the payment now"))
                self.assertIsNone(self.first("don't open Word"))
            self.assertIsNone(self.first("get rid of this"))  # close
        finally:
            self.brain = kept

    def test_unsure_does_nothing(self):
        brain = Lekhni()
        brain.think = lambda t: ("open_app", "Word", 0.79)
        self.assertEqual(brain.understand("open Word maybe", APPS), [])


if __name__ == "__main__":
    unittest.main()
