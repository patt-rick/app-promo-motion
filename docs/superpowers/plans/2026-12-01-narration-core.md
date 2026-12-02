# Narration Core Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add one-narrator voice-over, using ElevenLabs or supplied audio files, to promos and app tutorials of any length.

**Architecture:** `scripts/voice.py` is a thin command line over small modules in `scripts/voicelib/`. `narration.json` holds the script. `make` writes processed WAVs, `src/voice.ts` and `voice.lock.json`; `timeline.json` is still the only source of scene timing. Remotion plays the lines and sets the music level, and `master` fixes the final loudness.

**Tech Stack:** Python 3.10+ (standard library, numpy, scipy), ffmpeg/ffprobe, Remotion 4.0.532, TypeScript, `unittest`, `node --test`.

**Spec:** `docs/superpowers/specs/2026-12-01-ai-narration-design.md`. Read it before starting any task.

---

## Scope

This plan covers everything in the spec **except Kokoro**. Kokoro gets its own plan after Gate B, because its code depends on how the real package behaves. Until then, `provider: "kokoro"` is valid in `narration.json`, but `make` stops with a clear message. Don't document Kokoro as supported.

The spec names one file, `scripts/voice.py`. This plan keeps that command but puts the code in `scripts/voicelib/`, so each part can be tested on its own.

## Rules for every task

- **Never open, print, copy or commit `.env`.** Only `voicelib/eleven.py` reads it, and only for the key. Tests use temporary folders and fake keys. They never call ElevenLabs.
- **Don't commit, push, or change `~/.claude/skills` without the user's approval.** Each task ends with a checkpoint. If the user has approved commits, commit only the files listed for that task, by name (never `git add -A` or `git add -f`), and end the message with `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- The user's voice ID must not appear in this public repo. Tests use `voice123`.
- Read and write all text as UTF-8, with `\n` line endings.
- The first comment in each code block that creates a file gives its path. It can stay in the file, except in `references/tutorial.md`, where it must be removed.
- Don't run these scripts with `python -I`. It hides numpy and scipy when they're installed for the user only.
- **Use Git Bash for every command not marked PowerShell.** Agent shells may go back to their starting folder between
  calls. Use absolute paths, or start each call with `cd`. Put quotes around the repo path, because it has a space.
- Run Python tests from the repo root: `python -m unittest discover -s tests -v`.

## Files

| File | Responsibility |
|---|---|
| `scripts/voice.py` | Command line: `check`, `make`, `fit`, `verify`, `master` |
| `scripts/voicelib/common.py` | Errors, UTF-8 JSON, atomic writes, hashes |
| `scripts/voicelib/config.py` | Read and validate `narration.json`; usage rules |
| `scripts/voicelib/timing.py` | Frame grid, line positions, `fit` |
| `scripts/voicelib/store.py` | Lock file, audio sources, numbered takes |
| `scripts/voicelib/eleven.py` | Find the key, call ElevenLabs, group characters into words |
| `scripts/voicelib/audio.py` | Decode, trim, measure, limit, write WAVs |
| `scripts/voicelib/make.py` | Plan and generate takes; write the outputs |
| `scripts/voicelib/music.py` | Check that the music is long enough and matches the timeline |
| `scripts/voicelib/verify.py` | Final checks |
| `scripts/voicelib/mastering.py` | Master the final MP4 |
| `scripts/compose.py` (existing) | Also records which timeline its music was made for |
| `assets/template/src/voice.ts` | Generated data; empty in the template |
| `assets/template/src/lib/narration-math.ts` | Line frames and music level, with no imports |
| `assets/template/src/lib/narration.ts` | Connects that maths to the project |
| `references/tutorial.md` | How to make a tutorial |
| `tests/` | `helpers.py`, `test_*.py`, `line_frames.json` (shared by Python and Node), `narration.test.mjs` |

---

> **Note:** Tasks 1–8 have been built, then fixed after two code reviews. For those tasks, the code and tests in this
> repo are the source of truth, not the code blocks below. The spec describes the new behaviour. Tasks 9–12 haven't
> been built.

### Task 0: Branch and starting checks

**Files:** none changed.

- [ ] **Step 1: Check that the key is safe and see what has changed**

Run: `git check-ignore -v .env && git ls-files .env && git status --short`
Expected: the first line shows the `.gitignore` rule. `git ls-files` prints nothing. Status shows ` M .gitignore` and `?? docs/`. If `.env` is tracked or not ignored, stop and tell the user.

- [ ] **Step 2: Create the branch**

Run: `git switch -c feat/narration`
Expected: `Switched to a new branch 'feat/narration'`. Uncommitted changes come with it.

- [ ] **Step 3: Save audio from a project without narration, for Task 10**

Remotion refuses WAV output while `remotion.config.ts` sets a CRF. For every WAV render in this plan, create
`audio.config.ts` in the **scratch project** with `export {};` as its only line. Then use
`--codec=wav --config=audio.config.ts --concurrency=2`. Use the same options before and after a change, and
check Remotion's own exit code. Don't pipe its output, because that can hide a failure.

Use a new folder with a short path outside the repo. This example uses `/c/work/narr-base`. If it already exists, choose another name instead of deleting it.

```bash
REPO="/path/to/app-promo-motion"  # your clone of this repo
bash "$REPO/scripts/new_project.sh" /c/work/narr-base
cd /c/work/narr-base && python "$REPO/scripts/compose.py" && echo 'export {};' > audio.config.ts
pnpm exec remotion render Promo out/before.wav --codec=wav --config=audio.config.ts --concurrency=2; echo "exit $?"
ffmpeg -v error -i out/before.wav -map 0:a -f md5 -
```
Expected: `exit 0`, then an `MD5=...` line. Write it down. The template's example scenes use captures that a new project doesn't have. If the render stops because one is missing, put a placeholder image or clip at that path **in the scratch project only**, then rerun. Keep this project unchanged until Task 10.

---

### Task 1: Settings and usage rules

**Files:**
- Create: `scripts/voicelib/__init__.py` (empty), `scripts/voicelib/common.py`, `scripts/voicelib/config.py`
- Test: `tests/helpers.py`, `tests/test_config.py`

- [ ] **Step 1: Write the shared test helper**

```python
# tests/helpers.py
"""Shared by every test: puts scripts/ on the path and builds throwaway projects."""
import copy
import json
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
    """Each test gets its own project folder in self.root."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "src").mkdir()
        (self.root / "src" / "tokens.ts").write_text("export const FPS = 30;\n", encoding="utf-8")
        self.beats([])
        self.timeline = copy.deepcopy(TIMELINE)
        self.narration = copy.deepcopy(NARRATION)
        self.save()

    def beats(self, frames):
        text = f"export const BEAT_FRAMES: number[] = [{', '.join(map(str, frames))}];\n"
        (self.root / "src" / "beats.ts").write_text(text, encoding="utf-8")

    def save(self):
        for name, obj in (("timeline.json", self.timeline), ("narration.json", self.narration)):
            (self.root / name).write_text(json.dumps(obj, ensure_ascii=False), encoding="utf-8")
```

- [ ] **Step 2: Write the failing tests**

```python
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
```

- [ ] **Step 3: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `No module named 'voicelib'`

- [ ] **Step 4: Write the code**

```python
# scripts/voicelib/common.py
"""Small helpers. All text is UTF-8, and important files are replaced in one step."""
import hashlib
import json
import os
import tempfile
from pathlib import Path


class VoiceError(Exception):
    """A problem to show the user without a traceback."""


def read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        raise VoiceError(f"{path.name} not found; run this from the video project's folder") from None
    except ValueError as e:
        raise VoiceError(f"{path.name} can't be read: {e}") from None
    if not isinstance(data, dict):
        raise VoiceError(f"{path.name} must contain a JSON object")
    return data


def write_atomic(path: Path, data: bytes) -> None:
    if path.is_file() and path.read_bytes() == data:
        return  # unchanged, so its date still shows when it really changed
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


def write_json(path: Path, obj) -> None:
    write_atomic(path, (json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8"))


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_json(obj) -> str:
    return sha(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8"))


def sha_file(path: Path) -> str:
    try:
        return sha(path.read_bytes())
    except OSError:
        raise VoiceError(f"can't read {path}") from None
```

```python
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
```

- [ ] **Step 5: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 6: Checkpoint**

Files: `scripts/voicelib/__init__.py`, `scripts/voicelib/common.py`, `scripts/voicelib/config.py`, `tests/helpers.py`, `tests/test_config.py`.
Commit message, if approved: `feat(narration): read narration.json and apply usage rules`

---

### Task 2: Timing and `fit`

**Files:**
- Create: `scripts/voicelib/timing.py`
- Test: `tests/line_frames.json`, `tests/test_timing.py`

`line_frames.json` is also used by the Node tests in Task 9, so Python and TypeScript must give the same results.

- [ ] **Step 1: Write the shared test cases**

Each line is `[lead, duration]`, and each expected result is `[start frame, frames]`.

```json
[
  { "name": "one line", "fps": 30, "lines": [[0.3, 2.0]], "expect": [[9, 60]] },
  { "name": "half frames round up", "fps": 30, "lines": [[0.05, 1.0], [0.0, 1.01]], "expect": [[2, 30], [32, 31]] },
  { "name": "rounding doesn't build up", "fps": 30,
    "lines": [[0.32, 1.0], [0.32, 1.0], [0.32, 1.0], [0.32, 1.0]],
    "expect": [[10, 30], [49, 30], [89, 30], [128, 30]] }
]
```

- [ ] **Step 2: Write the failing tests**

```python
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
```

- [ ] **Step 3: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `No module named 'voicelib.timing'`

- [ ] **Step 4: Write the code**

```python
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
        beats_ts = (cfg.root / "src" / "beats.ts").read_text(encoding="utf-8")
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
```

- [ ] **Step 5: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 6: Checkpoint**

Files: `scripts/voicelib/timing.py`, `tests/line_frames.json`, `tests/test_timing.py`.
Commit message, if approved: `feat(narration): fit scene lengths to spoken lines`

---

### Task 3: Takes and audio sources

**Files:**
- Create: `scripts/voicelib/store.py`
- Test: `tests/test_store.py`

Takes are saved in `.voice/takes/<id>/<key>/<n>/`. New audio is saved as `raw.<ext>` with `pending.json`, **before** its
source is recorded. `meta.json` is written last, and only then can the take be used. If something fails in between,
`recover()` finishes the take on the next run, so audio that used credits isn't lost. `preflight()` runs before any
request and checks that the lock file and `.voice/` work. The key doesn't include the plan. Each take records its own
plan, and `takes()` only returns takes made on the current one.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_store.py
import shutil
import unittest
from unittest import mock

from helpers import ProjectCase
from voicelib import store as store_mod
from voicelib.common import VoiceError, read_json, sha
from voicelib.store import Store


class StoreTests(ProjectCase):
    def test_takes_are_numbered_and_never_overwritten(self):
        s = Store(self.root)
        self.assertEqual(s.add_take("intro", "k1", b"one", "mp3", {"words": []}, "elevenlabs", "free"), 1)
        self.assertEqual(s.add_take("intro", "k1", b"two", "mp3", {"words": []}, "elevenlabs", "free"), 2)
        self.assertEqual(s.takes("intro", "k1", "free"), [1, 2])
        self.assertEqual(s.take("intro", "k1", 1, "free")[0].read_bytes(), b"one")
        self.assertEqual(s.takes("intro", "other", "free"), [])
        self.assertEqual(s.takes("intro", "k1", "paid"), [])

    def test_the_source_is_recorded_even_if_saving_the_take_fails(self):
        real = store_mod.write_json

        def fail_on_meta(path, obj):
            if path.name == "meta.json":
                raise OSError("disk full")
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fail_on_meta), self.assertRaises(OSError):
            Store(self.root).add_take("intro", "k1", b"free audio", "mp3", {}, "elevenlabs", "free")
        self.assertEqual(Store(self.root).takes("intro", "k1", "free"), [])
        with self.assertRaisesRegex(VoiceError, "free"):
            Store(self.root).record_source(b"free audio", "elevenlabs", "paid")

    def test_free_audio_cannot_be_relabelled(self):
        Store(self.root).record_source(b"a", "elevenlabs", "free")
        for source, plan in (("elevenlabs", "paid"), ("recording", None), ("other", None)):
            with self.subTest(source=source), self.assertRaises(VoiceError):
                Store(self.root).record_source(b"a", source, plan)
        Store(self.root).record_source(b"a", "elevenlabs", "free")  # unchanged is fine

    def test_labels_can_be_corrected_to_a_stricter_one(self):
        s = Store(self.root)
        s.record_source(b"a", "recording", None)
        s.record_source(b"a", "elevenlabs", "paid")
        s.record_source(b"a", "elevenlabs", "free")
        with self.assertRaises(VoiceError):
            s.record_source(b"a", "elevenlabs", "paid")

    def test_source_records_survive_a_deleted_cache(self):
        Store(self.root).add_take("intro", "k1", b"a", "mp3", {}, "elevenlabs", "free")
        shutil.rmtree(self.root / ".voice")
        with self.assertRaises(VoiceError):
            Store(self.root).record_source(b"a", "elevenlabs", "paid")

    def test_finish_keeps_the_source_records(self):
        s = Store(self.root)
        s.record_source(b"a", "elevenlabs", "free")
        s.finish({"inputs": "x", "selected": {}, "files": {}})
        lock = read_json(self.root / "voice.lock.json")
        self.assertEqual(lock["inputs"], "x")
        self.assertEqual(len(lock["sources"]), 1)

    def test_an_interrupted_take_is_finished_later(self):
        real = store_mod.write_json

        def fail_on_lock(path, obj):
            if path.name == "voice.lock.json":
                raise PermissionError(13, "in use", str(path))
            real(path, obj)

        with mock.patch.object(store_mod, "write_json", fail_on_lock), self.assertRaises(PermissionError):
            Store(self.root).add_take("intro", "k1", b"paid for", "mp3", {"alignment": 1}, "elevenlabs", "free")
        s = Store(self.root)
        self.assertEqual(s.takes("intro", "k1", "free"), [])
        s.preflight()
        raw, meta = s.take("intro", "k1", 1, "free")
        self.assertEqual((raw.read_bytes(), meta["alignment"]), (b"paid for", 1))
        self.assertEqual(s.lock()["sources"][sha(b"paid for")]["plan"], "free")

    def test_preflight_refuses_a_damaged_lock(self):
        for text in ("<<<<<<< HEAD", "{}", '{"sources": []}'):
            with self.subTest(text=text):
                (self.root / "voice.lock.json").write_text(text, encoding="utf-8")
                with self.assertRaises(VoiceError):
                    Store(self.root).preflight()
                self.assertEqual((self.root / "voice.lock.json").read_text(encoding="utf-8"), text)

    def test_correct_to_free_covers_saved_takes_and_old_records(self):
        s = Store(self.root)
        s.add_take("intro", "k1", b"a", "mp3", {}, "elevenlabs", "paid")
        s.record_source(b"deleted from the cache", "elevenlabs", "paid")
        self.assertEqual(s.correct_to_free(), 1)
        self.assertEqual((s.takes("intro", "k1", "paid"), s.takes("intro", "k1", "free")), ([], [1]))
        self.assertEqual({e["plan"] for e in s.lock()["sources"].values()}, {"free"})


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `cannot import name 'store' from 'voicelib'`

- [ ] **Step 3: Write the code**

```python
# scripts/voicelib/store.py
"""Numbered takes in .voice/ (git-ignored), and the tracked voice.lock.json.

