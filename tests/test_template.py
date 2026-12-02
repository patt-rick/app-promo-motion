# tests/test_template.py
import unittest

from helpers import REPO
from voicelib.make import render_voice_ts

TEMPLATE = REPO / "assets" / "template"


class TemplateTests(unittest.TestCase):
    def test_voice_ts_is_what_make_would_write_with_no_lines(self):
        text = (TEMPLATE / "src" / "voice.ts").read_text(encoding="utf-8")
        self.assertEqual(text, render_voice_ts("promo", -14.0, []))

    def test_private_and_cached_files_are_ignored(self):
        for path in (TEMPLATE / "gitignore.txt", REPO / ".gitignore"):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertIn(".env", lines)
            self.assertIn(".env.*", lines)
        self.assertIn(".voice", (TEMPLATE / "gitignore.txt").read_text(encoding="utf-8").splitlines())

    def test_voice_ts_keeps_its_line_endings_in_git(self):
        self.assertIn("src/voice.ts text eol=lf", (TEMPLATE / ".gitattributes").read_text(encoding="utf-8").splitlines())

    def test_no_env_file_is_in_the_template(self):
        self.assertEqual(list(TEMPLATE.rglob(".env*")), [])


if __name__ == "__main__":
    unittest.main()
