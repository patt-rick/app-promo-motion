# scripts/voicelib/timing.py
"""Frames, line positions and suggested scene lengths. Must match timeline.ts and narration-math.ts."""
import math
import re
from dataclasses import dataclass

from .common import VoiceError
from .config import TAIL, Config

CUES = ("groove_start", "groove_end", "crash_beats", "fill_beats", "open_hat_beats", "swell_beats", "kick_gap_beats")


def rnd(x: float) -> int:
    """Math.round for positive numbers. Python's round() turns 112.5 into 112."""
    return math.floor(x + 0.5)


@dataclass
class Grid:
    bpm: float
    beats: list
    music: str
    fps: int

    def frame(self, beat: int) -> int:
        if beat < len(self.beats):
            return self.beats[beat]
        if self.music == "custom":
            raise VoiceError(
                f"the custom track has only {len(self.beats)} detected beats, but beat {beat} is needed. Run beats.py again "
                "with more --seconds. If the track is too short, use a longer one, generated music or none."
            )
        return rnd(beat * 60 * self.fps / self.bpm)


def load_grid(cfg: Config) -> Grid:
    try:
        tokens = (cfg.root / "src" / "tokens.ts").read_text(encoding="utf-8")
        beats_ts = (cfg.root / "src" / "beats.ts").read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError as e:
        raise VoiceError(f"{e.filename} not found; run this from the video project's folder") from None
    fps = re.search(r"export const FPS\s*=\s*(\d+)", tokens)
    found = re.search(r"BEAT_FRAMES[^=]*=\s*\[([^\]]*)\]", beats_ts)
    if not fps or not found:
        raise VoiceError("can't find FPS in src/tokens.ts or BEAT_FRAMES in src/beats.ts")
    beats = [int(x) for x in found.group(1).split(",") if x.strip()]
    music = cfg.timeline["music"]
    if music != "custom" and beats:
        raise VoiceError(f"music is {music}, but src/beats.ts still has beats from a custom track; reset BEAT_FRAMES to []")
    return Grid(cfg.timeline["bpm"], beats, music, int(fps.group(1)))


def line_frames(lines, fps: int) -> list:
    """[(lead, duration)] in seconds -> [(start frame within the scene, frames)]."""
    out, t = [], 0.0
    for lead, duration in lines:
        t += lead
        out.append((rnd(t * fps), math.ceil(duration * fps - 1e-6)))
        t += duration
    return out


def scene_need(cfg: Config, scene: str, durations: dict, fps: int) -> int:
    """Frames the scene needs for its approved minimum, its lines and the final pause."""
    need = math.ceil(cfg.min_scene_seconds[scene] * fps - 1e-6)
    placed = line_frames([(l.lead, durations[l.id]) for l in cfg.lines if l.scene == scene], fps)
    if placed:
        tail = math.ceil(TAIL[cfg.kind] * fps - 1e-6)
        need = max(need, placed[-1][0] + placed[-1][1] + tail)
    return need


def fit(cfg: Config, durations: dict, grid: Grid):
    """Returns ({scene: [start, end]}, notes). Changes nothing."""
    names, notes = list(cfg.timeline["scenes"]), []
    if grid.music == "generated" and len(names) < 3:
        raise VoiceError("generated music needs at least 3 scenes")
    extra = {n: 0 for n in names}

    def lay_out() -> dict:
        scenes, start = {}, 0
        for name in names:
            need, end = scene_need(cfg, name, durations, grid.fps), start + 1
            while grid.frame(end) - grid.frame(start) < need:
                end += 1
            end += extra[name]
            grid.frame(end)  # stops here if a custom track doesn't reach this beat
            scenes[name] = [start, end]
            start = end
        return scenes

    scenes = lay_out()
    if grid.music == "generated":
        fixed_end = cfg.timeline.get("groove_end")

        def span() -> int:
            drop = cfg.timeline.get("groove_start") or scenes[names[1]][0]
            return (fixed_end or scenes[names[-1]][0]) - drop

        if span() % 4 or span() < 8:
            if fixed_end:
                notes.append(f"groove_end: the music's main section is {span()} beats long. It must be a multiple of 4 and at least 8; fix it by hand")
            else:
                while span() % 4 or span() < 8:
                    extra[names[-2]] += 1
                    scenes = lay_out()
                notes.append(f'added {extra[names[-2]]} beat(s) to "{names[-2]}" so the music has whole bars')
        for key in CUES:
            if cfg.timeline.get(key):
                notes.append(f"check {key} = {cfg.timeline[key]}: these beats don't move when scenes change")
    total = grid.frame(scenes[names[-1]][1]) / grid.fps
    if total > cfg.max_seconds + 1e-6:
        notes.append(f"{total:.1f} s is over the approved maximum of {cfg.max_seconds:g} s: shorten the script, don't speed up the voice")
    return scenes, notes
