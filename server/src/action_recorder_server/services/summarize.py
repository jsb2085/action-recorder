"""Reduce a full transcript to one title and summary.

Long transcripts are summarized in 20_000-character pieces. If those piece
summaries are still longer than 20_000 characters, the same loop runs on the
combined text until a single summary remains.
"""

from __future__ import annotations

import logging
from typing import Callable

logger = logging.getLogger(__name__)

SUMMARY_CHUNK_CHARS = 20_000
MAX_SUMMARY_PASSES = 8

# summarize(text, final) -> model text. final is True only for the call that
# produces the stored title and summary.
SummarizeFn = Callable[[str, bool], str]

_CHUNK_SYSTEM = (
    "You summarize one consecutive part of a longer voice-recording transcript. "
    "Cover every topic, name, number, decision, and action in this part so a "
    "later pass can represent it without the original words. "
    "Be compact and write plain prose only. Do not add a title."
)

_FINAL_SYSTEM = (
    "You summarize voice recordings. "
    "Reply with exactly two lines:\n"
    "TITLE: <short title under 8 words>\n"
    "SUMMARY: <2-4 sentence summary>"
)


def chunk_text(text: str, size: int = SUMMARY_CHUNK_CHARS) -> list[str]:
    """Split text into contiguous pieces of at most `size` characters."""
    if size < 1:
        raise ValueError("chunk size must be positive")
    if not text:
        return []
    return [text[i : i + size] for i in range(0, len(text), size)]


def reduce_transcript(
    text: str,
    summarize: SummarizeFn,
    *,
    chunk_chars: int = SUMMARY_CHUNK_CHARS,
) -> str:
    """Summarize `text` until one summary remains.

    `summarize` is called once per chunk. When the joined chunk summaries are
    still longer than `chunk_chars`, the same loop runs on that text. The last
    call is the combine pass that produces the single stored summary.
    """
    if chunk_chars < 1:
        raise ValueError("chunk size must be positive")

    current = text or ""
    for _ in range(MAX_SUMMARY_PASSES):
        if len(current) <= chunk_chars:
            return summarize(current, True)

        chunks = chunk_text(current, chunk_chars)
        logger.info(
            "Summarizing %s chunk(s) covering %s characters",
            len(chunks),
            len(current),
        )
        parts: list[str] = []
        for chunk in chunks:
            piece = summarize(chunk, False).strip()
            if not piece:
                raise RuntimeError(
                    "Summarizer returned an empty summary for part of the transcript"
                )
            parts.append(piece)
        combined = "\n\n".join(parts)
        if len(combined) <= chunk_chars:
            return summarize(combined, True)
        current = combined

    raise RuntimeError(
        "Summaries did not converge on one result covering the full transcript"
    )


def parse_title_summary(raw: str, transcript: str) -> tuple[str, str]:
    """Pull a short title and summary out of the final model response."""
    title = "Recording"
    summary = raw.strip() or transcript[:280]

    for line in raw.splitlines():
        stripped = line.strip()
        upper = stripped.upper()
        if upper.startswith("TITLE:"):
            title = stripped.split(":", 1)[1].strip() or title
        elif upper.startswith("SUMMARY:"):
            summary = stripped.split(":", 1)[1].strip() or summary

    if title == "Recording":
        source = summary.strip() or transcript.strip()
        if source:
            title = " ".join(source.split()[:6])
    return title[:120], summary


def _complete(client: object, model: str, system: str, user: str) -> str:
    completion = client.chat.completions.create(  # type: ignore[attr-defined]
        model=model,
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    )
    return completion.choices[0].message.content or ""


def summarize_with_insights(transcript: str, complete: Callable[[str, str], str]):
    """Run the chunk loop and keep takeaways and tasks from every original chunk.

    `complete(system, user)` returns model text and is what tests call instead of
    a live model. `reduce_transcript` still walks the whole transcript. Each
    original chunk contributes takeaways and tasks. The final combine pass
    receives that full list, and any distinct item it drops is kept.
    """
    from .insights import (
        CHUNK_SYSTEM,
        FINAL_SYSTEM,
        ParsedInsights,
        _combine_user,
        _finalize,
        parse_model_insights,
    )

    original = (transcript or "").strip()
    if not original:
        return ParsedInsights(title="Recording", summary="", takeaways=[], tasks=[])

    collected_takeaways: list[str] = []
    collected_tasks: list[str] = []
    source_chunks = (
        set(chunk_text(original)) if len(original) > SUMMARY_CHUNK_CHARS else set()
    )

    def summarize(text: str, final: bool) -> str:
        if final:
            user = (
                _combine_user(text, collected_takeaways, collected_tasks)
                if collected_takeaways or collected_tasks
                else text
            )
            return complete(FINAL_SYSTEM, user)
        raw = complete(CHUNK_SYSTEM, text)
        parsed = parse_model_insights(raw, fallback_summary=text[:280])
        if text in source_chunks:
            collected_takeaways.extend(parsed.takeaways)
            collected_tasks.extend(parsed.tasks)
        prose = parsed.summary.strip()
        if not prose:
            raise RuntimeError(
                "Summarizer returned an empty summary for part of the transcript"
            )
        return prose

    raw_final = reduce_transcript(original, summarize)
    if not raw_final.strip():
        raise RuntimeError("Summarizer returned an empty summary")
    parsed = parse_model_insights(raw_final, fallback_summary=raw_final[:280])
    return _finalize(
        parsed,
        collected_takeaways,
        collected_tasks,
        original,
        summary_fallback=raw_final[:280],
    )


def summarize_transcript(client: object, model: str, transcript: str) -> tuple[str, str]:
    """Summarize the whole transcript. The title comes from the final summary."""
    parsed = summarize_with_insights(
        transcript,
        lambda system, user: _complete(client, model, system, user),
    )
    return parsed.title, parsed.summary
