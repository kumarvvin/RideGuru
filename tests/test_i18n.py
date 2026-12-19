# SPDX-License-Identifier: AGPL-3.0-only
"""Spanish text: the dictionary is valid, embedded in both apps, and covers the main screens."""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ES = json.loads((ROOT / "web" / "i18n" / "es.json").read_text())
PAGE = (ROOT / "web" / "app.html").read_text()


class Spanish(unittest.TestCase):
    def test_patterns_are_valid(self):
        for source, out in ES["patterns"]:
            groups = re.compile(source).groups
            used = {int(n) for n in re.findall(r"\{(\d)\}", out)}
            self.assertTrue(used <= set(range(1, groups + 1)), source)
            self.assertTrue(source.startswith("^") and source.endswith("$"), source)

    def test_every_entry_is_translated(self):
        same = {"Premium", "Hobby", "Bush Intercontinental", "Google Maps", "Apple Maps", "English", "Español", "Total"}
        for english, spanish in ES["text"].items():
            self.assertTrue(spanish.strip(), english)
            if english not in same:
                self.assertNotEqual(english, spanish, english)

    def test_copies_are_current(self):
        result = subprocess.run([sys.executable, str(ROOT / "scripts" / "embed_i18n.py"), "--check"], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_main_screens_are_covered(self):
        # Labels people need to book, offer, drive and get help must all have Spanish.
        for label in ("Book a ride", "Request offers", "Find a driver now", "City ride", "Airport", "Choose your driver",
                      "Accept and pay", "The car matches. Show my PIN", "Send offer", "Start driving to pickup",
                      "I've arrived", "Start trip", "Complete trip", "Get help", "Call 911", "Report a safety problem",
                      "Submit rating", "Sign in", "Create account", "Your RideGuru subscription", "Language"):
            self.assertIn(label, ES["text"], label)
            self.assertIn('"' + label + '"', PAGE, f"{label!r} is no longer in the web app; update es.json")

    def test_web_app_translates_what_it_shows(self):
        self.assertIn("document.createTextNode(typeof kid === \"string\" ? tr(kid) : String(kid))", PAGE)
        self.assertIn("toastBox.textContent = tr(message);", PAGE)
        self.assertNotRegex(PAGE, r"(?<!window\.)\bconfirm\(\"")
        self.assertEqual(PAGE.count("window.confirm("), 1)


if __name__ == "__main__":
    unittest.main()


class SpanishSamples(unittest.TestCase):
    @unittest.skipUnless(__import__("shutil").which("node"), "needs node")
    def test_sample_sentences_translate_as_expected(self):
        result = subprocess.run(["node", str(ROOT / "scripts" / "i18n_samples.cjs")], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
