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

from voicelib.common import VoiceError, file_problem
from voicelib.config import TAIL, WORDS_PER_SECOND, check_usage, free_notice, load_config
from voicelib.make import correct_to_free, line_key, load_made, make, pending, why_make_would_stop
from voicelib.mastering import master
from voicelib.music import check_music
from voicelib.store import Preview
from voicelib.timing import fit, load_grid
from voicelib.verify import verify

SKILL = Path(__file__).resolve().parent.parent


def take_option(text: str):
    id_, sep, n = text.partition("=")
    if not sep or not n.isdigit() or int(n) < 1:
        raise argparse.ArgumentTypeError("use ID=N, such as intro=1")
    return id_, int(n)


def do_check(cfg) -> None:
    store = Preview(cfg.root)
    todo = pending(cfg, store)
    for line in cfg.lines:
        recovers = store.recovers(line.id, line_key(cfg, line), cfg.plan)
        status = "needs audio" if line in todo else "saved"
        if recovers:
            status += f" (make will recover take {', '.join(map(str, recovers))} without sending anything)"
        print(f"  {line.id} ({line.scene}): {status}, {len(line.spoken)} characters")
    if cfg.provider == "elevenlabs":
        chars = sum(len(l.spoken) for l in todo)
        print(f"make would send {chars} characters to ElevenLabs. Retakes would add more. This isn't a credit estimate.")
    problem = why_make_would_stop(cfg, store, todo)
    if problem:
        print("make will stop before sending anything:", problem)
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
            for line in cfg.lines:  # nothing is read here: an error now could lead to a retake that isn't needed
                print("  ", cfg.root / "public" / "audio" / "voice" / f"{line.id}.wav")
        elif args.cmd == "fit":
            do_fit(cfg)
        elif args.cmd == "verify":
            for warning in verify(cfg, SKILL):
                print("WARNING:", warning)
            print("verify: ok")
        else:
            lufs, peak = master(cfg, SKILL, args.input, args.output)
            print(f"saved {args.output}: {lufs:.1f} LUFS, peak {peak:.1f} dB")
    except VoiceError as e:
        print(f"voice.py: {e}", file=sys.stderr)
        return 1
    except OSError as e:
        print(f"voice.py: {file_problem(e)}. Close it in other programs, then try again", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
