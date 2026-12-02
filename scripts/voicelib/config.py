# scripts/voicelib/config.py
"""Reads narration.json and applies the usage rules."""
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from .common import VoiceError, read_json

ID = re.compile(r"[a-z0-9][a-z0-9-]*")
RESERVED = {"all", "con", "prn", "aux", "nul"} | {f"{n}{i}" for n in ("com", "lpt") for i in range(1, 10)}
WORDS_PER_SECOND = {"promo": 3.0, "tutorial": 2.5}
TAIL = {"promo": 0.3, "tutorial": 0.8}


@dataclass
class Line:
    id: str
    scene: str
    text: str
    spoken: str
    lead: float = 0.3
    file: Optional[str] = None
    words: list = field(default_factory=list)


@dataclass
class Config:
    root: Path
    kind: str
    use: str
    provider: str
    plan: Optional[str]
    source: Optional[str]
    voice: Optional[str]
    model: Optional[str]
    max_seconds: float
    min_scene_seconds: dict
    lines: list
    timeline: dict

    @property
    def is_eleven(self) -> bool:
        return self.provider == "elevenlabs" or (self.provider == "file" and self.source == "elevenlabs")


def is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _choice(data: dict, key: str, allowed: tuple) -> str:
    if data.get(key) not in allowed:
        raise VoiceError(f'narration.json: "{key}" must be one of: {", ".join(allowed)}')
    return data[key]


def _text(data: dict, key: str, where: str) -> str:
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise VoiceError(f'{where}: "{key}" must be non-empty text')
    return value.strip()


def _words(raw, where: str) -> list:
    if not isinstance(raw, list):
        raise VoiceError(f'{where}: "words" must be a list')
    out, last = [], 0.0
    for w in raw:
        ok = isinstance(w, dict) and isinstance(w.get("word"), str) and is_number(w.get("start")) and is_number(w.get("end"))
        if not ok or not last <= w["start"] <= w["end"]:
            raise VoiceError(f'{where}: every "words" entry needs a word, start and end, in time order')
        out.append({"word": w["word"], "start": float(w["start"]), "end": float(w["end"])})
        last = w["start"]
    return out


def _timeline(root: Path) -> dict:
    timeline = read_json(root / "timeline.json")
    if not is_number(timeline.get("bpm")) or timeline["bpm"] <= 0:
        raise VoiceError("timeline.json: bpm must be a number above 0")
    if timeline.get("music") not in ("generated", "custom", "none"):
        raise VoiceError("timeline.json: music must be generated, custom or none")
    scenes = timeline.get("scenes")
    if not isinstance(scenes, dict) or not scenes:
        raise VoiceError("timeline.json needs scenes")
    prev = 0
    for name, span in scenes.items():
        whole = isinstance(span, list) and len(span) == 2 and all(type(b) is int for b in span)
        if not whole or span[0] != prev or span[1] <= span[0]:
            raise VoiceError(f'timeline.json: scene "{name}" must be [start, end] in whole beats, starting at beat {prev}')
        prev = span[1]
    return timeline


def load_config(root: Path) -> Config:
    data, timeline = read_json(root / "narration.json"), _timeline(root)
    kind = _choice(data, "kind", ("promo", "tutorial"))
    use = _choice(data, "use", ("personal", "commercial"))
    provider = _choice(data, "provider", ("elevenlabs", "kokoro", "file"))
    source = _choice(data, "source", ("recording", "elevenlabs", "other")) if provider == "file" else None
    plan = None
    if provider == "elevenlabs" or source == "elevenlabs":
        plan = _choice(data, "plan", ("free", "paid"))
    voice = model = None
    if provider != "file":
        voice, model = _text(data, "voice", "narration.json"), _text(data, "model", "narration.json")

    order = list(timeline["scenes"])
    approved = data.get("approved")
    if not isinstance(approved, dict) or not is_number(approved.get("maxSeconds")) or approved["maxSeconds"] <= 0:
        raise VoiceError("narration.json: approved.maxSeconds must be a number above 0")
    mins = approved.get("minSceneSeconds")
    for scene in order:
        if not isinstance(mins, dict) or not is_number(mins.get(scene)) or mins[scene] <= 0:
            raise VoiceError(f'narration.json: approved.minSceneSeconds needs a number above 0 for scene "{scene}"')

    raw_lines = data.get("lines")
    if not isinstance(raw_lines, list) or not raw_lines:
        raise VoiceError("narration.json needs at least one line")
    lines, seen, last = [], set(), 0
    for n, raw in enumerate(raw_lines, 1):
        if not isinstance(raw, dict):
            raise VoiceError(f"narration.json: line {n} must be an object")
        id_ = raw.get("id")
        if not isinstance(id_, str) or not ID.fullmatch(id_) or id_ in RESERVED:
            raise VoiceError(f"narration.json: line {n} has an invalid id; use lowercase letters, numbers and hyphens, not a reserved name")
        where = f'line "{id_}"'
        if id_ in seen:
            raise VoiceError(f"{where} is used more than once; every id must be unique")
        seen.add(id_)
        scene = raw.get("scene")
        if scene not in order:
            raise VoiceError(f"{where}: scene {scene!r} isn't in timeline.json")
        if order.index(scene) < last:
            raise VoiceError(f"{where}: lines must be in the same order as the scenes")
        last = order.index(scene)
        lead = raw.get("lead", 0.3)
        if not is_number(lead) or lead < 0:
            raise VoiceError(f'{where}: "lead" must be 0 or more seconds')
        text = _text(raw, "text", where)
        spoken = _text(raw, "say", where) if "say" in raw else text
        line = Line(id_, scene, text, spoken, float(lead))
        if provider == "file":
            line.file = _text(raw, "file", where)
            line.words = _words(raw.get("words", []), where)
        lines.append(line)
    return Config(root, kind, use, provider, plan, source, voice, model, float(approved["maxSeconds"]),
                  {s: float(mins[s]) for s in order}, lines, timeline)


def check_usage(cfg: Config) -> None:
    if cfg.is_eleven and cfg.plan == "free" and cfg.use == "commercial":
        raise VoiceError(
            "ElevenLabs Free audio can't be used for anything commercial, even if you upgrade later. "
            "Use Kokoro once it's supported, new audio from a paid ElevenLabs plan, or your own recording."
        )


def free_notice(cfg: Config) -> str:
    if not (cfg.is_eleven and cfg.plan == "free"):
        return ""
    return ('ElevenLabs Free: personal, non-commercial use only. Include "elevenlabs.io" or "11.ai" in the published title. '
            "Replace this narration before any commercial use; upgrading doesn't cover it.")