Each take is .voice/takes/<id>/<key>/<n>/ with raw.<ext> and meta.json. New audio is saved with pending.json first. It
becomes usable when meta.json is written, after its source is recorded. If that fails, recover() finishes it later.
"""
from pathlib import Path
from typing import Optional

from .common import VoiceError, read_json, sha, write_atomic, write_json

FREE = {"source": "elevenlabs", "plan": "free"}
PAID = {"source": "elevenlabs", "plan": "paid"}


class Store:
    def __init__(self, root: Path):
        self.lock_path = root / "voice.lock.json"
        self.dir = root / ".voice" / "takes"

    # --- voice.lock.json
    def lock(self) -> dict:
        lock = read_json(self.lock_path) if self.lock_path.exists() else {"version": 1, "sources": {}}
        if not isinstance(lock.get("sources"), dict):
            raise VoiceError("voice.lock.json is damaged: its source records are missing. Restore it from Git; don't delete it")
        return lock

    def _add(self, sources: dict, digest: str, source: str, plan: Optional[str]) -> None:
        """ElevenLabs audio can only be corrected to a stricter label."""
        entry, known = {"source": source, "plan": plan}, sources.get(digest)
        if known is None or entry == FREE:
            if source == "elevenlabs":  # other sources have no limits to remember, so a wrong label can still be fixed
                sources[digest] = entry
        elif known != entry:
            was = " ".join(x for x in (known["source"], known["plan"]) if x)
            now = " ".join(x for x in (source, plan) if x)
            raise VoiceError(f"this audio is already recorded as {was}, so it can't be changed to {now}. Make new audio instead")

    def check_source(self, data: bytes, source: str, plan: Optional[str]) -> None:
        self._add(self.lock()["sources"], sha(data), source, plan)

    def record_hashes(self, digests, source: str, plan: Optional[str]) -> None:
        lock = self.lock()
        for digest in digests:
            self._add(lock["sources"], digest, source, plan)
        write_json(self.lock_path, lock)

    def record_source(self, data: bytes, source: str, plan: Optional[str]) -> None:
        self.record_hashes([sha(data)], source, plan)

    def finish(self, result: dict) -> None:
        """Replaces everything in the lock except the source records."""
        write_json(self.lock_path, {"version": 1, "sources": self.lock()["sources"], **result})

    # --- before anything costs credits
    def preflight(self) -> None:
        """Proves the lock and .voice/ can be read and written, then finishes any interrupted takes."""
        lock = self.lock()
        probe = self.lock_path.with_name("voice.lock.json.check")
        write_json(probe, lock)
        probe.replace(self.lock_path)
        probe = self.dir / "write-check"
        write_atomic(probe, b"ok")
        probe.unlink()
        self.recover()

    def recover(self) -> None:
        for path in sorted(self.dir.glob("*/*/*/pending.json")):
            self._finish_take(path.parent)

    def _finish_take(self, folder: Path) -> None:
        meta = read_json(folder / "pending.json")
        raw = folder / f"raw.{meta['ext']}"
        if not raw.is_file() or sha(raw.read_bytes()) != meta["sha"]:
            raise VoiceError(f"{raw} is incomplete, so it may have used credits without saving the audio. Check it, then move {folder} out of the project")
        self.record_hashes([meta["sha"]], meta["source"], meta["plan"])
        write_json(folder / "meta.json", meta)
        (folder / "pending.json").unlink()

    # --- takes
    def takes(self, id_: str, key: str, plan: Optional[str]) -> list:
        """Takes made on this plan, in order. Paid projects never see Free takes, and the other way round."""
        metas = (self.dir / id_ / key).glob("*/meta.json")
        return sorted(int(m.parent.name) for m in metas if m.parent.name.isdigit() and read_json(m)["plan"] == plan)

    def add_take(self, id_: str, key: str, data: bytes, ext: str, meta: dict, source: str, plan: Optional[str]) -> int:
        folder = self.dir / id_ / key
        n = max((int(p.name) for p in folder.glob("*") if p.name.isdigit()), default=0) + 1
        meta = {**meta, "ext": ext, "sha": sha(data), "source": source, "plan": plan}
        write_json(folder / str(n) / "pending.json", meta)
        write_atomic(folder / str(n) / f"raw.{ext}", data)
        self._finish_take(folder / str(n))
        return n

    def take(self, id_: str, key: str, n: int, plan: Optional[str]):
        """Returns (audio path, meta)."""
        saved = self.takes(id_, key, plan)
        if n not in saved:
            raise VoiceError(f'take {n} of "{id_}" isn\'t saved for the current text, voice and plan; saved: {saved or "none"}')
        folder = self.dir / id_ / key / str(n)
        meta = read_json(folder / "meta.json")
        raw = folder / f"raw.{meta['ext']}"
        if not raw.exists() or sha(raw.read_bytes()) != meta["sha"]:
            raise VoiceError(f"{raw} is missing or has changed, so it wasn't used")
        return raw, meta

    def restore_source(self, meta: dict) -> None:
        """Puts back a lost source record using what was saved with the take, never the current settings."""
        self.record_hashes([meta["sha"]], meta["source"], meta["plan"])

    def select(self, id_: str, key: str, n: int) -> None:
        write_json(self.dir / id_ / key / "selected.json", {"take": n})

    def selected(self, id_: str, key: str, plan: Optional[str]) -> Optional[int]:
        path = self.dir / id_ / key / "selected.json"
        n = read_json(path).get("take") if path.exists() else None
        return n if n in self.takes(id_, key, plan) else None

    def correct_to_free(self) -> int:
        """Marks all ElevenLabs audio in this project as made on Free. Sends nothing, and can't be undone."""
        metas = [(p, read_json(p)) for p in sorted(self.dir.glob("*/*/*/meta.json"))]
        wrong = [(p, m) for p, m in metas if {"source": m["source"], "plan": m["plan"]} == PAID]
        paid = {d for d, entry in self.lock()["sources"].items() if entry == PAID} | {m["sha"] for _, m in wrong}
        self.record_hashes(sorted(paid), "elevenlabs", "free")
        for path, meta in wrong:
            write_json(path, {**meta, "plan": "free"})
        return len(wrong)
```

- [ ] **Step 4: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 5: Checkpoint**

Files: `scripts/voicelib/store.py`, `tests/test_store.py`.
Commit message, if approved: `feat(narration): save takes and record audio sources`

---

### Task 4: The API key and ElevenLabs

**Files:**
- Create: `scripts/voicelib/eleven.py`
- Test: `tests/test_eleven.py`

The tests use a local web server and a fake key. Only tests change `BASE`. Each key test makes its own Git repo, because
the temporary folder may be inside another one. For example, the user's home folder can be a Git repo.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_eleven.py
import base64
import json
import os
import subprocess
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest import mock

from helpers import ProjectCase
from voicelib import eleven
from voicelib.common import VoiceError

KEY = "sk_fake_key_for_tests"


def reply(text="Tap Add."):
    n = len(text)
    return {
        "audio_base64": base64.b64encode(b"mp3 data").decode(),
        "alignment": {
            "characters": list(text),
            "character_start_times_seconds": [i * 0.1 for i in range(n)],
            "character_end_times_seconds": [(i + 1) * 0.1 for i in range(n)],
        },
    }


class KeyTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.skill = self.root / "skill"
        self.skill.mkdir()
        patch = mock.patch.dict(os.environ)
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("ELEVENLABS_API_KEY", None)
        # Its own repo, like a real project, so a Git repo in a parent folder can't change the result.
        self.git("init", "-q")
        (self.root / ".gitignore").write_text(".env\n", encoding="utf-8")

    def git(self, *args):
        subprocess.run(["git", "-C", str(self.root), *args], check=True, capture_output=True)

    def env(self, folder, text):
        (folder / ".env").write_bytes(text.encode("utf-8"))

    def test_order_and_blank_values(self):
        self.env(self.skill, f"ELEVENLABS_API_KEY={KEY}1\n")
        self.assertEqual(eleven.find_key(self.root, self.skill), (KEY + "1", "the skill's .env"))
        self.env(self.root, f"ELEVENLABS_API_KEY={KEY}2\n")
        self.assertEqual(eleven.find_key(self.root, self.skill)[0], KEY + "2")
        os.environ["ELEVENLABS_API_KEY"] = "  "
        self.assertEqual(eleven.find_key(self.root, self.skill)[0], KEY + "2")
        os.environ["ELEVENLABS_API_KEY"] = KEY + "3"
        self.assertEqual(eleven.find_key(self.root, self.skill), (KEY + "3", "the environment"))

    def test_formats_and_never_runs_the_file(self):
        for text in (f'# note\r\nOTHER=$(touch hacked)\r\n ELEVENLABS_API_KEY = "{KEY}" \r\n',
                     f"\ufeffELEVENLABS_API_KEY='{KEY}'"):
            with self.subTest(text=text):
                self.env(self.root, text)
                self.assertEqual(eleven.find_key(self.root, self.skill)[0], KEY)
        self.assertFalse((self.root / "hacked").exists())
        self.assertNotIn("OTHER", os.environ)

    def test_missing_and_malformed_keys_are_not_shown(self):
        with self.assertRaisesRegex(VoiceError, "ELEVENLABS_API_KEY"):
            eleven.find_key(self.root, self.skill)
        self.env(self.root, "ELEVENLABS_API_KEY=secret part two\n")
        with self.assertRaises(VoiceError) as e:
            eleven.find_key(self.root, self.skill)
        self.assertNotIn("secret", str(e.exception))

    def test_utf16_env_gives_a_clear_message(self):
        (self.root / ".env").write_bytes(f"ELEVENLABS_API_KEY={KEY}".encode("utf-16"))
        with self.assertRaisesRegex(VoiceError, "UTF-8") as e:
            eleven.find_key(self.root, self.skill)
        self.assertNotIn(KEY, str(e.exception))

    def test_git_must_ignore_the_file_and_not_track_it(self):
        (self.root / ".gitignore").unlink()
        self.env(self.root, f"ELEVENLABS_API_KEY={KEY}\n")
        with self.assertRaisesRegex(VoiceError, "ignore"):
            eleven.find_key(self.root, self.skill)
        (self.root / ".gitignore").write_text(".env\n", encoding="utf-8")
        self.assertEqual(eleven.find_key(self.root, self.skill)[0], KEY)
        self.git("add", "-f", ".env")
        with self.assertRaisesRegex(VoiceError, "track"):
            eleven.find_key(self.root, self.skill)


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.requests, self.replies = [], []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                test.requests.append((self.path, dict(self.headers), json.loads(body)))
                status, payload = test.replies.pop(0)
                if status == "slow":
                    time.sleep(1.0)
                    return
                data = json.dumps(payload).encode()
                self.send_response(status)
                if status == 302:
                    self.send_header("Location", "/stolen")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.waits = []
        for target, value in ((("BASE"), f"http://127.0.0.1:{server.server_port}"), ("sleep", self.waits.append)):
            patch = mock.patch.object(eleven, target, value)
            patch.start()
            self.addCleanup(patch.stop)

    def call(self, model="eleven_v4", **kw):
        return eleven.synthesize(KEY, "voice123", model, "Tap Add.", "before", "after", **kw)

    def test_request(self):
        self.replies = [(200, reply())]
        audio, alignment = self.call()
        self.assertEqual(audio, b"mp3 data")
        self.assertEqual("".join(alignment["characters"]), "Tap Add.")
        path, headers, body = self.requests[0]
        self.assertEqual(path, "/v1/text-to-speech/voice123/with-timestamps?output_format=mp3_44100_128")
        self.assertEqual({k.lower(): v for k, v in headers.items()}["xi-api-key"], KEY)
        self.assertEqual(body, {"text": "Tap Add.", "model_id": "eleven_v4"})

    def test_only_v2_gets_the_surrounding_text(self):
        self.replies = [(200, reply())]
        self.call("eleven_multilingual_v2")
        body = self.requests[0][2]
        self.assertEqual((body["previous_text"], body["next_text"]), ("before", "after"))

    def test_both_error_formats_hide_the_key(self):
        for status, detail in ((402, {"code": "insufficient_credits", "message": f"no credits for {KEY}"}),
                               (422, [{"loc": ["body"], "msg": f"bad {KEY}", "type": "x"}]),
                               (500, f"broken {KEY}")):
            with self.subTest(status=status):
                self.replies = [(status, {"detail": detail})]
                with self.assertRaises(VoiceError) as e:
                    self.call()
                self.assertIn(str(status), str(e.exception))
                self.assertNotIn(KEY, str(e.exception))
        self.assertEqual(len(self.requests), 3)

    def test_the_key_is_hidden_before_long_messages_are_cut(self):
        for size in range(270, 300, 5):
            for detail in ({"code": "x", "message": "a" * size + KEY}, {"code": "c" * (size - 200) + KEY, "message": ""}):
                self.replies = [(400, {"detail": detail})]
                with self.assertRaises(VoiceError) as e:
                    self.call()
                self.assertNotIn(KEY[:6], str(e.exception))

    def test_429_is_retried_three_times(self):
        self.replies = [(429, {"detail": {"code": "system_busy"}})] * 3 + [(200, reply())]
        self.call()
        self.assertEqual(self.waits, [2, 4, 8])
        self.replies = [(429, {"detail": {"code": "system_busy"}})] * 4
        with self.assertRaisesRegex(VoiceError, "system_busy"):
            self.call()
        self.assertEqual(len(self.requests), 8)

    def test_timeout_is_not_retried(self):
        self.replies = [("slow", None)]
        with self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.call(timeout=0.3)
        self.assertEqual(len(self.requests), 1)

    def test_redirects_are_refused(self):
        self.replies = [(302, {})]
        with self.assertRaisesRegex(VoiceError, "302"):
            self.call()
        self.assertEqual(len(self.requests), 1)

    def test_bad_success_reply(self):
        self.replies = [(200, {"audio_base64": ""})]
        with self.assertRaisesRegex(VoiceError, "may have used credits"):
            self.call()


class WordTests(unittest.TestCase):
    def words(self, text="Tap Add.", duration=0.8, **changes):
        return eleven.group_words({**reply(text)["alignment"], **changes}, text, duration)

    def test_groups_words_and_keeps_punctuation(self):
        words, warning = self.words()
        self.assertEqual([w["word"] for w in words], ["Tap", "Add."])
        self.assertAlmostEqual(words[1]["start"], 0.4)
        self.assertEqual(warning, "")

    def test_missing_or_different_text_gives_no_words(self):
        for alignment in (None, {}, {**reply()["alignment"], "characters": list("Tap Bad.")},
                          {**reply()["alignment"], "character_end_times_seconds": [0.1]},
                          {**reply()["alignment"], "character_start_times_seconds": [None] * 8}):
            words, warning = eleven.group_words(alignment, "Tap Add.", 0.8)
            self.assertEqual(words, [])
            self.assertTrue(warning)

    def test_small_overrun_is_clamped_and_a_bigger_one_is_refused(self):
        for duration, kept in ((0.76, True), (0.70, True), (0.69, False)):
            with self.subTest(duration=duration):
                words, warning = self.words(duration=duration)
                self.assertEqual(bool(words), kept)
                if kept:
                    self.assertAlmostEqual(words[-1]["end"], duration)

    def test_word_starting_after_the_audio_is_refused(self):
        starts = [0, 0.1, 0.2, 0.3, 0.75, 0.75, 0.75, 0.75]
        ends = [0.1, 0.2, 0.3, 0.75, 0.78, 0.78, 0.78, 0.78]
        words, _ = self.words(duration=0.72, character_start_times_seconds=starts, character_end_times_seconds=ends)
        self.assertEqual(words, [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `cannot import name 'eleven' from 'voicelib'`

- [ ] **Step 3: Write the code**

```python
# scripts/voicelib/eleven.py
"""Finds the API key and makes speech with ElevenLabs. The key is never printed or saved."""
import base64
import http.client
import json
import os
import re
import subprocess
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from time import sleep
from typing import Optional

from .common import VoiceError
from .config import is_number

BASE = "https://api.elevenlabs.io"
FORMAT = "mp3_44100_128"
REQUEST_VERSION = 1  # change only when the request changes: a new number makes every line cost credits again
NAME = "ELEVENLABS_API_KEY"
OVERRUN = 0.1
HINTS = {
    "missing_api_key": "check the key in .env",
    "invalid_api_key": "check the key in .env, or create a new one",
    "insufficient_credits": "the account or key may be out of credits",
    "voice_access_denied": "this plan or key may not be allowed to use this voice",
    "subscription_required": "this may need a paid plan",
    "voice_not_found": "check the voice ID",
    "insufficient_permissions": "the key needs Text to Speech access",
}


def _git(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(folder), *args], capture_output=True, text=True)


def _check_git(folder: Path) -> None:
    try:
        inside = _git(folder, "rev-parse", "--is-inside-work-tree").stdout.strip() == "true"
    except FileNotFoundError:
        if any((p / ".git").exists() for p in (folder, *folder.parents)):
            raise VoiceError("Git isn't available, so there's no way to check that it ignores .env") from None
        return
    if not inside:
        if any((p / ".git").exists() for p in (folder, *folder.parents)):
            raise VoiceError(f"couldn't check whether Git ignores {folder / '.env'}")
        return
    if _git(folder, "ls-files", "--", ".env").stdout.strip():
        raise VoiceError(f"Git tracks {folder / '.env'}; remove it from Git and replace the key")
    if _git(folder, "check-ignore", "-q", ".env").returncode != 0:
        raise VoiceError(f"Git doesn't ignore {folder / '.env'}; add .env to .gitignore first")


def _clean(value: str) -> str:
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        value = value[1:-1].strip()
    if value and not re.fullmatch(r"[\x21-\x7e]+", value):
        raise VoiceError(f"{NAME} contains spaces or unusual characters; copy the key again")
    return value


def find_key(root: Path, skill: Path):
    """Returns (key, where it was found)."""
    key = _clean(os.environ.get(NAME, ""))
    if key:
        return key, "the environment"
    for folder, where in ((root, "the project's .env"), (skill, "the skill's .env")):
        path = folder / ".env"
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            raise VoiceError(f"{where} must be saved as UTF-8") from None
        except OSError:
            raise VoiceError(f"{where} can't be read") from None
        for line in text.splitlines():
            m = re.match(rf"\s*{NAME}\s*=(.*)$", line)
            key = _clean(m.group(1)) if m else ""
            if key:
                _check_git(folder)
                return key, where
    raise VoiceError(f"{NAME} isn't set; add it to .env in an editor, never in chat")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _describe(status: int, raw: bytes, key: str) -> str:
    code, message = "", ""
    try:
        body = json.loads(raw)
        detail = body.get("detail", "") if isinstance(body, dict) else ""
    except ValueError:
        detail = ""
    if isinstance(detail, dict):
        code, message = str(detail.get("code") or ""), str(detail.get("message") or "")
    elif isinstance(detail, list):
        message = "; ".join(str(d.get("msg")) for d in detail if isinstance(d, dict))
    else:
        message = str(detail)
    code, message = (x.replace(key, "[key hidden]") for x in (code, message))  # before cutting, or part of it could show
    parts = [f"ElevenLabs returned HTTP {status}", code[:100], message[:300], HINTS.get(code, "")]
    return ": ".join(p for p in parts if p)


