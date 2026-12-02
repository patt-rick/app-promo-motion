# tests/test_records.py
"""Free audio must stay Free: the checks that verify and master make, and damaged imports."""
import json
import os
import shutil
import subprocess
import unittest
from pathlib import Path
from unittest import mock

from test_audio import speechlike
from test_make import MakeCase
from voicelib import audio, mastering, store as store_mod
from voicelib.common import VoiceError, read_json, sha, write_json
from voicelib.config import load_config
from voicelib.make import correct_to_free
from voicelib.store import FREE, PAID, Store
from voicelib.verify import verify


def snapshot(root):
    """Every file and folder, with its contents and the time it was changed."""
    return {p.relative_to(root).as_posix(): (p.read_bytes() if p.is_file() else None, p.stat().st_mtime_ns) for p in root.rglob("*")}


class RecordCase(MakeCase):
    def cfg(self):
        self.save()
        return load_config(self.root)

    def verify(self):
        return verify(self.cfg(), self.skill)

    def correct(self):
        self.narration.update(plan="free", use="personal")
        return correct_to_free(self.cfg())

    def keep_settings(self):
        """Returns a function that puts back the current settings and lock file, as restoring them from Git would."""
        settings, lock = json.dumps(self.narration), (self.root / "voice.lock.json").read_bytes()

        def restore():
            self.narration = json.loads(settings)
            self.save()
            (self.root / "voice.lock.json").write_bytes(lock)

        return restore

    def metas(self):
        return sorted(self.root.glob(".voice/takes/*/*/*/meta.json"))


