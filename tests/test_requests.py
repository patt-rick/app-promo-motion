# tests/test_requests.py
"""An unclear request must never lead to another payment without the user's approval. Uses a fake server on this computer."""
import base64
import contextlib
import functools
import io
import json
import re
import shutil
import socket
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from helpers import NARRATION
from test_audio import speechlike
from test_make import MakeCase
from test_records import snapshot
import voice
from voicelib import audio, common, eleven, store as store_mod
from voicelib.common import VoiceError, read_json, write_json
from voicelib.config import load_config
from voicelib.make import correct_to_free, line_key
from voicelib.store import Store

REAL = eleven.synthesize
KEY = "sk_fake_key_for_tests"
CHARS = {line["id"]: len(line["text"]) for line in NARRATION["lines"]}


class RequestCase(MakeCase):
    @property
    def record(self):
        return self.root / ".voice" / "sending.json"

    def blocked(self, **kw):
        """The run must stop before sending anything, change no takes, and keep the record. Returns the error."""
        sent, before = len(self.sent), self.record.read_bytes()
        takes = {p: p.read_bytes() for p in self.root.glob(".voice/takes/**/*") if p.is_file()}
        with self.assertRaises(VoiceError) as e:
            self.make(**kw)
        self.assertEqual((len(self.sent), self.record.read_bytes()), (sent, before))
        self.assertEqual({p: p.read_bytes() for p in self.root.glob(".voice/takes/**/*") if p.is_file()}, takes)
        self.assertIn(str(self.record), str(e.exception))
        return str(e.exception)

    def approve(self):
        """Stands for the user checking their ElevenLabs history, then approving a new request."""
        shutil.move(self.record, self.root / "moved-out.json")

    def unclear(self, **kw):
        """A run whose request gets no reply."""
        with mock.patch.object(eleven, "synthesize", side_effect=VoiceError("the connection failed")), self.assertRaises(VoiceError) as e:
            self.make(**kw)
        self.assertTrue(self.record.is_file())
        return str(e.exception)

    def cannot_delete(self):
        real = Path.unlink

        def unlink(path, *args, **kw):
            if path.name == "sending.json":
                raise PermissionError(13, "in use", str(path))
            return real(path, *args, **kw)

        return mock.patch.object(Path, "unlink", unlink)