def synthesize(key: str, voice: str, model: str, text: str, previous: str, following: str, timeout: float = 120):
    """Returns (mp3 bytes, alignment or None). Retries only a 429."""
    body = {"text": text, "model_id": model}
    if model == "eleven_multilingual_v2":
        if previous:
            body["previous_text"] = previous
        if following:
            body["next_text"] = following
    url = f"{BASE}/v1/text-to-speech/{urllib.parse.quote(voice, safe='')}/with-timestamps?output_format={FORMAT}"
    headers = {"xi-api-key": key, "Content-Type": "application/json", "User-Agent": "python-client/1.0"}
    opener = urllib.request.build_opener(_NoRedirect)
    for wait in (2, 4, 8, None):
        req = urllib.request.Request(url, json.dumps(body).encode("utf-8"), headers, method="POST")
        problem = ""
        try:
            with opener.open(req, timeout=timeout) as res:
                data = json.loads(res.read())
                audio = base64.b64decode(data["audio_base64"], validate=True)
                if not audio:
                    raise ValueError("no audio")
                return audio, data.get("alignment")
        except urllib.error.HTTPError as e:
            with e:
                if e.code == 429 and wait is not None:
                    e.read()
                else:
                    problem = _describe(e.code, e.read(), key)
        except (OSError, http.client.HTTPException) as e:
            problem = f"the connection failed ({type(e).__name__}). It may have used credits, so it wasn't retried. Ask before trying again"
        except (ValueError, KeyError, TypeError):
            problem = "ElevenLabs sent a reply that couldn't be used. It may have used credits, so it wasn't retried. Ask before trying again"
        if problem:
            raise VoiceError(problem.replace(key, "[key hidden]"))
        sleep(wait)


def group_words(alignment: Optional[dict], text: str, duration: float):
    """Groups character times into words. Returns (words, warning); never guesses a time."""
    try:
        chars = alignment["characters"]
        starts = alignment["character_start_times_seconds"]
        ends = alignment["character_end_times_seconds"]
        ok = "".join(chars) == text and len(chars) == len(starts) == len(ends) and all(map(is_number, starts + ends))
    except (KeyError, TypeError):
        ok = False
    if not ok:
        return [], "no word times: they're missing or don't match the script"
    words, current = [], None
    for c, a, b in zip(chars, starts, ends):
        if c.isspace():
            current = None
        elif current is None:
            current = {"word": c, "start": float(a), "end": float(b)}
            words.append(current)
        else:
            current["word"] += c
            current["end"] = float(b)
    last = 0.0
    for w in words:
        if not last <= w["start"] <= w["end"] or w["start"] >= duration or w["end"] > duration + OVERRUN + 1e-6:
            return [], "no word times: some are out of order or outside the audio"
        w["end"] = min(w["end"], duration)
        last = w["start"]
    return words, ""
```

- [ ] **Step 4: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 5: Checkpoint**

Files: `scripts/voicelib/eleven.py`, `tests/test_eleven.py`. Before any commit, run `git diff --cached --name-only` and check that `.env` isn't listed.
Commit message, if approved: `feat(narration): make speech with ElevenLabs`

---

### Task 5: Audio processing

**Files:**
- Create: `scripts/voicelib/audio.py`
- Test: `tests/test_audio.py`

The limiter gave the Gate A v4 sample −14.1 LUFS with a −1.7 dB peak, and kept its length the same. Its −1.7 dB ceiling leaves 0.2 dB of room below the spec's −1.5 dB limit.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_audio.py
import subprocess
import unittest
from unittest import mock

import numpy as np

from helpers import ProjectCase
from voicelib import audio
from voicelib.common import VoiceError

SR = audio.SR


def speechlike(seconds, level=0.2, seed=1):
    """Noise bursts with brief spikes, so its peaks are far above its average level, as in speech."""
    rng = np.random.default_rng(seed)
    n = int(seconds * SR)
    t = np.arange(n) / SR
    x = rng.standard_normal(n) * 0.25 * (0.3 + 0.7 * np.abs(np.sin(2 * np.pi * 2 * t)))
    x[:: SR // 3] += 3.0
    return level * x / np.abs(x).max()


class AudioTests(ProjectCase):
    def test_trim_keeps_50_ms_and_reports_the_shift(self):
        x = np.concatenate([np.zeros(SR), speechlike(1.0), np.zeros(SR // 2)])
        y, shift = audio.trim(x)
        self.assertAlmostEqual(shift, 0.95, delta=0.02)
        self.assertAlmostEqual(len(y) / SR, 1.1, delta=0.04)

    def test_trim_does_not_add_silence(self):
        y, shift = audio.trim(speechlike(1.0))
        self.assertEqual(shift, 0.0)
        self.assertLessEqual(len(y), SR)

    def test_silence_is_refused(self):
        with self.assertRaisesRegex(VoiceError, "silent"):
            audio.trim(np.zeros(SR))

    def test_words_move_with_the_trim(self):
        words = [{"word": "a", "start": 1.0, "end": 1.4}, {"word": "b", "start": 1.5, "end": 2.3}]
        moved, warning = audio.shift_words(words, 0.95, 1.3)
        self.assertEqual(warning, "")
        self.assertAlmostEqual(moved[0]["start"], 0.05)
        self.assertAlmostEqual(moved[1]["end"], 1.3)
        self.assertEqual(words[0]["start"], 1.0)

    def test_words_trimmed_away_give_no_times(self):
        words, warning = audio.shift_words([{"word": "a", "start": 2.5, "end": 2.6}], 0.0, 2.0)
        self.assertEqual(words, [])
        self.assertTrue(warning)

    def test_one_gain_keeps_the_difference_between_lines(self):
        loud, quiet = speechlike(2.0, 0.2), speechlike(2.0, 0.1)
        (a, b), lufs = audio.level([loud, quiet])
        self.assertEqual((len(a), len(b)), (len(loud), len(quiet)))
        rms = lambda x: np.sqrt(np.mean(x**2))
        self.assertGreater(20 * np.log10(rms(a) / rms(b)), 3)
        self.assertGreaterEqual(lufs, -30)

    def test_peaks_are_limited_by_6_db_at_most_and_the_voice_is_never_lowered_for_them(self):
        x = speechlike(3.0, 0.98)
        before, _ = audio.measure(x)
        (y,), after = audio.level([x])
        self.assertGreater(after, before)
        self.assertLessEqual(audio.measure(y)[1], -1.5)
        self.assertLessEqual(audio.gain_for(before, audio.peak_db(x)), audio.CEILING + 6 - audio.peak_db(x) + 1e-6)

    def test_wav_round_trip(self):
        x = speechlike(0.5)
        path = self.root / "a.wav"
        path.write_bytes(audio.wav_bytes(x))
        self.assertEqual(audio.wav_info(path), (SR, 1, len(x)))
        np.testing.assert_allclose(audio.decode(path), x, atol=1e-4)

    def test_unreadable_audio(self):
        bad = self.root / "bad.mp3"
        bad.write_bytes(b"not audio")
        with self.assertRaisesRegex(VoiceError, "bad.mp3"):
            audio.decode(bad)

    def test_level_never_limits_by_more_than_6_db(self):
        x = speechlike(3.0, 0.9)
        x[np.abs(x) < 0.5] *= 0.1  # quiet, with loud spikes, so reaching the target would need far more limiting
        with mock.patch.object(audio, "_limit", side_effect=audio._limit) as limiter:
            audio.level([x])
        self.assertAlmostEqual(audio.peak_db(limiter.call_args[0][0]), audio.CEILING + 6, delta=0.05)

    def test_the_limiter_starts_before_the_peak_and_changes_smoothly(self):
        x = np.full(SR, 0.1)
        x[SR // 2] = 2.0
        gain = audio._limit(x) / x
        self.assertLess(gain[SR // 2 - 96], 0.9)
        self.assertLess(gain[SR // 2], gain[SR // 2 - 200])
        self.assertLess(np.abs(np.diff(gain)).max(), 0.01)
        self.assertAlmostEqual(gain[0], 1.0)

    def test_very_high_peaks_need_a_cleaner_recording(self):
        with self.assertRaisesRegex(VoiceError, "cleaner recording"):
            audio.gain_for(-10.1, 11.1)
        self.assertAlmostEqual(audio.gain_for(-10.0, 0.0), -4.0)
        self.assertAlmostEqual(audio.gain_for(-30.0, 0.0), audio.CEILING + 6)

    def test_length_of_a_24_bit_wav(self):
        path = self.root / "music.wav"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=2", "-c:a", "pcm_s24le", str(path)], check=True)
        self.assertAlmostEqual(audio.media_seconds(path), 2.0, places=2)
        with self.assertRaisesRegex(VoiceError, "length"):
            audio.media_seconds(self.root / "missing.wav")


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `cannot import name 'audio' from 'voicelib'`

- [ ] **Step 3: Write the code**

```python
# scripts/voicelib/audio.py
"""Voice audio as mono 48 kHz numpy arrays."""
import io
import math
import re
import subprocess
import wave
from pathlib import Path

import numpy as np
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import resample_poly

from .common import VoiceError

SR = 48000
TARGET = -14.0
CEILING = -1.7  # 0.2 dB below the -1.5 dBTP limit, for peaks between samples
MAX_REDUCTION = 6.0
QUIET = -18.0


def run_ffmpeg(args: list, data: bytes = None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], input=data, capture_output=True)
    except FileNotFoundError:
        raise VoiceError("ffmpeg isn't installed or isn't on PATH") from None


def decode(path: Path) -> np.ndarray:
    r = run_ffmpeg(["-v", "error", "-i", str(path), "-vn", "-ac", "1", "-ar", str(SR), "-f", "f32le", "-"])
    if r.returncode != 0 or not r.stdout:
        raise VoiceError(f"can't read the audio in {path}")
    return np.frombuffer(r.stdout, np.float32).astype(np.float64)


def parse_loudness(stderr: bytes):
    """Returns (LUFS, true peak in dB) from ffmpeg's ebur128 summary. Silence gives -inf."""
    text = stderr.decode("utf-8", "replace")
    text = text[text.rfind("Summary:"):]
    lufs, peak = re.search(r"I:\s+(-?[\d.]+|-inf|nan) LUFS", text), re.search(r"Peak:\s+(-?[\d.]+|-inf|nan)", text)
    if not lufs or not peak:
        raise VoiceError("ffmpeg couldn't measure the loudness")
    return float(lufs[1]), float(peak[1])


def measure(x: np.ndarray):
    r = run_ffmpeg(["-f", "f32le", "-ar", str(SR), "-ac", "1", "-i", "-", "-af", "ebur128=peak=true:framelog=quiet",
                    "-f", "null", "-"], x.astype(np.float32).tobytes())
    return parse_loudness(r.stderr)


def trim(x: np.ndarray, keep: float = 0.05):
    """Trims silence from both ends. Returns (audio, seconds removed from the start)."""
    hop = SR // 100
    n = math.ceil(len(x) / hop)
    blocks = np.pad(x, (0, n * hop - len(x))).reshape(n, hop)
    rms = np.sqrt((blocks**2).mean(axis=1))
    if rms.max(initial=0.0) < 1e-4:
        raise VoiceError("this audio is silent")
    loud = np.flatnonzero(rms > rms.max() * 10 ** (-40 / 20))
    pad = int(keep * SR)
    a, b = max(0, loud[0] * hop - pad), min(len(x), (loud[-1] + 1) * hop + pad)
    return x[a:b], a / SR


def shift_words(words: list, shift: float, duration: float):
    """Moves word times to match the trimmed audio. Returns (words, warning)."""
    out = []
    for w in words:
        start, end = max(0.0, w["start"] - shift), min(duration, w["end"] - shift)
        if start >= duration or end < start:
            return [], "no word times: some fall outside the trimmed audio"
        out.append({"word": w["word"], "start": round(start, 4), "end": round(end, 4)})
    return out, ""


def _true_peaks(x: np.ndarray) -> np.ndarray:
    return np.abs(resample_poly(x, 4, 1)[: len(x) * 4].reshape(-1, 4)).max(axis=1)


def peak_db(x: np.ndarray) -> float:
    return 20 * math.log10(max(float(_true_peaks(x).max()), 1e-12))


def gain_for(lufs: float, peak: float) -> float:
    """The gain towards the target, with at most 6 dB of limiting. Never turns the voice down just because of its peaks."""
    wanted, most = TARGET - lufs, CEILING + MAX_REDUCTION - peak
    if most < min(0.0, wanted):
        raise VoiceError("this recording's peaks are too high to fix cleanly; use a cleaner recording")
    return min(wanted, most)


def _limit(x: np.ndarray, half: int = 240) -> np.ndarray:
    """Look-ahead limiter. The length stays the same and there's no delay."""
    need = np.minimum(1.0, 10 ** (CEILING / 20) / np.maximum(_true_peaks(x), 1e-12))
    return x * uniform_filter1d(minimum_filter1d(need, 2 * half + 1), 2 * half + 1)


def level(lines: list):
    """Uses one gain for every line, then limits the peaks. Returns (lines, final LUFS)."""
    joined = np.concatenate(lines)
    lufs, _ = measure(joined)
    if not math.isfinite(lufs) or lufs < -60:
        raise VoiceError("the voice is too quiet or too short to measure")
    y = _limit(joined * 10 ** (gain_for(lufs, peak_db(joined)) / 20))
    cuts = np.cumsum([len(x) for x in lines])[:-1]
    return np.split(y, cuts), round(measure(y)[0], 2)


def wav_bytes(x: np.ndarray) -> bytes:
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes((np.clip(x, -1, 1) * 32767).round().astype("<i2").tobytes())
    return buf.getvalue()


def wav_info(path: Path):
    """Returns (sample rate, channels, samples)."""
    try:
        with wave.open(str(path), "rb") as w:
            return w.getframerate(), w.getnchannels(), w.getnframes()
    except (OSError, EOFError, wave.Error):
        raise VoiceError(f"can't read the WAV file {path}") from None


