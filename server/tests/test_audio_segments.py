"""Audio splitting without calling OpenAI."""

from __future__ import annotations

import array
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

from action_recorder_server.services.audio_segments import (
    choose_window_seconds,
    find_tool,
    iter_spans,
    probe_duration,
    split_audio,
)


class SpanPlanTests(unittest.TestCase):
    def test_hour_is_ten_minute_slices(self) -> None:
        spans = iter_spans(3600, 600)
        self.assertEqual(spans, [(i * 600, 600.0) for i in range(6)])
        self.assertEqual(sum(length for _, length in spans), 3600)

    def test_tail_is_kept(self) -> None:
        spans = iter_spans(3900, 600)
        self.assertEqual(spans[-1], (3600, 300))
        self.assertAlmostEqual(sum(length for _, length in spans), 3900)

    def test_voice_bitrate_stays_near_ten_minutes(self) -> None:
        # 64 kbps for an hour is about 28.8 MB. Ten minutes is well under 24 MB.
        window = choose_window_seconds(
            file_size=8_000 * 3600,
            duration=3600,
            max_bytes=24_000_000,
            target_seconds=600,
        )
        self.assertEqual(window, 600)

    def test_high_bitrate_shortens_the_window(self) -> None:
        window = choose_window_seconds(
            file_size=2_000_000 * 3600,
            duration=3600,
            max_bytes=24_000_000,
            target_seconds=600,
        )
        self.assertLess(window, 600)
        self.assertGreaterEqual(window, 0.5)


class SplitGeneratedAudioTests(unittest.TestCase):
    def test_generated_m4a_is_split_without_dropping_audio(self) -> None:
        ffmpeg = find_tool("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "tone.m4a"
            self._generate_tone(ffmpeg, src, seconds=12)
            original_size = src.stat().st_size
            duration = probe_duration(src)
            max_bytes = max(8_000, original_size // 3)

            parts = split_audio(
                src,
                root / "parts",
                max_bytes=max_bytes,
                segment_seconds=600,
            )

            self.assertGreaterEqual(len(parts), 2)
            self.assertTrue(all(part.stat().st_size <= max_bytes for part in parts))
            covered = sum(probe_duration(part) for part in parts)
            self.assertAlmostEqual(
                covered,
                duration,
                delta=1.5,
                msg=(covered, duration, len(parts)),
            )
            self.assertEqual(src.stat().st_size, original_size)
            self.assertTrue(src.is_file())

    def test_file_under_the_limit_is_not_copied(self) -> None:
        ffmpeg = find_tool("ffmpeg")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "short.m4a"
            self._generate_tone(ffmpeg, src, seconds=1)
            parts = split_audio(
                src,
                root / "unused",
                max_bytes=src.stat().st_size,
                segment_seconds=1,
            )
            self.assertEqual(parts, [src])

    def _generate_tone(self, ffmpeg: str, dest: Path, seconds: float) -> None:
        sample_rate = 44100
        count = int(sample_rate * seconds)
        one_second = array.array(
            "h",
            (
                int(8000 * math.sin(2 * math.pi * 440 * i / sample_rate))
                for i in range(sample_rate)
            ),
        )
        samples = one_second * int(seconds)
        if len(samples) < count:
            samples.extend([0] * (count - len(samples)))
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-f",
            "s16le",
            "-ar",
            str(sample_rate),
            "-ac",
            "1",
            "-i",
            "pipe:0",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            str(dest),
        ]
        subprocess.run(cmd, input=samples.tobytes(), check=True, capture_output=True)


if __name__ == "__main__":
    unittest.main()
