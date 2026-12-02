# tests/test_recovery.py
"""Damaged choices, takes that can't be used, and choices during --correct-to-free."""
import shutil
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from test_make import MakeCase
from voicelib import audio, store as store_mod
from voicelib.common import VoiceError, read_json, write_json
from voicelib.config import load_config
from voicelib.make import correct_to_free, make
from voicelib.store import Store


class RecoveryCase(MakeCase):
    def correct(self):
        self.narration["plan"] = "free"
        self.save()
        return correct_to_free(load_config(self.root))

    def choice(self, id_="tap-add", plan="free"):
        return next(self.root.glob(f".voice/takes/{id_}/*/choice-{plan}.json"))


class ChoiceTests(RecoveryCase):
    def test_a_damaged_choice_stops_every_run_and_is_never_changed(self):
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})
        path = self.choice()
        good, sent = path.read_bytes(), len(self.sent)
        for data in (b"", b"[]", b"{}", b'{"take": "1", "replaces": []}', b'{"take": 1, "replaces": 2}', b'{"take": 1, "replaces": ["2"]}'):
            for kw in ({}, {"redo": ["tap-add"]}, {"redo": ["intro"]}, {"take": {"tap-add": 2}}, {"take": {"intro": 1}, "redo": ["tap-add"]}):
                with self.subTest(data=data, kw=kw):
                    path.write_bytes(data)
                    with self.assertRaises(VoiceError) as e:
                        self.make(**kw)
                    self.assertIn(str(path), str(e.exception))
                    self.assertRegex(str(e.exception), "(?s)[Rr]epair.*move only this file out of the project.*loses that choice")
                    self.assertEqual((path.read_bytes(), len(self.sent)), (data, sent))
        path.write_bytes(good)
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 1)
        path.write_bytes(b"")
        shutil.move(path, self.root / "moved-out.json")
        self.make(max_chars=0)
        self.assertEqual((self.selected(), len(self.sent)), (2, sent))  # the choice is lost, so the newest take is used

    def test_a_damaged_choice_stops_before_a_line_without_takes_is_sent(self):
        self.make()
        path = self.choice()
        shutil.move(path.parent / "1", self.root / "moved-out")
        path.write_bytes(b"")
        with self.assertRaises(VoiceError) as e:
            self.make()
        self.assertIn(str(path), str(e.exception))
        self.assertEqual(len(self.sent), 3)

    def test_a_correction_stopped_by_a_damaged_choice_can_be_finished_once_it_is_repaired(self):
        self.narration["plan"] = "paid"
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})
        path = self.choice(plan="paid")
        good = path.read_bytes()
        path.write_bytes(b"")
        for _ in range(2):
            with self.assertRaises(VoiceError) as e:
                self.correct()
            self.assertIn(str(path), str(e.exception))
            self.assertIn("move only this file", str(e.exception))
            self.assertEqual(path.read_bytes(), b"")
            with self.assertRaisesRegex(VoiceError, "--correct-to-free again"):
                self.make()
        path.write_bytes(good)
        self.assertEqual(self.correct(), 4)
        self.make(max_chars=0)
        self.assertEqual((self.selected(), len(self.sent)), (1, 4))
        self.assertEqual({e["plan"] for e in read_json(self.root / "voice.lock.json")["sources"].values()}, {"free"})

    def test_a_damaged_choice_is_not_overwritten_when_a_take_is_saved(self):
        """For example, if it's damaged while a request is waiting. The take can be finished once the choice is repaired."""
        self.make()
        path = self.choice()
        good = path.read_bytes()

        def damage(*args):
            path.write_bytes(b"")
            return self.fake(*args)

        with mock.patch("voicelib.eleven.synthesize", damage), self.assertRaises(VoiceError) as e:
            self.make(redo=["tap-add"])
        self.assertIn(str(path), str(e.exception))
        self.assertEqual(path.read_bytes(), b"")
        with self.assertRaises(VoiceError):
            self.make()
        self.assertEqual(path.read_bytes(), b"")
        path.write_bytes(good)
        self.make(max_chars=None)
        self.assertEqual((self.selected(), len(self.sent)), (2, 4))

    def test_a_damaged_free_choice_is_not_replaced_by_the_correction(self):
        self.make()
        self.narration["plan"] = "paid"
        self.make()
        path = self.choice()
        path.write_bytes(b"")
        with self.assertRaises(VoiceError) as e:
            self.correct()
        self.assertIn(str(path), str(e.exception))
        self.assertEqual(path.read_bytes(), b"")