def media_seconds(path: Path) -> float:
    """Length of any audio or video file that ffprobe can read, including 24-bit WAVs."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
                           capture_output=True, text=True)
    except FileNotFoundError:
        raise VoiceError("ffprobe isn't installed or isn't on PATH") from None
    try:
        seconds = float(r.stdout.strip())
    except ValueError:
        seconds = math.nan
    if not math.isfinite(seconds):
        raise VoiceError(f"can't read the length of {path}")
    return seconds
```

- [ ] **Step 4: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 5: Checkpoint**

Files: `scripts/voicelib/audio.py`, `tests/test_audio.py`.
Commit message, if approved: `feat(narration): trim, level and limit voice audio`

---

### Task 6: `make`

**Files:**
- Create: `scripts/voicelib/make.py`, `assets/template/.gitattributes` (Task 7 tests it)
- Test: `tests/test_make.py`

Everything is prepared in memory before any output is replaced. Raw takes are the exception: each one is saved, and
selected, as soon as it arrives. A saved choice is remembered for each version of a line, even if a later step fails.
If a `free` project only has takes marked `paid`, `make` stops before any request. Only the user can say whether to
use `--correct-to-free`. The processed WAVs' hashes are added to the source records too, so they can't be imported as a recording. The lock file also stores the processed lines, so `fit` and `verify` don't need to read TypeScript.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_make.py
import shutil
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from helpers import REPO, ProjectCase
from test_audio import speechlike
from voicelib import audio, make as make_mod
from voicelib.common import VoiceError, read_json, sha
from voicelib.config import load_config
from voicelib.make import correct_to_free, load_made, make, pending, render_voice_ts
from voicelib.store import Store


class MakeTests(ProjectCase):
    def setUp(self):
        super().setUp()
        self.sent = []
        for name, value in (("find_key", lambda root, skill: ("fake", "a test")), ("synthesize", self.fake)):
            patch = mock.patch.object(make_mod.eleven, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def fake(self, key, voice, model, text, previous, following):
        self.sent.append((text, previous, following))
        n = len(text)
        x = speechlike(1.0, seed=len(self.sent))
        return audio.wav_bytes(x), {
            "characters": list(text),
            "character_start_times_seconds": [i / n for i in range(n)],
            "character_end_times_seconds": [(i + 1) / n for i in range(n)],
        }

    def make(self, **kw):
        self.save()
        kw.setdefault("max_chars", 1000)
        return make(load_config(self.root), REPO, **kw)

    def use_files(self, source="recording"):
        self.narration.update(provider="file", source=source)
        for i, line in enumerate(self.narration["lines"]):
            path = self.root / f"in{i}.wav"
            path.write_bytes(audio.wav_bytes(speechlike(1.0, seed=50 + i)))
            line["file"] = path.name

    def test_makes_every_output_and_then_reuses_the_takes(self):
        self.make()
        self.assertEqual([t for t, _, _ in self.sent], ["Let’s add a receipt.", "Tap Add.", "Choose a photo."])
        self.assertEqual(self.sent[1][1:], ("Let’s add a receipt.", "Choose a photo."))
        lock = load_made(load_config(self.root))
        self.assertEqual([l["id"] for l in lock["lines"]], ["intro", "tap-add", "choose"])
        self.assertEqual([w["word"] for w in lock["lines"][1]["words"]], ["Tap", "Add."])
        for line in lock["lines"]:
            rate, channels, n = audio.wav_info(self.root / "public" / line["src"])
            self.assertEqual((rate, channels), (48000, 1))
            self.assertAlmostEqual(n / rate, line["duration"], places=4)
        self.assertIn('"tutorial"', (self.root / "src/voice.ts").read_text(encoding="utf-8"))
        self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)

    def test_character_limit_stops_before_any_request(self):
        total = sum(len(l["text"]) for l in self.narration["lines"])
        for limit in (None, total - 1):
            with self.subTest(limit=limit), self.assertRaisesRegex(VoiceError, "--max-chars"):
                self.make(max_chars=limit)
        self.assertEqual(self.sent, [])
        self.make(max_chars=total)
        with self.assertRaisesRegex(VoiceError, "--max-chars"):
            self.make(max_chars=len("Tap Add.") - 1, redo=["tap-add"])
        self.assertEqual(len(self.sent), 3)

    def test_only_a_changed_line_is_sent_again(self):
        self.make()
        self.narration["lines"][1]["text"] = "Tap Create."
        self.narration["lines"][2]["lead"] = 3
        self.make()
        self.assertEqual([t for t, _, _ in self.sent[3:]], ["Tap Create."])

    def test_a_changed_plan_voice_model_or_id_needs_new_audio(self):
        self.make()
        for key, value in (("plan", "paid"), ("voice", "other"), ("model", "eleven_multilingual_v2")):
            saved, self.narration[key] = self.narration[key], value
            self.save()
            self.assertEqual(len(pending(load_config(self.root), Store(self.root))), 3, key)
            self.narration[key] = saved
        self.narration.update(plan="free", voice="voice123", model="eleven_v4")
        self.narration["lines"][0]["id"] = "start"
        self.save()
        self.assertEqual([l.id for l in pending(load_config(self.root), Store(self.root))], ["start"])

    def test_redo_then_switch_back(self):
        self.make()
        first = self.root.joinpath("public/audio/voice/tap-add.wav").read_bytes()
        self.make(redo=["tap-add"])
        self.assertEqual(load_made(load_config(self.root))["selected"]["tap-add"]["take"], 2)
        self.assertNotEqual(self.root.joinpath("public/audio/voice/tap-add.wav").read_bytes(), first)
        self.make(max_chars=0)
        self.assertEqual(load_made(load_config(self.root))["selected"]["tap-add"]["take"], 2)
        self.make(max_chars=0, take={"tap-add": 1})
        self.assertEqual(load_made(load_config(self.root))["selected"]["tap-add"]["take"], 1)
        self.assertEqual(len(self.sent), 4)

    def test_a_failure_keeps_finished_takes_and_old_outputs(self):
        self.make()
        before = (self.root / "src/voice.ts").read_bytes()
        for line in self.narration["lines"]:
            line["text"] += " Now."
        real = self.fake

        def fails_on_the_second(*args):
            if len(self.sent) == 4:
                raise VoiceError("no credits")
            return real(*args)

        with mock.patch.object(make_mod.eleven, "synthesize", fails_on_the_second), self.assertRaisesRegex(VoiceError, "no credits"):
            self.make()
        self.assertEqual((self.root / "src/voice.ts").read_bytes(), before)
        raw = [p for p in self.root.glob(".voice/takes/*/*/*/raw.*")]
        self.assertEqual(len(raw), 4)
        sources = read_json(self.root / "voice.lock.json")["sources"]
        self.assertTrue(all(sha(p.read_bytes()) in sources for p in raw))
        self.make()
        self.assertEqual(len(self.sent), 6)

    def test_changing_the_processing_sends_nothing(self):
        self.make()
        with mock.patch.object(audio, "CEILING", -3.0):
            self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)

    def test_missing_times_warn_and_leave_words_empty(self):
        self.use_files()
        warnings = self.make()
        self.assertEqual(load_made(load_config(self.root))["lines"][0]["words"], [])
        self.assertTrue(any("intro" in w and "no word times" in w for w in warnings))

    def test_supplied_words_and_a_replaced_file(self):
        self.use_files()
        self.narration["lines"][0]["words"] = [{"word": "Hi", "start": 0.1, "end": 0.4}]
        self.make()
        lock = load_made(load_config(self.root))
        self.assertEqual(lock["lines"][0]["words"][0]["word"], "Hi")
        old = lock["selected"]["intro"]["key"]
        (self.root / "in0.wav").write_bytes(audio.wav_bytes(speechlike(1.4, seed=99)))
        self.make()
        self.assertNotEqual(load_made(load_config(self.root))["selected"]["intro"]["key"], old)
        self.assertEqual(self.sent, [])

    def test_imported_free_audio_stays_free(self):
        self.use_files("elevenlabs")
        self.make()
        self.narration.update(plan="paid", use="commercial")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()
        self.narration.update(source="recording")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()

    def test_commercial_free_audio_and_kokoro_are_refused(self):
        self.narration["use"] = "commercial"
        with self.assertRaisesRegex(VoiceError, "commercial"):
            self.make()
        self.narration.update(use="personal", provider="kokoro")
        with self.assertRaisesRegex(VoiceError, "isn't supported yet"):
            self.make()
        self.assertEqual(self.sent, [])

    def test_bad_options(self):
        for kw in ({"redo": ["nope"]}, {"take": {"nope": 1}}, {"redo": ["intro"], "take": {"intro": 1}}):
            with self.subTest(kw=kw), self.assertRaises(VoiceError):
                self.make(**kw)
        self.make()
        with self.assertRaisesRegex(VoiceError, "take 9"):
            self.make(take={"intro": 9})

    def test_removed_lines_lose_their_wav(self):
        self.make()
        self.narration["lines"].pop()
        self.make()
        self.assertFalse((self.root / "public/audio/voice/choose.wav").exists())
        self.assertTrue((self.root / "public/audio/voice/intro.wav").exists())

    def test_fit_needs_make_after_a_script_change(self):
        self.make()
        shutil.rmtree(self.root / ".voice")
        load_made(load_config(self.root))
        self.narration["lines"][0]["text"] = "Changed."
        self.save()
        with self.assertRaisesRegex(VoiceError, "voice.py make"):
            load_made(load_config(self.root))

    def test_empty_voice_ts(self):
        text = render_voice_ts("promo", -14.0, [])
        self.assertIn('VIDEO_KIND: "promo" | "tutorial" = "promo"', text)
        self.assertIn("VOICE_LUFS: number = -14;", text)
        self.assertTrue(text.endswith("export const VOICE: VoiceLine[] = [];\n"))

    def selected(self, id_="tap-add"):
        return load_made(load_config(self.root))["selected"][id_]["take"]

    def test_a_damaged_or_locked_lock_file_stops_before_any_request(self):
        (self.root / "voice.lock.json").write_text("<<<<<<< HEAD", encoding="utf-8")
        with self.assertRaises(VoiceError):
            self.make()
        (self.root / "voice.lock.json").unlink()
        real = Path.replace

        def in_use(path, target):
            if Path(target).name == "voice.lock.json":
                raise PermissionError(13, "in use", str(target))
            return real(path, target)

        with mock.patch.object(Path, "replace", in_use), self.assertRaises(PermissionError):
            self.make()
        self.assertEqual(self.sent, [])

    def test_audio_survives_a_lock_failure_after_the_reply(self):
        real = Store.record_hashes

        def fails_for_takes(store, *args):
            if self.sent:
                raise PermissionError(13, "in use", "voice.lock.json")
            return real(store, *args)

        with mock.patch.object(Store, "record_hashes", fails_for_takes), self.assertRaises(PermissionError):
            self.make()
        self.assertEqual(len(self.sent), 1)
        self.make()
        self.assertEqual(len(self.sent), 3)  # the first line wasn't sent again

    def test_a_retake_stays_selected_when_a_wav_cannot_be_replaced(self):
        self.make()
        self.make(max_chars=0, take={"tap-add": 1})  # an older choice that the retake must replace
        real = make_mod.write_atomic

        def wav_open(path, data):
            if path.suffix == ".wav":
                raise PermissionError(13, "in use", str(path))
            real(path, data)

        with mock.patch.object(make_mod, "write_atomic", wav_open), self.assertRaises(PermissionError):
            self.make(redo=["tap-add"])
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 2)
        self.assertEqual(len(self.sent), 4)

    def test_finished_retakes_are_listed_and_not_sent_again(self):
        self.make()
        real = self.fake

        def second_fails(*args):
            if len(self.sent) == 4:
                raise VoiceError("no credits")
            return real(*args)

        with mock.patch.object(make_mod.eleven, "synthesize", second_fails), self.assertRaises(VoiceError) as e:
            self.make(redo=["intro", "tap-add"])
        self.assertIn("Already made and selected: intro", str(e.exception))
        self.make(max_chars=0)
        self.assertEqual((self.selected("intro"), self.selected("tap-add")), (2, 1))
        self.assertEqual(len(self.sent), 4)

    def test_a_chosen_take_is_remembered_when_the_text_changes_back(self):
        self.make()
        self.make(redo=["tap-add"])
        self.make(max_chars=0, take={"tap-add": 1})
        text = self.narration["lines"][1]["text"]
        self.narration["lines"][1]["text"] = "Something new."
        self.make()
        self.narration["lines"][1]["text"] = text
        self.make(max_chars=0)
        self.assertEqual(self.selected(), 1)

    def test_paid_to_free_needs_a_free_correction_and_cannot_be_undone(self):
        self.narration["plan"] = "paid"
        self.make()
        self.narration["plan"] = "free"
        with self.assertRaisesRegex(VoiceError, "--correct-to-free"):
            self.make()
        self.assertEqual(len(self.sent), 3)
        self.assertEqual(correct_to_free(load_config(self.root)), 3)
        self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)
        self.narration.update(plan="paid", use="commercial")
        with self.assertRaisesRegex(VoiceError, "--max-chars"):  # the Free takes aren't reused
            self.make(max_chars=0)
        self.assertEqual(len(self.sent), 3)

    def test_correct_to_free_needs_the_free_plan(self):
        self.narration["plan"] = "paid"
        self.save()
        with self.assertRaisesRegex(VoiceError, '"plan"'):
            correct_to_free(load_config(self.root))

    def test_a_lost_lock_is_rebuilt_from_what_was_saved_with_each_take(self):
        self.make()
        (self.root / "voice.lock.json").unlink()
        self.make(max_chars=0)
        sources = read_json(self.root / "voice.lock.json")["sources"]
        for path in self.root.glob(".voice/takes/*/*/*/raw.*"):
            self.assertEqual(sources[sha(path.read_bytes())], {"source": "elevenlabs", "plan": "free"})
        (self.root / "voice.lock.json").unlink()
        self.narration.update(plan="paid")
        with self.assertRaisesRegex(VoiceError, "--max-chars"):
            self.make(max_chars=0)

    def test_processed_free_audio_cannot_be_imported_as_a_recording(self):
        self.make()
        for i, line in enumerate(self.narration["lines"]):
            shutil.copy(self.root / f"public/audio/voice/{line['id']}.wav", self.root / f"copy{i}.wav")
            line["file"] = f"copy{i}.wav"
        self.narration.update(provider="file", source="recording", use="commercial")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()

    def test_every_import_is_checked_before_any_is_saved(self):
        self.use_files()
        Store(self.root).record_source((self.root / "in2.wav").read_bytes(), "elevenlabs", "free")
        with self.assertRaisesRegex(VoiceError, "already recorded"):
            self.make()
        self.assertEqual(list(self.root.glob(".voice/takes/*/*/*/*")), [])

    def test_word_times_move_with_the_trim(self):
        self.use_files()
        x = np.concatenate([np.zeros(audio.SR), speechlike(1.0)])
        (self.root / "in0.wav").write_bytes(audio.wav_bytes(x))
        self.narration["lines"][0]["words"] = [{"word": "Hi", "start": 1.2, "end": 1.5}]
        self.make()
        word = load_made(load_config(self.root))["lines"][0]["words"][0]
        self.assertAlmostEqual(word["start"], 0.25, delta=0.02)
        self.assertAlmostEqual(word["end"], 0.55, delta=0.02)

    def test_lines_with_the_same_text_have_their_own_takes(self):
        self.narration["lines"][2]["text"] = self.narration["lines"][1]["text"]
        self.make()
        self.make(redo=["choose"])
        self.assertEqual((self.selected("tap-add"), self.selected("choose")), (1, 2))


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `cannot import name 'make' from 'voicelib'`

- [ ] **Step 3: Write the code**

Create `assets/template/.gitattributes` with this line. Without it, Git on Windows can change the line endings in a
fresh clone, and `verify` then reports that `voice.ts` has changed:

```text
src/voice.ts text eol=lf
```

```python
# scripts/voicelib/make.py
"""Generates or imports takes, then writes the WAVs, src/voice.ts and voice.lock.json."""
import json
from pathlib import Path
from typing import Optional

from . import audio, eleven
from .common import VoiceError, sha, sha_json, write_atomic
from .config import Config, Line, check_usage
from .store import Store


def inputs_hash(cfg: Config) -> str:
    """Everything that affects the audio or voice.ts. Approved lengths and "use" aren't included."""
    return sha_json([cfg.kind, cfg.provider, cfg.source, cfg.plan, cfg.voice, cfg.model,
                     [[l.id, l.scene, l.text, l.spoken, l.lead, l.file, l.words] for l in cfg.lines]])


def source_bytes(cfg: Config, line: Line) -> bytes:
    try:
        return (cfg.root / line.file).read_bytes()
    except OSError:
        raise VoiceError(f'line "{line.id}": can\'t read {line.file}') from None


def line_key(cfg: Config, line: Line) -> str:
    """Doesn't include the plan: each take records its own, and Store.takes() only returns takes made on that plan."""
    if cfg.provider == "elevenlabs":
        parts = [line.id, cfg.provider, cfg.voice, cfg.model, {}, eleven.FORMAT, line.spoken, eleven.REQUEST_VERSION]
    elif cfg.provider == "file":
        parts = [line.id, cfg.provider, cfg.source, line.spoken, sha(source_bytes(cfg, line)), line.words]
    else:
        raise VoiceError("Kokoro isn't supported yet")
    return sha_json(parts)[:16]


def pending(cfg: Config, store: Store, redo=()) -> list:
    """The lines that need a new take."""
    return [l for l in cfg.lines if l.id in redo or not store.takes(l.id, line_key(cfg, l), cfg.plan)]


def load_made(cfg: Config) -> dict:
    """The lock from the last make. Stops if it doesn't match narration.json."""
    lock = Store(cfg.root).lock()
    if lock.get("inputs") != inputs_hash(cfg):
        raise VoiceError("the voice is missing or out of date; run voice.py make first")
    return lock


def render_voice_ts(kind: str, lufs: float, lines: list) -> str:
    body = "[]" if not lines else json.dumps(lines, ensure_ascii=False, indent=2)
    return (
        "// GENERATED by scripts/voice.py make. Don't edit. An empty VOICE means there's no narration.\n"
        "export type VoiceWord = { word: string; start: number; end: number }; // seconds from the start of the WAV\n"
        "export type VoiceLine = { id: string; scene: string; src: string; lead: number; duration: number; words: VoiceWord[] };\n"
        f'export const VIDEO_KIND: "promo" | "tutorial" = "{kind}";\n'
        f"export const VOICE_LUFS: number = {lufs:g}; // measured level of the processed voice\n"
        f"export const VOICE: VoiceLine[] = {body};\n"
    )


def _generate(cfg: Config, store: Store, todo: list, skill: Path) -> dict:
    key, where = eleven.find_key(cfg.root, skill)
    print(f"key found in {where} (not shown)")
    made = {}

    def make_one(line: Line) -> None:
        i = cfg.lines.index(line)
        before = cfg.lines[i - 1].spoken if i else ""
        after = cfg.lines[i + 1].spoken if i + 1 < len(cfg.lines) else ""
        data, alignment = eleven.synthesize(key, cfg.voice, cfg.model, line.spoken, before, after)
        take_key = line_key(cfg, line)
        n = store.add_take(line.id, take_key, data, "mp3", {"alignment": alignment}, "elevenlabs", cfg.plan)
        store.select(line.id, take_key, n)
        made[line.id] = n
        print(f'made "{line.id}", take {n}')

    for line in todo:
        try:
            make_one(line)
        except (VoiceError, OSError) as e:
            if not made:
                raise
            raise VoiceError(f"{e}\nAlready made and selected: {', '.join(made)}. Run plain make to use them. "
                             "Use --redo only for the other lines, and get approval for any new characters") from None
    return made


