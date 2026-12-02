# tests/test_audio.py
import subprocess
import tracemalloc
import unittest
from unittest import mock

import numpy as np
from scipy.ndimage import minimum_filter1d, uniform_filter1d
from scipy.signal import resample_poly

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

    def test_working_in_blocks_gives_the_same_peaks_and_limiting(self):
        x = speechlike(0.5, 1.5)
        x[[0, 999, 1000, 1001, 1999, 2000, -1]] = [2, -3, 3, -2, 2.5, 2.5, -2]  # peaks at block edges and both ends
        for size in (1000, 4801, len(x) - 1, len(x)):
            for n in (1, 500, 1000, 2001, len(x)):
                with self.subTest(size=size, n=n), mock.patch.object(audio, "BLOCK", size):
                    y = x[:n]
                    peaks = np.abs(resample_poly(y, 4, 1)[: n * 4].reshape(-1, 4)).max(axis=1)
                    np.testing.assert_allclose(audio._true_peaks(y), peaks, rtol=1e-12, atol=1e-12)
                    self.assertAlmostEqual(audio.peak_db(y), 20 * np.log10(peaks.max()), places=9)
                    need = np.minimum(1.0, 10 ** (audio.CEILING / 20) / np.maximum(peaks, 1e-12))
                    expected = y * uniform_filter1d(minimum_filter1d(need, 481), 481)
                    np.testing.assert_allclose(audio._limit(y), expected, rtol=1e-9, atol=1e-12)

    def test_memory_grows_slowly_with_length(self):
        def peak(seconds):
            x = speechlike(seconds)
            tracemalloc.start()
            try:
                audio.level([x])
                return tracemalloc.get_traced_memory()[1]
            finally:
                tracemalloc.stop()

        self.assertLess((peak(24) - peak(12)) / 12, 1_200_000)  # bytes for each extra second


if __name__ == "__main__":
    unittest.main()
