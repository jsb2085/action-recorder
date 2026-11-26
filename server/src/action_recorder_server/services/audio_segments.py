"""Split long recordings into pieces the transcription API will accept.

OpenAI rejects audio over 25 MB, and an hour of AAC can exceed that. Segments
are about ten minutes, shortened when the bitrate would still make a piece too
large, and split again if a written segment is over the limit. Cuts are
contiguous and cover the whole duration.
"""

from __future__ import annotations

import logging
import os
import shutil
import subprocess
from pathlib import Path

logger = logging.getLogger(__name__)

# 24 MB is safely under the API's 25 MB request limit.
MAX_TRANSCRIPTION_BYTES = 24_000_000
TARGET_SEGMENT_SECONDS = 10 * 60
MIN_SEGMENT_SECONDS = 0.5
# The OpenAI client times out at 600s. A segment needs more headroom than that.
TRANSCRIBE_TIMEOUT_SECONDS = 30 * 60
_SIZE_SAFETY = 0.85


def find_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    for candidate in (
        Path.home() / ".local" / "bin" / name,
        Path("/opt/homebrew/bin") / name,
        Path("/usr/local/bin") / name,
    ):
        if candidate.is_file() and os_access_executable(candidate):
            return str(candidate)
    raise RuntimeError(f"{name} is required to split recordings but was not found")


def os_access_executable(path: Path) -> bool:
    return path.is_file() and os.access(path, os.X_OK)


def choose_window_seconds(
    *,
    file_size: int,
    duration: float,
    max_bytes: int,
    target_seconds: float,
) -> float:
    """Pick a segment length around `target_seconds` that should fit in `max_bytes`."""
    if duration <= 0:
        raise RuntimeError("Audio duration must be positive")
    if file_size <= 0:
        raise RuntimeError("Audio file is empty")
    bytes_per_second = file_size / duration
    safe_seconds = (max_bytes * _SIZE_SAFETY) / bytes_per_second
    return max(MIN_SEGMENT_SECONDS, min(target_seconds, safe_seconds))


def iter_spans(duration: float, window: float) -> list[tuple[float, float]]:
    """Contiguous (start, length) spans that cover `duration` exactly."""
    if duration <= 0:
        raise RuntimeError("Audio duration must be positive")
    if window <= 0:
        raise RuntimeError("Segment length must be positive")

    spans: list[tuple[float, float]] = []
    start = 0.0
    while start < duration:
        length = min(window, duration - start)
        if length <= 0.01 and spans:
            prev_start, prev_length = spans[-1]
            spans[-1] = (prev_start, prev_length + length)
            break
        spans.append((start, length))
        start += length

    covered = sum(length for _, length in spans)
    if abs(covered - duration) > 0.05:
        raise RuntimeError(
            f"Segment plan covers {covered:.3f}s of {duration:.3f}s"
        )
    return spans


def probe_duration(path: Path) -> float:
    cmd = [
        find_tool("ffprobe"),
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"Timed out reading duration of {path.name}") from exc
    if result.returncode != 0:
        detail = (result.stderr or result.stdout or "ffprobe failed").strip()
        raise RuntimeError(f"Could not read audio duration: {detail}")
    try:
        duration = float(result.stdout.strip())
    except ValueError as exc:
        raise RuntimeError(f"Could not read audio duration of {path.name}") from exc
    if duration <= 0:
        raise RuntimeError(f"{path.name} has no audio duration")
    return duration


def split_audio(
    path: Path,
    dest_dir: Path,
    *,
    max_bytes: int = MAX_TRANSCRIPTION_BYTES,
    segment_seconds: float = TARGET_SEGMENT_SECONDS,
) -> list[Path]:
    """Return ordered audio files, each at most `max_bytes`.

    A file that is already under the limit is returned as-is and is not copied.
    Larger files are cut into time spans. Any piece that is still too big is
    split again. The original file is never deleted.
    """
    path = Path(path)
    size = path.stat().st_size
    if size <= max_bytes:
        return [path]
    if size == 0:
        raise RuntimeError(f"{path.name} is empty")

    duration = probe_duration(path)
    window = choose_window_seconds(
        file_size=size,
        duration=duration,
        max_bytes=max_bytes,
        target_seconds=segment_seconds,
    )
    if window >= duration:
        window = duration / 2
    if window < MIN_SEGMENT_SECONDS:
        raise RuntimeError(
            f"{path.name} is {size} bytes, over the {max_bytes}-byte transcription "
            "limit, and is too short to split further"
        )

    dest_dir.mkdir(parents=True, exist_ok=True)
    spans = iter_spans(duration, window)
    if len(spans) < 2:
        raise RuntimeError(f"Failed to plan a split for {path.name}")

    parts: list[Path] = []
    suffix = path.suffix or ".m4a"
    for index, (start, length) in enumerate(spans):
        out = dest_dir / f"segment-{index:04d}{suffix}"
        _export_span(path, out, start, length)
        parts.append(out)

    flattened: list[Path] = []
    for part in parts:
        if part.stat().st_size > max_bytes:
            logger.info(
                "Segment %s is %s bytes; splitting further",
                part.name,
                part.stat().st_size,
            )
            nested = dest_dir / f"{part.stem}-split"
            flattened.extend(
                split_audio(
                    part,
                    nested,
                    max_bytes=max_bytes,
                    segment_seconds=max(window / 2, MIN_SEGMENT_SECONDS),
                )
            )
        else:
            flattened.append(part)

    covered = sum(probe_duration(part) for part in flattened)
    # Packet-aligned copies can miss a frame at each cut. A multi-second gap
    # means audio was dropped, so fail instead of transcribing a short piece.
    if covered + 2 < duration:
        raise RuntimeError(
            f"Split audio covers {covered:.1f}s of {duration:.1f}s; "
            "refusing to drop the rest of the recording"
        )
    return flattened


def _export_span(src: Path, dest: Path, start: float, length: float) -> None:
    """Copy one time range without re-encoding, so samples are not dropped."""
    cmd = [
        find_tool("ffmpeg"),
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(src),
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{length:.3f}",
        "-map",
        "0:a:0",
        "-c",
        "copy",
        "-avoid_negative_ts",
        "make_zero",
        "-movflags",
        "+faststart",
        str(dest),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=600,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(
            f"Timed out splitting {src.name} at {start:.1f}s"
        ) from exc
    if result.returncode != 0 or not dest.is_file() or dest.stat().st_size == 0:
        detail = (result.stderr or result.stdout or "ffmpeg failed").strip()
        raise RuntimeError(f"Failed to split audio at {start:.1f}s: {detail}")
