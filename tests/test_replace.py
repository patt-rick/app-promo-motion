# tests/test_replace.py
"""Renames on Windows can fail for a moment if another program has either file open. Only the rename is ever repeated."""
import contextlib
import json
import os
import unittest
from pathlib import Path
from unittest import mock

from test_make import MakeCase
from voicelib import common, store as store_mod
from voicelib.common import file_problem, read_json, sha, write_atomic
from voicelib.store import FREE, Store

WAITS = [0.05, 0.1, 0.25, 0.6]
REAL = os.replace
ON_WINDOWS = unittest.skipUnless(os.name == "nt", "only Windows stops a rename when a file is open")


def windows_error(code, src="src", dst="dst"):
    e = PermissionError(13, "in use", str(src), code, str(dst))
    if os.name != "nt":
        e.winerror = code
    return e


class ReplaceCase(MakeCase):
    def setUp(self):
        super().setUp()
        self.waits, self.tries, self.errors, self.on_wait = [], [], [], lambda: None

        def wait(seconds):
            self.waits.append(seconds)
            self.on_wait()

        patch = mock.patch.object(common, "sleep", wait, create=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.lock = self.root / "voice.lock.json"
        self.path = self.root / "voice.ts"

    @contextlib.contextmanager
    def renames(self, match, error=None, times=1000):
        """Records each matching rename. The first `times` of them raise error(src, dst), if there is one."""
        self.waits.clear()
        self.tries.clear()
        self.errors.clear()

        def replace(src, dst):
            if match(Path(src), Path(dst)):
                self.tries.append((Path(src), Path(dst)))
                if error and len(self.tries) <= times:
                    self.errors.append(error(src, dst))
                    raise self.errors[-1]
            return REAL(src, dst)

        with mock.patch.object(common.os, "replace", replace):
            yield

    def to_path(self, src, dst):
        return dst == self.path

    def checks_lock(self, src, dst):
        return src.name == "voice.lock.json.check" and dst == self.lock

    def temp_files(self):
        return [p for p in self.root.iterdir() if p.name.startswith(self.path.name + ".")]

    def edit_lock(self):
        """Stands for an editor saving a new Free record. Returns the new contents."""
        lock = read_json(self.lock)
        lock["sources"][sha(b"someone else's audio")] = FREE
        self.lock.write_text(json.dumps(lock), encoding="utf-8")
        return self.lock.read_bytes()


class TemporaryTests(ReplaceCase):
    @ON_WINDOWS
    def test_preflight_gets_past_a_lock_file_that_is_open_for_a_moment(self):
        store = Store(self.root)
        store.record_source(b"mine", "elevenlabs", "free")
        before = self.lock.read_bytes()
        reader = open(self.lock, "rb")
        self.addCleanup(reader.close)
        self.on_wait = reader.close
        store.preflight()
        self.assertEqual((self.waits, reader.closed), (WAITS[:1], True))
        self.assertEqual(self.lock.read_bytes(), before)
        self.assertFalse((self.root / "voice.lock.json.check").exists())

    def test_the_new_contents_are_saved_after_a_temporary_failure(self):
        for code in (5, 32):
            for old in (b"old", None):
                for times in (1, 4):
                    with self.subTest(code=code, old=old, times=times):
                        self.path.unlink(missing_ok=True)
                        if old is not None:
                            self.path.write_bytes(old)
                        with self.renames(self.to_path, lambda src, dst: windows_error(code, src, dst), times):
                            write_atomic(self.path, b"new")
                        self.assertEqual(self.path.read_bytes(), b"new")
                        self.assertEqual((len(self.tries), self.waits), (times + 1, WAITS[:times]))
                        self.assertEqual(len(set(self.tries)), 1)  # the same synced file every time
                        self.assertEqual(self.temp_files(), [])

    def test_a_held_pending_file_after_a_reply_still_saves_the_take_with_one_request(self):
        self.make()
        sent, takes = len(self.sent), self.root / ".voice" / "takes"
        with self.renames(lambda src, dst: dst.name == "pending.json" and takes in dst.parents,
                          lambda src, dst: windows_error(32, src, dst), 1):
            self.make(redo=["tap-add"], max_chars=8)
        self.assertEqual((len(self.sent), len(self.tries), self.waits), (sent + 1, 2, WAITS[:1]))
        folder = self.tries[0][1].parent
        self.assertEqual((folder.name, self.selected()), ("2", 2))
        self.assertEqual({p.name for p in folder.iterdir()}, {"raw.mp3", "meta.json"})
        self.assertEqual(sha((folder / "raw.mp3").read_bytes()), read_json(folder / "meta.json")["sha"])
        self.assertFalse((self.root / ".voice/sending.json").exists())
        self.make(max_chars=None)
        self.assertEqual((len(self.sent), self.selected()), (sent + 1, 2))


class LastingTests(ReplaceCase):
    @ON_WINDOWS
    def test_a_lock_file_that_stays_open_stops_before_any_request(self):
        Store(self.root).record_source(b"mine", "elevenlabs", "free")
        before = self.lock.read_bytes()
        with open(self.lock, "rb"), self.renames(self.checks_lock), self.assertRaises(PermissionError) as e:
            self.make()
        self.assertEqual(self.waits, WAITS)
        self.assertAlmostEqual(sum(self.waits), 1.0)
        self.assertEqual(len(self.tries), 5)
        self.assertEqual((e.exception.winerror, e.exception.filename2), (5, str(self.lock)))
        self.assertEqual((self.sent, self.lock.read_bytes()), ([], before))

    def test_nothing_is_sent_if_the_request_record_stays_held(self):
        record = self.root / ".voice" / "sending.json"
        with self.renames(lambda src, dst: dst == record, lambda src, dst: windows_error(32, src, dst)), \
                self.assertRaises(PermissionError) as e:
            self.make()
        self.assertEqual((len(self.tries), self.waits), (5, WAITS))
        self.assertIs(e.exception, self.errors[-1])
        self.assertEqual(self.sent, [])
        self.assertEqual(list(record.parent.glob("sending*")), [])
        self.assertEqual(list(self.root.glob(".voice/takes/*")), [])

    def test_other_errors_are_never_retried(self):
        for error in (OSError(28, "disk full"), PermissionError(13, "in use"), windows_error(33)):
            with self.subTest(error=repr(error), code=getattr(error, "winerror", None)):
                self.path.write_bytes(b"old")
                with self.renames(self.to_path, lambda src, dst: error, 1), self.assertRaises(OSError) as e:
                    write_atomic(self.path, b"new")
                self.assertIs(e.exception, error)
                self.assertEqual((len(self.tries), self.waits), (1, []))
                self.assertEqual((self.path.read_bytes(), self.temp_files()), (b"old", []))


class ChangedTests(ReplaceCase):
    """If the destination changes during the wait, the rename must not be tried again."""

    def setUp(self):
        super().setUp()
        self.store = Store(self.root)
        self.store.record_source(b"mine", "elevenlabs", "free")

    def stops(self, match, action, code=5):
        """One try, then the original rename error."""
        with self.renames(match, lambda src, dst: windows_error(code, src, dst), 1), self.assertRaises(PermissionError) as e:
            action()
        self.assertEqual((len(self.tries), self.waits), (1, WAITS[:1]))
        self.assertIs(e.exception, self.errors[0])

    def test_a_free_record_saved_during_the_wait_is_kept(self):
        cases = {
            "preflight": (self.checks_lock, self.store.preflight),
            "record_hashes": (lambda src, dst: dst == self.lock,
                              lambda: self.store.record_hashes([sha(b"new")], "elevenlabs", "free")),
        }
        original = self.lock.read_bytes()
        for name, (match, action) in cases.items():
            with self.subTest(name):
                self.lock.write_bytes(original)
                edited = []
                self.on_wait = lambda: edited.append(self.edit_lock())
                self.stops(match, action)
                self.assertEqual([self.lock.read_bytes()], edited)
                self.assertEqual(read_json(self.lock)["sources"][sha(b"someone else's audio")], FREE)

    def test_a_change_made_while_the_check_file_is_written_is_kept(self):
        real, edited = store_mod.write_json, []

        def write(path, obj):
            if path.name == "voice.lock.json.check":
                edited.append(self.edit_lock())
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", write):
            self.stops(self.checks_lock, self.store.preflight)
        self.assertEqual([self.lock.read_bytes()], edited)

    def test_a_destination_created_deleted_or_unreadable_during_the_wait_is_left_alone(self):
        unreadable = mock.patch.object(Path, "read_bytes", side_effect=PermissionError(13, "can't read"))
        cases = {
            "created": (None, lambda: self.path.write_bytes(b"theirs"), b"theirs"),
            "deleted": (b"old", self.path.unlink, None),
            "unreadable": (b"old", unreadable.start, b"old"),
        }
        for code in (5, 32):
            for name, (old, change, expected) in cases.items():
                with self.subTest(name, code=code):
                    self.path.unlink(missing_ok=True)
                    if old is not None:
                        self.path.write_bytes(old)
                    self.on_wait = change
                    try:
                        self.stops(self.to_path, lambda: write_atomic(self.path, b"new"), code)
                    finally:
                        if name == "unreadable" and self.waits:
                            unreadable.stop()
                    self.assertEqual(self.path.read_bytes() if self.path.exists() else None, expected)
                    self.assertEqual(self.temp_files(), [])


class CleanupTests(ReplaceCase):
    def cannot_delete_temp(self):
        real = os.unlink

        def unlink(path, *args, **kw):
            if Path(path).name.startswith(self.path.name + "."):
                raise PermissionError(13, "the temp file is in use", str(path))
            return real(path, *args, **kw)

        return mock.patch.object(common.os, "unlink", unlink)

    def test_a_failed_cleanup_never_hides_the_rename_error(self):
        self.path.write_bytes(b"old")
        with self.renames(self.to_path, lambda src, dst: windows_error(32, src, dst)), self.cannot_delete_temp(), \
                self.assertRaises(PermissionError) as e:
            write_atomic(self.path, b"new")
        self.assertEqual(file_problem(e.exception), f"can't use {self.path} (in use)")
        self.assertIs(e.exception, self.errors[-1])
        self.assertEqual(self.path.read_bytes(), b"old")

    def test_ctrl_c_during_the_wait_is_passed_on_and_the_temp_file_is_removed(self):
        def stop():
            raise KeyboardInterrupt

        self.on_wait = stop
        for can_delete in (True, False):
            with self.subTest(can_delete=can_delete):
                self.path.write_bytes(b"old")
                cleanup = contextlib.nullcontext() if can_delete else self.cannot_delete_temp()
                with self.renames(self.to_path, lambda src, dst: windows_error(5, src, dst)), cleanup, \
                        self.assertRaises(KeyboardInterrupt):
                    write_atomic(self.path, b"new")
                self.assertEqual((len(self.tries), self.path.read_bytes()), (1, b"old"))
                self.assertEqual(len(self.temp_files()), 0 if can_delete else 1)


if __name__ == "__main__":
    unittest.main()
