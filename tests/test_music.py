# tests/test_music.py
import subprocess
import sys
import unittest

from helpers import REPO, ProjectCase
from voicelib.common import VoiceError, read_json
from voicelib.config import load_config
from voicelib.music import INPUTS, check_music


class MusicTests(ProjectCase):
    def test_compose_marks_its_music_for_this_timeline(self):
        self.timeline["music"] = "generated"
        self.save()
        subprocess.run([sys.executable, str(REPO / "scripts" / "compose.py")], cwd=self.root, check=True, capture_output=True)
        self.assertEqual(set(read_json(self.root / "public/audio/music.json")["inputs"]), set(INPUTS))
        check_music(load_config(self.root), 16.0)
        self.timeline["bpm"] = 121
        self.save()
        with self.assertRaisesRegex(VoiceError, "compose.py"):
            check_music(load_config(self.root), 15.0)

    def test_sfx_only_never_marks_music(self):
        subprocess.run([sys.executable, str(REPO / "scripts" / "compose.py"), "--sfx-only"], cwd=self.root, check=True, capture_output=True)
        self.assertFalse((self.root / "public/audio/music.json").exists())

    def test_fit_checks_only_custom_music(self):
        for kind, stops in (("none", False), ("generated", False), ("custom", True)):
            with self.subTest(kind=kind):
                self.timeline["music"] = kind
                self.save()
                if stops:
                    with self.assertRaisesRegex(VoiceError, "missing"):
                        check_music(load_config(self.root), 5.0, for_fit=True)
                else:
                    check_music(load_config(self.root), 5.0, for_fit=True)


if __name__ == "__main__":
    unittest.main()
