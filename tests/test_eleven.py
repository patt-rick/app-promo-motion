# tests/test_eleven.py
import base64
import json
import os
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from helpers import ProjectCase
from voicelib import eleven
from voicelib.common import VoiceError

KEY = "sk_fake_key_for_tests"


def reply(text="Tap Add."):
    n = len(text)
    return {
        "audio_base64": base64.b64encode(b"mp3 data").decode(),
        "alignment": {
            "characters": list(text),
            "character_start_times_seconds": [i * 0.1 for i in range(n)],
            "character_end_times_seconds": [(i + 1) * 0.1 for i in range(n)],
        },
    }


class KeyTests(ProjectCase):
    def setUp(self):
        super().setUp()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("ELEVENLABS_API_KEY", None)
        # Its own repo, so a Git repo in a parent folder can't change the result.
        self.git("init", "-q")
        (self.skill / ".gitignore").write_text(".env\n", encoding="utf-8")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.skill), *args], check=True, capture_output=True)

    def env(self, text):
        (self.skill / ".env").write_bytes(text.encode("utf-8"))

    def test_order_and_blank_values(self):
        self.env(f"ELEVENLABS_API_KEY=\nELEVENLABS_API_KEY={KEY}1\n")
        self.assertEqual(eleven.find_key(self.root, self.skill), (KEY + "1", "the skill's .env"))
        os.environ["ELEVENLABS_API_KEY"] = "  "
        self.assertEqual(eleven.find_key(self.root, self.skill), (KEY + "1", "the skill's .env"))
        os.environ["ELEVENLABS_API_KEY"] = KEY + "3"
        self.assertEqual(eleven.find_key(self.root, self.skill), (KEY + "3", "the environment"))

    def test_formats_and_never_runs_the_file(self):
        for text in (f'# note\r\nOTHER=$(touch hacked)\r\n ELEVENLABS_API_KEY = "{KEY}" \r\n',
                     f"\ufeffELEVENLABS_API_KEY='{KEY}'"):
            with self.subTest(text=text):
                self.env(text)
                self.assertEqual(eleven.find_key(self.root, self.skill)[0], KEY)
        for folder in (self.root, self.skill, Path.cwd()):
            self.assertFalse((folder / "hacked").exists())
        self.assertNotIn("OTHER", os.environ)

    def test_missing_and_malformed_keys_are_not_shown(self):
        with self.assertRaisesRegex(VoiceError, "ELEVENLABS_API_KEY"):
            eleven.find_key(self.root, self.skill)
        self.env("ELEVENLABS_API_KEY=secret part two\n")
        with self.assertRaises(VoiceError) as e:
            eleven.find_key(self.root, self.skill)
        self.assertNotIn("secret", str(e.exception))

    def test_utf16_env_gives_a_clear_message(self):
        (self.skill / ".env").write_bytes(f"ELEVENLABS_API_KEY={KEY}".encode("utf-16"))
        with self.assertRaisesRegex(VoiceError, "UTF-8") as e:
            eleven.find_key(self.root, self.skill)
        self.assertNotIn(KEY, str(e.exception))

    def test_git_must_ignore_the_file_and_not_track_it(self):
        (self.skill / ".gitignore").unlink()
        self.env(f"ELEVENLABS_API_KEY={KEY}\n")
        with self.assertRaisesRegex(VoiceError, "ignore"):
            eleven.find_key(self.root, self.skill)
        (self.skill / ".gitignore").write_text(".env\n", encoding="utf-8")
        self.assertEqual(eleven.find_key(self.root, self.skill)[0], KEY)
        self.git("add", "-f", ".env")
        with self.assertRaisesRegex(VoiceError, "track"):
            eleven.find_key(self.root, self.skill)

    def test_advice_about_the_key_always_says_which_env_file(self):
        """Otherwise, someone could put the key in the project, where Remotion can expose it."""
        with self.assertRaisesRegex(VoiceError, r"the \.env next to SKILL\.md"):
            eleven.find_key(self.root, self.skill)
        for code in ("missing_api_key", "invalid_api_key"):
            self.assertIn("the .env next to SKILL.md", eleven.HINTS[code])
        self.env(f"ELEVENLABS_API_KEY={KEY}\n")
        (self.skill / ".gitignore").unlink()
        with self.assertRaises(VoiceError) as e:
            eleven.find_key(self.root, self.skill)
        self.assertIn(str(self.skill / ".gitignore"), str(e.exception))
        with mock.patch.object(eleven, "_git", side_effect=FileNotFoundError), self.assertRaises(VoiceError) as e:
            eleven.find_key(self.root, self.skill)
        self.assertIn(str(self.skill / ".env"), str(e.exception))


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.requests, self.replies = [], []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.requests.append((self.path, dict(self.headers), json.loads(body)))
                status, payload = test.replies.pop(0)
                if status == "slow":
                    time.sleep(1.0)
                    return
                if payload in ("cut off", "stalled"):
                    self.send_response(status)
                    self.send_header("Content-Length", "500")
                    self.end_headers()
                    self.wfile.write(f'{{"detail": "{KEY}'.encode())
                    if payload == "stalled":
                        self.wfile.flush()
                        time.sleep(1.0)
                    return
                data = json.dumps(payload).encode()
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/stolen")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.waits = []
        for target, value in ((("BASE"), f"http://127.0.0.1:{server.server_port}"), ("sleep", self.waits.append)):
            patch = mock.patch.object(eleven, target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, model="eleven_v4", **kw):
        return eleven.synthesize(KEY, "voice123", model, "Tap Add.", "before", "after", **kw)

    def test_request(self):
        self.replies = [(200, reply())]
        audio, alignment = self.call()
        self.assertEqual(audio, b"mp3 data")
        self.assertEqual("".join(alignment["characters"]), "Tap Add.")
        path, headers, body = self.requests[0]
        self.assertEqual(path, "/v1/text-to-speech/voice123/with-timestamps?output_format=mp3_44100_128")
        self.assertEqual({k.lower(): v for k, v in headers.items()}["xi-api-key"], KEY)
        self.assertEqual(body, {"text": "Tap Add.", "model_id": "eleven_v4"})

    def test_only_v2_gets_the_surrounding_text(self):
        self.replies = [(200, reply())]
        self.call("eleven_multilingual_v2")
        body = self.requests[0][2]
        self.assertEqual((body["previous_text"], body["next_text"]), ("before", "after"))

    def test_both_error_formats_hide_the_key(self):
        for status, detail in ((402, {"code": "insufficient_credits", "message": f"no credits for {KEY}"}),
                               (422, [{"loc": ["body"], "msg": f"bad {KEY}", "type": "x"}]),
                               (500, f"broken {KEY}")):
            with self.subTest(status=status):
                self.replies = [(status, {"detail": detail})]
                with self.assertRaises(VoiceError) as e:
                    self.call()
                self.assertIn(str(status), str(e.exception))
                self.assertNotIn(KEY, str(e.exception))
        self.assertEqual(len(self.requests), 3)

    def test_the_key_is_hidden_before_long_messages_are_cut(self):
        for size in range(270, 300, 5):
            for detail in ({"code": "x", "message": "a" * size + KEY}, {"code": "c" * (size - 200) + KEY, "message": ""}):
                self.replies = [(400, {"detail": detail})]
                with self.assertRaises(VoiceError) as e:
                    self.call()
                self.assertNotIn(KEY[:6], str(e.exception))

    def test_429_is_retried_three_times(self):
        self.replies = [(429, {"detail": {"code": "system_busy"}})] * 3 + [(200, reply())]
        self.call()
        self.assertEqual(self.waits, [2, 4, 8])
        self.replies = [(429, {"detail": {"code": "system_busy"}})] * 4
        with self.assertRaisesRegex(VoiceError, "system_busy"):
            self.call()
        self.assertEqual(len(self.requests), 8)

    def test_only_errors_that_cannot_have_used_credits_say_so(self):
        """The type of the error decides this, never its text."""
        for status in (400, 401, 402, 404, 422, 499):
            with self.subTest(status=status):
                self.replies = [(status, {"detail": "may have used credits"})]
                with self.assertRaises(eleven.NotCharged):
                    self.call()
        self.replies = [(429, {})] * 4
        with self.assertRaises(eleven.NotCharged):
            self.call()
        for case in ((500, "cut off"), (429, "stalled"), (302, {}), (200, {}), (201, {"detail": "no credits used"}), ("slow", None)):
            with self.subTest(case=case):
                self.replies = [case]
                with self.assertRaises(VoiceError) as e:
                    self.call(timeout=0.3)
                self.assertNotIsInstance(e.exception, eleven.NotCharged)

    def test_server_errors_and_408_may_have_used_credits(self):
        """They can arrive after ElevenLabs has done the work. The reply's text must never change that."""
        for status in (408, 500, 502, 503, 504, 524, 599):
            for before in ([], [(429, {})]):
                with self.subTest(status=status, after_429=bool(before)):
                    sent, self.waits[:] = len(self.requests), []
                    self.replies = [*before, (status, {"detail": f"no credits were used by {KEY}"}), (200, reply())]
                    with self.assertRaises(VoiceError) as e:
                        self.call()
                    self.assertNotIsInstance(e.exception, eleven.NotCharged)
                    self.assertIn(f"HTTP {status}", str(e.exception))
                    self.assertIn(eleven.UNCLEAR, str(e.exception))
                    self.assertNotIn(KEY, str(e.exception))
                    self.assertEqual((len(self.requests) - sent, len(self.waits)), (len(before) + 1, len(before)))

    def test_timeout_is_not_retried(self):
        self.replies = [("slow", None)]
        with self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.call(timeout=0.3)
        self.assertEqual(len(self.requests), 1)

    def test_an_error_reply_that_cannot_be_read_is_explained_and_not_retried(self):
        for status in (500, 429):
            for problem in ("cut off", "stalled"):
                with self.subTest(status=status, problem=problem):
                    before = len(self.requests)
                    self.replies = [(status, problem), (200, reply())]
                    with self.assertRaises(VoiceError) as e:
                        self.call(timeout=0.3)
                    self.assertIn(f"HTTP {status}", str(e.exception))
                    self.assertIn("may have used credits", str(e.exception))
                    self.assertNotIn(KEY, str(e.exception))
                    self.assertEqual((len(self.requests) - before, self.waits), (1, []))

    def test_the_last_429_is_explained_if_its_reply_is_cut_off(self):
        self.replies = [(429, {})] * 3 + [(429, "cut off")]
        with self.assertRaisesRegex(VoiceError, "HTTP 429.*may have used credits"):
            self.call()
        self.assertEqual(len(self.requests), 4)

    def test_redirects_are_refused(self):
        self.replies = [(302, {})]
        with self.assertRaisesRegex(VoiceError, "302"):
            self.call()
        self.assertEqual(len(self.requests), 1)

    def test_bad_success_reply(self):
        self.replies = [(200, {"audio_base64": ""})]
        with self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.call()


