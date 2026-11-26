"""Recording failure handling without calling OpenAI or touching user audio."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from action_recorder_server.services.process_recording import process_recording


class ProcessRecordingFailureTests(unittest.TestCase):
    def test_segment_failure_marks_failed_and_keeps_audio(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp) / "recording.m4a"
            audio.write_bytes(b"keep-this-audio")

            with (
                patch(
                    "action_recorder_server.services.process_recording.get_settings"
                ),
                patch(
                    "action_recorder_server.services.process_recording.get_openai"
                ),
                patch(
                    "action_recorder_server.services.process_recording.split_audio",
                    side_effect=RuntimeError("segment 2 failed"),
                ),
                patch(
                    "action_recorder_server.services.process_recording.update_recording"
                ) as update,
            ):
                process_recording("rec-1", str(audio))

            self.assertEqual(audio.read_bytes(), b"keep-this-audio")
            update.assert_called_once_with(
                "rec-1",
                status="failed",
                error="segment 2 failed",
            )


if __name__ == "__main__":
    unittest.main()
