# tests/test_mastering.py
import os
import re
import subprocess
import unittest
from unittest import mock

import numpy as np
from scipy.signal import correlate

from helpers import ProjectCase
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
        make(load_config(self.root), self.skill)
        return load_config(self.root)

    def test_master_runs_verify_first(self):
        cfg = self.project()
        src = self.video(speechlike(16.0, 0.4))
        (self.root / "public/audio/voice/intro.wav").unlink()
        with self.assertRaisesRegex(VoiceError, "intro.wav"):
            mastering.master(cfg, self.skill, src, self.root / "out.mp4")
        self.assertFalse((self.root / "out.mp4").exists())

    def test_master_refuses_old_or_partial_renders(self):
        cfg = self.project()
        with self.assertRaisesRegex(VoiceError, "whole video"):
            mastering.master(cfg, self.skill, self.video(speechlike(5.0, 0.4), "part.mp4"), self.root / "a.mp4")
        src = self.video(speechlike(16.0, 0.4), "full.mp4")
        mastering.master(cfg, self.skill, src, self.root / "b.mp4")
        made = src.stat().st_mtime
        make(cfg, self.skill)  # nothing changed, so the render is still good
        mastering.check_render(cfg, src)
        os.utime(self.root / "src" / "tokens.ts", (made + 10, made + 10))
        with self.assertRaisesRegex(VoiceError, "tokens.ts"):
            mastering.master(cfg, self.skill, src, self.root / "c.mp4")

    def test_master_refuses_renders_older_than_the_timeline_or_public_files(self):
        cfg = self.project()
        src = self.video(speechlike(16.0, 0.4), "full.mp4")
        made = src.stat().st_mtime
        mastering.check_render(cfg, src)
        for name in ("timeline.json", "public/audio/voice/intro.wav", "public/captures/home.png"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if not path.exists():
                path.write_bytes(b"image")
            with self.subTest(name=name):
                os.utime(path, (made + 10, made + 10))
                with self.assertRaisesRegex(VoiceError, f"^{name} changed"):
                    mastering.master(cfg, self.skill, src, self.root / "out.mp4")
                os.utime(path, (made - 10, made - 10))
        mastering.check_render(cfg, src)

    def test_the_index_comes_first_so_the_video_can_start_quickly(self):
        dst = self.root / "out.mp4"
        mastering.master_file(self.video(speechlike(2.0, 0.3)), dst)
        data, boxes, at = dst.read_bytes(), [], 0
        while at < len(data):
            size, kind = int.from_bytes(data[at : at + 4], "big"), data[at + 4 : at + 8]
            boxes.append(kind)
            at += int.from_bytes(data[at + 8 : at + 16], "big") if size == 1 else size or len(data)
        self.assertLess(boxes.index(b"moov"), boxes.index(b"mdat"))

    def test_a_high_peak_lowers_the_next_limit(self):
        src, limits, real = self.video(speechlike(2.0, 0.3)), [], mastering.run_ffmpeg

        def note(args, *rest):
            limits.extend(float(m) for a in args for m in re.findall(r"alimiter=limit=([\d.]+)", str(a)))
            return real(args, *rest)

        results = [(-20.0, -5.0), (-14.0, -0.5), (-14.0, -0.9), (-14.0, -1.5)]
        with mock.patch.object(mastering, "run_ffmpeg", note), mock.patch.object(mastering, "measure_file", side_effect=results):
            mastering.master_file(src, self.root / "out.mp4")
        self.assertEqual(len(limits), 3)
        self.assertAlmostEqual(limits[1], limits[0] * 10 ** (-0.7 / 20), places=3)
        self.assertAlmostEqual(limits[2], limits[1] * 10 ** (-0.3 / 20), places=3)


if __name__ == "__main__":
    unittest.main()