class WordTests(unittest.TestCase):
    def words(self, text="Tap Add.", duration=0.8, **changes):
        return eleven.group_words({**reply(text)["alignment"], **changes}, text, duration)

    def test_groups_words_and_keeps_punctuation(self):
        words, warning = self.words()
        self.assertEqual([w["word"] for w in words], ["Tap", "Add."])
        self.assertAlmostEqual(words[1]["start"], 0.4)
        self.assertEqual(warning, "")

    def test_missing_or_different_text_gives_no_words(self):
        for alignment in (None, {}, {**reply()["alignment"], "characters": list("Tap Bad.")},
                          {**reply()["alignment"], "character_end_times_seconds": [0.1]},
                          {**reply()["alignment"], "character_start_times_seconds": [None] * 8}):
            words, warning = eleven.group_words(alignment, "Tap Add.", 0.8)
            self.assertEqual(words, [])
            self.assertTrue(warning)

    def test_small_overrun_is_clamped_and_a_bigger_one_is_refused(self):
        for duration, kept in ((0.76, True), (0.70, True), (0.69, False)):
            with self.subTest(duration=duration):
                words, warning = self.words(duration=duration)
                self.assertEqual(bool(words), kept)
                if kept:
                    self.assertAlmostEqual(words[-1]["end"], duration)

    def test_word_starting_after_the_audio_is_refused(self):
        starts = [0, 0.1, 0.2, 0.3, 0.75, 0.75, 0.75, 0.75]
        ends = [0.1, 0.2, 0.3, 0.75, 0.78, 0.78, 0.78, 0.78]
        words, _ = self.words(duration=0.72, character_start_times_seconds=starts, character_end_times_seconds=ends)
        self.assertEqual(words, [])


if __name__ == "__main__":
    unittest.main()