def make(cfg: Config, skill: Path, max_chars: Optional[int] = None, redo=(), take: Optional[dict] = None) -> list:
    """Returns warnings."""
    take = take or {}
    check_usage(cfg)
    if cfg.provider == "kokoro":
        raise VoiceError("Kokoro isn't supported yet; use elevenlabs or file")
    unknown = (set(redo) | set(take)) - {l.id for l in cfg.lines}
    if unknown or set(redo) & set(take):
        raise VoiceError(f"unknown line: {', '.join(sorted(unknown))}" if unknown else "use either --redo or --take for a line, not both")
    if cfg.provider == "file" and redo:
        raise VoiceError("--redo doesn't work with your own files; replace the file, then run make again")

    store = Store(cfg.root)
    keys = {l.id: line_key(cfg, l) for l in cfg.lines}
    store.preflight()
    for id_, n in take.items():  # check these before anything costs credits
        store.take(id_, keys[id_], n, cfg.plan)
    new = {}
    if cfg.provider == "elevenlabs":
        todo = pending(cfg, store, redo)
        mislabelled = [l.id for l in todo if cfg.plan == "free" and l.id not in redo and store.takes(l.id, keys[l.id], "paid")]
        if mislabelled:
            raise VoiceError(
                f"audio for {', '.join(mislabelled)} is saved as made on a paid plan, so nothing was sent. Ask the user. If all the "
                "ElevenLabs audio in this project was really made on Free, run make --correct-to-free (it costs nothing and can't "
                'be undone). If it really was paid, set "plan" back to paid, or start a new project for Free audio'
            )
        chars = sum(len(l.spoken) for l in todo)
        if chars and (max_chars is None or chars > max_chars):
            raise VoiceError(f"this would send {chars} characters. Get the user's approval, then use --max-chars {chars}")
        if todo:
            new = _generate(cfg, store, todo, skill)
    else:
        files = {l.id: source_bytes(cfg, l) for l in cfg.lines}
        for data in files.values():
            store.check_source(data, cfg.source, cfg.plan)
        for line in pending(cfg, store):
            ext = (Path(line.file).suffix.lstrip(".") or "audio").lower()
            new[line.id] = store.add_take(line.id, keys[line.id], files[line.id], ext, {}, cfg.source, cfg.plan)

    for id_, n in take.items():
        store.select(id_, keys[id_], n)
    previous, warnings, selected, clips, lines = store.lock(), [], {}, [], []
    for line in cfg.lines:
        key = keys[line.id]
        n = new.get(line.id) or store.selected(line.id, key, cfg.plan) or store.takes(line.id, key, cfg.plan)[-1]
        raw, meta = store.take(line.id, key, n, cfg.plan)
        store.restore_source(meta)
        selected[line.id] = {"key": key, "take": int(raw.parent.name), "sha": meta["sha"]}
        x = audio.decode(raw)
        if cfg.provider == "elevenlabs":
            words, warning = eleven.group_words(meta.get("alignment"), line.spoken, len(x) / audio.SR)
        else:
            words, warning = line.words, "" if line.words else "no word times: none were supplied"
            if words and words[-1]["end"] > len(x) / audio.SR + eleven.OVERRUN:
                words, warning = [], "no word times: some are outside the audio"
        clip, shift = audio.trim(x)
        duration = len(clip) / audio.SR
        if words:
            words, warning = audio.shift_words(words, shift, duration)
        if warning:
            warnings.append(f'line "{line.id}": {warning}')
        clips.append(clip)
        lines.append({"id": line.id, "scene": line.scene, "src": f"audio/voice/{line.id}.wav", "lead": line.lead,
                      "duration": round(duration, 6), "words": words})

    clips, lufs = audio.level(clips)
    if lufs < audio.QUIET:
        warnings.append(f"the voice is quiet ({lufs} LUFS); listen carefully, or use a louder recording")
    outputs = {f"public/{l['src']}": audio.wav_bytes(c) for l, c in zip(lines, clips)}
    outputs["src/voice.ts"] = render_voice_ts(cfg.kind, lufs, lines).encode("utf-8")
    if cfg.is_eleven:  # the processed WAVs have the same limits as the audio they came from
        store.record_hashes([sha(data) for name, data in outputs.items() if name.endswith(".wav")], "elevenlabs", cfg.plan)
    for name, data in outputs.items():
        write_atomic(cfg.root / name, data)
    for name in set(previous.get("files", {})) - set(outputs):
        if name.startswith("public/audio/voice/") and "/" not in name[len("public/audio/voice/"):]:
            (cfg.root / name).unlink(missing_ok=True)
    store.finish({"inputs": inputs_hash(cfg), "selected": selected, "lines": lines, "lufs": lufs,
                  "files": {name: sha(data) for name, data in outputs.items()}})
    return warnings


def correct_to_free(cfg: Config) -> int:
    """For audio wrongly labelled as paid. Sends nothing. Returns how many takes changed."""
    if not cfg.is_eleven or cfg.plan != "free":
        raise VoiceError('set "plan" to "free" in narration.json first; this only applies to ElevenLabs audio')
    check_usage(cfg)
    store = Store(cfg.root)
    store.preflight()
    return store.correct_to_free()
```

- [ ] **Step 4: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 5: Checkpoint**

Files: `scripts/voicelib/make.py`, `assets/template/.gitattributes`, `tests/test_make.py`.
Commit message, if approved: `feat(narration): make narration with a character limit and saved takes`

---

### Task 7: `verify`

**Files:**
- Create: `scripts/voicelib/music.py`, `scripts/voicelib/verify.py`
- Modify: `scripts/compose.py`
- Test: `tests/test_verify.py`, `tests/test_music.py`

Lines in the same scene can't overlap, because `lead` can't be negative and each line starts after the last one ends. `scene_need` keeps every line inside its scene, so lines in different scenes can't overlap either.

- [ ] **Step 1: Write the failing tests**

```python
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
        make(cfg, REPO)
        durations = {l["id"]: l["duration"] for l in read_json(self.root / "voice.lock.json")["lines"]}
        self.timeline["scenes"], _ = fit(cfg, durations, load_grid(cfg))
        self.save()

    def verify(self):
        self.save()
        return verify(load_config(self.root))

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
        make(load_config(self.root), REPO)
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
        make(load_config(self.root), REPO)
        self.verify()
        lock = read_json(self.root / "voice.lock.json")
        lock["sources"] = {}
        write_json(self.root / "voice.lock.json", lock)
        self.fails("no source record")

    def test_fast_speech_is_only_a_warning(self):
        self.narration["lines"][0]["text"] = "one two three four five six seven eight"
        self.save()
        make(load_config(self.root), REPO)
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
        verify(load_config(clone))


if __name__ == "__main__":
    unittest.main()
```

```python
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
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: errors containing `No module named 'voicelib.music'`. `test_verify` fails for the same reason.

- [ ] **Step 3: Write the code**

```python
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
```

```python
# scripts/voicelib/verify.py
"""The last checks before rendering and mastering. Doesn't need .voice/."""
from . import audio
from .common import VoiceError, sha, sha_file
from .config import WORDS_PER_SECOND, Config, check_usage
from .make import load_made, source_bytes
from .music import check_music
from .store import Store
from .timing import load_grid, scene_need


def _words_ok(words: list, duration: float) -> bool:
    last = 0.0
    for w in words:
        if not last <= w["start"] <= w["end"] <= duration + 1e-3:
            return False
        last = w["start"]
    return True


def verify(cfg: Config) -> list:
    """Stops at the first problem. Returns warnings."""
    check_usage(cfg)
    lock, grid = load_made(cfg), load_grid(cfg)
    for name, expected in lock["files"].items():
        if not (cfg.root / name).is_file() or sha_file(cfg.root / name) != expected:
            raise VoiceError(f"{name} is missing or has changed since voice.py make")
    store = Store(cfg.root)
    for line in cfg.lines:
        digest = lock["selected"][line.id]["sha"]
        if cfg.provider == "file":
            data = source_bytes(cfg, line)
            if sha(data) != digest:
                raise VoiceError(f"{line.file} has changed since voice.py make")
            store.check_source(data, cfg.source, cfg.plan)
        if cfg.is_eleven and lock["sources"].get(digest) != {"source": "elevenlabs", "plan": cfg.plan}:
            raise VoiceError(f'line "{line.id}" has no source record for the ElevenLabs {cfg.plan} plan')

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
```

- [ ] **Step 4: Make `compose.py` record its timeline**

This adds a small file beside the music and doesn't change the audio. In `scripts/compose.py`, add `import hashlib`
on the line before `import json`. In `main()`, add this straight after `write_wav("music.wav", music)`:

```text
    # lets voice.py verify check that this music was made for the current timeline (same keys as voicelib/music.py)
    keys = ("bpm", "style", "scenes", "groove_start", "groove_end", "crash_beats", "fill_beats", "open_hat_beats", "swell_beats", "kick_gap_beats")
    stamp = {"sha": hashlib.sha256((OUT_DIR / "music.wav").read_bytes()).hexdigest(), "inputs": {k: CFG.get(k) for k in keys}}
    (OUT_DIR / "music.json").write_text(json.dumps(stamp, indent=2) + "\n", encoding="utf-8")
```

- [ ] **Step 5: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 6: Checkpoint**

Files: `scripts/voicelib/music.py`, `scripts/voicelib/verify.py`, `scripts/compose.py`, `tests/test_verify.py`, `tests/test_music.py`.
Commit message, if approved: `feat(narration): check narration before rendering`

---

### Task 8: `master` and the command line

**Files:**
- Create: `scripts/voicelib/mastering.py`, `scripts/voice.py`
- Test: `tests/test_mastering.py`, `tests/test_cli.py`

`master` refuses a render of the wrong length, or one older than the timeline or any file in `src/` or `public/`.
`make` doesn't rewrite files that haven't changed, so running it again doesn't make a good render look old. This
can't catch every old render, such as one where a file changed **during** the render. Always render again after a change.

- [ ] **Step 1: Write the failing tests**

```python
# tests/test_mastering.py
import os
import subprocess
import unittest
from unittest import mock

import numpy as np
from scipy.signal import correlate

from helpers import REPO, ProjectCase
from test_audio import speechlike
from voicelib import audio, mastering
from voicelib.common import VoiceError
from voicelib.config import load_config
from voicelib.make import make


def stream_md5(path, stream):
    r = subprocess.run(["ffmpeg", "-v", "error", "-i", str(path), "-map", stream, "-c", "copy", "-f", "md5", "-"],
                       capture_output=True, check=True)
    return r.stdout


class MasterTests(ProjectCase):
    def video(self, x, name="in.mp4"):
        wav = self.root / "mix.wav"
        wav.write_bytes(audio.wav_bytes(x))
        out = self.root / name
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=30", "-i", str(wav),
                        "-t", str(len(x) / audio.SR), "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "320k", "-ar", "48000",
                        str(out)], check=True)
        return out

    def test_masters_mixes_that_need_to_be_louder_or_quieter(self):
        for name, level in (("quiet", 0.25), ("loud", 0.85)):
            with self.subTest(name):
                src, dst = self.video(speechlike(6.0, level), f"{name}.mp4"), self.root / f"{name}-out.mp4"
                lufs, peak = mastering.master_file(src, dst)
                self.assertTrue(-14.5 <= lufs <= -13.5, lufs)
                self.assertLessEqual(peak, -1.0)
                self.assertEqual(stream_md5(src, "0:v"), stream_md5(dst, "0:v"))
                info = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
                                       "stream=sample_rate,codec_name", "-of", "csv=p=0", str(dst)], capture_output=True, text=True)
                self.assertEqual(info.stdout.strip(), "aac,48000")
        self.assertEqual(list(self.root.glob("*.part.mp4")), [])

    def test_a_clipped_mix_stops(self):
        x = np.clip(speechlike(4.0, 0.9) * 6, -1, 1)
        with self.assertRaisesRegex(VoiceError, "clipped"):
            mastering.master_file(self.video(x), self.root / "out.mp4")

    def test_never_overwrites(self):
        src, dst = self.video(speechlike(2.0, 0.3)), self.root / "out.mp4"
        dst.write_bytes(b"keep me")
        for target in (dst, src):
            with self.assertRaisesRegex(VoiceError, "already exists"):
                mastering.master_file(src, target)
        self.assertEqual(dst.read_bytes(), b"keep me")

    def test_missing_input_and_video_without_audio(self):
        with self.assertRaisesRegex(VoiceError, "not found"):
            mastering.master_file(self.root / "nope.mp4", self.root / "out.mp4")
        silent = self.root / "silent.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=blue:s=64x64:r=30:d=1", str(silent)], check=True)
        with self.assertRaises(VoiceError):
            mastering.master_file(silent, self.root / "out.mp4")

    def test_gives_up_after_four_tries_and_saves_nothing(self):
        src, dst = self.video(speechlike(2.0, 0.3)), self.root / "out.mp4"
        with mock.patch.object(mastering, "measure_file", side_effect=[(-20.0, -5.0)] + [(-18.0, -0.5)] * 4) as m:
            with self.assertRaisesRegex(VoiceError, "4 tries"):
                mastering.master_file(src, dst)
        self.assertEqual(m.call_count, 5)
        self.assertFalse(dst.exists())
        self.assertEqual(list(self.root.glob("*.part.mp4")), [])

    def test_no_delay_and_a_high_bitrate(self):
        src, dst = self.video(speechlike(5.0, 0.4)), self.root / "out.mp4"
        mastering.master_file(src, dst)
        a, b = audio.decode(src), audio.decode(dst)
        n = min(len(a), len(b))
        lag = correlate(b[:n], a[:n], mode="full", method="fft").argmax() - (n - 1)
        self.assertLessEqual(abs(lag), 48)  # 1 ms; without latency=1 it's 5 ms
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries", "stream=bit_rate", "-of", "csv=p=0",
                            str(dst)], capture_output=True, text=True)
        self.assertGreater(int(r.stdout.strip().strip(",")), 200_000)

    def project(self):
        """A project that passes verify, with a 16 s timeline."""
        self.narration.update(provider="file", source="recording")
        for i, line in enumerate(self.narration["lines"]):
            (self.root / f"in{i}.wav").write_bytes(audio.wav_bytes(speechlike(1.2, seed=i)))
            line["file"] = f"in{i}.wav"
        self.save()
        make(load_config(self.root), REPO)
        return load_config(self.root)

    def test_master_runs_verify_first(self):
        cfg = self.project()
        src = self.video(speechlike(16.0, 0.4))
        (self.root / "public/audio/voice/intro.wav").unlink()
        with self.assertRaisesRegex(VoiceError, "intro.wav"):
            mastering.master(cfg, src, self.root / "out.mp4")
        self.assertFalse((self.root / "out.mp4").exists())

    def test_master_refuses_old_or_partial_renders(self):
        cfg = self.project()
        with self.assertRaisesRegex(VoiceError, "whole video"):
            mastering.master(cfg, self.video(speechlike(5.0, 0.4), "part.mp4"), self.root / "a.mp4")
        src = self.video(speechlike(16.0, 0.4), "full.mp4")
        mastering.master(cfg, src, self.root / "b.mp4")
        made = src.stat().st_mtime
        make(cfg, REPO)  # nothing changed, so the render is still good
        mastering.check_render(cfg, src)
        os.utime(self.root / "src" / "tokens.ts", (made + 10, made + 10))
        with self.assertRaisesRegex(VoiceError, "tokens.ts"):
            mastering.master(cfg, src, self.root / "c.mp4")


if __name__ == "__main__":
    unittest.main()
```

```python
# tests/test_cli.py
import subprocess
import sys
import unittest

from helpers import REPO, ProjectCase
from test_audio import speechlike
from voicelib import audio


class CliTests(ProjectCase):
    def run_cli(self, *args):
        self.save()
        return subprocess.run([sys.executable, str(REPO / "scripts" / "voice.py"), *args], cwd=self.root,
                              capture_output=True, text=True, encoding="utf-8")

    def use_files(self):
        self.narration.update(provider="file", source="recording")
        for i, line in enumerate(self.narration["lines"]):
            (self.root / f"in{i}.wav").write_bytes(audio.wav_bytes(speechlike(1.2, seed=i)))
            line["file"] = f"in{i}.wav"

    def test_check_shows_characters_status_and_the_title_credit(self):
        r = self.run_cli("check")
        self.assertEqual(r.returncode, 0, r.stderr)
        chars = sum(len(l["text"]) for l in self.narration["lines"])
        self.assertIn(f"{chars} characters", r.stdout)
        self.assertIn("needs audio", r.stdout)
        self.assertIn("elevenlabs.io", r.stdout)

    def test_check_flags_a_scene_that_looks_too_short(self):
        self.narration["lines"][0]["text"] = "word " * 40
        self.assertIn("looks too short", self.run_cli("check").stdout)

    def test_make_fit_verify(self):
        self.use_files()
        r = self.run_cli("make")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("intro.wav", r.stdout)
        r = self.run_cli("fit")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing was changed", r.stdout)
        self.assertIn('"add"', r.stdout)
        r = self.run_cli("verify")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("verify: ok", r.stdout)

    def test_problems_are_short_and_exit_1(self):
        self.narration["use"] = "commercial"
        for args in (["check"], ["make", "--max-chars", "999"], ["fit"], ["verify"], ["master", "a.mp4", "b.mp4"]):
            with self.subTest(args=args):
                r = self.run_cli(*args)
                self.assertEqual(r.returncode, 1)
                self.assertIn("commercial", r.stderr)
                self.assertNotIn("Traceback", r.stderr)

    def test_bad_take_option(self):
        self.assertEqual(self.run_cli("make", "--take", "intro").returncode, 2)

    def test_fit_stops_if_custom_music_is_missing_or_too_short(self):
        self.use_files()
        self.timeline["music"] = "custom"
        self.beats([15 * i for i in range(100)])
        self.assertEqual(self.run_cli("make").returncode, 0)
        self.assertIn("music.wav is missing", self.run_cli("fit").stderr)
        music = self.root / "public/audio/music.wav"
        for seconds, code in ((2, 1), (60, 0)):
            music.write_bytes(audio.wav_bytes(speechlike(seconds)))
            self.assertEqual(self.run_cli("fit").returncode, code)

    def test_correct_to_free_is_used_on_its_own(self):
        r = self.run_cli("make", "--correct-to-free", "--max-chars", "5")
        self.assertIn("on its own", r.stderr)
        r = self.run_cli("make", "--correct-to-free")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("nothing was sent", r.stdout)

    def test_a_file_problem_is_explained_without_a_traceback(self):
        self.use_files()
        (self.root / "public").write_text("a file where a folder should be", encoding="utf-8")
        r = self.run_cli("make")
        self.assertEqual(r.returncode, 1)
        self.assertIn("can't use", r.stderr)
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `python -m unittest discover -s tests -v`
Expected: an error containing `cannot import name 'mastering' from 'voicelib'`. The `test_cli` tests also fail, because `voice.py` doesn't exist yet.

- [ ] **Step 3: Write the mastering code**

```python
# scripts/voicelib/mastering.py
"""Masters a rendered MP4 with fixed gain and a limiter. loudnorm isn't used: it can switch to changing gain."""
import os
from pathlib import Path

from .audio import TARGET, media_seconds, parse_loudness, run_ffmpeg
from .common import VoiceError
from .config import Config
from .timing import load_grid
from .verify import verify

TRIES = 4
MAX_PEAK = -1.0


def measure_file(path: Path):
    r = run_ffmpeg(["-i", str(path), "-map", "0:a:0", "-af", "ebur128=peak=true:framelog=quiet", "-f", "null", "-"])
    if r.returncode != 0:
        raise VoiceError(f"can't measure the audio in {path}; does the video have sound?")
    return parse_loudness(r.stderr)


