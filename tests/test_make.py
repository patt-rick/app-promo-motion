# tests/test_make.py
import contextlib
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from helpers import ProjectCase
from test_audio import speechlike
from voicelib import audio, common, make as make_mod, store as store_mod
from voicelib.common import VoiceError, read_json, sha, write_json
from voicelib.config import load_config
from voicelib.make import correct_to_free, load_made, make, pending, render_voice_ts
from voicelib.store import Store


class MakeCase(ProjectCase):
    """A project that makes fake audio. It has no tests, so other test files can use it."""
    def setUp(self):
        super().setUp()
        self.sent = []
        for name, value in (("find_key", lambda root, skill: ("fake", "a test")), ("synthesize", self.fake)):
            patch = mock.patch.object(make_mod.eleven, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def fake(self, key, voice, model, text, previous, following):
        self.sent.append((text, previous, following))
        n = len(text)
        x = speechlike(1.0, seed=len(self.sent))
        return audio.wav_bytes(x), {
            "characters": list(text),
            "character_start_times_seconds": [i / n for i in range(n)],
            "character_end_times_seconds": [(i + 1) / n for i in range(n)],
        }

    def make(self, **kw):
        self.save()
        kw.setdefault("max_chars", 1000)
        return make(load_config(self.root), self.skill, **kw)

    def use_files(self, source="recording"):
        self.narration.update(provider="file", source=source)
        for i, line in enumerate(self.narration["lines"]):
            path = self.root / f"in{i}.wav"
            path.write_bytes(audio.wav_bytes(speechlike(1.0, seed=50 + i)))
            line["file"] = path.name

    def selected(self, id_="tap-add"):
        return load_made(load_config(self.root))["selected"][id_]["take"]

    @contextlib.contextmanager
    def fails(self, owner, name, match, error, before=False):
        """Once a request has been sent, raises `error` just after (or before) the first matching call."""
        real, sent, failed = getattr(owner, name), len(self.sent), []

        def wrapped(*args, **kw):
            hit = not failed and len(self.sent) > sent and match(*args)
            if hit:
                failed.append(True)
            result = None if hit and before else real(*args, **kw)
            if hit:
                raise error
            return result

        with mock.patch.object(owner, name, wrapped):
            yield

    @contextlib.contextmanager
    def copy(self):
        """A copy of the project, so every case starts from the same files."""
        base = self.root
        with tempfile.TemporaryDirectory() as tmp:
            self.root = Path(tmp) / "project"
            shutil.copytree(base, self.root)
            try:
                yield
            finally:
                self.root = base

    def wav_locked(self):
        return self.fails(make_mod, "write_atomic", lambda path, data: path.name == "tap-add.wav",
                          PermissionError(13, "in use", "tap-add.wav"), before=True)


class MakeTests(MakeCase):
    def test_makes_every_output_and_then_reuses_the_takes(self):
        self.make()
        self.assertEqual([t for t, _, _ in self.sent], ["Let’s add a receipt.", "Tap Add.", "Choose a photo."])
        self.assertEqual(self.sent[1][1:], ("Let’s add a receipt.", "Choose a photo."))
        lock = load_made(load_config(self.root))
        self.assertEqual([l["id"] for l in lock["lines"]], ["intro", "tap-add", "choose"])
        self.assertEqual([w["word"] for w in lock["lines"][1]["words"]], ["Tap", "Add."])
        for line in lock["lines"]:
            rate, channels, n = audio.wav_info(self.root / "public" / line["src"])
            self.assertEqual((rate, channels), (48000, 1))
            self.assertAlmostEqual(n / rate, line["duration"], places=4)
        self.assertIn('"tutorial"', (self.root / "src/voice.ts").read_text(encoding="utf-8"))
        self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)

    def test_character_limit_stops_before_any_request(self):
        total = sum(len(l["text"]) for l in self.narration["lines"])
        for limit in (None, total - 1):
            with self.subTest(limit=limit), self.assertRaisesRegex(VoiceError, "--max-chars"):
                self.make(max_chars=limit)
        self.assertEqual(self.sent, [])
        self.make(max_chars=total)
        with self.assertRaisesRegex(VoiceError, "--max-chars"):
            self.make(max_chars=len("Tap Add.") - 1, redo=["tap-add"])
        self.assertEqual(len(self.sent), 3)

    def test_only_a_changed_line_is_sent_again(self):
        self.make()
        self.narration["lines"][1]["text"] = "Tap Create."
        self.narration["lines"][2]["lead"] = 3
        self.make()
        self.assertEqual([t for t, _, _ in self.sent[3:]], ["Tap Create."])

    def test_a_changed_plan_voice_model_or_id_needs_new_audio(self):
        self.make()
        for key, value in (("plan", "paid"), ("voice", "other"), ("model", "eleven_multilingual_v2")):
            saved, self.narration[key] = self.narration[key], value
            self.save()
            self.assertEqual(len(pending(load_config(self.root), Store(self.root))), 3, key)
            self.narration[key] = saved
        self.narration.update(plan="free", voice="voice123", model="eleven_v4")
        self.narration["lines"][0]["id"] = "start"
        self.save()
        self.assertEqual([l.id for l in pending(load_config(self.root), Store(self.root))], ["start"])

    def test_redo_then_switch_back(self):
        self.make()
        first = self.root.joinpath("public/audio/voice/tap-add.wav").read_bytes()
        self.make(redo=["tap-add"])
        self.assertEqual(load_made(load_config(self.root))["selected"]["tap-add"]["take"], 2)
        self.assertNotEqual(self.root.joinpath("public/audio/voice/tap-add.wav").read_bytes(), first)
        self.make(max_chars=0)
        self.assertEqual(load_made(load_config(self.root))["selected"]["tap-add"]["take"], 2)
        self.make(max_chars=0, take={"tap-add": 1})
        self.assertEqual(load_made(load_config(self.root))["selected"]["tap-add"]["take"], 1)
        self.assertEqual(len(self.sent), 4)

    def test_a_failure_keeps_finished_takes_and_old_outputs(self):
        self.make()
        before = (self.root / "src/voice.ts").read_bytes()
        for line in self.narration["lines"]:
            line["text"] += " Now."
        real = self.fake

        def fails_on_the_second(*args):
            if len(self.sent) == 4:
                raise make_mod.eleven.NotCharged("no credits")
            return real(*args)

        with mock.patch.object(make_mod.eleven, "synthesize", fails_on_the_second), self.assertRaisesRegex(VoiceError, "no credits"):
            self.make()
        self.assertEqual((self.root / "src/voice.ts").read_bytes(), before)
        raw = [p for p in self.root.glob(".voice/takes/*/*/*/raw.*")]
        self.assertEqual(len(raw), 4)
        sources = read_json(self.root / "voice.lock.json")["sources"]
        self.assertTrue(all(sha(p.read_bytes()) in sources for p in raw))
        self.make()
        self.assertEqual(len(self.sent), 6)

    def test_changing_the_processing_sends_nothing(self):
        self.make()
        with mock.patch.object(audio, "CEILING", -3.0):
            self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)

    def test_missing_times_warn_and_leave_words_empty(self):
        self.use_files()
        warnings = self.make()
        self.assertEqual(load_made(load_config(self.root))["lines"][0]["words"], [])
        self.assertTrue(any("intro" in w and "no word times" in w for w in warnings))

    def test_supplied_words_and_a_replaced_file(self):
        self.use_files()
        self.narration["lines"][0]["words"] = [{"word": "Hi", "start": 0.1, "end": 0.4}]
        self.make()
        lock = load_made(load_config(self.root))
        self.assertEqual(lock["lines"][0]["words"][0]["word"], "Hi")
        old = lock["selected"]["intro"]["key"]
        (self.root / "in0.wav").write_bytes(audio.wav_bytes(speechlike(1.4, seed=99)))
        self.make()
        self.assertNotEqual(load_made(load_config(self.root))["selected"]["intro"]["key"], old)
        self.assertEqual(self.sent, [])

    def test_imported_free_audio_stays_free(self):
        self.use_files("elevenlabs")
        self.make()
        self.narration.update(plan="paid", use="commercial")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()
        self.narration.update(source="recording")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()

    def test_commercial_free_audio_and_kokoro_are_refused(self):
        self.narration["use"] = "commercial"
        with self.assertRaisesRegex(VoiceError, "commercial"):
            self.make()
        self.narration.update(use="personal", provider="kokoro")
        with self.assertRaisesRegex(VoiceError, "isn't supported yet"):
            self.make()
        self.assertEqual(self.sent, [])

    def test_bad_options(self):
        for kw in ({"redo": ["nope"]}, {"take": {"nope": 1}}, {"redo": ["intro"], "take": {"intro": 1}}):
            with self.subTest(kw=kw), self.assertRaises(VoiceError):
                self.make(**kw)
        self.make()
        with self.assertRaisesRegex(VoiceError, "take 9"):
            self.make(take={"intro": 9})

    def test_removed_lines_lose_their_wav(self):
        self.make()
        self.narration["lines"].pop()
        self.make()
        self.assertFalse((self.root / "public/audio/voice/choose.wav").exists())
        self.assertTrue((self.root / "public/audio/voice/intro.wav").exists())

    def test_fit_needs_make_after_a_script_change(self):
        self.make()
        shutil.rmtree(self.root / ".voice")
        load_made(load_config(self.root))
        self.narration["lines"][0]["text"] = "Changed."
        self.save()
        with self.assertRaisesRegex(VoiceError, "voice.py make"):
            load_made(load_config(self.root))

    def test_empty_voice_ts(self):
        text = render_voice_ts("promo", -14.0, [])
        self.assertIn('VIDEO_KIND: "promo" | "tutorial" = "promo"', text)
        self.assertIn("VOICE_LUFS: number = -14;", text)
        self.assertTrue(text.endswith("export const VOICE: VoiceLine[] = [];\n"))

    def test_a_damaged_or_locked_lock_file_stops_before_any_request(self):
        (self.root / "voice.lock.json").write_text("<<<<<<< HEAD", encoding="utf-8")
        with self.assertRaises(VoiceError):
            self.make()
        (self.root / "voice.lock.json").unlink()
        real = common.os.replace

        def in_use(src, dst):
            if Path(src).name == "voice.lock.json.check" and Path(dst).name == "voice.lock.json":
                raise PermissionError(13, "in use", str(dst))
            return real(src, dst)

        with mock.patch.object(common.os, "replace", in_use), self.assertRaises(PermissionError):
            self.make()
        self.assertEqual(self.sent, [])

    def test_audio_survives_a_lock_failure_after_the_reply(self):
        real = Store.record_hashes

        def fails_for_takes(store, *args):
            if self.sent:
                raise PermissionError(13, "in use", "voice.lock.json")
            return real(store, *args)

        with mock.patch.object(Store, "record_hashes", fails_for_takes), \
                self.assertRaisesRegex(VoiceError, r"(?s)voice.lock.json.*intro \(take 1\).*WITHOUT --redo"):
            self.make()
        self.assertEqual(len(self.sent), 1)
        self.make()
        self.assertEqual(len(self.sent), 3)  # the first line wasn't sent again

    def test_a_retake_stays_selected_when_a_wav_cannot_be_replaced(self):
        self.make()
        self.make(max_chars=0, take={"tap-add": 1})  # an older choice that the retake must replace
        real = make_mod.write_atomic

        def wav_open(path, data):
            if path.suffix == ".wav":
                raise PermissionError(13, "in use", str(path))
            real(path, data)

        with mock.patch.object(make_mod, "write_atomic", wav_open), self.assertRaisesRegex(VoiceError, r"tap-add \(take 2\)"):
            self.make(redo=["tap-add"])
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 2)
        self.assertEqual(len(self.sent), 4)

    def test_finished_retakes_are_listed_and_not_sent_again(self):
        self.make()
        real = self.fake

        def second_fails(*args):
            if len(self.sent) == 4:
                raise VoiceError("no credits")
            return real(*args)

        with mock.patch.object(make_mod.eleven, "synthesize", second_fails), self.assertRaises(VoiceError) as e:
            self.make(redo=["intro", "tap-add"])
        self.assertIn("Already made and selected: intro", str(e.exception))
        self.make(max_chars=0)
        self.assertEqual((self.selected("intro"), self.selected("tap-add")), (2, 1))
        self.assertEqual(len(self.sent), 4)

    def test_a_chosen_take_is_remembered_when_the_text_changes_back(self):
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})
        text = self.narration["lines"][1]["text"]
        self.narration["lines"][1]["text"] = "Something new."
        self.make()
        self.narration["lines"][1]["text"] = text
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 1)

    def test_paid_to_free_needs_a_free_correction_and_cannot_be_undone(self):
        self.narration["plan"] = "paid"
        self.make()
        self.narration["plan"] = "free"
        with self.assertRaisesRegex(VoiceError, "--correct-to-free"):
            self.make()
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(correct_to_free(load_config(self.root)), 3)
        self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)
        self.narration.update(plan="paid", use="commercial")
        with self.assertRaisesRegex(VoiceError, "--max-chars"):  # the Free takes aren't reused
            self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)

    def test_correct_to_free_needs_the_free_plan(self):
        self.narration["plan"] = "paid"
        self.save()
        with self.assertRaisesRegex(VoiceError, '"plan"'):
            correct_to_free(load_config(self.root))

    def test_a_lost_lock_is_rebuilt_from_what_was_saved_with_each_take(self):
        self.make()
        (self.root / "voice.lock.json").unlink()
        self.make(max_chars=0)
        sources = read_json(self.root / "voice.lock.json")["sources"]
        for path in self.root.glob(".voice/takes/*/*/*/raw.*"):
            self.assertEqual(sources[sha(path.read_bytes())], {"source": "elevenlabs", "plan": "free"})
        (self.root / "voice.lock.json").unlink()
        self.narration.update(plan="paid")
        with self.assertRaisesRegex(VoiceError, "--max-chars"):
            self.make(max_chars=0)

    def test_processed_free_audio_cannot_be_imported_as_a_recording(self):
        self.make()
        for i, line in enumerate(self.narration["lines"]):
            shutil.copy(self.root / f"public/audio/voice/{line['id']}.wav", self.root / f"copy{i}.wav")
            line["file"] = f"copy{i}.wav"
        self.narration.update(provider="file", source="recording", use="commercial")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()

    def test_every_import_is_checked_before_any_is_saved(self):
        self.use_files()
        Store(self.root).record_source((self.root / "in2.wav").read_bytes(), "elevenlabs", "free")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()
        self.assertEqual(list(self.root.glob(".voice/takes/*/*/*/*")), [])

    def test_word_times_move_with_the_trim(self):
        self.use_files()
        x = np.concatenate([np.zeros(audio.SR), speechlike(1.0)])
        (self.root / "in0.wav").write_bytes(audio.wav_bytes(x))
        self.narration["lines"][0]["words"] = [{"word": "Hi", "start": 1.2, "end": 1.5}]
        self.make()
        word = load_made(load_config(self.root))["lines"][0]["words"][0]
        self.assertAlmostEqual(word["start"], 0.25, delta=0.02)
        self.assertAlmostEqual(word["end"], 0.55, delta=0.02)

    def test_lines_with_the_same_text_have_their_own_takes(self):
        self.narration["lines"][2]["text"] = self.narration["lines"][1]["text"]
        self.make()
        self.make(redo=["choose"])
        self.assertEqual((self.selected("tap-add"), self.selected("choose")), (1, 2))

    # --- saved audio, retries and choices
    def test_a_crash_after_the_audio_is_saved_never_costs_another_request(self):
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})  # an older take is selected
        starts = lambda text: lambda path, *_, **__: path.name.startswith(text)
        steps = {
            "raw": (store_mod, "_write_new", starts("raw.")),
            "source": (store_mod, "write_json", starts("voice.lock.json")),
            "choice": (store_mod, "write_json", starts("choice-")),
            "meta": (store_mod, "write_json", starts("meta.json")),
            "pending deleted": (Path, "unlink", starts("pending.json")),
            "first wav": (make_mod, "write_atomic", starts("intro.wav")),
            "voice.ts": (make_mod, "write_atomic", starts("voice.ts")),
            "lock finished": (Store, "finish", lambda *_: True),
        }
        for step, (owner, name, match) in steps.items():
            with self.subTest(step=step), self.copy():
                with self.assertRaises(KeyboardInterrupt), self.fails(owner, name, match, KeyboardInterrupt()):
                    self.make(redo=["tap-add"])
                sent = len(self.sent)
                for _ in range(2):  # repeating the same command
                    with self.assertRaisesRegex(VoiceError, "without --redo"):
                        self.make(redo=["tap-add"])
                self.assertEqual(len(self.sent), sent)
                self.make(max_chars=0)
                self.assertEqual((self.selected(), len(self.sent)), (3, sent))
                self.make(redo=["tap-add"])  # allowed again, now that the waiting take has been used
                self.assertEqual((self.selected(), len(self.sent)), (4, sent + 1))

    def test_a_crash_before_the_audio_is_saved_stops_until_someone_checks(self):
        self.make()
        raw, = self.root.glob(".voice/takes/tap-add/*/1/raw.mp3")
        meta, data = raw.with_name("meta.json").read_bytes(), raw.read_bytes()
        states = {
            "undelivered only": {},
            "no audio": {"pending.json": meta},
            "half the audio": {"pending.json": meta, "raw.mp3": data[:100]},
            "audio without its details": {"raw.mp3": data},
        }
        for state, files in states.items():
            with self.subTest(state=state), self.copy():
                folder = next(self.root.glob(".voice/takes/tap-add/*")) / "2"
                folder.mkdir()
                for name, content in {"undelivered": b"", **files}.items():
                    (folder / name).write_bytes(content)
                for redo in ([], ["tap-add"]):
                    with self.assertRaisesRegex(VoiceError, "may have used credits"):
                        self.make(redo=redo)
                self.assertEqual(len(self.sent), 3)
                self.assertEqual({p.name: p.read_bytes() for p in folder.iterdir()}, {"undelivered": b"", **files})

    def test_a_locked_wav_gives_advice_that_costs_nothing(self):
        self.make()
        with self.assertRaises(VoiceError) as e, self.wav_locked():
            self.make(redo=["tap-add"])
        self.assertRegex(str(e.exception), "(?s)tap-add.wav.*in use.*selected: tap-add .take 2.*plain make WITHOUT --redo.*no new requests")
        self.make(max_chars=0)
        self.assertEqual((self.selected(), len(self.sent)), (2, 4))

    def test_every_kind_of_failure_after_a_reply_lists_the_new_audio(self):
        for error in (VoiceError("odd audio"), MemoryError("out of memory"), PermissionError(13, "in use", "x.wav")):
            with self.subTest(error=type(error).__name__), self.copy():
                with self.assertRaises(VoiceError) as e, self.fails(audio, "level", lambda *_: True, error):
                    self.make()
                self.assertRegex(str(e.exception), "(?s)(odd audio|out of memory|x.wav).*intro .take 1., tap-add .take 1., choose .take 1.")
                self.assertIn("WITHOUT --redo", str(e.exception))

    def test_audio_that_could_not_be_saved_is_reported_and_stops_the_next_run(self):
        disk_full = OSError(28, "No space left on device", "raw.mp3")
        with self.assertRaises(VoiceError) as e, \
                self.fails(store_mod, "_write_new", lambda path, _: path.name == "raw.mp3", disk_full, before=True):
            self.make()
        self.assertRegex(str(e.exception), "(?s)No space left.*intro.*couldn't be saved")
        self.assertNotIn("Already made", str(e.exception))
        with self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.make()
        self.assertEqual(len(self.sent), 1)

    def test_new_audio_that_cannot_be_used_has_a_way_forward_that_sends_nothing(self):
        with mock.patch.object(audio, "trim", side_effect=VoiceError("this audio is silent")), \
                self.assertRaisesRegex(VoiceError, "(?s)silent.*WITHOUT --redo"):
            self.make()
        with self.assertRaisesRegex(VoiceError, r"without --redo.*--take.*ask the user before moving.*\.voice/takes"):
            self.make(redo=["intro"])
        self.assertEqual(len(self.sent), 3)

    def test_choosing_another_take_handles_the_waiting_one(self):
        self.make()
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make(redo=["tap-add"])
        for fails_first in (False, True):
            with self.subTest(fails_first=fails_first), self.copy():
                sent = len(self.sent)
                if fails_first:  # the choice is kept even if its own run fails
                    with mock.patch.object(Store, "finish", side_effect=PermissionError(13, "in use")), self.assertRaises(OSError):
                        self.make(max_chars=0, take={"tap-add": 1})
                    with self.assertRaisesRegex(VoiceError, "without --redo"):
                        self.make(redo=["tap-add"])
                    self.make(max_chars=0)
                else:
                    self.make(max_chars=0, take={"tap-add": 1})
                self.assertEqual((self.selected(), len(self.sent)), (1, sent))
                self.make(redo=["tap-add"])
                self.assertEqual((self.selected(), len(self.sent)), (3, sent + 1))

    def test_a_retake_is_only_blocked_for_its_own_line_and_text(self):
        self.make()
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make(redo=["tap-add"])
        self.make(redo=["intro"])  # another line, which also uses the waiting take
        self.assertEqual((self.selected("intro"), self.selected()), (2, 2))
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make(redo=["tap-add"])
        self.narration["lines"][1]["text"] = "Tap Create."
        self.make()
        self.make(redo=["tap-add"])
        self.assertEqual(len(self.sent), 8)

    def test_changed_audio_stops_before_any_request(self):
        self.make()
        raw, = self.root.glob(".voice/takes/tap-add/*/1/raw.mp3")
        raw.write_bytes(b"changed")
        self.narration["lines"][0]["text"] = "Changed."
        with self.assertRaisesRegex(VoiceError, "missing or has changed"):
            self.make()
        self.assertEqual(len(self.sent), 3)
        self.make(redo=["tap-add"])
        self.assertEqual((raw.read_bytes(), self.selected()), (b"changed", 2))

    def test_unfinished_or_changed_imports_never_block_a_run(self):
        self.use_files()
        self.make()
        raw, = self.root.glob(".voice/takes/intro/*/1/raw.wav")
        self.assertEqual(list(self.root.glob(".voice/takes/*/*/*/undelivered")), [])
        meta, data = read_json(raw.with_name("meta.json")), raw.read_bytes()
        raw.write_bytes(b"changed")
        for n, content in ((2, data[:100]), (3, None)):
            folder = raw.parents[1] / str(n)
            folder.mkdir()
            write_json(folder / "pending.json", meta)
            if content:
                (folder / "raw.wav").write_bytes(content)
        self.make()
        self.assertEqual((self.selected("intro"), raw.read_bytes()), (4, b"changed"))

    def test_choices_are_kept_for_each_plan(self):
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})
        self.narration["plan"] = "paid"
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 3})
        self.narration["plan"] = "free"
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 1)
        self.narration["plan"] = "paid"
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 3)
        self.use_files()
        self.make()
        for name in ("free", "paid", "none"):
            self.assertEqual(len(list(self.root.glob(f".voice/takes/tap-add/*/choice-{name}.json"))), 1)

    def test_choices_are_all_checked_then_saved_before_any_request(self):
        self.make()
        self.make(redo=["intro", "tap-add"])
        with self.assertRaisesRegex(VoiceError, "take 9"):
            self.make(max_chars=0, take={"intro": 1, "tap-add": 9})
        self.make(max_chars=0)
        self.assertEqual((self.selected("intro"), self.selected()), (2, 2))
        with mock.patch.object(make_mod.eleven, "synthesize", side_effect=VoiceError("no credits")), \
                self.assertRaisesRegex(VoiceError, "no credits"):
            self.make(redo=["choose"], take={"intro": 1, "tap-add": 1})
        self.make(max_chars=0)
        self.assertEqual((self.selected("intro"), self.selected()), (1, 1))

    def paid_choice(self):
        self.narration["plan"] = "paid"
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})
        self.narration["plan"] = "free"
        self.save()

    def test_correct_to_free_keeps_the_choice(self):
        self.paid_choice()
        correct_to_free(load_config(self.root))
        self.make(max_chars=0)
        self.assertEqual((self.selected(), len(self.sent)), (1, 4))

    def test_correct_to_free_keeps_an_existing_free_choice(self):
        self.make()
        self.narration["plan"] = "paid"
        self.make()
        self.narration["plan"] = "free"
        self.save()
        correct_to_free(load_config(self.root))
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 1)

    def test_a_free_choice_is_kept_when_a_waiting_paid_take_becomes_free(self):
        self.make()
        self.narration["plan"] = "paid"
        self.make()
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make(redo=["tap-add"])
        self.narration["plan"] = "free"
        self.save()
        correct_to_free(load_config(self.root))
        with self.assertRaisesRegex(VoiceError, "without --redo"):
            self.make(redo=["tap-add"])
        for _ in range(2):
            self.make(max_chars=0)
            self.assertEqual((self.selected("intro"), self.selected(), len(self.sent)), (1, 1, 7))

    def test_an_interrupted_correct_to_free_can_be_finished(self):
        self.paid_choice()
        real, writes = store_mod.write_json, []

        def note(path, obj):
            writes.append(path.name)
            real(path, obj)

        with self.copy(), mock.patch.object(store_mod, "write_json", note):
            correct_to_free(load_config(self.root))
        self.assertEqual(writes.count("meta.json"), 4)
        for stop in range(1, len(writes) + 1):  # stops after each file that it saves
            with self.subTest(after=writes[stop - 1], stop=stop), self.copy():
                done = []

                def crash(path, obj):
                    real(path, obj)
                    done.append(path)
                    if len(done) == stop:
                        raise KeyboardInterrupt

                with mock.patch.object(store_mod, "write_json", crash), self.assertRaises(KeyboardInterrupt):
                    correct_to_free(load_config(self.root))
                # No take may become available to Free projects until every Free record is saved.
                if any(read_json(m)["plan"] == "free" for m in self.root.glob(".voice/takes/*/*/*/meta.json")):
                    for sources in (read_json(self.root / "voice.lock.json")["sources"], read_json(self.root / ".voice/sources.json")):
                        self.assertEqual({e["plan"] for e in sources.values()}, {"free"})
                with self.assertRaisesRegex(VoiceError, "--correct-to-free"):
                    self.make()
                correct_to_free(load_config(self.root))
                self.make(max_chars=0)
                self.assertEqual((self.selected(), len(self.sent)), (1, 4))
                self.narration.update(plan="paid", use="commercial")
                with self.assertRaisesRegex(VoiceError, "--max-chars"):
                    self.make(max_chars=0)
                self.narration.update(plan="free", use="personal")

    # --- Free and paid
    def refuses_as_recordings(self, paths):
        saved = json.dumps(self.narration)
        for i, path in enumerate(paths):
            shutil.copy(path, self.root / f"copy{i}{path.suffix}")
            self.narration["lines"][i]["file"] = f"copy{i}{path.suffix}"
        self.narration.update(provider="file", source="recording", use="commercial")
        try:
            with self.assertRaisesRegex(VoiceError, "already recorded"):
                self.make()
        finally:
            self.narration = json.loads(saved)

    def test_free_audio_stays_free_without_the_lock_or_with_an_older_one(self):
        lock, ids = self.root / "voice.lock.json", [l["id"] for l in self.narration["lines"]]
        self.make()
        older, keep = lock.read_bytes(), self.root / "keep"
        shutil.copytree(self.root / "public/audio/voice", keep / "1")
        self.make(redo=ids)
        shutil.copytree(self.root / "public/audio/voice", keep / "2")
        for old_lock in (None, older):
            for kind in ("raw", "processed"):
                for n in ("1", "2"):  # take 1 isn't selected any more
                    with self.subTest(older_lock=bool(old_lock), kind=kind, take=n):
                        lock.unlink(missing_ok=True)
                        if old_lock:
                            lock.write_bytes(old_lock)
                        self.refuses_as_recordings([
                            next(self.root.glob(f".voice/takes/{id_}/*/{n}/raw.mp3")) if kind == "raw" else keep / n / f"{id_}.wav"
                            for id_ in ids])

    def test_processed_wavs_are_recorded_in_the_cache_before_they_are_replaced(self):
        seen = []

        def stop(path, data):
            seen.append(sha(data))
            raise PermissionError(13, "in use", str(path))

        with mock.patch.object(make_mod, "write_atomic", stop), self.assertRaises(VoiceError):
            self.make()
        (self.root / "voice.lock.json").unlink()
        Store(self.root).preflight()
        self.assertEqual(Store(self.root).lock()["sources"].get(seen[0]), store_mod.FREE)

    def test_corrected_audio_stays_free_without_the_lock_or_with_an_older_one(self):
        self.narration["plan"] = "paid"
        self.make()
        lock = self.root / "voice.lock.json"
        older = lock.read_bytes()
        audio_files = [self.root / f"public/audio/voice/{l['id']}.wav" for l in self.narration["lines"]]
        audio_files += self.root.glob(".voice/takes/*/*/*/raw.mp3")
        self.narration["plan"] = "free"
        self.save()
        correct_to_free(load_config(self.root))
        for old_lock in (None, older):
            with self.subTest(older_lock=bool(old_lock)):
                lock.unlink(missing_ok=True)
                if old_lock:
                    lock.write_bytes(old_lock)
                Store(self.root).preflight()
                sources = read_json(lock)["sources"]
                for path in audio_files:
                    self.assertEqual(sources.get(sha(path.read_bytes())), store_mod.FREE)

    def test_a_paid_take_already_recorded_as_free_never_blocks_a_run(self):
        self.narration["plan"] = "paid"
        self.make()
        raw = [next(self.root.glob(f".voice/takes/{l['id']}/*/1/raw.mp3")) for l in self.narration["lines"]]
        Store(self.root).record_hashes([sha(p.read_bytes()) for p in raw], "elevenlabs", "free")
        with self.assertRaisesRegex(VoiceError, "--max-chars"):  # it can't be used as paid audio
            self.make(max_chars=0)
        self.make()
        self.assertEqual((self.selected(), len(self.sent)), (2, 6))
        sources = read_json(self.root / "voice.lock.json")["sources"]
        self.assertEqual({sources[sha(p.read_bytes())]["plan"] for p in raw}, {"free"})

    def test_a_free_project_with_only_paid_takes_stops_whatever_changed(self):
        self.narration["plan"] = "paid"
        self.make()
        self.narration["plan"] = "free"
        changes = {"text": lambda: [l.update(text=l["text"] + " Now.") for l in self.narration["lines"]],
                   "voice": lambda: self.narration.update(voice="other"), "redo": lambda: None}
        saved = json.dumps(self.narration)
        for name, change in changes.items():
            with self.subTest(changed=name):
                self.narration = json.loads(saved)
                change()
                with self.assertRaisesRegex(VoiceError, "--correct-to-free"):
                    self.make(redo=[l["id"] for l in self.narration["lines"]] if name == "redo" else [])
                self.assertEqual(len(self.sent), 3)

    def test_a_project_with_both_kinds_checks_each_line(self):
        self.make()  # Free
        self.narration["plan"] = "paid"
        for line in self.narration["lines"][1:]:
            line["text"] += " Now."
        self.make()
        self.narration["plan"] = "free"
        sent = len(self.sent)
        with self.assertRaisesRegex(VoiceError, "audio for tap-add, choose is"):
            self.make()
        self.assertEqual(len(self.sent), sent)
        for line in self.narration["lines"][1:]:
            line["text"] += " Please."
        self.make()
        self.assertEqual(len(self.sent), sent + 2)

    def test_imported_paid_audio_does_not_stop_a_free_project(self):
        self.use_files("elevenlabs")
        self.narration["plan"] = "paid"
        self.make()
        self.narration.update(provider="elevenlabs", plan="free")
        self.make()
        self.assertEqual(len(self.sent), 3)

    # --- before any request
    def test_nothing_is_sent_if_the_cache_cannot_be_written(self):
        for name in (".voice", ".voice/takes"):
            with self.subTest(name=name), self.copy():
                (self.root / name).parent.mkdir(exist_ok=True)
                (self.root / name).write_text("a file where a folder should be", encoding="utf-8")
                with self.assertRaises((OSError, VoiceError)):
                    self.make()
                self.assertEqual(self.sent, [])

    def test_nothing_is_sent_if_a_take_path_would_be_too_long(self):
        real = common.tempfile.mkstemp
        takes = self.root / ".voice" / "takes"
        limit = len(str(takes / "choose" / ("k" * 16)))  # long enough for everything except the take's files

        def short_paths_only(dir=None, prefix=None):
            if len(str(dir)) + 1 + len(prefix) + 8 > limit:
                raise FileNotFoundError(2, "No such file or directory", f"{dir}/{prefix}")
            return real(dir=dir, prefix=prefix)

        with mock.patch.object(common.tempfile, "mkstemp", short_paths_only), self.assertRaisesRegex(VoiceError, "shorter"):
            self.make()
        self.assertEqual(self.sent, [])
        self.assertEqual([p for p in (self.root / ".voice").rglob("*") if p not in (takes, self.root / ".voice/run.lock")], [])
        self.make()

    def test_one_run_at_a_time(self):
        self.make()
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file() and p.name != "run.lock"}
        with Store(self.root).run_lock():
            for run in (lambda: self.make(redo=["intro"]), lambda: correct_to_free(load_config(self.root))):
                with mock.patch.object(Store, "preflight") as preflight, self.assertRaisesRegex(VoiceError, "already running"):
                    run()
                preflight.assert_not_called()
        self.assertEqual(len(self.sent), 3)
        self.assertEqual({p: p.read_bytes() for p in before}, before)
        self.assertTrue((self.root / ".voice/run.lock").is_file())  # a leftover file doesn't block anything
        self.make(max_chars=0)

    def test_every_supplied_word_must_fit_the_audio(self):
        self.use_files()
        for words, kept in (([["a", 0.1, 99], ["b", 0.5, 0.8]], False), ([["a", 0.1, 1.15]], False), ([["a", 1.0, 1.0]], False),
                            ([["a", 0.1, 0.4], ["b", 0.5, 1.05]], True)):  # the audio is 1 second long
            with self.subTest(words=words):
                self.narration["lines"][0]["words"] = [{"word": w, "start": a, "end": b} for w, a, b in words]
                warnings = self.make()
                line = load_made(load_config(self.root))["lines"][0]
                self.assertEqual([w["word"] for w in line["words"]], [w for w, _, _ in words] if kept else [])
                self.assertEqual(any('"intro"' in w for w in warnings), not kept)


if __name__ == "__main__":
    unittest.main()
