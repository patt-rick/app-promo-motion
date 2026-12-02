# tests/test_sync.py
"""On POSIX, new, renamed and deleted entries are synced, as well as the files themselves.

The POSIX folder calls are simulated, so these tests also run on Windows. Every other file operation is real. They can't show
what a real POSIX disk does.
"""
import contextlib
import os
import unittest
from pathlib import Path
from unittest import mock

from test_make import MakeCase
from voicelib import common, eleven, store as store_mod
from voicelib.common import VoiceError, read_json, sha, write_atomic, write_json
from voicelib.config import load_config
from voicelib.make import correct_to_free
from voicelib.store import Store

FIRST_FAKE = 10**6  # real file numbers are much smaller


class SyncCase(MakeCase):
    posix = True

    def setUp(self):
        super().setUp()
        self.events, self.folders, self.closed = [], {}, []
        self.broken = lambda path: False  # not "fail", which unittest uses for every check
        real = {name: getattr(os, name) for name in ("open", "fsync", "close", "replace")}
        real_new, real_unlink, real_send = store_mod._write_new, Path.unlink, eleven.synthesize

        def open_(path, *args, **kw):
            if not Path(path).is_dir():
                return real["open"](path, *args, **kw)
            fd = FIRST_FAKE + len(self.folders)
            self.folders[fd] = Path(path)
            return fd

        def fsync(fd):
            if fd not in self.folders:
                return real["fsync"](fd)
            self.note("sync", self.folders[fd])
            if self.broken(self.folders[fd]):
                raise OSError(5, "Input/output error")

        def close(fd):
            return self.closed.append(fd) if fd in self.folders else real["close"](fd)

        def replace(src, dst):
            real["replace"](src, dst)
            self.note("save", dst)

        def new(path, data):
            real_new(path, data)
            self.note("save", path)

        def unlink(path, *args, **kw):
            existed = path.exists()
            real_unlink(path, *args, **kw)
            if existed:
                self.note("delete", path)

        def send(*args):
            self.note("send", self.root)
            result = real_send(*args)
            self.note("reply", self.root)
            return result

        patches = [mock.patch.object(common.os, "open", open_), mock.patch.object(common.os, "fsync", fsync),
                   mock.patch.object(common.os, "close", close), mock.patch.object(common.os, "replace", replace),
                   mock.patch.object(store_mod, "_write_new", new), mock.patch.object(Path, "unlink", unlink),
                   mock.patch.object(eleven, "synthesize", send),
                   mock.patch.object(common, "POSIX", self.posix, create=True)]
        for patch in patches:
            patch.start()
            self.addCleanup(patch.stop)

    def note(self, what, path):
        with contextlib.suppress(ValueError):  # leaves out anything outside this project
            self.events.append((what, Path(path).relative_to(self.root).as_posix()))

    @property
    def record(self):
        return self.root / ".voice" / "sending.json"

    def assert_order(self, *steps, events=None):
        """Each step must come after the one before it."""
        at = -1
        events = self.events if events is None else events
        for step in steps:
            self.assertIn(step, events[at + 1:], f"after {steps[:steps.index(step)]}")
            at = events.index(step, at + 1)


class FolderTests(SyncCase):
    def test_a_saved_file_and_its_new_folders_are_synced(self):
        path = self.root / "a" / "b" / "c.json"
        write_atomic(path, b"new")
        self.assert_order(("save", "a/b/c.json"), ("sync", "a/b"), ("sync", "a"), ("sync", "."))
        self.events.clear()
        write_atomic(path, b"newer")
        self.assertEqual(self.events, [("save", "a/b/c.json"), ("sync", "a/b")])

    def test_an_unchanged_file_is_synced_too_in_case_the_last_sync_failed(self):
        path = self.root / "a.json"
        self.broken = lambda folder: True
        with self.assertRaises(OSError) as e:
            write_atomic(path, b"new")
        self.assertEqual((e.exception.errno, e.exception.filename), (5, str(self.root)))
        self.assertEqual(path.read_bytes(), b"new")
        self.broken = lambda folder: False
        self.events.clear()
        write_atomic(path, b"new")
        self.assertEqual(self.events, [("sync", ".")])

    def test_folders_are_always_closed(self):
        for fails in (False, True):
            with self.subTest(fails=fails):
                self.broken = lambda folder: fails
                with contextlib.suppress(OSError):
                    write_atomic(self.root / "a.json", b"%d" % fails)
                self.assertGreater(len(self.folders), 0)
                self.assertEqual(sorted(self.closed), sorted(self.folders))