BAD_AUDIO = {"silent": audio.wav_bytes(np.zeros(audio.SR)), "not audio": b"this isn't audio"}


class MovingTests(RecoveryCase):
    def test_moving_a_take_and_sending_a_new_request_need_separate_approvals(self):
        def incomplete():
            folder = next(self.root.glob(".voice/takes/intro/*")) / "2"
            folder.mkdir()
            (folder / "undelivered").write_bytes(b"")
            self.make()

        def damaged():
            next(self.root.glob(".voice/takes/intro/*/1/meta.json")).write_bytes(b"")
            self.make()

        def waiting():
            with self.wav_locked(), self.assertRaises(VoiceError):
                self.make(redo=["tap-add"])
            self.make(redo=["tap-add"])

        self.make()
        for case in (incomplete, damaged, waiting):
            with self.subTest(case.__name__), self.copy():
                with self.assertRaises(VoiceError) as e:
                    case()
                error = str(e.exception)
                self.assertRegex(error, "(?s)ask the user before moving.*could lose paid audio and the record of its plan".replace("ask", "[Aa]sk"))
                self.assertIn("doesn't approve a new request, which needs its own separate approval", error)
                self.assertNotIn("Only after they approve a new request, move", error)
                self.assertNotIn("and making another", error)


class UnusableTakeTests(RecoveryCase):
    def failed(self, n, **kw):
        with self.assertRaises(VoiceError) as e:
            self.make(**kw)
        text = str(e.exception)
        self.assertRegex(text, rf'(?s)"tap-add".*take {n}\b')
        self.assertIn("othing has been deleted", text)
        self.assertNotIn("run plain make", text)
        return text

    def make_bad(self, data, n, **kw):
        """Sends back unusable audio for tap-add only."""
        def reply(*args):
            good, alignment = self.fake(*args)
            return (data if args[3] == "Tap Add." else good), alignment

        with mock.patch("voicelib.eleven.synthesize", reply):
            return self.failed(n, **kw)

    def test_without_an_older_take_the_user_is_asked_first(self):
        for name, data in BAD_AUDIO.items():
            with self.subTest(audio=name), self.copy():
                sent = len(self.sent)
                for text in (self.make_bad(data, 1), self.failed(1), self.failed(1, max_chars=None)):
                    self.assertIn("sk the user before changing the script or sending anything", text)
                    self.assertNotIn("--take", text)
                with self.assertRaisesRegex(VoiceError, "without --redo"):  # this still can't send anything
                    self.make(redo=["tap-add"])
                self.assertEqual(len(self.sent), sent + 3)
                self.assertEqual(next(self.root.glob(".voice/takes/tap-add/*/1/raw.mp3")).read_bytes(), data)

    def test_an_older_take_can_be_used_instead(self):
        self.make()
        for name, data in BAD_AUDIO.items():
            with self.subTest(audio=name), self.copy():
                sent = len(self.sent)
                for text in (self.make_bad(data, 2, redo=["tap-add"]), self.failed(2)):
                    self.assertIn("--take tap-add=1", text)
                    self.assertIn("sk the user before changing the script or sending anything", text)
                with self.assertRaisesRegex(VoiceError, "without --redo"):
                    self.make(redo=["tap-add"])
                for kw in ({"take": {"tap-add": 1}}, {}):
                    self.make(max_chars=None, **kw)
                    self.assertEqual((self.selected(), len(self.sent)), (1, sent + 1))
                self.assertEqual(next(self.root.glob(".voice/takes/tap-add/*/2/raw.mp3")).read_bytes(), data)

    def test_an_import_can_be_replaced(self):
        for name, data in BAD_AUDIO.items():
            with self.subTest(audio=name), self.copy():
                self.use_files()
                good = (self.root / "in1.wav").read_bytes()
                (self.root / "in1.wav").write_bytes(data)
                for _ in range(2):
                    text = self.failed(1)
                    self.assertRegex(text, "[Rr]eplace in1.wav")
                    self.assertNotIn("--take", text)
                (self.root / "in1.wav").write_bytes(good)
                self.make()
                self.assertEqual(self.sent, [])

    def test_an_older_import_can_be_used_instead(self):
        self.use_files()
        good = (self.root / "in1.wav").read_bytes()
        for name, data in BAD_AUDIO.items():
            with self.subTest(audio=name), self.copy():
                (self.root / "in1.wav").write_bytes(data)
                self.failed(1)
                key = next(self.root.glob(".voice/takes/tap-add/*")).name
                store = Store(self.root)
                store.add_take("tap-add", key, good, "wav", {}, "recording", None, imported=True)
                store.add_take("tap-add", key, data, "wav", {}, "recording", None, imported=True)
                text = self.failed(3)
                self.assertIn("--take tap-add=2", text)  # take 1 has the same audio as take 3, so it's no use either
                self.assertRegex(text, "[Rr]eplace in1.wav")
                self.make(take={"tap-add": 2})
                self.assertEqual(self.selected(), 2)

    def test_two_unusable_takes_never_suggest_each_other(self):
        self.make_bad(BAD_AUDIO["silent"], 1)
        raw = next(self.root.glob(".voice/takes/tap-add/*/1/raw.mp3"))
        key = raw.parents[1].name
        Store(self.root).add_take("tap-add", key, BAD_AUDIO["not audio"], "mp3", {}, "elevenlabs", "free")
        self.assertIn("--take tap-add=1", self.failed(2))
        self.assertNotIn("--take", self.failed(1, take={"tap-add": 1}))

    def test_a_copy_of_the_same_audio_is_never_suggested(self):
        self.use_files()
        (self.root / "in1.wav").write_bytes(BAD_AUDIO["silent"])
        self.failed(1)
        key = next(self.root.glob(".voice/takes/tap-add/*")).name
        Store(self.root).add_take("tap-add", key, BAD_AUDIO["silent"], "wav", {}, "recording", None, imported=True)
        self.assertNotIn("--take", self.failed(2))

    def test_the_options_only_include_takes_whose_audio_is_still_there(self):
        self.make()
        self.make(redo=["tap-add"])
        next(self.root.glob(".voice/takes/tap-add/*/2/raw.mp3")).unlink()
        text = self.make_bad(BAD_AUDIO["silent"], 3, redo=["tap-add"])
        self.assertIn("--take tap-add=1", text)
        self.assertNotIn("tap-add=2", text)

    def test_a_missing_ffmpeg_is_not_blamed_on_the_take(self):
        self.make()
        with mock.patch("voicelib.audio.subprocess.run", side_effect=FileNotFoundError), \
                self.assertRaisesRegex(VoiceError, "^ffmpeg isn't installed"):
            self.make()