class ReplyTests(RequestCase):
    """Every reply that ElevenLabs could send, using the real request code."""

    def setUp(self):
        super().setUp()
        self.replies, test = [], self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                text = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["text"]
                test.sent.append(text)
                test.seen = test.record.is_file()
                kind, status = test.replies.pop(0) if test.replies else ("whole", 200)
                data = json.dumps({"detail": {"code": "x", "message": "y"}}).encode()
                if status == 200 and kind != "unusable":
                    wav = audio.wav_bytes(speechlike(1.0, seed=len(test.sent)))
                    data = json.dumps({"audio_base64": base64.b64encode(wav).decode(), "alignment": None}).encode()
                if kind == "slow":
                    time.sleep(1.5)
                if kind in ("slow", "dropped"):
                    return
                self.send_response(status)
                if kind == "chunked":
                    self.send_header("Transfer-Encoding", "chunked")
                    data = b"%x\r\n%s\r\n0\r\n\r\n" % (len(data), data)
                elif kind == "cut chunk":
                    self.send_header("Transfer-Encoding", "chunked")
                    data = b"%x\r\n%s\r\n" % (len(data), data)
                elif kind != "no length":
                    self.send_header("Content-Length", str(len(data)))
                if status == 302:
                    self.send_header("Location", "/elsewhere")
                self.end_headers()
                self.wfile.write(data[:-5] if kind == "cut off" else data)

            def log_message(self, *args):
                pass

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads, server.handle_error = True, lambda *_: None  # some tests stop waiting for the reply
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.port, self.waits = server.server_port, []
        for name, value in (("BASE", f"http://127.0.0.1:{self.port}"), ("synthesize", functools.partial(REAL, timeout=1)),
                            ("find_key", lambda root, skill: (KEY, "a test")), ("sleep", lambda s: self.waits.append(self.record.is_file()))):
            patch = mock.patch.object(eleven, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def test_complete_error_replies_never_block_the_next_run(self):
        cases = [("whole", status) for status in (400, 401, 402, 404, 422)] + [("chunked", 402)]
        for case in cases:
            with self.subTest(case=case), self.copy():
                sent, self.replies = len(self.sent), [case]
                with self.assertRaisesRegex(VoiceError, f"HTTP {case[1]}") as e:
                    self.make()
                self.assertNotIn("may have used credits", str(e.exception))
                self.assertTrue(self.seen)  # the record was there while the request was waiting
                self.assertFalse(self.record.exists())
                self.make()
                self.assertEqual(len(self.sent), sent + 4)
                self.assertFalse(self.record.exists())

    def test_the_record_stays_between_429_retries_and_goes_after_the_last_one(self):
        self.replies = [("whole", 429)] * 4
        with self.assertRaisesRegex(VoiceError, "HTTP 429"):
            self.make()
        self.assertEqual((self.waits, len(self.sent)), ([True] * 3, 4))
        self.assertFalse(self.record.exists())
        self.make()
        self.assertEqual(len(self.sent), 7)

    def test_a_request_that_was_never_sent_does_not_block_the_next_run(self):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            closed = s.getsockname()[1]
        cases = {
            "DNS": mock.patch.object(socket, "getaddrinfo", side_effect=socket.gaierror(11001, "getaddrinfo failed")),
            "refused": mock.patch.object(eleven, "BASE", f"http://127.0.0.1:{closed}"),
        }
        for name, problem in cases.items():
            # Windows takes about 2 seconds to refuse a connection.
            with self.subTest(name), self.copy(), mock.patch.object(eleven, "synthesize", functools.partial(REAL, timeout=30)):
                with problem, self.assertRaisesRegex(VoiceError, "nothing was sent") as e:
                    self.make()
                self.assertNotIn("may have used credits", str(e.exception))
                self.assertFalse(self.record.exists())
                self.assertEqual(self.sent, [])
        self.make()
        self.assertEqual(len(self.sent), 3)

    def test_anything_unclear_blocks_new_requests_until_the_user_approves(self):
        cases = [("slow", 200), ("dropped", 200), ("cut off", 200), ("cut chunk", 200), ("unusable", 200), ("cut off", 500),
                 ("cut chunk", 500), ("no length", 500), ("no length", 429), ("cut off", 429), ("whole", 302)]
        for case in cases:
            with self.subTest(case=case), self.copy():
                sent, self.replies = len(self.sent), [case]
                with self.assertRaisesRegex(VoiceError, "may have used credits") as e:
                    self.make()
                self.assertIn(str(self.record), str(e.exception))
                self.assertNotIn("run plain make", str(e.exception))
                self.assertEqual((len(self.sent), self.waits), (sent + 1, []))
                self.blocked()
                self.approve()
                self.make()
                self.assertEqual(len(self.sent), sent + 4)

    def test_a_server_error_or_408_never_leads_to_another_payment(self):
        """Each reply is complete, and its body is JSON, but the work may already have been done."""
        self.make()
        redo = {"redo": ["tap-add"], "max_chars": 8}
        cases = [("whole", status) for status in (408, 500, 502, 503, 504, 524)] + [("chunked", 504)]
        for case in cases:
            with self.subTest(case=case), self.copy():
                sent, self.replies = len(self.sent), [case]
                with self.assertRaisesRegex(VoiceError, f"HTTP {case[1]}.*may have used credits") as e:
                    self.make(**redo)
                self.assertNotIn(KEY, str(e.exception))
                self.assertIn(str(self.record), str(e.exception))
                for _ in range(2):
                    self.assertIn("may have used credits", self.blocked(**redo))
                self.assertEqual((len(self.sent), self.waits), (sent + 1, []))
                self.approve()
                self.make(**redo)
                self.assertEqual(self.sent[sent:], ["Tap Add."] * 2)
                self.assertFalse(self.record.exists())

    def test_a_504_after_a_429_is_unclear(self):
        self.replies = [("whole", 429), ("whole", 504)]
        with self.assertRaisesRegex(VoiceError, "HTTP 504.*may have used credits"):
            self.make()
        self.assertEqual((self.waits, len(self.sent)), ([True], 2))
        self.blocked()
        self.approve()
        self.make()
        self.assertEqual(len(self.sent), 5)

    def test_a_dropped_retry_after_a_429_is_unclear(self):
        self.replies = [("whole", 429), ("dropped", 200)]
        with self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.make()
        self.blocked()

    def test_a_reset_after_the_request_was_sent_is_never_treated_as_refused(self):
        """Only a refusal while connecting proves that nothing was sent."""
        with mock.patch("http.client.HTTPConnection.getresponse", side_effect=ConnectionRefusedError(10061, "refused")), \
                self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.make()
        end = time.monotonic() + 30
        while not self.sent:  # this client never waits for a reply, so the server may still be reading the request
            self.assertLess(time.monotonic(), end, "timed out")
            time.sleep(0.05)
        self.blocked()
        time.sleep(0.5)
        self.assertEqual(len(self.sent), 1)

    def test_an_unclear_second_request_keeps_the_first_line(self):
        self.replies = [("whole", 200), ("dropped", 200)]
        with self.assertRaises(VoiceError) as e:
            self.make()
        self.assertRegex(str(e.exception), r"(?s)may have used credits.*intro \(take 1\)")
        self.assertIn(str(self.record), str(e.exception))
        self.assertEqual(read_json(self.record)["id"], "tap-add")
        self.blocked()
        self.approve()
        self.make()
        self.assertEqual(self.sent, [NARRATION["lines"][i]["text"] for i in (0, 1, 1, 2)])


class RecordTests(RequestCase):
    def test_the_record_is_saved_under_the_run_lock_before_each_request(self):
        seen = []

        def look(*args):
            with self.assertRaisesRegex(VoiceError, "already running"), Store(self.root).run_lock():
                pass
            seen.append((read_json(self.record), self.record.read_text(encoding="utf-8")))
            return self.fake(*args)

        with mock.patch.object(eleven, "synthesize", look), mock.patch.object(eleven, "find_key", lambda *_: (KEY, "a test")):
            self.make()
        keys = {line.id: line_key(load_config(self.root), line) for line in load_config(self.root).lines}
        self.assertEqual([r for r, _ in seen],
                         [{"id": i, "key": keys[i], "plan": "free", "characters": CHARS[i], "take": 1} for i in CHARS])
        for line, (_, text) in zip(NARRATION["lines"], seen):
            self.assertNotIn(KEY, text)
            self.assertNotIn(line["text"], text)
        self.assertFalse(self.record.exists())

    def test_the_record_is_synced_before_the_request(self):
        steps, real_sync, real_replace = [], store_mod.os.fsync, store_mod.os.replace

        def replace(src, dst):
            steps.append(Path(dst).name)
            real_replace(src, dst)

        def look(*args):
            self.assertEqual(steps[-2:], ["sync", "sending.json"])
            return self.fake(*args)

        with mock.patch.object(store_mod.os, "fsync", lambda fd: (steps.append("sync"), real_sync(fd))), \
                mock.patch.object(store_mod.os, "replace", replace), mock.patch.object(eleven, "synthesize", look), \
                mock.patch.object(common, "POSIX", False):  # only counts file syncs
            self.make()

    def test_nothing_is_sent_if_the_record_cannot_be_written(self):
        real = store_mod.write_json

        def fails(path, obj):
            if path.name == "sending.json":
                raise PermissionError(13, "in use", str(path))
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fails), self.assertRaises(PermissionError):
            self.make()
        self.assertEqual((self.sent, list(self.root.glob(".voice/takes/*"))), ([], []))
        self.assertFalse(self.record.exists())
        self.make()

    def test_the_take_must_go_in_the_recorded_folder(self):
        self.make()
        key = read_json(self.root / "voice.lock.json")["selected"]["tap-add"]["key"]
        with mock.patch.object(Store, "_next", return_value=1), self.assertRaisesRegex(VoiceError, "already exists.*nothing was sent"):
            self.make(redo=["tap-add"])
        self.assertEqual(len(self.sent), 3)
        self.assertFalse(self.record.exists())

        def another_take_appears(*args):
            (self.root / f".voice/takes/tap-add/{key}/2").mkdir()
            return self.fake(*args)

        with mock.patch.object(eleven, "synthesize", another_take_appears), self.assertRaises(VoiceError):
            self.make(redo=["tap-add"])
        self.assertFalse((self.root / f".voice/takes/tap-add/{key}/3").exists())
        self.blocked(redo=["tap-add"])

    def test_a_failure_at_each_step_of_saving_never_leads_to_another_request(self):
        starts = lambda text: lambda path, *_, **__: path.name.startswith(text)
        # After the first four, the audio isn't recoverable. After the rest, the next run finishes the take.
        steps = {
            "folder": (Path, "mkdir", lambda path, *_, **__: path.name == "1", False),
            "marker": (store_mod, "_write_new", starts("undelivered"), False),
            "pending": (store_mod, "write_json", starts("pending.json"), False),
            "raw": (store_mod, "_write_new", starts("raw."), False),
            "source": (store_mod, "write_json", starts("voice.lock.json"), True),
            "choice": (store_mod, "write_json", starts("choice-"), True),
            "meta": (store_mod, "write_json", starts("meta.json"), True),
            "pending deleted": (Path, "unlink", starts("pending.json"), True),
        }
        for step, (owner, name, match, recovers) in steps.items():
            for error in (OSError(28, "No space left on device", step), KeyboardInterrupt()):
                with self.subTest(step=step, error=type(error).__name__), self.copy():
                    sent = len(self.sent)
                    with self.assertRaises((VoiceError, KeyboardInterrupt)) as e, self.fails(owner, name, match, error, before=True):
                        self.make()
                    self.assertTrue(self.record.is_file())
                    if recovers:
                        self.assertNotIn(str(self.record), str(e.exception))  # plain make is all that's needed
                        self.make()
                        self.assertEqual(len(self.sent), sent + 3)
                        self.assertFalse(self.record.exists())
                        continue
                    if isinstance(error, OSError):
                        self.assertIn(str(self.record), str(e.exception))
                        self.assertNotIn("run plain make", str(e.exception))
                    raw = list(self.root.glob(".voice/takes/intro/*/1/raw.mp3"))
                    self.assertEqual(len(raw), 1 if step in ("marker", "pending") else 0)
                    for _ in range(2):
                        with self.assertRaisesRegex(VoiceError, "may have used credits"):
                            self.make()
                    # Even once the incomplete take is out of the way, the record still stops new requests.
                    for folder in self.root.glob(".voice/takes/intro/*/1"):
                        shutil.move(folder, self.root / "moved-out")
                    self.blocked()
                    self.assertEqual(len(self.sent), sent + 1)

    def test_a_kept_record_for_a_saved_take_is_shown_then_deleted_by_the_next_run(self):
        with self.cannot_delete():
            warnings = self.make()  # each new record replaces the last one, whose take is saved
        self.assertEqual(len(self.sent), 3)
        self.assertTrue(any(str(self.record) in w and "next run" in w for w in warnings))
        self.assertEqual(read_json(self.record)["id"], "choose")
        with self.cannot_delete():
            self.assertTrue(any(str(self.record) in w for w in self.make(max_chars=0)))
            self.make(redo=["intro"])
        self.assertFalse(any(str(self.record) in w for w in self.make(max_chars=0)))
        self.assertFalse(self.record.exists())
        self.assertEqual(len(self.sent), 4)

    def test_the_original_error_is_shown_when_the_record_cannot_be_deleted(self):
        with self.cannot_delete(), self.assertRaises(VoiceError) as e, \
                mock.patch.object(eleven, "synthesize", side_effect=eleven.NotCharged("ElevenLabs returned HTTP 401")):
            self.make()
        self.assertRegex(str(e.exception), "(?s)HTTP 401.*in use")
        self.assertIn(str(self.record), str(e.exception))
        self.blocked()

    def test_the_original_error_is_shown_even_if_the_cache_cannot_be_read(self):
        def fails(*args):
            patch = mock.patch.object(Store, "_metas", side_effect=PermissionError(13, "Access is denied", "takes"))
            patch.start()
            self.addCleanup(patch.stop)
            raise VoiceError("the connection failed")

        with mock.patch.object(eleven, "synthesize", fails), self.assertRaisesRegex(VoiceError, "^the connection failed") as e:
            self.make()
        self.assertIn(str(self.record), str(e.exception))

    def test_only_the_exact_saved_take_clears_the_record(self):
        self.make()
        chosen = read_json(self.root / "voice.lock.json")["selected"]["tap-add"]
        good = {"id": "tap-add", "key": chosen["key"], "plan": "free", "characters": 8, "take": 1}
        for change in ({"id": "intro"}, {"key": "0" * 16}, {"take": 2}):
            with self.subTest(change=change), self.copy():
                write_json(self.record, {**good, **change})
                self.blocked(redo=["choose"])
        with self.copy():
            next(self.root.glob(".voice/takes/tap-add/*/1/raw.mp3")).write_bytes(b"changed")
            write_json(self.record, good)
            self.blocked(redo=["tap-add"])
        for plan in ("free", "paid"):  # --correct-to-free may have relabelled a paid take
            with self.subTest(plan=plan), self.copy():
                write_json(self.record, {**good, "plan": plan})
                self.make(redo=["choose"])
                self.assertFalse(self.record.exists())

    def test_a_free_record_is_never_cleared_by_a_paid_take_or_an_import(self):
        self.narration["plan"] = "paid"
        self.make()
        key = read_json(self.root / "voice.lock.json")["selected"]["choose"]["key"]
        write_json(self.record, {"id": "choose", "key": key, "plan": "free", "characters": 15, "take": 1})
        self.blocked(redo=["tap-add"])
        Store(self.root).add_take("intro", "k1", b"x", "mp3", {}, "elevenlabs", "paid", imported=True)
        write_json(self.record, {"id": "intro", "key": "k1", "plan": "paid", "characters": 15, "take": 1})
        self.blocked(redo=["tap-add"])

    def test_a_correction_does_not_leave_a_saved_take_blocking_requests(self):
        self.narration["plan"] = "paid"
        with self.cannot_delete():
            self.make()
            self.narration["plan"] = "free"
            self.save()
            correct_to_free(load_config(self.root))
        self.assertEqual(read_json(self.record)["plan"], "paid")
        self.make(redo=["intro"])
        self.assertEqual(len(self.sent), 4)
        self.assertFalse(self.record.exists())

    def test_runs_that_send_nothing_still_work_and_keep_the_record(self):
        for damaged in (False, True):
            with self.subTest(damaged=damaged), self.copy():
                self.narration = json.loads(json.dumps(NARRATION))
                self.make()
                self.make(redo=["tap-add"])
                self.unclear(redo=["tap-add"])
                if damaged:
                    self.record.write_bytes(b'{"id": ')
                sent, before = len(self.sent), self.record.read_bytes()
                self.make(max_chars=None)
                self.make(max_chars=None, take={"tap-add": 1})
                self.assertEqual(self.selected(), 1)
                self.blocked(redo=["tap-add"])
                self.narration["lines"][0]["text"] = "Something else."
                self.blocked(take={"tap-add": 2})
                self.narration["lines"][0]["text"] = NARRATION["lines"][0]["text"]
                self.make(max_chars=None)
                self.assertEqual(self.selected(), 1)  # the stopped run didn't save its choice
                self.save()
                correct_to_free(load_config(self.root))
                self.use_files()
                self.make(max_chars=None)
                self.assertEqual((len(self.sent), self.record.read_bytes()), (sent, before))

    def test_the_message_says_exactly_what_to_do_and_comes_before_the_character_limit(self):
        first = self.unclear()
        for limit in (None, 1, 1000):
            later = self.blocked(max_chars=limit)
            self.assertNotIn("--max-chars", later)
            for text in (first, later):
                self.assertRegex(text, '(?s)may have used credits.*ask the user.*ElevenLabs usage or history.*Only after they approve'
                                       '.*move.*out of the project.*[Nn]ever (delete or move|move or delete) it')
        self.assertIn('"intro"', later)
        self.assertIn(f'{CHARS["intro"]} characters', later)

    def test_a_damaged_record_blocks_requests_and_its_path_is_shown(self):
        self.record.parent.mkdir()
        good = {"id": "intro", "key": "k1", "plan": "free", "characters": 5, "take": 1}
        damaged = [b"", b"[]", b"{}", b"\xff\xfe"] + [json.dumps({**good, **bad}).encode() for bad in (
            {"id": 1}, {"id": "../x"}, {"key": None}, {"plan": "x"}, {"characters": "5"}, {"take": 0}, {"take": True})]
        for data in damaged:
            with self.subTest(data=data):
                self.record.write_bytes(data)
                self.assertRegex(self.blocked(), "damaged")
        self.record.unlink()
        self.record.mkdir()  # it exists, but can't be read as a file
        with self.assertRaisesRegex(VoiceError, re.escape(str(self.record))):
            self.make()
        self.assertEqual(self.sent, [])

    def test_the_longest_paths_are_tested_before_anything_is_sent(self):
        self.make()
        self.make(redo=["choose"])
        self.narration["lines"][0]["id"] = "a-much-longer-id-than-any-of-the-others"
        real, probes, used = common.tempfile.mkstemp, [], []

        def note(dir=None, prefix=None):
            path = (Path(dir) / (prefix + "x" * 8)).relative_to(self.root)
            checking = path.parts[:2] == (".voice", "check") or path.name.startswith("sending.test")
            (probes if checking else used).append(path)
            return real(dir=dir, prefix=prefix)

        with mock.patch.object(common.tempfile, "mkstemp", note):
            self.make(take={"choose": 1})
        takes = [p for p in used if p.parts[0] == ".voice"]
        self.assertIn("sending.json", {p.name[:12] for p in takes})
        self.assertIn(len(str(next(p for p in takes if p.name.startswith("sending.json")))), {len(str(p)) for p in probes})
        self.assertGreaterEqual(max(len(str(p)) for p in probes), max(len(str(p)) for p in used))
        self.assertGreaterEqual(max(len(part) for p in probes for part in p.parts), max(len(part) for p in used for part in p.parts))
        choices = {p.parts[2] for p in probes if p.name.startswith("choice-")}
        self.assertEqual(choices, {line["id"] for line in self.narration["lines"]})  # --take saves one too, without a new take
        self.assertFalse([p for p in self.root.glob(".voice/*") if p.name.startswith(("check", "sending"))])
        self.assertEqual(len(list(self.root.glob(".voice/takes/*/*/*"))) - len(list(self.root.glob(".voice/takes/*/*/choice-*"))), 5)

    def test_nothing_is_sent_if_the_record_path_would_fail(self):
        real = common.tempfile.mkstemp

        def fails(dir=None, prefix=None):
            if prefix.startswith("sending.t"):
                raise FileNotFoundError(2, "No such file or directory", f"{dir}/{prefix}")
            return real(dir=dir, prefix=prefix)

        with mock.patch.object(common.tempfile, "mkstemp", fails), self.assertRaisesRegex(VoiceError, "nothing was sent"):
            self.make()
        self.assertEqual(self.sent, [])
        self.assertFalse(self.record.exists())


