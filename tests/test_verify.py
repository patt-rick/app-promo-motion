# tests/test_verify.py
import shutil
import subprocess
import unittest

import numpy as np

from helpers import REPO, ProjectCase
from test_audio import speechlike
from voicelib import audio
from voicelib.common import VoiceError, read_json, sha_file, write_json
from voicelib.config import load_config
from voicelib.make import make
from voicelib.music import INPUTS
from voicelib.timing import fit, load_grid
from voicelib.verify import verify


class VerifyTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.narration.update(provider="file", source="recording")
        for i, line in enumerate(self.narration["lines"]):
            (self.root / f"in{i}.wav").write_bytes(audio.wav_bytes(speechlike(1.5, seed=i)))
            line["file"] = f"in{i}.wav"
        self.save()
        cfg = load_config(self.root)
        make(cfg, self.skill)
        durations = {l["id"]: l["duration"] for l in read_json(self.root / "voice.lock.json")["lines"]}
        self.timeline["scenes"], _ = fit(cfg, durations, load_grid(cfg))
        self.save()

    def verify(self):
        self.save()
        return verify(load_config(self.root), self.skill)

    def fails(self, text):
        with self.assertRaises(VoiceError) as e:
            self.verify()
        self.assertIn(text, str(e.exception))

    def music(self, seconds):
        path = self.root / "public/audio/music.wav"
        path.write_bytes(audio.wav_bytes(np.zeros(int(seconds * audio.SR))))
        self.save()
        inputs = {k: self.timeline.get(k) for k in INPUTS}
        write_json(path.with_suffix(".json"), {"sha": sha_file(path), "inputs": inputs})

    def test_passes_even_without_the_cache(self):
        shutil.rmtree(self.root / ".voice")
        self.assertTrue(any("no word times" in w for w in self.verify()))

    def test_missing_lock(self):
        (self.root / "voice.lock.json").unlink()
        self.fails("voice.py make")

    def test_changed_script(self):
        self.narration["lines"][0]["text"] = "Something else."
        self.fails("voice.py make")

    def test_different_wav_of_the_same_length(self):
        path = self.root / "public/audio/voice/intro.wav"
        _, _, n = audio.wav_info(path)
        path.write_bytes(audio.wav_bytes(np.zeros(n)))
        self.fails("intro.wav")

    def test_missing_wav_and_edited_voice_ts(self):
        (self.root / "public/audio/voice/intro.wav").unlink()
        self.fails("intro.wav")
        make(load_config(self.root), self.skill)
        (self.root / "src/voice.ts").write_text("changed", encoding="utf-8")
        self.fails("voice.ts")

    def test_changed_or_missing_source_file(self):
        (self.root / "in0.wav").write_bytes(audio.wav_bytes(speechlike(1.5, seed=77)))
        self.fails("in0.wav")
        (self.root / "in0.wav").unlink()
        self.fails("in0.wav")

    def test_scene_too_short_for_its_lines(self):
        a, b = self.timeline["scenes"]["add"]
        end = self.timeline["scenes"]["end"]
        self.timeline["scenes"]["add"] = [a, b - 1]
        self.timeline["scenes"]["end"] = [b - 1, end[1]]
        self.fails('"add"')

    def test_silent_scene_below_its_minimum(self):
        self.narration["approved"]["minSceneSeconds"]["end"] = 30
        self.fails('"end"')

    def test_over_the_approved_length(self):
        self.narration["approved"]["maxSeconds"] = 3
        self.fails("approved maximum")

    def test_music(self):
        self.timeline["music"] = "generated"
        self.fails("music.wav")
        self.music(1)
        self.fails("ends before")
        self.music(60)
        self.verify()
        self.timeline["crash_beats"] = [4]
        self.fails("compose.py")
        del self.timeline["crash_beats"]
        (self.root / "public/audio/music.wav").write_bytes(audio.wav_bytes(np.zeros(61 * audio.SR)))
        self.fails("compose.py")  # a different track under the same name
        (self.root / "public/audio/music.json").unlink()
        self.fails("compose.py")
        self.timeline["music"] = "custom"
        self.fails("--seconds")
        self.timeline["music"] = "none"
        self.beats([0, 15])
        self.fails("beats.ts")

    def test_bad_word_times(self):
        for words in ([{"word": "a", "start": 0.5, "end": 99}],
                      [{"word": "a", "start": 0.5, "end": 0.6}, {"word": "b", "start": 0.1, "end": 0.2}]):
            lock = read_json(self.root / "voice.lock.json")
            lock["lines"][0]["words"] = words
            write_json(self.root / "voice.lock.json", lock)
            self.fails("word times")

    def test_usage_rules_and_source_records(self):
        self.narration.update(source="elevenlabs", plan="free", use="commercial")
        self.fails("commercial")
        self.narration.update(use="personal")
        self.save()
        make(load_config(self.root), self.skill)
        self.verify()
        lock = read_json(self.root / "voice.lock.json")
        lock["sources"] = {}
        write_json(self.root / "voice.lock.json", lock)
        self.fails("no source record")

    def test_fast_speech_is_only_a_warning(self):
        self.narration["lines"][0]["text"] = "one two three four five six seven eight"
        self.save()
        make(load_config(self.root), self.skill)
        self.assertTrue(any("words per second" in w for w in self.verify()))

    def test_relabelled_audio_is_refused_when_everything_else_is_fine(self):
        self.verify()
        lock = read_json(self.root / "voice.lock.json")
        lock["sources"][lock["selected"]["intro"]["sha"]] = {"source": "elevenlabs", "plan": "free"}
        write_json(self.root / "voice.lock.json", lock)
        self.fails("already recorded")

    def test_wav_length_must_match_even_when_the_hash_does(self):
        lock = read_json(self.root / "voice.lock.json")
        lock["lines"][0]["duration"] -= 0.2
        write_json(self.root / "voice.lock.json", lock)
        self.fails("length")

    def test_a_fresh_windows_clone_passes(self):
        shutil.copy(REPO / "assets/template/.gitattributes", self.root)
        (self.root / ".gitignore").write_text(".voice\n.env\n", encoding="utf-8")
        clone = self.root / "clone"
        git = ["git", "-c", "core.autocrlf=true", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
        subprocess.run([*git, "init", "-q"], cwd=self.root, check=True, capture_output=True)
        for args in (["add", "."], ["commit", "-q", "-m", "x"], ["clone", "-q", "--no-hardlinks", ".", str(clone)]):
            subprocess.run([*git, *args], cwd=self.root, check=True, capture_output=True)
        self.assertIn(b"\r\n", (clone / "src/tokens.ts").read_bytes())  # shows that Git did convert line endings
        self.assertFalse((clone / ".voice").exists())
        verify(load_config(clone), self.skill)


if __name__ == "__main__":
    unittest.main()