class VerifyRecordTests(RecordCase):
    def video(self):
        """A good render of the whole project. It's newer than every project file, so the old-render check can't stop it."""
        mix, out = self.root.parent / f"{self.root.name}-mix.wav", self.root / "out" / "in.mp4"
        self.addCleanup(mix.unlink, missing_ok=True)
        mix.write_bytes(audio.wav_bytes(speechlike(16.0, 0.4)))
        out.parent.mkdir(exist_ok=True)
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=30", "-i", str(mix), "-t", "16",
                        "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k", str(out)], check=True)
        cfg = self.cfg()
        newest = max(p.stat().st_mtime for p in self.root.rglob("*") if p.is_file())
        os.utime(out, (newest + 10, newest + 10))
        mastering.check_render(cfg, out)
        return out

    def refused(self, text):
        src = self.video()
        before = snapshot(self.root)
        with self.assertRaisesRegex(VoiceError, text):
            verify(load_config(self.root), self.skill)
        with self.assertRaisesRegex(VoiceError, text):
            mastering.master(load_config(self.root), self.skill, src, self.root / "out" / "final.mp4")
        self.assertEqual(snapshot(self.root), before)  # so no MP4 was saved, not even a temporary one

    def paid(self):
        self.narration.update(plan="paid", use="commercial")
        self.make()

    def test_a_finished_correction_still_counts_after_the_old_lock_and_settings_are_restored(self):
        self.paid()
        restore = self.keep_settings()
        self.assertEqual(self.correct(), 3)
        restore()
        self.refused("recorded as.*[Ff]ree")

    def test_an_interrupted_correction_stops_verify_and_master(self):
        self.paid()
        restore = self.keep_settings()
        real = store_mod.write_json

        def in_use(path, obj):
            if path.name == "sources.json":
                raise PermissionError(13, "in use", str(path))
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", in_use), self.assertRaises(PermissionError):
            self.correct()
        self.assertEqual({read_json(m)["plan"] for m in self.metas()}, {"paid"})  # only the flag shows what happened
        restore()
        self.refused('(?s)"plan": "free".*"use": "personal".*--correct-to-free again.*[Dd]on\'t run plain make')

    def test_a_corrected_import_still_counts_after_the_old_lock_and_settings_are_restored(self):
        self.use_files()
        self.narration["use"] = "commercial"
        self.make()
        restore = self.keep_settings()
        self.narration.update(source="elevenlabs", plan="free", use="personal")
        self.make()
        restore()
        with self.assertRaisesRegex(VoiceError, "wav is recorded as.*Free"):
            verify(load_config(self.root), self.skill)
        (self.root / ".voice/sources.json").unlink()  # the imported file is checked separately from the processed WAVs
        with self.assertRaisesRegex(VoiceError, "already recorded as elevenlabs free"):
            verify(load_config(self.root), self.skill)

    def test_every_kind_of_record_counts_and_free_always_wins(self):
        self.paid()
        digest = read_json(self.root / "voice.lock.json")["selected"]["intro"]["sha"]
        free = {"ext": "mp3", "sha": digest, "source": "elevenlabs", "plan": "free", "imported": False}

        def in_take(name):
            def save():
                folder = self.root / ".voice/takes/old/k1/1"
                folder.mkdir(parents=True)
                write_json(folder / name, free)
            return save

        def in_sources():
            write_json(self.root / ".voice/sources.json", {**read_json(self.root / ".voice/sources.json"), digest: FREE})

        # An unfinished take can't be in the video, but its Free label still counts.
        for name, save in {"meta": in_take("meta.json"), "unfinished": in_take("pending.json"), "sources": in_sources}.items():
            with self.subTest(record=name), self.copy():
                self.verify()
                save()
                with self.assertRaisesRegex(VoiceError, "recorded as.*[Ff]ree"):
                    self.verify()

    def test_processed_wavs_are_checked_too(self):
        self.use_files()
        self.narration["use"] = "commercial"
        self.make()
        self.verify()
        wav = sha((self.root / "public/audio/voice/choose.wav").read_bytes())
        write_json(self.root / ".voice/sources.json", {wav: FREE})
        with self.assertRaisesRegex(VoiceError, "choose.wav.*recorded as.*Free"):
            self.verify()
        self.narration["use"] = "personal"
        self.verify()
        write_json(self.root / ".voice/sources.json", {wav: PAID})
        self.narration["use"] = "commercial"
        self.verify()

    def test_honest_projects_pass_with_and_without_the_cache(self):
        self.make()  # Free, for a personal video
        self.verify()
        self.paid()  # new audio, for a commercial one
        self.verify()
        mastering.master(self.cfg(), self.skill, self.video(), self.root / "out" / "final.mp4")
        shutil.rmtree(self.root / ".voice")
        self.verify()

    def test_verify_changes_nothing(self):
        def unchanged():
            before = snapshot(self.root)
            verify(load_config(self.root), self.skill)
            self.assertEqual(snapshot(self.root), before)

        self.paid()
        unchanged()
        (self.root / ".voice/run.lock").unlink()
        unchanged()
        shutil.rmtree(self.root / ".voice")  # like a fresh clone
        unchanged()

    def test_unfinished_takes_do_not_fail_verify_by_themselves(self):
        self.paid()
        for n, files in enumerate(({"undelivered": b""}, {"undelivered": b"", "raw.mp3": b"x"}, {"raw.mp3": b"x"})):
            folder = self.root / f".voice/takes/old{n}/k1/1"
            folder.mkdir(parents=True)
            for name, data in files.items():
                (folder / name).write_bytes(data)
        used = read_json(self.root / "voice.lock.json")["selected"]["intro"]["sha"]
        for n, (digest, plan) in enumerate(((sha(b"not used"), "free"), (used, "paid"))):
            folder = self.root / f".voice/takes/intro/k1/{n + 1}"
            folder.mkdir(parents=True)
            write_json(folder / "pending.json", {"ext": "mp3", "sha": digest, "source": "elevenlabs", "plan": plan, "imported": False})
        self.verify()

    def test_unfinished_imports_do_not_fail_verify_by_themselves(self):
        self.use_files()  # for a recording, even a paid label would be a problem
        self.make()
        folder = self.root / ".voice/takes/intro/k2/1"
        folder.mkdir(parents=True)
        label = {"sha": read_json(self.root / "voice.lock.json")["selected"]["intro"]["sha"], "source": "elevenlabs", "plan": "paid"}
        write_json(folder / "import.json", label)
        write_json(folder / "pending.json", {**label, "ext": "wav", "imported": True})
        self.verify()

    def test_records_that_cannot_be_read_stop_verify(self):
        self.paid()
        meta = self.metas()[0].relative_to(self.root).as_posix()
        for name in (meta, ".voice/sources.json"):
            for data in (b"", b"<<<<<<< HEAD", b"[]", b'{"a": 1}'):
                with self.subTest(name=name, data=data), self.copy():
                    (self.root / name).write_bytes(data)
                    with self.assertRaises(VoiceError) as e:
                        self.verify()
                    self.assertIn(str(self.root / name), str(e.exception))
        for name in (".voice", ".voice/takes"):
            with self.subTest(name=name), self.copy():
                shutil.rmtree(self.root / name)
                (self.root / name).write_text("a file where a folder should be", encoding="utf-8")
                with self.assertRaises((VoiceError, OSError)):
                    self.verify()
        real = Path.iterdir
        for hidden in (".voice", "takes", "intro"):
            def no_access(path):
                if path.name == hidden:
                    raise PermissionError(13, "Access is denied", str(path))
                return real(path)

            with self.subTest(hidden=hidden), mock.patch.object(Path, "iterdir", no_access), self.assertRaises(PermissionError):
                verify(load_config(self.root), self.skill)


LABELS = (("recording", None, None), ("elevenlabs", "free", FREE), ("elevenlabs", "paid", PAID))


