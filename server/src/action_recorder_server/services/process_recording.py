from __future__ import annotations

import logging
import tempfile
from pathlib import Path

from ..config import get_settings
from ..db import replace_recording_insights, update_recording
from .audio_segments import MAX_TRANSCRIPTION_BYTES, TRANSCRIBE_TIMEOUT_SECONDS, split_audio
from .embeddings import redact_secrets
from .openai_client import get_openai
from .summarize import summarize_with_insights

logger = logging.getLogger(__name__)


def _complete(client: object, model: str, system: str, user: str) -> str:
    completion = client.chat.completions.create(  # type: ignore[attr-defined]
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return completion.choices[0].message.content or ""


def process_recording(recording_id: str, audio_path: str) -> None:
    path = Path(audio_path)
    try:
        settings = get_settings()
        client = get_openai()
        transcript = _transcribe(client, settings.openai_transcription_model, path)
        parsed = summarize_with_insights(
            transcript,
            lambda system, user: _complete(client, settings.openai_model, system, user),
        )
        # Writing title, transcript, and summary also refreshes FTS and the
        # hybrid search index inside update_recording.
        update_recording(
            recording_id,
            title=parsed.title,
            transcript=transcript,
            summary=parsed.summary,
            status="ready",
            error=None,
        )
        replace_recording_insights(
            recording_id,
            takeaways=parsed.takeaways,
            tasks=parsed.tasks,
        )
    except Exception as exc:  # noqa: BLE001 — persist failure for the client
        logger.exception("Failed processing recording %s", recording_id)
        update_recording(
            recording_id,
            status="failed",
            error=redact_secrets(str(exc)),
        )


def _transcribe(client: object, model: str, path: Path) -> str:
    """Transcribe the whole recording, splitting only when a piece exceeds the API limit."""
    with tempfile.TemporaryDirectory(prefix="action-recorder-segments-") as tmp:
        segments = split_audio(path, Path(tmp))
        logger.info(
            "Transcribing %s segment(s) of %s (%s bytes)",
            len(segments),
            path.name,
            path.stat().st_size,
        )
        # The default client timeout is 600s, which is too tight for a long segment.
        transcriber = client.with_options(timeout=TRANSCRIBE_TIMEOUT_SECONDS)  # type: ignore[attr-defined]
        parts: list[str] = []
        for index, segment in enumerate(segments, start=1):
            size = segment.stat().st_size
            if size > MAX_TRANSCRIPTION_BYTES:
                raise RuntimeError(
                    f"Segment {index} is {size} bytes, over the {MAX_TRANSCRIPTION_BYTES}-byte limit"
                )
            logger.info(
                "Transcribing segment %s/%s (%s bytes)",
                index,
                len(segments),
                size,
            )
            with segment.open("rb") as audio_file:
                transcription = transcriber.audio.transcriptions.create(
                    model=model,
                    file=audio_file,
                )
            text = (getattr(transcription, "text", None) or str(transcription)).strip()
            if text:
                parts.append(text)
        return "\n".join(parts)
