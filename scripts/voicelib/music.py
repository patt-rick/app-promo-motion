# scripts/voicelib/music.py
"""Checks that music.wav is long enough and, if it was generated, that it matches the current timeline."""
from . import audio
from .common import VoiceError, read_json, sha_file
from .config import Config
from .timing import CUES

# compose.py saves the same settings in music.json (tests/test_music.py checks that they match)
INPUTS = ("bpm", "style", "scenes", *CUES)


def check_music(cfg: Config, total: float, for_fit: bool = False) -> None:
    kind, path = cfg.timeline["music"], cfg.root / "public" / "audio" / "music.wav"
    if kind == "none" or (for_fit and kind == "generated"):  # generated music is made after fit
        return
    if not path.is_file():
        raise VoiceError("public/audio/music.wav is missing")
    seconds = audio.media_seconds(path)
    if seconds < total - 1e-3:
        raise VoiceError(f"music.wav ends before the video does ({seconds:.1f} s of {total:.1f} s). "
                         "Use a longer track, generated music or none")
    if kind == "generated":
        stamp_path = path.with_suffix(".json")
        stamp = read_json(stamp_path) if stamp_path.is_file() else {}
        if stamp.get("sha") != sha_file(path) or stamp.get("inputs") != {k: cfg.timeline.get(k) for k in INPUTS}:
            raise VoiceError("music.wav wasn't generated for this timeline; run compose.py again")