class DamagedImportTests(RecordCase):
    def for_each(self, check):
        """Damages one imported take in each kind of project, with and without voice.lock.json.

        Calls check with its folder, the damaged file, the hash of its audio, and the label that must be kept.
        """
        narration = json.dumps(self.narration)
        for source, plan, label in LABELS:
            for name in ("meta.json", "pending.json"):
                for lock in (True, False):
                    with self.subTest(source=source, plan=plan, damaged=name, lock=lock), self.copy():
                        self.narration = {**json.loads(narration), "plan": plan or "free"}
                        self.use_files(source)
                        self.make()
                        folder = next(self.root.glob(".voice/takes/intro/*/1"))
                        digest = read_json(folder / "meta.json")["sha"]
                        (folder / "meta.json").unlink()
                        (folder / name).write_bytes(b'{"sha": ')
                        if not lock:
                            (self.root / "voice.lock.json").unlink()
                        check(folder, folder / name, digest, label)

    def files(self, folder):
        return {p.name: p.read_bytes() for p in folder.iterdir()}

    def test_it_is_imported_again_and_its_label_is_kept(self):
        def check(folder, _path, digest, label):
            before = self.files(folder)
            store = Store(self.root)
            store.preflight()
            self.assertEqual(store.lock()["sources"].get(digest), label)
            self.make(max_chars=None)
            self.assertEqual((self.selected("intro"), self.sent), (2, []))
            self.assertEqual(self.files(folder), before)  # it's kept, but never used
            self.verify()
            self.make(max_chars=None)
            self.assertEqual(self.selected("intro"), 2)

        self.for_each(check)

    def test_a_damaged_take_is_never_finished_from_its_pending_file(self):
        self.use_files("elevenlabs")
        self.make()
        folder = next(self.root.glob(".voice/takes/intro/*/1"))
        (folder / "pending.json").write_bytes((folder / "meta.json").read_bytes())
        (folder / "meta.json").write_bytes(b"")
        before = self.files(folder)
        self.make()
        self.assertEqual((self.selected("intro"), self.files(folder)), (2, before))

    def test_a_free_label_that_is_only_in_the_marker_still_counts(self):
        def check(folder, _path, digest, label):
            if label != FREE:
                return
            for change in ({"source": "recording", "use": "commercial"}, {"plan": "paid", "use": "commercial"}):
                saved = json.dumps(self.narration)
                self.narration.update(change)
                with self.assertRaisesRegex(VoiceError, "already recorded as elevenlabs free"):
                    self.make()
                self.narration = json.loads(saved)

        self.for_each(check)

    def test_verify_uses_the_marker(self):
        for source, plan, label in LABELS:
            with self.subTest(source=source, plan=plan), self.copy():
                self.use_files()
                self.narration["use"] = "commercial"
                self.make()
                folder = next(self.root.glob(".voice/takes/intro/*/1"))
                (folder / "meta.json").write_bytes(b"")
                self.verify()
                write_json(folder / "import.json", {**read_json(folder / "import.json"), "source": source, "plan": plan})
                if label:
                    with self.assertRaisesRegex(VoiceError, f"already recorded as elevenlabs {plan}"):
                        self.verify()
                else:
                    self.verify()

    def test_without_a_good_marker_it_still_stops(self):
        def check(folder, damaged, _digest, _label):
            before = self.files(folder)
            for marker in (None, b"", b"{}", b'{"source": "elevenlabs", "plan": null, "sha": "x"}'):
                (folder / "import.json").unlink(missing_ok=True)
                if marker is not None:
                    (folder / "import.json").write_bytes(marker)
                for run in (lambda: self.make(max_chars=None), lambda: Store(self.root).known_sources({"sources": {}})):
                    with self.assertRaises(VoiceError) as e:
                        run()
                    self.assertIn(str(damaged), str(e.exception))
                    self.assertIn("ask the user", str(e.exception))
            self.assertEqual({k: v for k, v in self.files(folder).items() if k != "import.json"},
                             {k: v for k, v in before.items() if k != "import.json"})

        self.for_each(check)

    def test_a_damaged_marker_stops_even_if_the_take_is_fine(self):
        self.use_files("elevenlabs")
        self.make()
        marker = next(self.root.glob(".voice/takes/intro/*/1/import.json"))
        marker.write_bytes(b"")
        for run in (self.verify, lambda: self.make(max_chars=None)):
            with self.assertRaises(VoiceError) as e:
                run()
            self.assertIn(str(marker), str(e.exception))

    def test_a_damaged_api_take_always_stops(self):
        self.make()
        for name in ("meta.json", "pending.json"):
            for waiting in (True, False):
                for marker in ((True, False) if waiting else (False,)):
                    with self.subTest(name=name, waiting=waiting, marker=marker), self.copy():
                        folder = next(self.root.glob(".voice/takes/intro/*/1"))
                        meta = read_json(folder / "meta.json")
                        (folder / "meta.json").unlink()
                        (folder / name).write_bytes(b"")
                        if waiting:
                            (folder / "undelivered").write_bytes(b"")
                        if marker:
                            write_json(folder / "import.json", {k: meta[k] for k in ("source", "plan", "sha")})
                        sent = len(self.sent)
                        with self.assertRaises(VoiceError) as e:
                            self.make(redo=["tap-add"])
                        self.assertIn(str(folder / name), str(e.exception))
                        self.assertEqual(len(self.sent), sent)

    def test_an_api_take_missing_its_marker_is_never_treated_as_an_import(self):
        self.make()
        folder = next(self.root.glob(".voice/takes/intro/*/1"))
        (folder / "meta.json").rename(folder / "pending.json")
        (folder / "raw.mp3").write_bytes(b"half")
        with self.assertRaisesRegex(VoiceError, "incomplete"):
            self.make()
        self.assertEqual(len(self.sent), 3)

    def test_the_marker_is_saved_before_anything_else(self):
        self.use_files("elevenlabs")
        self.make()
        for marker in self.root.glob(".voice/takes/*/*/1/import.json"):
            meta = read_json(marker.with_name("meta.json"))
            self.assertEqual(read_json(marker), {k: meta[k] for k in ("source", "plan", "sha")})
        data, real = b"not seen before", store_mod.write_json

        def fails(path, obj):
            if path.name != "import.json":
                raise PermissionError(13, "in use", str(path))
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fails), self.assertRaises(PermissionError):
            Store(self.root).add_take("intro", "k1", data, "wav", {}, "elevenlabs", "free", imported=True)
        Store(self.root).preflight()
        self.assertEqual(Store(self.root).lock()["sources"][sha(data)], FREE)

    def test_correct_to_free_covers_damaged_imports(self):
        def check(folder, damaged, digest, label):
            before, narration = damaged.read_bytes(), json.dumps(self.narration)
            if label is None:
                self.narration["source"] = "elevenlabs"
            self.correct()
            expected = FREE if label else None
            for sources in (read_json(self.root / ".voice/sources.json") if label else {}, read_json(self.root / "voice.lock.json")["sources"]):
                self.assertEqual(sources.get(digest), expected)
            self.assertEqual(damaged.read_bytes(), before)
            self.assertFalse((self.root / ".voice/correcting-to-free").exists())
            if label:
                # Even if both lists are lost, the marker can't bring the paid label back.
                (self.root / ".voice/sources.json").unlink()
                (self.root / "voice.lock.json").unlink()
                Store(self.root).preflight()
                self.assertEqual(Store(self.root).lock()["sources"][digest], FREE)
                self.narration.update(plan="paid", use="commercial")
                with self.assertRaisesRegex(VoiceError, "already recorded as elevenlabs free"):
                    self.make()
            self.narration = json.loads(narration)

        self.for_each(check)

    def test_an_unfinished_import_is_corrected_too(self):
        self.use_files("elevenlabs")
        self.narration["plan"] = "paid"
        self.make()
        folder = next(self.root.glob(".voice/takes/intro/*/1"))
        digest = read_json(folder / "meta.json")["sha"]
        (folder / "meta.json").rename(folder / "pending.json")
        (folder / "raw.wav").unlink()
        (folder / "import.json").unlink()
        (self.root / "voice.lock.json").unlink()
        self.correct()
        self.assertEqual(read_json(self.root / ".voice/sources.json")[digest], FREE)

    def test_an_interrupted_correction_with_a_damaged_import_never_loses_free(self):
        self.use_files("elevenlabs")
        self.narration["plan"] = "paid"
        self.make()
        folder = next(self.root.glob(".voice/takes/intro/*/1"))
        digest = read_json(folder / "meta.json")["sha"]
        (folder / "meta.json").write_bytes(b"")
        (self.root / "voice.lock.json").unlink()
        real, stop, done = store_mod.write_json, [0], []

        def crash(path, obj):
            real(path, obj)
            done.append(path.name)
            if len(done) == stop[0]:
                raise KeyboardInterrupt

        with self.copy(), mock.patch.object(store_mod, "write_json", crash):
            self.correct()
        steps = list(done)
        self.assertIn("import.json", steps)
        for at in range(1, len(steps) + 1):
            with self.subTest(step=steps[at - 1], at=at), self.copy():
                done.clear()
                stop[0] = at
                with mock.patch.object(store_mod, "write_json", crash), self.assertRaises(KeyboardInterrupt):
                    self.correct()
                stop[0] = 0
                self.correct()
                self.assertEqual(read_json(self.root / ".voice/sources.json")[digest], FREE)
                self.make(max_chars=None)
                (self.root / "voice.lock.json").unlink()
                Store(self.root).preflight()
                self.assertEqual({e["plan"] for e in Store(self.root).lock()["sources"].values()}, {"free"})


if __name__ == "__main__":
    unittest.main()
