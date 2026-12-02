# tests/test_config.py
import unittest

from helpers import ProjectCase
from voicelib.common import VoiceError
from voicelib.config import check_usage, free_notice, load_config


class ConfigTests(ProjectCase):
    def load(self):
        self.save()
        return load_config(self.root)

    def refused(self, text):
        with self.assertRaises(VoiceError) as e:
            check_usage(self.load())
        self.assertIn(text, str(e.exception))

    def test_reads_utf8_defaults_and_say(self):
        self.narration["lines"][1]["say"] = "Tap the Add button — café."
        cfg = self.load()
        self.assertEqual(cfg.lines[0].text, "Let’s add a receipt.")
        self.assertEqual(cfg.lines[0].spoken, cfg.lines[0].text)
        self.assertEqual(cfg.lines[1].spoken, "Tap the Add button — café.")
        self.assertEqual([l.lead for l in cfg.lines], [0.3, 0.3, 1.2])

    def test_kind_use_and_provider_have_no_default(self):
        for key in ("kind", "use", "provider"):
            with self.subTest(key=key):
                saved = self.narration.pop(key)
                self.refused(key)
                self.narration[key] = saved

    def test_bad_ids(self):
        for bad in ("Intro", "-a", "a_b", "../x", "", "all", "con", "com1"):
            with self.subTest(bad=bad):
                self.narration["lines"][0]["id"] = bad
                self.refused("id")

    def test_duplicate_id(self):
        self.narration["lines"][1]["id"] = "intro"
        self.refused("more than once")

    def test_lines_must_follow_scene_order(self):
        self.narration["lines"].reverse()
        self.refused("order")

    def test_unknown_scene_empty_text_and_bad_lead(self):
        for key, value, message in (("scene", "nope", "timeline.json"), ("text", "  ", "text"), ("lead", -1, "lead"), ("lead", True, "lead")):
            with self.subTest(key=key, value=value):
                saved = dict(self.narration["lines"][0])
                self.narration["lines"][0][key] = value
                self.refused(message)
                self.narration["lines"][0] = saved

    def test_every_scene_needs_an_approved_minimum(self):
        del self.narration["approved"]["minSceneSeconds"]["end"]
        self.refused("end")

    def test_usage_rules_for_every_combination(self):
        for provider, source in (("elevenlabs", None), ("file", "elevenlabs"), ("file", "recording"), ("file", "other"), ("kokoro", None)):
            for plan in ("free", "paid"):
                for use in ("personal", "commercial"):
                    with self.subTest(provider=provider, source=source, plan=plan, use=use):
                        self.narration.update(provider=provider, plan=plan, use=use)
                        self.narration.pop("source", None)
                        if source:
                            self.narration["source"] = source
                        for line in self.narration["lines"]:
                            line["file"] = "a.wav"
                        eleven = provider == "elevenlabs" or source == "elevenlabs"
                        if eleven and plan == "free" and use == "commercial":
                            self.refused("commercial")
                        else:
                            cfg = self.load()
                            check_usage(cfg)
                            self.assertEqual(bool(free_notice(cfg)), eleven and plan == "free")

    def test_elevenlabs_needs_a_plan(self):
        del self.narration["plan"]
        self.refused("plan")

    def test_free_notice_gives_the_title_credit(self):
        self.assertIn("title", free_notice(self.load()))
        self.assertIn("elevenlabs.io", free_notice(self.load()))


if __name__ == "__main__":
    unittest.main()
