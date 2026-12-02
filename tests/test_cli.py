# tests/test_cli.py
import os
import subprocess
import sys
import unittest

from helpers import ProjectCase
from test_audio import speechlike
from voicelib import audio


class CliTests(ProjectCase):
    def run_cli(self, *args):
        self.save()
        env = {**os.environ, "ELEVENLABS_API_KEY": "sk_fake_key_for_tests"}  # so the real key is never read
        return subprocess.run([sys.executable, str(self.scripts() / "voice.py"), *args], cwd=self.root, env=env,
                              capture_output=True, text=True, encoding="utf-8")

    def use_files(self):
        self.narration.update(provider="file", source="recording")
        for i, line in enumerate(self.narration["lines"]):
            (self.root / f"in{i}.wav").write_bytes(audio.wav_bytes(speechlike(1.2, seed=i)))
            line["file"] = f"in{i}.wav"

    def test_check_shows_characters_status_and_the_title_credit(self):
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        chars = sum(len(l["text"]) for l in self.narration["lines"])
        self.assertIn(f"{chars} characters", r.stdout)
        self.assertIn("needs audio", r.stdout)
        self.assertIn("elevenlabs.io", r.stdout)

    def test_check_flags_a_scene_that_looks_too_short(self):
        self.narration["lines"][0]["text"] = "word " * 40
        self.assertIn("looks too short", self.run_cli("check").stdout)

    def test_make_fit_verify(self):
        self.use_files()
        r = self.run_cli("make")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("intro.wav", r.stdout)
        r = self.run_cli("fit")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing was changed", r.stdout)
        self.assertIn('"add"', r.stdout)
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("verify: ok", r.stdout)

    def test_problems_are_short_and_exit_1(self):
        self.narration["use"] = "commercial"
        for args in (["check"], ["make", "--max-chars", "999"], ["fit"], ["verify"], ["master", "a.mp4", "b.mp4"]):
            with self.subTest(args=args):
                r = self.run_cli(*args)
                self.assertEqual(r.returncode, 1)
                self.assertIn("commercial", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_bad_take_option(self):
        self.assertEqual(self.run_cli("make", "--take", "intro").returncode, 2)

    def test_fit_stops_if_custom_music_is_missing_or_too_short(self):
        self.use_files()
        self.timeline["music"] = "custom"
        self.beats([15 * i for i in range(100)])
        self.assertEqual(self.run_cli("make").returncode, 0)
        self.assertIn("music.wav is missing", self.run_cli("fit").stderr)
        music = self.root / "public/audio/music.wav"
        for seconds, code in ((2, 1), (60, 0)):
            music.write_bytes(audio.wav_bytes(speechlike(seconds)))
            self.assertEqual(self.run_cli("fit").returncode, code)

    def test_correct_to_free_is_used_on_its_own(self):
        r = self.run_cli("make", "--correct-to-free", "--max-chars", "5")
        self.assertIn("on its own", r.stderr)
        r = self.run_cli("make", "--correct-to-free")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing was sent", r.stdout)

    def test_a_file_problem_is_explained_without_a_traceback(self):
        self.use_files()
        (self.root / "public").write_text("a file where a folder should be", encoding="utf-8")
        r = self.run_cli("make")
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't use", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