class CheckTests(RequestCase):
    def check(self):
        """Runs check, proves that it changed nothing, and returns (its output, its character count)."""
        self.save()
        before, out = snapshot(self.root), io.StringIO()
        with contextlib.redirect_stdout(out):
            voice.do_check(load_config(self.root))
        self.assertEqual(snapshot(self.root), before)
        return out.getvalue(), int(re.search(r"make would send (\d+) characters", out.getvalue())[1])

    def make_needs(self):
        """The number of characters that make itself would need."""
        sent = len(self.sent)
        try:
            self.make(max_chars=0)
            needed = 0
        except VoiceError as e:
            needed = int(re.search(r"this would send (\d+) characters", str(e))[1])
        self.assertEqual(len(self.sent), sent)
        return needed

    def unfinished(self, **kw):
        """A crash just after the audio is saved. The next run can finish the take."""
        with self.assertRaises(KeyboardInterrupt), \
                self.fails(store_mod, "_write_new", lambda path, _: path.name == "raw.mp3", KeyboardInterrupt()):
            self.make(**kw)

    def test_takes_that_make_will_recover_are_not_counted(self):
        self.unfinished()
        out, chars = self.check()
        self.assertRegex(out, r"intro \(intro\): .*make will recover take 1")
        self.assertNotRegex(out, r"intro \(intro\): needs audio")
        self.assertRegex(out, r"tap-add \(add\): needs audio")
        self.assertNotIn("will stop", out)  # that take also answers the request in sending.json
        self.assertEqual((chars, self.make_needs()), (CHARS["tap-add"] + CHARS["choose"],) * 2)
        out, chars = self.check()
        self.assertNotIn("recover", out)
        self.assertEqual(chars, CHARS["tap-add"] + CHARS["choose"])

    def test_an_unfinished_retake_is_shown(self):
        self.make()
        self.unfinished(redo=["tap-add"])
        out, chars = self.check()
        self.assertRegex(out, r"tap-add \(add\): saved.*make will recover take 2")
        self.assertEqual((chars, self.make_needs(), self.selected()), (0, 0, 2))

    def test_it_counts_with_every_source_record_like_make(self):
        self.narration.update(plan="paid")
        self.make()
        lock = self.root / "voice.lock.json"
        raw = read_json(lock)["selected"]["intro"]["sha"]
        saved = self.root / ".voice/sources.json"
        write_json(saved, {**read_json(saved), raw: store_mod.FREE})
        for old_lock in (True, False):
            with self.subTest(old_lock=old_lock), self.copy():
                if not old_lock:
                    (self.root / "voice.lock.json").unlink()
                self.assertEqual((self.check()[1], self.make_needs()), (CHARS["intro"],) * 2)

    def test_a_take_for_another_plan_or_text_still_needs_audio(self):
        self.unfinished()
        self.narration["lines"][0]["text"] = "Changed."
        self.assertEqual((self.check()[1], self.make_needs()), (8 + CHARS["tap-add"] + CHARS["choose"],) * 2)

    def test_it_says_when_make_will_stop(self):
        self.make()
        self.unclear(redo=["tap-add"])
        self.assertNotIn("will stop", self.check()[0])  # make has nothing to send, so it won't stop
        self.narration["lines"][0]["text"] = "Changed."
        good = self.record.read_bytes()
        for data in (good, b""):
            self.record.write_bytes(data)
            out, chars = self.check()
            self.assertRegex(out, "make will stop before sending anything: .*" + re.escape(str(self.record)))
            self.assertEqual(chars, 8)
            self.blocked()

    def test_it_says_when_make_will_stop_for_another_reason(self):
        self.make()
        with self.copy():
            (self.root / ".voice/correcting-to-free").write_bytes(b"")
            self.assertRegex(self.check()[0], "make will stop before sending anything: .*--correct-to-free again")
        with self.copy():
            folder = next(self.root.glob(".voice/takes/intro/*")) / "2"
            folder.mkdir()
            (folder / "undelivered").write_bytes(b"")
            self.assertRegex(self.check()[0], "make will stop before sending anything: .*" + re.escape(str(folder)))
        with self.copy():
            path = next(self.root.glob(".voice/takes/intro/*/choice-free.json"))
            path.write_bytes(b"")
            self.assertRegex(self.check()[0], "make will stop before sending anything: .*" + re.escape(str(path)))
        with self.copy():
            for meta in self.root.glob(".voice/takes/*/*/1/meta.json"):
                write_json(meta, {**read_json(meta), "plan": "paid"})
            self.assertRegex(self.check()[0], "make will stop before sending anything: .*saved as made on a paid plan")

    def test_it_changes_nothing_in_a_new_project(self):
        self.assertEqual(self.check()[1], sum(CHARS.values()))
        self.assertFalse((self.root / ".voice").exists())


if __name__ == "__main__":
    unittest.main()
