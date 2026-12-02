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
BLOCK = 3 * SR  # true peaks use a lot of memory, so they're worked out a few seconds at a time


class MissingTool(VoiceError):
    """ffmpeg can't be run, so this says nothing about the audio."""


def run_ffmpeg(args: list, data=None) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(["ffmpeg", "-hide_banner", "-nostats", *args], input=data, capture_output=True)
    except FileNotFoundError:
        raise MissingTool("ffmpeg isn't installed or isn't on PATH") from None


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
                    "-f", "null", "-"], memoryview(x.astype(np.float32)).cast("B"))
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


def _in_blocks(x: np.ndarray, pad: int, process) -> np.ndarray:
    """The same as process(x), if each result only depends on the `pad` samples on either side of it."""
    out = np.empty(len(x))
    for a in range(0, len(x), BLOCK):
        start, size = max(0, a - pad), min(BLOCK, len(x) - a)
        out[a : a + size] = process(x[start : a + size + pad])[a - start : a - start + size]
    return out


def _true_peaks(x: np.ndarray) -> np.ndarray:
    def peaks(part: np.ndarray) -> np.ndarray:
        return np.abs(resample_poly(part, 4, 1)[: len(part) * 4].reshape(-1, 4)).max(axis=1)

    return _in_blocks(x, 64, peaks)  # resample_poly uses 10 samples on either side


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

    def limit(part: np.ndarray) -> np.ndarray:
        need = np.minimum(1.0, 10 ** (CEILING / 20) / np.maximum(_true_peaks(part), 1e-12))
        return part * uniform_filter1d(minimum_filter1d(need, 2 * half + 1), 2 * half + 1)

    return _in_blocks(x, 2 * half + 64, limit)


def level(lines: list):
    """Uses one gain for every line, then limits the peaks. Returns (lines, final LUFS)."""
    joined = np.concatenate(lines)
    lufs, _ = measure(joined)
    if not math.isfinite(lufs) or lufs < -60:
        raise VoiceError("the voice is too quiet or too short to measure")
    joined *= 10 ** (gain_for(lufs, peak_db(joined)) / 20)
    y = _limit(joined)
    del joined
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
