# tests/helpers.py
"""Shared by every test: puts scripts/ on the path and builds throwaway projects."""
import copy
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "scripts"))

TIMELINE = {
    "bpm": 120,
    "music": "none",
    "style": "calm",
    "scenes": {"intro": [0, 8], "add": [8, 24], "end": [24, 32]},
}
NARRATION = {
    "kind": "tutorial",
    "use": "personal",
    "provider": "elevenlabs",
    "plan": "free",
    "voice": "voice123",
    "model": "eleven_v4",
    "approved": {"maxSeconds": 60, "minSceneSeconds": {"intro": 2, "add": 4, "end": 2}},
    "lines": [
        {"id": "intro", "scene": "intro", "text": "Let’s add a receipt."},
        {"id": "tap-add", "scene": "add", "text": "Tap Add."},
        {"id": "choose", "scene": "add", "text": "Choose a photo.", "lead": 1.2},
    ],
}


class ProjectCase(unittest.TestCase):
    """Each test gets its own project folder in self.root, and a separate skill folder in self.skill.

    Tests must never use the real skill folder, because its .env may hold a real key.
    """

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        skill = tempfile.TemporaryDirectory()
        self.addCleanup(skill.cleanup)
        self.skill = Path(skill.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "tokens.ts").write_text("export const FPS = 30;\n", encoding="utf-8")
        self.beats([])
        self.timeline = copy.deepcopy(TIMELINE)
        self.narration = copy.deepcopy(NARRATION)
        self.save()

    def scripts(self):
        """Copies only voice.py and voicelib, so the real command line runs with self.skill as its skill folder."""
        scripts = self.skill / "scripts"
        if not scripts.exists():
            shutil.copytree(REPO / "scripts" / "voicelib", scripts / "voicelib", ignore=shutil.ignore_patterns(".env*", "__pycache__"))
            shutil.copyfile(REPO / "scripts" / "voice.py", scripts / "voice.py")
        return scripts

    def beats(self, frames):
        text = f"export const BEAT_FRAMES: number[] = [{', '.join(map(str, frames))}];\n"
        (self.root / "src" / "beats.ts").write_text(text, encoding="utf-8")

    def save(self):
        for name, obj in (("timeline.json", self.timeline), ("narration.json", self.narration)):
            (self.root / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
