# tests/test_timing.py
import json
import unittest
from pathlib import Path

from helpers import ProjectCase
from voicelib.common import VoiceError
from voicelib.config import load_config
from voicelib.timing import Grid, fit, line_frames, load_grid, rnd

CASES = json.loads((Path(__file__).parent / "line_frames.json").read_text(encoding="utf-8"))
DUR = {"intro": 2.0, "tap-add": 1.0, "choose": 1.5}


class TimingTests(ProjectCase):
    def fit(self, durations=DUR):
        self.save()
        cfg = load_config(self.root)
        return fit(cfg, durations, load_grid(cfg))

    def test_rounds_like_javascript(self):
        self.assertEqual(rnd(112.5), 113)
        self.assertEqual(Grid(96, [], "generated", 30).frame(6), 113)

    def test_shared_line_frames(self):
        for case in CASES:
            with self.subTest(case["name"]):
                got = [list(x) for x in line_frames(case["lines"], case["fps"])]
                self.assertEqual(got, case["expect"])

    def test_all_lines_and_the_tutorial_pause_fit(self):
        self.narration["approved"]["minSceneSeconds"]["add"] = 1
        scenes, _ = self.fit()
        # 0.3 + 1.0 + 1.2 + 1.5 + 0.8 = 4.8 s, which rounds up to 10 half-second beats
        self.assertEqual(scenes["add"][1] - scenes["add"][0], 10)

    def test_promo_pause_is_shorter(self):
        self.narration["kind"] = "promo"
        self.narration["approved"]["minSceneSeconds"]["add"] = 1
        scenes, _ = self.fit()  # 4.0 + 0.3 = 4.3 s, which rounds up to 9 beats
        self.assertEqual(scenes["add"][1] - scenes["add"][0], 9)

    def test_scene_shrinks_to_its_approved_minimum_not_its_current_length(self):
        self.timeline["scenes"] = {"intro": [0, 8], "add": [8, 60], "end": [60, 68]}
        self.narration["approved"]["minSceneSeconds"]["add"] = 6
        scenes, _ = self.fit()
        self.assertEqual(scenes["add"][1] - scenes["add"][0], 12)

    def test_silent_scene_keeps_its_minimum(self):
        scenes, _ = self.fit()
        self.assertEqual(scenes["end"][1] - scenes["end"][0], 4)

    def test_ten_minute_video(self):
        self.narration["approved"] = {"maxSeconds": 660, "minSceneSeconds": {"intro": 10, "add": 580, "end": 10}}
        scenes, notes = self.fit()
        self.assertEqual(scenes["end"][1], 1200)
        self.assertFalse([n for n in notes if "approved maximum" in n])

    def test_says_when_over_the_approved_maximum(self):
        self.narration["approved"]["maxSeconds"] = 5
        _, notes = self.fit()
        self.assertTrue(any("approved maximum" in n for n in notes))

    def test_generated_music_gets_whole_bars(self):
        self.timeline["music"] = "generated"
        self.narration["approved"]["minSceneSeconds"]["add"] = 4.8
        scenes, notes = self.fit()
        span = scenes["end"][0] - scenes["add"][0]
        self.assertEqual(span, 12)
        self.assertTrue(any("added" in n for n in notes))

    def test_generated_music_needs_three_scenes(self):
        self.timeline.update(music="generated", scenes={"intro": [0, 8], "add": [8, 24]})
        with self.assertRaisesRegex(VoiceError, "at least 3 scenes"):
            self.fit()

    def test_fixed_groove_end_is_reported_not_padded(self):
        self.timeline.update(music="generated", groove_end=17)
        scenes, notes = self.fit()
        self.assertTrue(any("groove_end" in n and "by hand" in n for n in notes))
        self.assertFalse(any("added" in n for n in notes))

    def test_lists_music_cues_to_check(self):
        self.timeline.update(music="generated", crash_beats=[8], fill_beats=[])
        _, notes = self.fit()
        self.assertTrue(any("crash_beats" in n for n in notes))
        self.assertFalse(any("fill_beats" in n for n in notes))

    def test_custom_music_uses_real_beats(self):
        self.timeline["music"] = "custom"
        self.beats([0] + [20 * i + (i % 2) for i in range(1, 80)])
        scenes, _ = self.fit()
        grid = load_grid(load_config(self.root))
        for name, (a, b) in scenes.items():
            seconds = (grid.frame(b) - grid.frame(a)) / 30
            self.assertGreaterEqual(seconds, self.narration["approved"]["minSceneSeconds"][name])

    def test_custom_music_without_enough_beats_stops(self):
        self.timeline["music"] = "custom"
        for frames in ([], [0, 15, 30]):
            with self.subTest(frames=frames):
                self.beats(frames)
                with self.assertRaisesRegex(VoiceError, "--seconds"):
                    self.fit()

    def test_no_music_refuses_leftover_beats(self):
        self.beats([0, 15])
        with self.assertRaisesRegex(VoiceError, "beats.ts"):
            self.fit()

    def test_uneven_beats_set_the_exact_scene_ends(self):
        self.timeline["music"] = "custom"
        self.narration["approved"] = {"maxSeconds": 60, "minSceneSeconds": {"intro": 1, "add": 1, "end": 2}}
        # Beats 0-9 are 10 frames apart and later ones 20, so an even 120 BPM grid (15 frames) gives different results.
        self.beats([10 * i for i in range(10)] + [90 + 20 * i for i in range(1, 60)])
        scenes, _ = self.fit()
        grid = load_grid(load_config(self.root))
        self.assertEqual([grid.frame(b) for b in (9, 10, 12)], [90, 110, 150])
        # intro: 9 + 60 + 24 = 93 frames -> beat 10 (110). add: 4.8 s = 144 frames -> 254 -> beat 18 (270). end: 60 -> beat 21
        self.assertEqual(scenes, {"intro": [0, 10], "add": [10, 18], "end": [18, 21]})

    def test_ten_minutes_of_uneven_beats(self):
        self.timeline["music"] = "custom"
        self.narration["approved"] = {"maxSeconds": 660, "minSceneSeconds": {"intro": 10, "add": 580, "end": 10}}
        frames = [0]
        for i in range(1300):
            frames.append(frames[-1] + 14 + i % 3)
        self.beats(frames)
        scenes, _ = self.fit()
        for name, seconds in (("intro", 10), ("add", 580), ("end", 10)):
            a, b = scenes[name]
            self.assertGreaterEqual(frames[b] - frames[a], seconds * 30)
            self.assertLess(frames[b - 1] - frames[a], seconds * 30)


if __name__ == "__main__":
    unittest.main()