def master_file(src: Path, dst: Path):
    """Returns the final (LUFS, true peak)."""
    if not src.is_file():
        raise VoiceError(f"{src} not found")
    if dst.exists():
        raise VoiceError(f"{dst} already exists; choose a new name")
    mix, peak = measure_file(src)
    if not -60 < mix < 0:
        raise VoiceError("the mix is silent or too quiet to measure")
    if peak >= 0:
        raise VoiceError(f"the mix peaks at {peak:.1f} dB, so it may already be clipped. Lower the mix or sound effects and render again")
    gain, limit, results = TARGET - mix, 0.79, []
    dst.parent.mkdir(parents=True, exist_ok=True)
    part = dst.with_name(f"{dst.stem}.{os.getpid()}.part.mp4")
    try:
        for _ in range(TRIES):
            chain = f"volume={gain:.3f}dB,aresample=192000,alimiter=limit={limit:.4f}:level=disabled:latency=1,aresample=48000"
            r = run_ffmpeg(["-v", "error", "-y", "-i", str(src), "-map", "0:v:0", "-map", "0:a:0", "-c:v", "copy", "-af", chain,
                            "-ar", "48000", "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", str(part)])
            if r.returncode != 0:
                raise VoiceError("ffmpeg couldn't master the video: " + r.stderr.decode("utf-8", "replace").strip()[-300:])
            lufs, peak = measure_file(part)
            results.append(f"{lufs:.1f} LUFS, peak {peak:.1f} dB")
            if abs(lufs - TARGET) <= 0.5 and peak <= MAX_PEAK:
                os.rename(part, dst)
                return lufs, peak
            if abs(lufs - TARGET) > 0.2:
                gain += TARGET - lufs
            if peak > MAX_PEAK:
                limit = max(0.0625, limit * 10 ** ((MAX_PEAK - 0.2 - peak) / 20))
    finally:
        part.unlink(missing_ok=True)
    raise VoiceError(f"couldn't reach the target after {TRIES} tries, so nothing was saved: " + "; ".join(results))


def check_render(cfg: Config, src: Path) -> None:
    """Catches the usual old renders: the wrong length, or made before a project file changed. It can't catch every one."""
    if not src.is_file():
        raise VoiceError(f"{src} not found")
    grid = load_grid(cfg)
    expected = grid.frame(max(end for _, end in cfg.timeline["scenes"].values())) / grid.fps
    seconds = media_seconds(src)
    if abs(seconds - expected) > 0.25:
        raise VoiceError(f"{src} is {seconds:.2f} s but the project is {expected:.2f} s; render the whole video again")
    inputs = [cfg.root / "timeline.json"]
    for folder in ("src", "public"):
        inputs += [p for p in (cfg.root / folder).rglob("*") if p.is_file()]
    newer = [p for p in inputs if p.is_file() and p.stat().st_mtime > src.stat().st_mtime]
    if newer:
        raise VoiceError(f"{newer[0].relative_to(cfg.root).as_posix()} changed after {src.name} was rendered; render it again")


def master(cfg: Config, src: Path, dst: Path):
    verify(cfg)
    check_render(cfg, src)
    return master_file(src, dst)
```

- [ ] **Step 4: Write the command line**

```python
# scripts/voice.py
"""Narration for a video project. Run it from the project's folder (narration.json, timeline.json).

    python voice.py check                          what would be made, and how many characters that would send
    python voice.py make [--max-chars N]           make the voice; N is the number of characters the user approved
                    [--redo ID] [--take ID=N]      make another take of a line, or switch to a saved one
                    [--correct-to-free]            mark audio wrongly labelled paid as Free (sends nothing; can't be undone)
    python voice.py fit                            suggest scene lengths (changes nothing)
    python voice.py verify                         final checks before rendering
    python voice.py master out/in.mp4 out/new.mp4  set the final loudness; never overwrites a file
"""
import argparse
import json
import sys
from pathlib import Path

from voicelib.common import VoiceError
from voicelib.config import TAIL, WORDS_PER_SECOND, check_usage, free_notice, load_config
from voicelib.make import correct_to_free, load_made, make, pending
from voicelib.mastering import master
from voicelib.music import check_music
from voicelib.store import Store
from voicelib.timing import fit, load_grid
from voicelib.verify import verify

SKILL = Path(__file__).resolve().parent.parent


def take_option(text: str):
    id_, sep, n = text.partition("=")
    if not sep or not n.isdigit() or int(n) < 1:
        raise argparse.ArgumentTypeError("use ID=N, such as intro=1")
    return id_, int(n)


def do_check(cfg) -> None:
    todo = {l.id for l in pending(cfg, Store(cfg.root))}
    for line in cfg.lines:
        print(f'  {line.id} ({line.scene}): {"needs audio" if line.id in todo else "saved"}, {len(line.spoken)} characters')
    if cfg.provider == "elevenlabs":
        chars = sum(len(l.spoken) for l in cfg.lines if l.id in todo)
        print(f"make would send {chars} characters to ElevenLabs. Retakes would add more. This isn't a credit estimate.")
    grid, pace, total = load_grid(cfg), WORDS_PER_SECOND[cfg.kind], 0.0
    for scene, (a, b) in cfg.timeline["scenes"].items():
        lines = [l for l in cfg.lines if l.scene == scene]
        if not lines:
            continue
        need = sum(l.lead + len(l.spoken.split()) / pace for l in lines) + TAIL[cfg.kind]
        have = (grid.frame(b) - grid.frame(a)) / grid.fps
        total += need
        note = "  <- looks too short" if need > have else ""
        print(f'  scene "{scene}": about {need:.1f} s of narration and pauses, {have:.1f} s available{note}')
    print(f"about {total:.1f} s of narration and pauses in total (an estimate at {pace:g} words per second)")


def do_fit(cfg) -> None:
    durations = {l["id"]: l["duration"] for l in load_made(cfg)["lines"]}
    grid = load_grid(cfg)
    scenes, notes = fit(cfg, durations, grid)
    check_music(cfg, grid.frame(max(end for _, end in scenes.values())) / grid.fps, for_fit=True)
    print("suggested scenes (nothing was changed):")
    for name, (a, b) in scenes.items():
        old = cfg.timeline["scenes"][name]
        print(f"  {json.dumps(name, ensure_ascii=False)}: [{a}, {b}]  (now {old}, new length {(grid.frame(b) - grid.frame(a)) / grid.fps:.2f} s)")
    print(f"total: {grid.frame(b) / grid.fps:.2f} s")
    for note in notes:
        print("NOTE:", note)


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("check", "fit", "verify"):
        sub.add_parser(name)
    mk = sub.add_parser("make")
    mk.add_argument("--max-chars", type=int, help="the most characters the user approved sending")
    mk.add_argument("--redo", action="append", default=[], metavar="ID")
    mk.add_argument("--take", action="append", default=[], type=take_option, metavar="ID=N")
    mk.add_argument("--correct-to-free", action="store_true", help="only if all this project's ElevenLabs audio was made on Free")
    ms = sub.add_parser("master")
    ms.add_argument("input", type=Path)
    ms.add_argument("output", type=Path)
    args = ap.parse_args()
    try:
        cfg = load_config(Path.cwd())
        check_usage(cfg)
        if free_notice(cfg):
            print(free_notice(cfg))
        if args.cmd == "check":
            do_check(cfg)
        elif args.cmd == "make" and args.correct_to_free:
            if args.redo or args.take or args.max_chars is not None:
                raise VoiceError("use --correct-to-free on its own")
            print(f"marked {correct_to_free(cfg)} take(s) as made on ElevenLabs Free; nothing was sent. Now run make")
        elif args.cmd == "make":
            warnings = make(cfg, SKILL, args.max_chars, args.redo, dict(args.take))
            for warning in warnings:
                print("WARNING:", warning)
            print("listen to these before building scenes:")
            for line in load_made(cfg)["lines"]:
                print("  ", cfg.root / "public" / line["src"])
        elif args.cmd == "fit":
            do_fit(cfg)
        elif args.cmd == "verify":
            for warning in verify(cfg):
                print("WARNING:", warning)
            print("verify: ok")
        else:
            lufs, peak = master(cfg, args.input, args.output)
            print(f"saved {args.output}: {lufs:.1f} LUFS, peak {peak:.1f} dB")
    except VoiceError as e:
        print(f"voice.py: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"voice.py: can't use {e.filename2 or e.filename or 'a file'} ({e.strerror}). Close it in other programs, then try again",
              file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 5: Run the tests and check that they pass**

Run: `python -m unittest discover -s tests -v`
Expected: `OK`

- [ ] **Step 6: Checkpoint**

Files: `scripts/voicelib/mastering.py`, `scripts/voice.py`, `tests/test_mastering.py`, `tests/test_cli.py`.
Commit message, if approved: `feat(narration): add voice.py and final mastering`

---

### Task 9: Line positions and music level

**Files:**
- Create: `assets/template/src/voice.ts`, `assets/template/src/lib/narration-math.ts`, `assets/template/src/lib/narration.ts`
- Modify: `assets/template/gitignore.txt`
- Test: `tests/narration.test.mjs`, `tests/test_template.py`

- [ ] **Step 1: Write the failing tests**

```js
// tests/narration.test.mjs
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { lineFrames, musicLevel } from "../assets/template/src/lib/narration-math.ts";

const cases = JSON.parse(readFileSync(new URL("./line_frames.json", import.meta.url), "utf8"));
const db = (x) => 20 * Math.log10(x);
const near = (a, b) => assert.ok(Math.abs(a - b) < 1e-6, `${a} is not ${b}`);
const span = { start: 100, end: 160 };

for (const c of cases) {
    test(`line frames match Python: ${c.name}`, () => assert.deepEqual(lineFrames(c.lines, c.fps), c.expect));
}

test("no lines: the music is never changed", () => {
    for (const kind of ["promo", "tutorial"]) {
        for (const lufs of [-14, -20]) {
            for (let f = 0; f < 900; f++) assert.equal(musicLevel(f, [], kind, lufs, 30), 1);
        }
    }
});

test("promo: 13 dB below the voice under speech, for loud and quiet voices", () => {
    for (const lufs of [-14, -16.6, -20]) {
        for (const f of [100, 130, 159]) near(-14 + db(musicLevel(f, [span], "promo", lufs, 30)), lufs - 13);
    }
});

test("promo: never louder than the voice or the original music", () => {
    near(musicLevel(0, [span], "promo", -14, 30), 1);
    near(musicLevel(0, [span], "promo", -10, 30), 1);
    near(-14 + db(musicLevel(0, [span], "promo", -20, 30)), -20);
});

test("promo: 6-frame fades on both sides", () => {
    const at = (f) => musicLevel(f, [span], "promo", -14, 30);
    near(at(94), 1);
    near(at(160), at(130));
    near(at(166), 1);
    near(at(97), (at(130) + 1) / 2);
    near(at(163), (at(130) + 1) / 2);
    assert.ok(at(93) === 1 && at(95) < 1 && at(165) < 1);
});

test("promo: stays low in gaps under 1 second, and comes back up in longer ones", () => {
    const low = musicLevel(130, [span], "promo", -14, 30);
    near(musicLevel(174, [span, { start: 189, end: 250 }], "promo", -14, 30), low);
    near(musicLevel(175, [span, { start: 190, end: 250 }], "promo", -14, 30), 1);
});

test("promo: speech on the first frame", () => {
    near(musicLevel(0, [{ start: 0, end: 30 }], "promo", -14, 30), 10 ** (-13 / 20));
});

test("tutorial: one level, 20 dB below the voice, for the whole video", () => {
    for (const lufs of [-14, -18]) {
        for (const f of [0, 99, 130, 175, 5000]) near(-14 + db(musicLevel(f, [span], "tutorial", lufs, 30)), lufs - 20);
    }
});
```

```python
# tests/test_template.py
import unittest

from helpers import REPO
from voicelib.make import render_voice_ts

TEMPLATE = REPO / "assets" / "template"


class TemplateTests(unittest.TestCase):
    def test_voice_ts_is_what_make_would_write_with_no_lines(self):
        text = (TEMPLATE / "src" / "voice.ts").read_text(encoding="utf-8")
        self.assertEqual(text, render_voice_ts("promo", -14.0, []))

    def test_private_and_cached_files_are_ignored(self):
        for path in (TEMPLATE / "gitignore.txt", REPO / ".gitignore"):
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertIn(".env", lines)
            self.assertIn(".env.*", lines)
        self.assertIn(".voice", (TEMPLATE / "gitignore.txt").read_text(encoding="utf-8").splitlines())

    def test_voice_ts_keeps_its_line_endings_in_git(self):
        self.assertIn("src/voice.ts text eol=lf", (TEMPLATE / ".gitattributes").read_text(encoding="utf-8").splitlines())

    def test_no_env_file_is_in_the_template(self):
        self.assertEqual(list(TEMPLATE.rglob(".env*")), [])


if __name__ == "__main__":
    unittest.main()
```

- [ ] **Step 2: Run the tests and check that they fail**

Run: `node --test tests/narration.test.mjs; python -m unittest discover -s tests -v`
Expected: Node reports `ERR_MODULE_NOT_FOUND`. Python fails `test_template`, because `voice.ts` doesn't exist and the template's `gitignore.txt` is missing the new entries.

- [ ] **Step 3: Write the template code**

Create `assets/template/src/voice.ts` from the Python code, so they always match:

```bash
PYTHONPATH=scripts python -c "from pathlib import Path; from voicelib.make import render_voice_ts; Path('assets/template/src/voice.ts').write_text(render_voice_ts('promo', -14.0, []), encoding='utf-8', newline='\n')"
```

Add these three lines to the end of `assets/template/gitignore.txt`:

```text
.voice
.env
.env.*
```

```ts
// assets/template/src/lib/narration-math.ts
// Narration timing and music level. No imports, so `node --test` can run this file directly.
// lineFrames must give the same results as line_frames() in scripts/voicelib/timing.py (tests/line_frames.json checks both).

export type Span = { start: number; end: number }; // frames in the whole video; end is the first frame after the line
export type Kind = "promo" | "tutorial";

const MUSIC_LUFS = -14; // level of music.wav from compose.py and beats.py
const FADE = 6;
const UNDER: Record<Kind, number> = { promo: 13, tutorial: 20 }; // dB below the voice

const gain = (db: number) => 10 ** (db / 20);

/** [lead, duration] in seconds -> [start frame within the scene, frames]. Adds up in seconds, then rounds once. */
export const lineFrames = (lines: [number, number][], fps: number): [number, number][] => {
    let t = 0;
    return lines.map(([lead, duration]) => {
        t += lead;
        const placed: [number, number] = [Math.floor(t * fps + 0.5), Math.ceil(duration * fps - 1e-6)];
        t += duration;
        return placed;
    });
};

/** Music volume at `frame`. `spans` must be in order. With no lines it's exactly 1. */
export const musicLevel = (frame: number, spans: Span[], kind: Kind, voiceLufs: number, fps: number): number => {
    if (spans.length === 0) return 1;
    const low = gain(voiceLufs - UNDER[kind] - MUSIC_LUFS);
    if (kind === "tutorial") return low;
    const high = Math.min(1, gain(voiceLufs - MUSIC_LUFS));
    let distance = Infinity; // frames to the nearest speech
    spans.forEach(({ start, end }, i) => {
        const next = spans[i + 1];
        const until = next && next.start - end < fps ? next.start : end; // stay low in gaps under 1 second
        distance = Math.min(distance, Math.max(0, start - frame, frame - until));
    });
    return low + (high - low) * Math.min(1, distance / FADE);
};
```

```ts
// assets/template/src/lib/narration.ts
import { scenes, SceneId } from "../timeline";
import { FPS } from "../tokens";
import { VIDEO_KIND, VOICE, VOICE_LUFS, VoiceLine } from "../voice";
import { lineFrames, musicLevel } from "./narration-math";

/** `start` is the line's first frame in its scene, and `from` is its first frame in the whole video. */
export type PlacedLine = VoiceLine & { start: number; from: number; frames: number };

const place = (): PlacedLine[] => {
    const out: PlacedLine[] = [];
    for (const id of new Set(VOICE.map((l) => l.scene))) {
        const scene = scenes[id as SceneId];
        if (!scene) throw new Error(`Narration uses scene "${id}", which isn't in timeline.json. Run voice.py verify.`);
        const lines = VOICE.filter((l) => l.scene === id);
        const spots = lineFrames(lines.map((l): [number, number] => [l.lead, l.duration]), FPS);
        lines.forEach((l, i) => out.push({ ...l, start: spots[i][0], from: scene.from + spots[i][0], frames: spots[i][1] }));
    }
    return out;
};

/** Every narration line, in the order it's spoken. */
export const LINES = place();
const SPANS = LINES.map((l) => ({ start: l.from, end: l.from + l.frames }));

/** Music volume for this frame, before the fade-out. Exactly 1 when there's no narration. */
export const musicGain = (frame: number) => musicLevel(frame, SPANS, VIDEO_KIND, VOICE_LUFS, FPS);

/** The frame in its scene when a line starts. Use it when the line has no word times. */
export const lineFrame = (id: string): number => {
    const line = LINES.find((l) => l.id === id);
    if (!line) throw new Error(`There's no narration line "${id}".`);
    return line.start;
};

