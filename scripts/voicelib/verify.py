# scripts/voicelib/verify.py
"""The last checks before rendering and mastering. Changes nothing. Doesn't need .voice/, but uses its records if it's there."""
from pathlib import Path

from . import audio, eleven
from .common import VoiceError, sha, sha_file
from .config import WORDS_PER_SECOND, Config, check_usage
from .make import load_made, source_bytes
from .music import check_music
from .store import FREE, Store
from .timing import load_grid, scene_need


def _words_ok(words: list, duration: float) -> bool:
    last = 0.0
    for w in words:
        if not last <= w["start"] <= w["end"] <= duration + 1e-3:
            return False
        last = w["start"]
    return True


def verify(cfg: Config, skill: Path) -> list:
    """Stops at the first problem. Returns warnings."""
    eleven.check_project(cfg.root, skill)  # first, before anything is read
    check_usage(cfg)
    store = Store(cfg.root)
    store.stop_if_correcting()
    lock, grid = load_made(cfg), load_grid(cfg)
    sources = store.known_sources(lock)
    for name, expected in lock["files"].items():
        if not (cfg.root / name).is_file() or sha_file(cfg.root / name) != expected:
            raise VoiceError(f"{name} is missing or has changed since voice.py make")
        if sources.get(expected) == FREE and (cfg.plan == "paid" or cfg.use == "commercial"):
            raise VoiceError(f"{name} is recorded as made on ElevenLabs Free, so it can't be used in a paid or commercial project. "
                             "Make new audio instead; never relabel this")
    for line in cfg.lines:
        digest = lock["selected"][line.id]["sha"]
        if cfg.provider == "file":
            data = source_bytes(cfg, line)
            if sha(data) != digest:
                raise VoiceError(f"{line.file} has changed since voice.py make")
            store.check_source(data, cfg.source, cfg.plan, sources)
        if cfg.is_eleven and cfg.plan == "paid" and sources.get(digest) == FREE:
            raise VoiceError(f'line "{line.id}": its audio is recorded as made on ElevenLabs Free, so it can\'t be used as paid audio. '
                             "Make new audio instead; never relabel this")
        # The lock needs its own record too, or the project would fail in a fresh clone without .voice/.
        if cfg.is_eleven and (digest not in lock["sources"] or sources[digest] != {"source": "elevenlabs", "plan": cfg.plan}):
            raise VoiceError(f'line "{line.id}" has no source record for the ElevenLabs {cfg.plan} plan. Keep .voice/ and run voice.py make')

    made = {l["id"]: l for l in lock["lines"]}
    durations, warnings = {}, []
    for line in cfg.lines:
        m = made[line.id]
        rate, _, samples = audio.wav_info(cfg.root / "public" / m["src"])
        if abs(samples / rate - m["duration"]) > 1e-3:
            raise VoiceError(f'line "{line.id}": the WAV length doesn\'t match voice.ts')
        if not _words_ok(m["words"], m["duration"]):
            raise VoiceError(f'line "{line.id}": word times are out of order or outside the audio')
        if not m["words"]:
            warnings.append(f'line "{line.id}" has no word times')
        pace, limit = len(line.spoken.split()) / m["duration"], WORDS_PER_SECOND[cfg.kind]
        if pace > limit + 0.05:
            warnings.append(f'line "{line.id}" is fast: {pace:.1f} words per second (aim for {limit:g} or less)')
        durations[line.id] = m["duration"]

    end = 0
    for scene, (a, b) in cfg.timeline["scenes"].items():
        have, need = grid.frame(b) - grid.frame(a), scene_need(cfg, scene, durations, grid.fps)
        if have < need:
            raise VoiceError(f'scene "{scene}" is {have / grid.fps:.2f} s but needs {need / grid.fps:.2f} s; run voice.py fit')
        end = b
    total = grid.frame(end) / grid.fps
    if total > cfg.max_seconds + 1e-6:
        raise VoiceError(f"the video is {total:.1f} s, over the approved maximum of {cfg.max_seconds:g} s")
    check_music(cfg, total)
    return warnings
