# tests/test_store.py
import shutil
import unittest
from pathlib import Path
from unittest import mock

from helpers import ProjectCase
from voicelib import common, store as store_mod
from voicelib.common import VoiceError, read_json, sha
from voicelib.store import Store


class StoreTests(ProjectCase):
    def test_takes_are_numbered_and_never_overwritten(self):
        s = Store(self.root)
        self.assertEqual(s.add_take("intro", "k1", b"one", "mp3", {"words": []}, "elevenlabs", "free"), 1)
        self.assertEqual(s.add_take("intro", "k1", b"two", "mp3", {"words": []}, "elevenlabs", "free"), 2)
        self.assertEqual(s.takes("intro", "k1", "free"), [1, 2])
        self.assertEqual(s.take("intro", "k1", 1, "free")[0].read_bytes(), b"one")
        self.assertEqual(s.takes("intro", "other", "free"), [])
        self.assertEqual(s.takes("intro", "k1", "paid"), [])

    def test_the_source_is_recorded_even_if_saving_the_take_fails(self):
        real = store_mod.write_json

        def fail_on_meta(path, obj):
            if path.name == "meta.json":
                raise OSError("disk full")
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fail_on_meta), self.assertRaises(OSError):
            Store(self.root).add_take("intro", "k1", b"free audio", "mp3", {}, "elevenlabs", "free")
        self.assertEqual(Store(self.root).takes("intro", "k1", "free"), [])
        with self.assertRaisesRegex(VoiceError, "free"):
            Store(self.root).record_source(b"free audio", "elevenlabs", "paid")

    def test_free_audio_cannot_be_relabelled(self):
        Store(self.root).record_source(b"a", "elevenlabs", "free")
        for source, plan in (("elevenlabs", "paid"), ("recording", None), ("other", None)):
            with self.subTest(source=source), self.assertRaises(VoiceError):
                Store(self.root).record_source(b"a", source, plan)
        Store(self.root).record_source(b"a", "elevenlabs", "free")  # unchanged is fine

    def test_labels_can_be_corrected_to_a_stricter_one(self):
        s = Store(self.root)
        s.record_source(b"a", "recording", None)
        s.record_source(b"a", "elevenlabs", "paid")
        s.record_source(b"a", "elevenlabs", "free")
        with self.assertRaises(VoiceError):
            s.record_source(b"a", "elevenlabs", "paid")

    def test_source_records_survive_a_deleted_cache(self):
        Store(self.root).add_take("intro", "k1", b"a", "mp3", {}, "elevenlabs", "free")
        shutil.rmtree(self.root / ".voice")
        with self.assertRaises(VoiceError):
            Store(self.root).record_source(b"a", "elevenlabs", "paid")

    def test_finish_keeps_the_source_records(self):
        s = Store(self.root)
        s.record_source(b"a", "elevenlabs", "free")
        s.finish({"inputs": "x", "selected": {}, "files": {}})
        lock = read_json(self.root / "voice.lock.json")
        self.assertEqual(lock["inputs"], "x")
        self.assertEqual(len(lock["sources"]), 1)

    def test_an_interrupted_take_is_finished_later(self):
        real = store_mod.write_json

        def fail_on_lock(path, obj):
            if path.name == "voice.lock.json":
                raise PermissionError(13, "in use", str(path))
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fail_on_lock), self.assertRaises(PermissionError):
            Store(self.root).add_take("intro", "k1", b"paid for", "mp3", {"alignment": 1}, "elevenlabs", "free")
        s = Store(self.root)
        self.assertEqual(s.takes("intro", "k1", "free"), [])
        s.preflight()
        raw, meta = s.take("intro", "k1", 1, "free")
        self.assertEqual((raw.read_bytes(), meta["alignment"]), (b"paid for", 1))
        self.assertEqual(s.lock()["sources"][sha(b"paid for")]["plan"], "free")

    def test_preflight_refuses_a_damaged_lock(self):
        for text in ("<<<<<<< HEAD", "{}", '{"sources": []}'):
            with self.subTest(text=text):
                (self.root / "voice.lock.json").write_text(text, encoding="utf-8")
                with self.assertRaises(VoiceError):
                    Store(self.root).preflight()
                self.assertEqual((self.root / "voice.lock.json").read_text(encoding="utf-8"), text)

    def test_correct_to_free_covers_saved_takes_and_old_records(self):
        s = Store(self.root)
        s.add_take("intro", "k1", b"a", "mp3", {}, "elevenlabs", "paid")
        s.record_source(b"deleted from the cache", "elevenlabs", "paid")
        self.assertEqual(s.correct_to_free(), 1)
        self.assertEqual((s.takes("intro", "k1", "paid"), s.takes("intro", "k1", "free")), ([], [1]))
        self.assertEqual({e["plan"] for e in s.lock()["sources"].values()}, {"free"})

    def test_new_audio_is_written_directly_and_kept_after_an_error(self):
        real = store_mod.os.replace

        def scanner(src, dst):  # antivirus software can stop a new file being renamed
            if "raw." in str(dst):
                raise PermissionError(13, "in use", str(dst))
            return real(src, dst)

        with mock.patch.object(store_mod.os, "replace", scanner):
            n = Store(self.root).add_take("intro", "k1", b"one", "mp3", {}, "elevenlabs", "free")
        self.assertEqual(n, 1)
        with mock.patch.object(store_mod.os, "fsync", side_effect=[None, None, OSError(5, "disk error")]), \
                mock.patch.object(common, "POSIX", False), self.assertRaises(OSError):  # only counts file syncs
            s = Store(self.root)
            s.add_take("intro", "k1", b"two", "mp3", {}, "elevenlabs", "free")
        self.assertEqual(s.received, {"intro": None})  # it was the audio's own sync that failed
        self.assertEqual((self.root / ".voice/takes/intro/k1/2/raw.mp3").read_bytes(), b"two")

    def test_the_audio_is_kept_even_if_its_details_cannot_be_saved(self):
        real = store_mod.write_json

        def fail(path, obj):
            if path.name == "pending.json":
                raise PermissionError(13, "in use", str(path))
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fail), self.assertRaises(PermissionError):
            Store(self.root).add_take("intro", "k1", b"paid for", "mp3", {}, "elevenlabs", "free")
        self.assertEqual((self.root / ".voice/takes/intro/k1/1/raw.mp3").read_bytes(), b"paid for")

    def test_a_take_folder_is_never_shared(self):
        s = Store(self.root)
        with mock.patch.object(Store, "_next", return_value=1):
            s.add_take("intro", "k1", b"one", "mp3", {}, "elevenlabs", "free")
            before = {p.name: p.read_bytes() for p in (s.dir / "intro/k1/1").iterdir()}
            for imported in (False, True):
                with self.assertRaises(FileExistsError):
                    s.add_take("intro", "k1", b"two", "mp3", {}, "elevenlabs", "free", imported=imported)
        self.assertEqual({p.name: p.read_bytes() for p in (s.dir / "intro/k1/1").iterdir()}, before)

    def test_a_waiting_paid_take_already_recorded_as_free_can_be_finished(self):
        s = Store(self.root)
        with mock.patch.object(Store, "record_hashes", side_effect=PermissionError(13, "in use")), self.assertRaises(PermissionError):
            s.add_take("intro", "k1", b"a", "mp3", {}, "elevenlabs", "paid")
        s.record_source(b"a", "elevenlabs", "free")
        s.preflight()
        self.assertEqual(s.lock()["sources"], {sha(b"a"): store_mod.FREE})
        self.assertEqual((s.takes("intro", "k1", "paid"), s.takes("intro", "k1", "free")), ([], []))

    def test_rebuilding_records_every_take_in_one_save(self):
        s = Store(self.root)
        for n, plan in enumerate(("paid", "free", "paid")):
            s.add_take("intro", "k1", b"%d" % n, "mp3", {}, "elevenlabs", plan)
        s.add_take("intro", "k2", b"mine", "wav", {}, "recording", None, imported=True)
        (self.root / "voice.lock.json").unlink()
        real, saves = store_mod.write_json, []

        def note(path, obj):
            if path == s.lock_path:
                saves.append(obj)
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", note):
            s.preflight()
        expected = {sha(b"0"): store_mod.PAID, sha(b"1"): store_mod.FREE, sha(b"2"): store_mod.PAID}
        self.assertEqual([save["sources"] for save in saves], [expected])

    def test_the_steps_for_saving_a_take_are_in_a_safe_order(self):
        real_new, real_json, real_unlink, steps = store_mod._write_new, store_mod.write_json, Path.unlink, []

        def note(real):
            def wrapped(path, *args, **kw):
                steps.append(("delete " if real is real_unlink else "") + path.name)
                return real(path, *args, **kw)
            return wrapped

        for imported in (False, True):
            steps.clear()
            with mock.patch.object(store_mod, "_write_new", note(real_new)), \
                    mock.patch.object(store_mod, "write_json", note(real_json)), mock.patch.object(Path, "unlink", note(real_unlink)):
                Store(self.root).add_take("intro", "k1", b"%d" % imported, "mp3", {}, "elevenlabs", "free", imported=imported)
            self.assertEqual(steps, ["import.json" if imported else "undelivered"] + [
                "pending.json", "raw.mp3", "voice.lock.json", "choice-free.json", "meta.json", "delete pending.json"])

    def test_an_interrupted_import_with_all_its_audio_is_finished(self):
        s = Store(self.root)
        with mock.patch.object(Store, "record_hashes", side_effect=PermissionError(13, "in use")), self.assertRaises(PermissionError):
            s.add_take("intro", "k1", b"mine", "wav", {}, "elevenlabs", "free", imported=True)
        s.preflight()
        self.assertEqual((s.takes("intro", "k1", "free"), s.current("intro", "k1", "free")), ([1], 1))
        self.assertEqual(s.lock()["sources"], {sha(b"mine"): store_mod.FREE})


if __name__ == "__main__":
    unittest.main()