/** The frame in its scene when word `n` (from 0) of a line starts. Start visuals 1-2 frames earlier. */
export const wordFrame = (id: string, n: number): number => {
    const start = lineFrame(id);
    const word = LINES.find((l) => l.id === id)?.words[n];
    if (!word) throw new Error(`Line "${id}" has no time for word ${n}. Use lineFrame("${id}") instead of guessing.`);
    return Math.floor(start + word.start * FPS + 0.5);
};
```

- [ ] **Step 4: Run the tests and check that they pass**

Run: `node --test tests/narration.test.mjs && python -m unittest discover -s tests -v`
Expected: Node reports `fail 0`, and Python reports `OK`

- [ ] **Step 5: Checkpoint**

Files: `assets/template/src/voice.ts`, `assets/template/src/lib/narration-math.ts`, `assets/template/src/lib/narration.ts`, `assets/template/gitignore.txt`, `.gitignore`, `tests/narration.test.mjs`, `tests/test_template.py`.
Commit message, if approved: `feat(narration): add line timing and music levels to the template`

---

### Task 10: Play the narration

**Files:**
- Modify: `assets/template/src/timeline.ts`, `assets/template/src/Promo.tsx`

- [ ] **Step 1: Show whether the project has music**

In `assets/template/src/timeline.ts`, replace this comment line:

```ts
//   { "bpm", "music": "generated" | "custom", "style", "scenes": { id: [startBeat, endBeat] } }
```

with:

```ts
//   { "bpm", "music": "generated" | "custom" | "none", "style", "scenes": { id: [startBeat, endBeat] } }
```

Then add this to the end of the file:

```ts
/** "music": "none" means there's no music file, so nothing may load one. */
export const HAS_MUSIC = plan.music !== "none";
```

- [ ] **Step 2: Play the lines and set the music volume**

In `assets/template/src/Promo.tsx`, replace this import:

```tsx
import { scenes, SceneId, TOTAL_FRAMES } from "./timeline";
```

with:

```tsx
import { LINES, musicGain } from "./lib/narration";
import { HAS_MUSIC, scenes, SceneId, TOTAL_FRAMES } from "./timeline";
```

Then replace the whole music `<Audio>` element (keep the comment above it) with:

```tsx
        {HAS_MUSIC && (
            <Audio
                src={staticFile("audio/music.wav")}
                volume={(f) => musicGain(f) * interpolate(f, [TOTAL_FRAMES - 15, TOTAL_FRAMES], [1, 0], { extrapolateLeft: "clamp", extrapolateRight: "clamp" })}
            />
        )}
        {/* narration from src/voice.ts (scripts/voice.py make); with no lines, nothing plays here */}
        {LINES.map((l) => (
            <Sequence key={l.id} from={l.from} durationInFrames={l.frames} layout="none" name={`voice: ${l.id}`}>
                <Audio src={staticFile(l.src)} />
            </Sequence>
        ))}
```

- [ ] **Step 3: Check the types with no lines and with two lines**

In a new scratch project made with `bash scripts/new_project.sh <new short path>`:

Run: `pnpm typecheck`
Expected: no errors.

In that scratch project only, replace the last line of `src/voice.ts` with this, then run `pnpm typecheck` again:

```ts
export const VOICE: VoiceLine[] = [
    { id: "one", scene: "hook", src: "audio/voice/one.wav", lead: 0.3, duration: 1, words: [{ word: "One", start: 0, end: 1 }] },
    { id: "two", scene: "featureA", src: "audio/voice/two.wav", lead: 0.3, duration: 1, words: [] },
];
```
Expected: no errors.

- [ ] **Step 4: Check that a project without narration sounds the same**

In the Task 0 scratch project, copy in the new `src/timeline.ts`, `src/Promo.tsx`, `src/voice.ts` and `src/lib/narration*.ts`. Keep the same music file, then run:

```bash
cd /c/work/narr-base
pnpm exec remotion render Promo out/after.wav --codec=wav --config=audio.config.ts --concurrency=2; echo "exit $?"
ffmpeg -v error -i out/after.wav -map 0:a -f md5 -
```
Expected: `exit 0`, then exactly the same `MD5=` line as in Task 0. If it's different, stop and find out why. Don't accept a "close enough" result.

- [ ] **Step 5: Checkpoint**

Files: `assets/template/src/timeline.ts`, `assets/template/src/Promo.tsx`.
Commit message, if approved: `feat(narration): play narration and lower the music`

---

### Task 11: Documentation

**Files:**
- Create: `references/tutorial.md`
- Modify: `SKILL.md`, `README.md`, `references/audio.md`, `references/intake.md`, `references/motion.md`, `references/qc.md`, `references/pitfalls.md`

Keep every rule that this task doesn't mention. Don't describe Kokoro as available.

- [ ] **Step 1: Write the tutorial guide**

````markdown
<!-- references/tutorial.md -->
# Narrated tutorials

A tutorial teaches one real task. Where these rules conflict with the promo rules, follow these. The rules for
real UI, privacy, honesty, readability, safe areas and the user's device still apply.

## Plan
- Ask what the viewer should be able to do by the end, what they need first (an account, a permission, some
  data), the maximum length, and whether they want quiet music. No music is the default.
- **Cover one task per video.** If there are several, make several videos instead of rushing.
- Use an introduction (the goal, and anything needed first), one scene per step, then a recap. If the brand has
  a logo animation, end on it in full. A marketing CTA isn't needed.
- **Do every step in the real app before writing the script.** Use the exact labels on screen. Never skip a
  required step, or show a result the app doesn't produce. If the app changes, check the steps again.

## Script
- Use one action per sentence, in order. Say where it is, then what to do: "At the bottom, tap Add."
- Aim for at most 2.5 words per second. Put each instruction on its own line in `narration.json`. A step can
  have several lines. Use `lead` to leave time for the action on screen before the next line.
- Set `"kind": "tutorial"`. This leaves 0.8 s after a scene's last line so the result stays visible, and
  keeps any music 20 dB below the voice. If the result needs longer, raise the scene's approved minimum.
- For no music, set `"music": "none"` in `timeline.json` and leave `BEAT_FRAMES` empty. Run `compose.py
  --sfx-only` if you need UI sounds. `bpm` still sets the scene grid: at 120 BPM, a beat is half a second.

## Picture
- Keep the whole action and its result visible, at a speed the viewer can follow. Make each press
  land on its verb. Set `Tap`'s `at` to the verb's `wordFrame`; its press starts 4 f earlier. For other controls,
  start early enough that the press lands on that frame. If there are no word times, `lineFrame` only gives the
  start of the line, so start the line with the action, or let the picture follow the line.
- Use real recordings at normal speed. A long wait can be cut or sped up only if that's clear on screen.
- Use slow zooms to make small controls readable. Never cover the control being explained. Keep the layout
  consistent, so viewers always know where to look.
- **It must work on mute:** give each step a short title, such as "2. Tap Add". Full captions aren't included.
- Skip the promo hook, the 20-30 second length, a proof moment in every scene, fast cuts, and the rules
  that make each scene use a different layout or recipe.

## Long videos
- Approve the voice and stills before the full render. Preview risky sections with
  `pnpm exec remotion render Promo out/part.mp4 --frames=900-1200 --concurrency=2`.
- Time a short section first, then tell the user how long the full render may take. Split renders aren't supported.
- The generated harmony repeats, so it can get repetitive in a long video. A custom track must last the
  whole video, because it isn't looped.

## Checks
- Run `voice.py verify`, then compare every step with the real app one last time.
- Planned pauses can make `motion_check.py` report `FROZEN` or "slideshow-ish". Look at each one and explain it,
  but don't add movement just to remove a warning.
- Give the fresh-eyes reviewer the script and frames. Ask them to list the steps, and flag anything missing,
  unclear, or out of order. They can't hear the audio, so the user still has to approve the voice.
````

- [ ] **Step 2: Update `SKILL.md`**

1. In `description`:
   - After `social video for Reels/TikTok/Shorts/X/YouTube)`, add ` or a narrated step-by-step app or website tutorial`.
   - Replace `and music (generated, or the user's own track beat-synced)` with `optional AI or recorded narration, and music (generated, the user's own track beat-synced, or none for tutorials)`.
   - After `"animate my product"`, add `, want a narrated app tutorial or how-to video`.
   - Replace `README GIFs, bug-report screen recordings, or narrated tutorials.` with `README GIFs or bug-report screen recordings.`
2. Replace `This skill turns a real product into a 15–60 s motion-graphics promo using Remotion (React → MP4).` with:

   ```markdown
   This skill turns a real product into a motion-graphics promo or a narrated tutorial using Remotion (React → MP4).
   **For tutorials, read `references/tutorial.md` first.** Its rules replace the promo rules where they conflict.
   ```
3. Replace the paragraph that starts `Length: default 20–30 s.` with:

   ```markdown
   Promo length: default 20–30 s. Use 15 s for a single-feature ad (see `motion.md` §2). Go longer when the user asks
   or wants several features explained. The extra time goes to a morph chain (`motion.md` §5, recipe 12), more
   explanation and the end logo animation, not to longer holds. Tutorials are as long as the task needs. There's no
   fixed limit, but agree a maximum length for each narrated video.
   ```
4. Replace `The user approves at **two checkpoints**: the storyboard, and the` and the next line's `stills.` with `The user approves the storyboard and the stills. With narration, they also listen to and approve the voice **before** scenes are built.` Keep the rest of that paragraph. In the storyboard section, replace `skip both checkpoints` with `skip the checkpoints`. Then add this to that note: `Usage rules still apply. ElevenLabs needs a character limit approved upfront. If nobody has listened to the voice, say so clearly in the final report, and list any words to check.`
5. In section 1, add `promo or tutorial, maximum length, narration (tutorials always have it),` before `music (generated`. Then add: `For narration, follow "Narration" in references/audio.md.`
6. In section 3, after the seam sentence, add: `With narration, add a column for the spoken lines. They and the headline make the same point in different words. Tutorials use the step plan in references/tutorial.md instead.`
7. Add this after section 3:

   ```markdown
   ### 3b. Voice (narrated videos only; checkpoint)
   Scaffold the project first (section 4), because that replaces `timeline.json` and `src/beats.ts`. For a custom
   track, run `beats.py` next, then change only `scenes`. Follow "Narration" in `references/audio.md`: write
   `narration.json`, then run `voice.py check` and `voice.py make`. **The user listens to the voice before you build
   any scenes.** You can't hear it, so never say it sounds good. After they approve it, run `voice.py fit`, update
   `timeline.json` (and any music cues `fit` lists), then run `voice.py verify`.
   ```
8. At the start of section 4's code block, add the comment `# skip this if you already scaffolded the project in 3b`. In section 5, replace `### 5. Stills (checkpoint 2)` with `### 5. Stills (checkpoint)`.
9. At the end of section 6, add: `With narration, do this after voice.py fit. For a custom track or no music, run only compose.py --sfx-only, because plain compose.py can replace the user's track.`
10. In section 7, add: `With narration, run voice.py verify before rendering. Afterwards, run voice.py master out/promo.mp4 out/promo-final.mp4 and run the checks on the mastered file.`
11. In section 8, add: `For narration, name the voice and its source, and say what nobody has listened to. For ElevenLabs Free, suggest a title that includes "elevenlabs.io" or "11.ai". Say that the video is for personal, non-commercial use only, and that its narration must be replaced before any commercial use, even after upgrading.`
12. Add these to "Non-negotiables":

    ```markdown
    - **Voice rights.** ElevenLabs Free audio is never used commercially. Ask what each video is for, and follow
      `voice.py`'s usage rules. Never relabel audio, edit `voice.lock.json` or look for other ways around them.
      Use only recordings the user has the right to use.
    - **API keys.** Never open, print, copy or commit any `.env*` file, and never ask for a key in chat. The ElevenLabs
      key goes only in the environment or the `.env` next to `SKILL.md`. **Never put it in a project's `.env*` file:**
      Remotion can expose every value there. Explain this before anyone starts Studio or renders. Run Remotion
      from the project, never the skill folder. Never spend more ElevenLabs characters than the user approved.
    ```
13. In "Reference map", add `references/tutorial.md` (planning, writing and checking tutorials). Add `voice.py` (with its code in `voicelib/`) to the scripts. Add `voice.ts`, `lib/narration.ts` and `lib/narration-math.ts` to the template list.

- [ ] **Step 3: Update `references/audio.md`**

1. Below the first `timeline.json` example, add: ``For a tutorial without music, use `"music": "none"` and keep `BEAT_FRAMES` empty.``
2. In "Mastering the final mix", replace everything from `When re-mastering the whole mix yourself` to `near −13).` with: ``To re-master a narrated mix, use `voice.py master`. For other mixes, measure the loudness, then use fixed gain and a limiter: `volume=<gain>dB,aresample=192000,alimiter=limit=0.79:level=disabled:latency=1,aresample=48000`, with `-c:a aac -b:a 320k -ar 48000`. Don't use `loudnorm` here, even with `linear=true`: it can switch to dynamic gain, raise the peaks, and change the sample rate. Without `latency=1`, the limiter delayed the test audio by 5 ms.`` Keep the advice before and after it.
3. Replace the whole `## Optional: voice-over` section with:

````markdown
## Narration
One narrator, from ElevenLabs or the user's own audio files. Promos must still make sense on mute. For tutorials,
read `tutorial.md` too. Never ship the computer's built-in text-to-speech. Narration is English only for now.

**1. Ask what the video is for.** Any video for a business, a client, or a product that earns money (including from a
paid tier or ads) is `commercial`, even if the video itself earns nothing. If unsure, use `commercial`.

| Source | Use |
|---|---|
| ElevenLabs Free | Personal, non-commercial videos only. The published **title** must include "elevenlabs.io" or "11.ai". Upgrading later doesn't cover this audio |
| ElevenLabs paid plan | Personal or commercial, if the audio was made while the plan was paid. Check the current terms |
| The user's own recording | Whatever they have the rights for; ask once |

Plans change, so check ElevenLabs' current terms. Tell the user that the script is sent to ElevenLabs, and never
put personal or customer data in it.

**2. Set up ElevenLabs (once).** The user creates a key that can only access Text to Speech, with a credit limit if
their account offers one. In their own editor, they put it in the `.env` next to `SKILL.md`, as
`ELEVENLABS_API_KEY=...`. They can also set that name in their environment, which is used first. **Never open any
`.env*` file or ask for the key in chat.** If the skill folder is in a Git repo, Git must ignore its `.env`, or `voice.py` stops.

**Explain this before anyone starts Remotion Studio or renders: never put the key in the project's `.env`, `.env.local`
or any other `.env*` file, even if Git ignores it.** Remotion loads the project's `.env` (or `.env.local` if there's
no `.env`) and can expose every value to the pages it renders. Studio also writes the values into its page, and other
devices on the network may be able to open that page. Choosing a different env file for Remotion isn't a full fix.
- **If Studio or a render has already run with the key in the project**, the user must create a new key, revoke the
  old one, remove the key from the project and put the new one next to `SKILL.md`. If neither has run, they move
  the key there.
- `make` stops before sending anything if it needs the key and finds one in the project's `.env` or `.env.local`. `verify`
  and `master` also stop. **None of them can stop someone running Remotion directly**, so don't rely on them to catch this first.
- **`check`, `fit` and a `make` that needs no key don't run this check.** If they succeed, that doesn't mean the project is
  safe to use with Remotion. The check also can't find the key under another name.
- If the name is in the file but there's no key, the user should remove the whole `ELEVENLABS_API_KEY` entry in their own
  editor. The command can still stop for an entry that looks blank, such as `ELEVENLABS_API_KEY:` directly above another
  setting. Never open the file for them.
- Run Remotion from the project, never the skill folder. The project and skill folders must be separate.
- Never give a variable that holds this key a name starting with `REMOTION_`, because Remotion shares those too.

Default and Voice Library voices may not work on Free. One user's saved Voice Design voice
worked on Free in December 2026, but that doesn't mean it will work on every account. Saving a voice gives it an
ID, which isn't secret. Test a new setup with one short line, and ask before sending it.

**3. Write `narration.json`** in the project, with a minimum length for **every** scene:
```json
{
  "kind": "promo", "use": "personal",
  "provider": "elevenlabs", "plan": "free", "voice": "<voice id>", "model": "eleven_v4",
  "approved": { "maxSeconds": 30, "minSceneSeconds": { "hook": 2.5, "featureA": 4.5, "featureB": 3.5, "end": 3.5 } },
  "lines": [
    { "id": "hook", "scene": "hook", "text": "Know where every dollar goes." },
    { "id": "files", "scene": "featureA", "text": "Acme files your receipts.", "say": "Ack-mee files your receipts.", "lead": 0.5 }
  ]
}
```
- `lead` is the silence before a line: after the scene starts, or after the line before it. `say` fixes
  pronunciation. A scene can have several lines. Changing a line's `id` makes new audio, which costs credits.
- `plan` is the plan **when the audio was made**. Only change the `approved` lengths when the user approves them.
- **Your own files:** use `"provider": "file"`, set `source` to `recording`, `elevenlabs` or `other`, and add a
  `file` to each line. ElevenLabs website audio also needs `plan`, and follows the same limits. `words` (a list of
  `{ "word", "start", "end" }`, in seconds) is optional. Without it, match visuals to whole lines.
- Write for the ear: short words, one clause per **line**, and numbers written as they're spoken. Aim for at most 3 words
  per second in a promo, or 2.5 in a tutorial. Make a promo's main claim in the first 10 seconds.
- The headline and the spoken line make the same point in different words, never two different claims.

**4. Make it** from the project folder, using `python <skill>/scripts/voice.py`:
- `check` shows what's needed and how many characters it would send. This isn't a credit estimate.
- `make --max-chars N` uses the number the user approved. Your own files don't need it. Unchanged lines are reused.
  `--redo <id>` makes another take (which uses more characters), and `--take <id>=1` switches back for free.
