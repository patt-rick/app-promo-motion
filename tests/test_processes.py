# tests/test_processes.py
"""Runs the real command line in separate processes. They use a fake key, and a fake server on this computer."""
import base64
import contextlib
import json
import os
import shutil
import subprocess
import sys
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from helpers import ProjectCase
from test_audio import speechlike
from voicelib import audio
from voicelib.common import read_json
from voicelib.store import Store

KEY = "sk_fake_key_for_tests"
# Only this test code can point the command line at another server.
LAUNCH = """
import sys
scripts, base = sys.argv[1:3]
assert base.startswith("http://127.0.0.1:")
sys.path.insert(0, scripts)
sys.argv = ["voice.py", *sys.argv[3:]]
from voicelib import eleven
eleven.BASE = base
import voice
# extra
sys.exit(voice.main())
"""


class ProcessTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.sent, self.errors, self.reply_now = [], [], threading.Event()  # errors: (status, body) to send first
        self.reply_now.set()
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                text = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["text"]
                test.sent.append(text)
                wav = audio.wav_bytes(speechlike(1.0, seed=len(test.sent)))
                test.reply_now.wait(60)
                data = json.dumps({"audio_base64": base64.b64encode(wav).decode(), "alignment": None}).encode()
                status, data = test.errors.pop(0) if test.errors else (200, data)
                with contextlib.suppress(OSError):  # the test may have stopped the process that asked
                    self.send_response(status)
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(self.reply_now.set)
        self.base = f"http://127.0.0.1:{server.server_port}"

    def start(self, *args, extra=""):
        env = {**os.environ, "ELEVENLABS_API_KEY": KEY, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"}
        p = subprocess.Popen([sys.executable, "-c", LAUNCH.replace("# extra", extra), str(self.scripts()), self.base, *args], cwd=self.root, env=env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8")

        def stop():
            if p.poll() is None:
                p.kill()
            p.communicate()

        self.addCleanup(stop)
        return p

    def run_cli(self, *args, extra=""):
        p = self.start(*args, extra=extra)
        out, err = p.communicate(timeout=60)
        self.assertNotIn(KEY, out + err)
        return p.returncode, err

    def wait_for(self, check):
        end = time.monotonic() + 30
        while not check():
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.05)

    @contextlib.contextmanager
    def locked(self, path):
        """Stops the file being replaced, as an audio player does on Windows."""
        if os.name == "nt":
            with open(path, "rb"):
                yield
        else:
            saved = path.read_bytes()
            path.unlink()
            path.mkdir()
            yield
            path.rmdir()
            path.write_bytes(saved)

    def test_following_the_advice_after_a_locked_output_sends_one_request(self):
        self.assertEqual(self.run_cli("make", "--max-chars", "100"), (0, ""))
        before = len(self.sent)
        with self.locked(self.root / "public/audio/voice/tap-add.wav"):
            code, err = self.run_cli("make", "--redo", "tap-add", "--max-chars", "8")
        self.assertEqual(code, 1)
        self.assertRegex(err, "(?s)tap-add.wav.*tap-add .take 2.*plain make WITHOUT --redo")
        self.assertNotIn("try again", err)
        self.assertNotIn("Traceback", err)
        code, err = self.run_cli("make", "--redo", "tap-add", "--max-chars", "8")  # the old advice led to this
        self.assertEqual(code, 1)
        self.assertIn("without --redo", err)
        self.assertEqual(self.run_cli("make"), (0, ""))
        self.assertEqual(read_json(self.root / "voice.lock.json")["selected"]["tap-add"]["take"], 2)
        self.assertEqual(self.sent[before:], ["Tap Add."])

    def test_a_finished_retake_never_ends_with_advice_to_try_again(self):
        self.assertEqual(self.run_cli("make", "--max-chars", "100"), (0, ""))
        locked = "def locked(cfg): raise PermissionError(13, 'in use', 'voice.lock.json')\nvoice.load_made = locked"
        code, err = self.run_cli("make", "--redo", "tap-add", "--max-chars", "8", extra=locked)
        self.assertEqual((code, err), (0, ""))

    def test_two_runs_at_once_and_a_killed_run(self):
        self.reply_now.clear()
        first = self.start("make", "--max-chars", "100")
        self.wait_for(lambda: self.sent)
        for args in (["make", "--max-chars", "100"], ["make", "--correct-to-free"]):
            code, err = self.run_cli(*args)
            self.assertEqual(code, 1)
            self.assertIn("already running", err)
        self.assertEqual(len(self.sent), 1)
        self.assertFalse((self.root / "voice.lock.json.check").exists())

        first.kill()
        first.wait(30)
        self.assertTrue((self.root / ".voice/run.lock").is_file())
        self.reply_now.set()
        with Store(self.root).run_lock():  # it was released
            pass
        before = len(self.sent)
        self.stops_until_approved("make", "--max-chars", "100")
        self.assertEqual(self.run_cli("make", "--max-chars", "100"), (0, ""))
        self.assertEqual(len(self.sent), before + 3)

    def stops_until_approved(self, *args):
        """Repeating the command must send nothing. Then this moves the record out, which stands for the user's approval."""
        record, sent = self.root / ".voice/sending.json", len(self.sent)
        results = [self.run_cli(*args) for _ in range(2)]
        self.assertEqual(len(self.sent), sent, "it was sent again")
        for code, err in results:
            self.assertEqual(code, 1)
            self.assertIn(str(record), err)
            self.assertIn("may have used credits", err)
            self.assertNotIn("Traceback", err)
        self.assertNotIn(KEY, record.read_text(encoding="utf-8"))
        shutil.move(record, self.root / "moved-out.json")

    def test_a_retake_killed_while_waiting_is_never_sent_again_without_approval(self):
        self.assertEqual(self.run_cli("make", "--max-chars", "100"), (0, ""))
        self.reply_now.clear()
        before, retake = len(self.sent), ["make", "--redo", "tap-add", "--max-chars", "8"]
        p = self.start(*retake)
        self.wait_for(lambda: len(self.sent) > before)
        p.kill()
        p.wait(30)
        self.reply_now.set()
        self.assertEqual(self.run_cli("make"), (0, ""))  # this sends nothing, so it still works and keeps the record
        self.stops_until_approved(*retake)
        self.assertEqual(self.sent[before:], ["Tap Add."])
        self.assertEqual(self.run_cli(*retake), (0, ""))
        self.assertEqual(self.sent[before:], ["Tap Add."] * 2)
        self.assertFalse((self.root / ".voice/sending.json").exists())

    def test_a_server_error_is_never_sent_again_without_approval(self):
        self.assertEqual(self.run_cli("make", "--max-chars", "100"), (0, ""))
        retake = ["make", "--redo", "tap-add", "--max-chars", "8"]
        for status, body in ((504, json.dumps({"detail": {"code": "timeout", "message": f"no credits used: {KEY}"}}).encode()),
                             (524, b"<html>A timeout occurred</html>")):
            with self.subTest(status=status):
                before, self.errors = len(self.sent), [(status, body)]
                code, err = self.run_cli(*retake)
                self.assertEqual(code, 1)
                self.assertIn(f"HTTP {status}", err)
                self.stops_until_approved(*retake)
                self.assertEqual(self.sent[before:], ["Tap Add."])
                self.assertEqual(self.run_cli(*retake), (0, ""))
                self.assertEqual(self.sent[before:], ["Tap Add."] * 2)
                self.assertFalse((self.root / ".voice/sending.json").exists())

    def test_a_key_in_the_project_stops_make_verify_and_master_without_showing_it(self):
        self.assertEqual(self.run_cli("make", "--max-chars", "100"), (0, ""))
        self.assertEqual(self.run_cli("verify"), (0, ""))
        sent = len(self.sent)
        for name in (".env", ".env.local"):
            path = self.root / name
            path.write_text(f"ELEVENLABS_API_KEY={KEY}_project\n", encoding="utf-8")  # run_cli() checks that KEY is never shown
            for args in (["make", "--redo", "tap-add", "--max-chars", "8"], ["verify"], ["master", "in.mp4", "out.mp4"]):
                with self.subTest(name=name, args=args):
                    code, err = self.run_cli(*args)
                    self.assertEqual(code, 1)
                    self.assertIn(str(path), err)
                    self.assertIn("Remotion can expose every value in this file", err)
                    self.assertNotIn("Traceback", err)
            path.unlink()
        self.assertEqual(len(self.sent), sent)
        self.assertFalse((self.root / ".voice/sending.json").exists())
        self.assertFalse((self.root / "out.mp4").exists())


if __name__ == "__main__":
    unittest.main()