class BeforeRequestTests(SyncCase):
    def test_the_voice_folder_is_synced_before_each_run_starts(self):
        with Store(self.root).run_lock():
            self.assertEqual(self.events, [("sync", ".")])
        self.broken = lambda folder: True
        with self.assertRaises(OSError), Store(self.root).run_lock():
            raise AssertionError("the run started")

    def test_the_request_record_is_synced_before_each_request(self):
        self.make()
        self.assertEqual(self.events.count(("send", ".")), 3)
        start = 0
        for _ in range(3):
            end = self.events.index(("send", "."), start)
            before = self.events[start:end]
            saved = max(i for i, event in enumerate(before) if event == ("save", ".voice/sending.json"))
            self.assertIn(("sync", ".voice"), before[saved:])
            start = end + 1

    def test_nothing_is_sent_if_the_request_record_cannot_be_synced(self):
        failed = []

        def once(folder):
            if folder == self.record.parent and self.record.exists() and not failed:
                failed.append(True)
                return True
            return False

        self.broken = once
        with self.assertRaises(OSError) as e:
            self.make()
        self.assertEqual(e.exception.filename, str(self.record.parent))
        self.assertEqual((self.sent, self.record.exists(), failed), ([], False, [True]))
        self.assertEqual(list(self.root.glob(".voice/takes/*")), [])
        self.make()  # nothing was sent, so nothing needs approval
        self.assertEqual((len(self.sent), self.record.exists()), (3, False))

    def test_if_the_folder_still_cannot_be_synced_the_error_explains_it(self):
        seen = []

        def always(folder):
            if folder == self.record.parent and self.record.exists():
                seen.append(True)
            return folder == self.record.parent and bool(seen)

        self.broken = always
        with self.assertRaises((VoiceError, OSError)) as e:
            self.make()
        self.assertEqual((self.sent, self.record.exists()), ([], False))
        self.assertIn("used no credits", str(e.exception))
        self.assertIn("power cut", str(e.exception))

    def test_a_record_changed_by_someone_else_is_never_deleted(self):
        theirs = {"id": "tap-add", "key": "k1", "plan": "free", "characters": 8, "take": 1}

        def change(folder):
            if folder == self.record.parent and self.record.exists():
                self.record.write_text('{"id": "tap-add", "key": "k1", "plan": "free", "characters": 8, "take": 1}', encoding="utf-8")
                return True
            return False

        self.broken = change
        with self.assertRaises(OSError):
            self.make()
        self.assertEqual((self.sent, read_json(self.record)), ([], theirs))


