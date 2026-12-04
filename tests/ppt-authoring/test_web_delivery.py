import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPTS = Path(__file__).resolve().parents[2] / "skills" / "ppt-authoring" / "scripts"


def run(script, *args):
    return subprocess.run([sys.executable, str(SCRIPTS / script), *map(str, args)],
                          text=True, capture_output=True, timeout=60)


class WebDeliveryTest(unittest.TestCase):
    def test_pilot_and_changed_stylesheet_cannot_release(self):
        if run("browser.py").returncode:
            self.skipTest("local Chrome/Chromium unavailable")
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            css = root / "style.css"
            css.write_text("h1 {font-size: 60px; margin: 120px;}", encoding="utf-8")
            source = root / "source.html"
            source.write_text(
                '<!doctype html><html><head><link rel="stylesheet" href="style.css"></head>'
                '<body><section class="slide" data-slide="1" data-title="Local CSS">'
                '<h1>Local CSS</h1></section></body></html>',
                encoding="utf-8",
            )
            deck = root / "deck.html"
            compiled = run("web_deck.py", source, "-o", deck)
            self.assertEqual(compiled.returncode, 0, compiled.stderr)
            for pilot in (True, False):
                with self.subTest(pilot=pilot):
                    checks = root / ("pilot" if pilot else "full")
                    args = ["--pilot"] if pilot else []
                    inspected = run("web_delivery.py", "review", deck, "--out-dir", checks, *args)
                    self.assertEqual(inspected.returncode, 0, inspected.stdout + inspected.stderr)
                    (report,) = checks.glob("*/review.json")
                    raw = report.read_bytes()
                    stamp = hashlib.sha256(raw).hexdigest()[:16]
                    payload = json.loads(raw)
                    self.assertIn(str(css.resolve()), payload["inputs"])
                    self.assertTrue((report.parent / "page-01.png").is_file())
                    release_args = ["release", deck, "--report", report, "--reviewed", stamp,
                                    "--review-note", "Single-title completed frame inspected"]
                    if pilot:
                        forbidden = run("web_delivery.py", *release_args)
                        self.assertNotEqual(forbidden.returncode, 0)
                        self.assertIn("full-deck review", forbidden.stderr)
                    else:
                        ready = run("web_delivery.py", *release_args)
                        self.assertEqual(ready.returncode, 0, ready.stdout + ready.stderr)
                        original = deck.read_bytes()
                        css.write_text("h1 {font-size: 15px; margin: 120px;}", encoding="utf-8")
                        outdated = run("web_delivery.py", *release_args)
                        self.assertEqual(deck.read_bytes(), original)
                        self.assertNotEqual(outdated.returncode, 0)
                        self.assertIn("style.css", outdated.stderr)


if __name__ == "__main__":
    unittest.main()