class CorrectionChoiceTests(RecoveryCase):
    def waiting_paid_take(self):
        """A paid retake (the newest take) that no finished run has used."""
        self.narration["plan"] = "paid"
        self.make()
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make(redo=["tap-add"])

    def reject_it(self, take):
        """Chooses another take, in a run that then fails."""
        with mock.patch.object(Store, "finish", side_effect=PermissionError(13, "in use")), self.assertRaises(OSError):
            self.make(max_chars=0, take={"tap-add": take})

    def free_choice(self):
        """Free takes 1 and 2, with 1 chosen."""
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})

    def state(self):
        files = [*self.root.glob(".voice/**/*.json"), self.root / "voice.lock.json"]
        return {p.relative_to(self.root).as_posix(): read_json(p) for p in files if p.name != "sending.json"}

    def check(self, expected_take, expected_choice):
        """Corrects the project, then repeats that with an interruption at every step. The result must always be the same."""
        self.narration["plan"] = "free"
        self.save()
        marked = [p.relative_to(self.root) for p in self.root.glob(".voice/takes/*/*/*/undelivered")
                  if read_json(p.with_name("meta.json"))["plan"] == "paid"]
        steps, stop = [], [None, False]  # the step to stop at, and whether to stop before it or after it
        reals = {(store_mod, n): getattr(store_mod, n) for n in ("write_json", "write_atomic")}
        reals[(Path, "unlink")] = Path.unlink

        def wrap(real):
            def wrapped(path, *args, **kw):
                steps.append(path.name)
                hit = len(steps) == stop[0]
                if hit and stop[1]:
                    raise KeyboardInterrupt
                result = real(path, *args, **kw)
                if hit:
                    raise KeyboardInterrupt
                return result
            return wrapped

        def run():
            steps.clear()
            patches = [mock.patch.object(owner, name, wrap(real)) for (owner, name), real in reals.items()]
            for p in patches:
                p.start()
            try:
                correct_to_free(load_config(self.root))
            finally:
                for p in patches:
                    p.stop()

        with self.copy():
            run()
            count, names, final = len(steps), list(steps), self.state()
            found = list(self.root.glob(".voice/takes/tap-add/*/choice-free.json"))
            self.assertEqual(read_json(found[0]) if found else None, expected_choice)
            sent = len(self.sent)
            for _ in range(2):
                make(load_config(self.root), self.root, max_chars=None)
                self.assertEqual((self.selected(), len(self.sent)), (expected_take, sent))
        self.assertIn("correcting-to-free", names)
        for at in range(1, count + 1):
            for before in (True, False):
                with self.subTest(step=names[at - 1], at=at, before=before), self.copy():
                    stop[:] = [at, before]
                    with self.assertRaises(KeyboardInterrupt):
                        run()
                    stop[0] = None
                    now = self.state()
                    if any(read_json((self.root / m).with_name("meta.json"))["plan"] == "free" for m in marked):
                        # Every choice must be saved before any waiting take becomes Free.
                        self.assertEqual({k: v for k, v in now.items() if "choice-" in k}, {k: v for k, v in final.items() if "choice-" in k})
                    run()
                    self.assertEqual(self.state(), final)
                    self.assertFalse((self.root / ".voice/correcting-to-free").exists())

    def test_a_free_choice_survives_a_waiting_paid_take(self):
        self.free_choice()
        self.waiting_paid_take()
        self.check(1, {"take": 1, "replaces": [4]})

    def test_a_free_choice_survives_a_rejected_paid_take(self):
        self.free_choice()
        self.waiting_paid_take()
        self.reject_it(3)
        self.check(1, {"take": 1, "replaces": [4]})

    def test_a_free_choice_survives_without_a_paid_choice(self):
        self.free_choice()
        self.waiting_paid_take()
        self.choice(plan="paid").unlink()
        self.check(1, {"take": 1, "replaces": [4]})

    def test_rejected_takes_stay_rejected_even_if_they_are_no_longer_waiting(self):
        self.free_choice()
        self.waiting_paid_take()
        path = self.choice(plan="paid")
        write_json(path, {"take": 4, "replaces": [3]})
        self.check(1, {"take": 1, "replaces": [3, 4]})

    def test_without_a_free_choice_the_paid_one_is_copied(self):
        self.waiting_paid_take()
        self.check(2, {"take": 2, "replaces": []})

    def test_without_a_free_choice_a_rejected_take_stays_rejected(self):
        self.waiting_paid_take()
        self.reject_it(1)
        self.check(1, {"take": 1, "replaces": [2]})

    def test_without_any_choice_the_waiting_take_is_used(self):
        self.waiting_paid_take()
        self.choice(plan="paid").unlink()
        self.check(2, None)

    def test_a_copied_choice_stays_the_same_when_the_correction_is_run_again(self):
        """Unlike a Free choice from before, a copied one mustn't reject the waiting take."""
        self.waiting_paid_take()
        write_json(self.choice(plan="paid"), {"take": 1, "replaces": []})
        self.check(2, {"take": 1, "replaces": []})

    def test_a_waiting_free_take_that_was_chosen_is_still_used(self):
        self.make()
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make(redo=["tap-add"])
        self.waiting_paid_take()
        self.check(2, {"take": 2, "replaces": [4]})

    def test_every_line_keeps_its_own_choice(self):
        self.make()
        self.make(redo=["intro"])
        self.make(max_chars=0, take={"intro": 1})
        self.narration["plan"] = "paid"
        with self.assertRaises(VoiceError), self.wav_locked():
            self.make()  # every paid take is waiting
        self.narration["plan"] = "free"
        self.save()
        self.correct()
        sent = len(self.sent)
        self.make(max_chars=0)
        self.assertEqual([self.selected(i) for i in ("intro", "tap-add", "choose")], [1, 1, 1])
        self.make(redo=["intro"])  # nothing is waiting any more
        self.assertEqual(len(self.sent), sent + 1)
        self.assertEqual({e["plan"] for e in read_json(self.root / ".voice/sources.json").values()}, {"free"})


if __name__ == "__main__":
    unittest.main()