class AfterReplyTests(SyncCase):
    def one_take(self):
        """Makes one retake. Returns (its folder, what happened from the reply until its record was deleted)."""
        self.make()
        self.events.clear()
        self.make(redo=["tap-add"], max_chars=8)
        folder = next(self.root.glob(".voice/takes/tap-add/*/2")).relative_to(self.root).as_posix()
        start = self.events.index(("reply", "."))
        end = self.events.index(("delete", ".voice/sending.json"))
        return folder, self.events[start:end + 1]

    def test_the_audio_and_every_folder_above_it_are_synced_before_anything_is_cleared(self):
        folder, events = self.one_take()
        key = str(Path(folder).parent.as_posix())
        self.assert_order(("save", f"{folder}/undelivered"), ("save", f"{folder}/pending.json"), ("sync", folder),
                          ("save", f"{folder}/raw.mp3"), events=events)
        raw = events.index(("save", f"{folder}/raw.mp3"))
        # Only the records and choices come after these, and all of them come before pending.json is deleted.
        first_change = next(i for i in range(raw + 1, len(events)) if events[i][0] in ("save", "delete"))
        synced = {path for what, path in events[raw + 1:first_change] if what == "sync"}
        self.assertLessEqual({folder, key, ".voice/takes/tap-add", ".voice/takes", ".voice", "."}, synced)
        self.assert_order(("save", f"{folder}/raw.mp3"), ("save", "voice.lock.json"), ("sync", "."), ("save", f"{key}/choice-free.json"),
                          ("sync", key), ("save", f"{folder}/meta.json"), ("sync", folder), ("delete", f"{folder}/pending.json"),
                          ("sync", folder), ("delete", ".voice/sending.json"), events=events)

    def test_deleting_each_record_is_synced(self):
        folder, _ = self.one_take()
        self.assert_order(("delete", f"{folder}/pending.json"), ("sync", folder), ("delete", ".voice/sending.json"), ("sync", ".voice"),
                          ("save", "voice.lock.json"), ("delete", f"{folder}/undelivered"), ("sync", folder))
        end = self.events.index(("delete", ".voice/sending.json"))
        self.assertEqual(self.events[end + 1], ("sync", ".voice"))
        end = self.events.index(("delete", f"{folder}/undelivered"))
        self.assertEqual(self.events[end + 1], ("sync", folder))

    def test_a_failed_sync_after_a_reply_never_loses_the_audio_or_sends_anything_else(self):
        """Makes every folder sync after the first reply fail in turn, until the one that comes after its record is deleted."""
        nth, steps = 0, []
        while True:
            with self.copy():
                self.events.clear()
                count, sent, failed, late = [], len(self.sent), [], []

                def fail(folder):
                    if len(self.sent) == sent or failed:
                        return False
                    count.append(folder)
                    if len(count) == nth + 1:
                        failed.append(folder.relative_to(self.root).as_posix())
                        late.append(("delete", ".voice/sending.json") in self.events)
                        return True
                    return False

                self.broken = fail
                error = None
                try:
                    self.make()
                except VoiceError as e:
                    error = str(e)
                self.assertEqual(len(failed), 1, f"there's no folder sync number {nth + 1} after the reply")
                if late[0]:
                    break  # this is the sync after its record is deleted, which is tested below
                with self.subTest(nth=nth, folder=failed[0]):
                    steps.append(failed[0])
                    self.assertEqual(len(self.sent), sent + 1)
                    self.assertTrue(self.record.is_file())
                    raw = next(self.root.glob(".voice/takes/intro/*/1/raw.mp3"))
                    details = raw.parent / "pending.json"
                    details = details if details.exists() else raw.parent / "meta.json"
                    self.assertEqual(sha(raw.read_bytes()), read_json(details)["sha"])
                    self.assertIn("intro", error)
                    self.broken = lambda folder: False
                    self.make()  # it finishes this take, then makes only the other two lines
                    self.assertEqual(len(self.sent), sent + 3)
                    self.assertFalse(self.record.exists())
            nth += 1
            self.assertLess(nth, 40)
        self.assertGreaterEqual(len(steps), 10, steps)

    def test_a_failed_sync_after_the_record_is_deleted_is_shown_and_costs_nothing(self):
        gone = []

        def fail(folder):
            if folder == self.record.parent and len(self.sent) == 3 and not self.record.exists() and not gone \
                    and self.events[-2] == ("delete", ".voice/sending.json"):
                gone.append(True)
                return True
            return False

        self.broken = fail
        warnings = self.make()
        self.assertTrue(gone)
        self.assertTrue(any(str(self.record) in w and "power cut" in w and "fully saved" in w for w in warnings), warnings)
        self.assertEqual(len(self.sent), 3)
        self.assertEqual([w for w in self.make(max_chars=0) if str(self.record) in w], [])
        self.assertEqual(len(self.sent), 3)

    def test_recovery_syncs_the_audio_before_clearing_the_record(self):
        with self.assertRaises(KeyboardInterrupt), \
                self.fails(store_mod, "_write_new", lambda path, _: path.name == "raw.mp3", KeyboardInterrupt()):
            self.make()
        self.assertTrue(self.record.is_file())
        sent = len(self.sent)
        folder = next(self.root.glob(".voice/takes/intro/*/1")).relative_to(self.root).as_posix()
        self.events.clear()
        self.broken = lambda path: path == self.root / folder
        with self.assertRaises(OSError):
            self.make()
        self.assertTrue(self.record.is_file())
        self.assertTrue((self.root / folder / "pending.json").is_file())
        self.broken = lambda path: False
        self.events.clear()
        self.make()
        self.assertEqual(len(self.sent), sent + 2)
        self.assert_order(("sync", folder), ("sync", ".voice/takes"), ("sync", ".voice"), ("delete", f"{folder}/pending.json"),
                          ("sync", folder), ("delete", ".voice/sending.json"), ("sync", ".voice"))

    def test_a_replaced_take_that_was_moved_out_is_still_fine(self):
        self.make()
        self.make(redo=["tap-add"], max_chars=8)
        store = Store(self.root)
        chosen = read_json(self.root / "voice.lock.json")["selected"]["tap-add"]
        choice = store.dir / "tap-add" / chosen["key"] / "choice-free.json"
        write_json(choice, {"take": 2, "replaces": [99]})
        store.deliver("tap-add", chosen["key"], 2, "free")

    def test_finishing_a_correction_is_synced(self):
        self.narration["plan"] = "paid"
        self.make()
        self.narration["plan"] = "free"
        self.save()
        self.events.clear()
        correct_to_free(load_config(self.root))
        self.assert_order(("save", ".voice/correcting-to-free"), ("sync", ".voice"), ("save", ".voice/sources.json"), ("sync", ".voice"),
                          ("save", "voice.lock.json"), ("sync", "."), ("delete", ".voice/correcting-to-free"), ("sync", ".voice"))
        end = self.events.index(("delete", ".voice/correcting-to-free"))
        self.assertEqual(self.events[end + 1], ("sync", ".voice"))


class WindowsTests(SyncCase):
    posix = False

    def test_windows_never_opens_or_syncs_a_folder(self):
        self.make()
        self.make(redo=["tap-add"], max_chars=8)
        self.assertEqual((self.folders, [event for event in self.events if event[0] == "sync"]), ({}, []))


class PlatformTests(unittest.TestCase):
    def test_only_posix_uses_folder_syncs(self):
        self.assertEqual(getattr(common, "POSIX", None), os.name != "nt")


if __name__ == "__main__":
    unittest.main()