- **`--max-chars` is the limit for one run, and only covers the work the user approved.** It isn't extra approval for
  later edits, retakes or retries. Get approval for any new characters.
- If a run fails, read the whole error before you do anything else, then use the table below. **If it says a request may
  have used credits, stop and ask the user.** Never repeat that command, or any other that needs new audio, until they approve.
- Give the user the WAV paths, and wait for their approval. Ask them to check names and unusual words.
- `fit` suggests scene lengths and changes nothing. If the video is too long, shorten the script.
- `verify` runs the final checks. Run it again whenever the script, audio, music or scenes change.

**Keep both `.voice/` and `voice.lock.json`.** `.voice/` (git-ignored) holds Free records as well as audio. If you delete
it, you lose those records and have to pay to remake the takes. Commit `voice.lock.json`, and never edit or delete
it. If you restore it from Git, keep `.voice/` and run `make` before `verify` or `master`.

**The checks can't catch everything.** They can't detect a wrong first answer, so don't guess the plan. They also
can't detect deleted or edited records, a new project, re-encoded audio, or Free records missing from a fresh clone
without `.voice/`. Incomplete Free audio whose hash was never recorded can't be recognised if it's moved out and imported
under the wrong label. Never use any of these to get around the rules.

**5. Match visuals to words.** `wordFrame(id, n)` and `lineFrame(id)` in `lib/narration.ts` give frames from the
scene's start. Text and reveals lead their word by 1–2 f. Make each press land on its verb: set `Tap`'s `at` to the verb's frame; its press starts 4 f earlier. For other controls, start early enough that the press lands on that frame.
Before relying on v4's word times, compare at least 10 clear word starts with the waveform. If any are more than
100 ms out, use `lineFrame`.

**6. Mix.** The music level is automatic:
- **Promos:** 13 dB below the voice under speech, and never louder than the voice between lines.
- **Tutorials:** 20 dB below the voice throughout, or no music.

Sound effects aren't lowered automatically, so put them between lines or turn them down. Put a promo's payoff
sound in the pause before the line that names it. After rendering, use `voice.py master in.mp4 out.mp4`. If it says
the mix is clipped, lower the mix or sound effects, and render again.

| Problem | Fix |
|---|---|
| `ELEVENLABS_API_KEY isn't set` | The user checks that the `.env` next to `SKILL.md` is saved and has their key. **Never put it in the project** |
| `Remotion can expose every value in this file` | Nothing was sent. **Don't start Studio or render.** In their own editor, the user removes the whole `ELEVENLABS_API_KEY` entry from the project file named in the error, even if there's no key. If there's a key, they put it in the `.env` next to `SKILL.md`. If Studio or a render has run with it in the project, they create a new key, revoke the old one, and put the new one there instead. Never open either file or ask for the key |
| The project's `.env` or `.env.local` `can't be read` | Nothing was sent. The user checks the file named in the error, and makes sure it doesn't have the key. Never open it yourself |
| `Use a separate project` | Move the video project out of the skill folder, or make a new one with `new_project.sh`. Never run Remotion from the skill folder |
| Git doesn't ignore the skill's `.env` | Add `.env` to the `.gitignore` named in the error. Never skip this check, or move the key to the project |
| `insufficient_credits` | Ask the user to check their account and the key's limit |
| `voice_access_denied` or `subscription_required` | The plan may not allow that voice. Ask the user; never try to get around it |
| No word times | Use `lineFrame`. Never guess |
| `voice.py fit` says the video is too long | Shorten the script and make the changed lines again. Don't speed up the voice |
| The audio or a WAV is already recorded as Free | Make new audio, with the user's approval for any new characters. Never relabel it |
| Audio is saved as made on a paid plan, but the project says `free` | Nothing was sent. Ask which is right. If **all** this project's ElevenLabs audio was really made on Free, use `make --correct-to-free`. It's free but can't be undone. If it really was paid, set `plan` back to `paid`, or start a new project for Free audio |
| A request **may have used credits** (a timeout, dropped connection, killed run or `sending.json` error) | Never repeat the command, and never move or delete `.voice/sending.json` without the user's approval. Ask them to check their ElevenLabs usage or history, and tell them how many characters a new request needs. **Only after they approve:** move only the `sending.json` at the path in the error out of the project (don't delete it), then run the approved command with `--max-chars` set to the approved number. Moving it can't recover lost audio or refund credits. Until then, runs that need new audio stop. `make` still works if it only uses saved takes, `--take`, your own files or `--correct-to-free`, unless an API take is incomplete |
| New audio arrived and was **fully saved** ("Already made"), but the run failed | If the error says to run plain `make`, fix the problem, then run it **without `--redo`**. It uses that audio with no new requests for those lines. If other lines need new audio, get approval first. If the error also says a request may have used credits, follow that row instead. If a take can't be used, follow that row instead |
| New audio arrived but is **incomplete or wasn't saved** | Keep everything, including the take's folder and `sending.json`, and ask the user. If they approve a new request, move only the incomplete folder named in the error (if there is one) out of the project. This loses whatever audio and labels it holds. Move `sending.json` out too if it's there. Never import that audio under another label |
| A take **can't be used** (silent or can't be read) | Nothing was deleted, and plain `make` won't fix it. If the error suggests an older take, use that exact `--take <id>=<n>`. For your own file, replace it, then run `make`. Otherwise, ask the user before changing the script or sending anything. Don't use `--redo` to get around a waiting take |
| `--correct-to-free` **didn't finish** | Close any locked file. Keep the same ElevenLabs settings, with `"plan": "free"` and `"use": "personal"`, then run `make --correct-to-free` again. Don't run plain `make`, change to `paid`, or delete `.voice/correcting-to-free`. If a file is damaged, follow that row first |
| `make` is **already running** | Wait for the other run. Never delete `.voice/run.lock`; a leftover file doesn't block anything |
| A file in `.voice/` **is damaged** | Use the exact path in the error, and repair or restore that file first. If you can't, tell the user what moving it would lose, and move only what the error names after they agree. **A choice:** loses which take was chosen. **A take's folder:** loses its audio (an API take may cost credits to replace) and maybe the record that it was made on Free. **`import.json`:** loses a backup of where that audio came from. **`sending.json`:** follow the "may have used credits" row. **`sources.json`:** never move or delete it; if it can't be repaired, stop and ask. Never relabel audio, or import it under another label |
| `voice.lock.json` is damaged | Nothing was sent. Restore it from Git and keep `.voice/`, then run `make` before `verify` or `master`. Never delete it |
| `can't use <file>` | Close it in other programs, such as an audio player. If the error says to, run plain `make`. Finished takes are kept, so don't use `--redo` for them again. If `--correct-to-free` stopped, follow that row instead |
| The music wasn't generated for this timeline | Run `compose.py` again |
| A file changed after the video was rendered | Render the video again. This check can't catch every old render, so always do this after a change |
| This recording's peaks are too high | Use a cleaner recording |
| `the skill's .env must be saved as UTF-8` | The user saves the `.env` next to `SKILL.md` again as UTF-8 in their editor |
````

- [ ] **Step 4: Update the other guides**

- `references/intake.md`:
  - Replace brief question 4 with: ``4. **Promo or tutorial, and how long?** Promos default to 20–30 s, or 15 s for a single-feature ad. Longer is fine if asked. For a tutorial, agree a maximum length, ask what the viewer should be able to do by the end, and read `tutorial.md`.``
  - In question 2, replace `Push back on more than 6 in 30 s.` with `For a 30 s promo, push back on more than 6. A tutorial covers one task.`
  - In question 5, add `(c) No music, the default for tutorials.`
  - Add this after question 7: ``8. **Narration?** Optional for promos, and always included in tutorials. If they want it, ask what the video is for, who will provide the voice, and which ElevenLabs plan they use, if any. Follow "Narration" in `audio.md`. Never ask for an API key.``
- `references/motion.md`, at the end of §2, add: ``- **Longer promos:** give each extra section a new idea, repeat the hit-and-stillness rhythm, and keep the reading holds. With narration, `voice.py fit` sets each scene's minimum length, so a scene can be longer than these plans. Tutorials follow `tutorial.md`.``
- `references/qc.md`:
  - At the end of "Loop", add: `For tutorials, follow the checks in tutorial.md. Planned pauses may cause FROZEN or "slideshow-ish" warnings. Review and explain each one. Promo-only scoring rules for varied layouts and striking moments don't lower a tutorial's score.`
  - At the end of "Audio checks", add:

    ```markdown
    - **Narration:** `voice.py verify` passes, and the mastered file has AAC (`aac`), 48 kHz, made by `voice.py master` (`-b:a 320k`). `ffprobe` should show no more than about 330 kb/s. Speech-only or quiet audio can be much lower, which is fine. Overall loudness
      can't show whether the music is too loud, so compare the voice and music separately. Between lines, compare the music
      with the level of the spoken sections, not with silence. Check that effects don't cover any words. Measurements can't judge how natural the voice sounds
      or whether words are said correctly, so report whether the user has listened.
    ```
- `references/pitfalls.md`: add a "Narration" section:

  ```markdown
  ## Narration
  - Don't run the scripts with `python -I`. It hides numpy and scipy when they're installed for the user only.
  - A parent folder, even the user's home folder, can be a Git repo. Give each video project its own repo
    (`new_project.sh` does this). If `voice.py` says Git doesn't ignore the skill's `.env`, fix the `.gitignore` named in the error.
  - Never put the ElevenLabs key in a project's `.env*` file. Remotion can expose it, even if Git ignores the file.
    Follow "Set up ElevenLabs" in `audio.md` before starting Studio or rendering.
  - Older projects need the template's `.gitattributes` line before they add narration. Otherwise, a Windows clone
    can change the line endings in `voice.ts`, and `verify` fails.
  - Don't include `.env` in a ZIP, `.skill` package or installed copy. Git ignoring it doesn't keep it out of those.
  ```
- `README.md`:
  - In the first paragraph, replace `promo videos for apps and websites` with `promo videos and narrated tutorials for apps and websites`.
  - After the Music step, add a Narration step and renumber the QC step:

    ```markdown
    6. **Narration (optional for promos, included in tutorials):** one voice, made with your ElevenLabs account or from
       your own recordings. Scenes are timed to the voice, and the music stays below it. You approve the voice before any
       scenes are built, and no text is sent to ElevenLabs without a character limit you've approved.
    ```
  - In "Requirements", replace `(for music)` with `(for music and narration)`. Add ``- Optional: an ElevenLabs account and API key, set as an environment variable or saved in the git-ignored `.env` next to `SKILL.md`. Never put the key in a video project's `.env*` file, because Remotion can expose it``.
  - In "What's inside", add `tutorials` to the references, `voice.py` and `voicelib/` to the scripts, and narration to the template. Also add `tests/`, with its commands: `python -m unittest discover -s tests` and `node --test tests/narration.test.mjs` (this needs a Node version that runs TypeScript files directly).
  - In "Notes", add: `ElevenLabs Free audio is for personal, non-commercial use only, and the published title must include "elevenlabs.io" or "11.ai". Upgrading later doesn't cover audio made on Free. Check ElevenLabs' current terms.`

- [ ] **Step 5: Check the documentation**

Run: `grep -rnE 'narrated tutorials\.$|15–60 s|two checkpoints|skip both checkpoints|checkpoint 2|LRA=7:linear=true|sidechaincompress' SKILL.md README.md references; grep -rniE 'kokoro' SKILL.md README.md references scripts assets tests | grep -v 'scripts/voicelib/config.py\|scripts/voicelib/make.py\|tests/test_'`
Expected: no output. Then reread every changed section in full. Use `python scripts/voice.py --help` to check each command in the docs, and make sure every file they mention exists.

- [ ] **Step 6: Checkpoint**

Files: `references/tutorial.md`, `SKILL.md`, `README.md`, `references/audio.md`, `references/intake.md`, `references/motion.md`, `references/qc.md`, `references/pitfalls.md`.
Commit message, if approved: `docs: add narration and tutorials`

---

### Task 12: Full tests with real audio and video

**Files:** none in the repo, except for adding results to the spec. Use new scratch projects with short paths. Use the `file` source with Windows speech: these are **tests only** and are never shipped. They don't use any credits.

The template's example scenes need real captures. In each scratch project, replace the scenes in `Promo.tsx` with plain `AbsoluteFill` scenes that show the scene name on a coloured background. Keep the `Audio`, `Sequence` and `Camera` code as it is. Windows can make each line of speech:

```powershell
Add-Type -AssemblyName System.Speech; $s = New-Object System.Speech.Synthesis.SpeechSynthesizer; $s.SetOutputToWaveFile("C:\work\narr-promo\in1.wav"); $s.Speak("Acme files your receipts."); $s.Dispose()
```

- [ ] **Step 1: Test a narrated promo**

1. Make a promo of about 20 seconds with generated music, one line in each of three scenes, and sound effects. Leave at least one gap of 2 seconds or more between lines.
2. Run `check`, `make` and `fit`, and update `timeline.json`. Then run `compose.py` and `verify`.
3. Render it once at `--concurrency=2`, then run `master`.
4. Render three audio-only WAVs with the Task 0 WAV options: the full mix, the voice only (remove the music and effects) and the music only (remove the voice `<Audio>` elements and effects, but keep `musicGain`). Make these changes in the scratch project only.

Check that:
- each line starts within 1 frame of its place in `LINES`, after allowing for the silence kept at the start of its WAV. Measure this in the voice-only WAV;
- under speech, the music is 12–14 dB below the voice, within 1 dB. Measure LUFS over the same spoken sections of both WAVs. In gaps of 2 seconds or more, the music is no louder than the voice, within 1 dB. The voice-only WAV is **silent** there, so compare the music with the voice-only WAV's spoken sections joined together. Leave out the music fades;
- the full mix peaks below 0 dB before mastering;
- the final MP4 is between −14.5 and −13.5 LUFS, with a true peak of −1 dB or lower. Its audio is AAC (`aac`), 48 kHz, made by `voice.py master` (`-b:a 320k`). `ffprobe` should show no more than about 330 kb/s. Speech-only or quiet audio can be much lower, which is fine. Its video stream MD5 matches the render.

If a music measurement fails, find out whether the cause is the code or the music getting louder and quieter naturally. Report it, but don't change the target to make it pass.

- [ ] **Step 2: Test a mix that needs to be louder**

Lower the full test MP4 by 4 dB with ffmpeg, copy its video stream unchanged and save it under a new name. Run `master` on it.
Expected: it passes the same final checks.

- [ ] **Step 3: Test a long tutorial**

1. Make a tutorial of at least 90 seconds, with at least five steps and several lines in at least two of them. Set `"music": "none"`, and make sure the project has no `music.wav`.
2. Run `check`, `make` and `fit`, update the timeline, then run `verify`.
3. Render 5 seconds with `--scale=0.5 --concurrency=2`, and time it. **Use that to estimate the full render time, and ask the user before starting it.**
4. If they agree, render it at `--scale=0.5 --concurrency=2`, then run `master`. Check that the first and last lines start at the right times, and record the render time.
5. Change to quiet generated music. Run `fit`, update the timeline, then run `compose.py` and `verify`. Render **only the audio** as voice-only and music-only WAVs, using the Task 0 WAV options. Check two things. **Gain:** in every section, including each gap, the music-only WAV must be the expected gain below the same part of `music.wav`, after Remotion's volume rounding, within 0.7 dB. **Level:** under speech, and across all gaps of 2 s or more together, the music must be 20 dB below the voice, within 2 dB. Compare gaps with the spoken sections of the voice-only WAV joined together, not with silence. Report each gap's level, but don't fail one on that alone: the music's own level changes from gap to gap. Record the render time.

- [ ] **Step 4: Run every test again**

Run: `python -m unittest discover -s tests -v && node --test tests/narration.test.mjs && git check-ignore -q .env && git ls-files .env && git status --short`
Expected: all tests pass, `git ls-files` prints nothing, and status shows only this plan's files.

Before **any** commit, also check that the voice ID isn't in a file that will be committed, including those in `docs/`.
Get the ID from the user's private notes, outside the repo, and never put it in a command, script or file in the repo.
Check only the files listed for that commit, skip every `.env*` file, and report only "found" or "not found". Check for parts of it too.

- [ ] **Step 5: Test a real script with the user's voice (needs their approval)**

Write a short tutorial script of 30–60 words for the user's app, using steps checked in the real app. Show them the script and its exact character count. **Send nothing until they approve both.** Then run `make --max-chars <approved number>` with `eleven_v4`, and ask them to listen.

Compare at least 10 clear word starts with the waveform. If any are more than 100 ms out, use `lineFrame` for v4 visuals, and say so in the results. Add these results to the spec, along with the results from Steps 1–3. Don't add the script if it's private, and never add the voice ID.

- [ ] **Step 6: Final review**

Ask an **Opus** subagent (`model: opus`) for an adversarial, read-only review of the whole change against the spec. Tell it never to open `.env` or call ElevenLabs. Fix the problems it finds, and run Step 4 again. Only then report the work as finished, including anything that wasn't tested.

Ask the user separately before doing any of these: committing, pushing, updating `~/.claude/skills`, or making a release. Never copy `.env` into the installed skill or a package, and never overwrite or delete one that's already there.

---

## After this plan

Kokoro needs the user's approval for Gate B's licence check and large download. Once Gate B passes, write its plan from the real test results. That plan adds `scripts/voice_kokoro.py` and a Kokoro path in `make`, and updates the docs. It can reuse `timing.py`, `audio.py`, `verify.py`, `mastering.py` and the template code as they are.
