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


def master(cfg: Config, skill: Path, src: Path, dst: Path):
    verify(cfg, skill)
    check_render(cfg, src)
    return master_file(src, dst)
