"""Key takeaways, next actions, and the 7-day digest.

Summary generation walks every 20_000-character chunk. Takeaways and tasks are
collected from each chunk of the original transcript, then merged in one final
combine pass so a long recording is not reduced to its opening.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

CHUNK_CHARS = 20_000
MAX_ITEMS = 30

CompleteFn = Callable[[str, str], str]

_BULLET_RE = re.compile(r"^\s*(?:[-*•–]|\d+[.)])\s+")
_HEADER_RE = re.compile(
    r"^\s*(?:\*\*|__)?\s*([A-Za-z][A-Za-z ]{0,40}?)\s*(?:\*\*|__)?\s*:\s*(.*)$"
)
_NORM_RE = re.compile(r"[^a-z0-9]+")

_SECTIONS = {
    "title": "title",
    "summary": "summary",
    "takeaway": "takeaways",
    "takeaways": "takeaways",
    "key takeaway": "takeaways",
    "key takeaways": "takeaways",
    "task": "tasks",
    "tasks": "tasks",
    "next": "tasks",
    "next action": "tasks",
    "next actions": "tasks",
    "action": "tasks",
    "actions": "tasks",
    "action item": "tasks",
    "action items": "tasks",
    "to do": "tasks",
    "todo": "tasks",
    "next step": "tasks",
    "next steps": "tasks",
}

CHUNK_SYSTEM = (
    "You read one part of a voice recording transcript. "
    "The part may start or stop mid-thought. "
    "Reply in exactly this format and no other preamble:\n"
    "SUMMARY: <2-4 sentences covering only this part>\n"
    "TAKEAWAYS:\n"
    "- <short important point>\n"
    "TASKS:\n"
    "- <concrete next action>\n"
    "Use as many bullets as this part actually supports. "
    "If a section has nothing, leave it with no bullets. "
    "Do not invent people, dates, or tasks."
)

FINAL_SYSTEM = (
    "You combine notes from one voice recording into a single result. "
    "Reply in exactly this format and no other preamble:\n"
    "TITLE: <short title under 8 words>\n"
    "SUMMARY: <2-4 sentences covering the whole recording>\n"
    "TAKEAWAYS:\n"
    "- <important point>\n"
    "TASKS:\n"
    "- <concrete next action>\n"
    "Merge duplicate takeaways and tasks. Keep every distinct point and every "
    "concrete action from the notes. Do not invent new ones."
)


@dataclass
class ParsedInsights:
    title: str
    summary: str
    takeaways: list[str] = field(default_factory=list)
    tasks: list[str] = field(default_factory=list)


def split_chunks(text: str, size: int = CHUNK_CHARS) -> list[str]:
    body = text.strip()
    if not body:
        return []
    return [body[i : i + size] for i in range(0, len(body), size)]


def _clean_item(raw: str) -> str:
    text = _BULLET_RE.sub("", raw.replace("\u2022", " ")).strip()
    return " ".join(text.split()).strip(" -*")


def _norm_item(text: str) -> str:
    return _NORM_RE.sub(" ", text.casefold()).strip()


def dedupe_items(items: list[str], *, limit: int = MAX_ITEMS) -> list[str]:
    kept: list[str] = []
    seen: set[str] = set()
    for raw in items:
        text = _clean_item(raw)
        key = _norm_item(text)
        if not text or not key or key in seen:
            continue
        seen.add(key)
        kept.append(text)
        if len(kept) >= limit:
            break
    return kept


def merge_insight_lists(
    preferred: list[str],
    collected: list[str],
    *,
    limit: int = MAX_ITEMS,
) -> list[str]:
    """Model merge first, then any chunk items the model dropped."""
    return dedupe_items([*preferred, *collected], limit=limit)


def parse_model_insights(
    raw: str,
    *,
    fallback_title: str = "Recording",
    fallback_summary: str = "",
) -> ParsedInsights:
    title = fallback_title
    summary_lines: list[str] = []
    takeaways: list[str] = []
    tasks: list[str] = []
    section: str | None = None
    saw_section = False

    for line in (raw or "").splitlines():
        match = _HEADER_RE.match(line.strip())
        if match:
            name = _SECTIONS.get(" ".join(match.group(1).split()).casefold())
            if name:
                saw_section = True
                section = name
                rest = match.group(2).strip()
                if name == "title" and rest:
                    title = rest
                elif name == "summary" and rest:
                    summary_lines.append(rest)
                elif name in {"takeaways", "tasks"} and rest:
                    item = _clean_item(rest)
                    if item:
                        (takeaways if name == "takeaways" else tasks).append(item)
                continue
        if section == "summary":
            if line.strip():
                summary_lines.append(line.strip())
        elif section == "takeaways":
            item = _clean_item(line)
            if item:
                takeaways.append(item)
        elif section == "tasks":
            item = _clean_item(line)
            if item:
                tasks.append(item)
        elif section is None and line.strip():
            summary_lines.append(line.strip())

    summary = " ".join(summary_lines).strip() or (fallback_summary or "").strip()
    if not saw_section and (raw or "").strip() and not summary:
        summary = raw.strip()
    cleaned_title = " ".join(title.split()).strip() or fallback_title
    return ParsedInsights(
        title=cleaned_title,
        summary=summary,
        takeaways=dedupe_items(takeaways),
        tasks=dedupe_items(tasks),
    )


def _fallback_title(transcript: str) -> str:
    words = transcript.strip().split()
    if not words:
        return "Recording"
    return " ".join(words[:6])[:120]


def _clean_title(title: str, transcript: str) -> str:
    cleaned = " ".join((title or "").split()).strip()
    if not cleaned or cleaned.casefold() == "recording":
        cleaned = _fallback_title(transcript)
    return (cleaned or "Recording")[:120]


def _bullet_block(label: str, items: list[str]) -> str:
    if not items:
        return f"{label}:\n(none)"
    lines = "\n".join(f"- {item}" for item in items)
    return f"{label}:\n{lines}"


def _combine_user(summary: str, takeaways: list[str], tasks: list[str]) -> str:
    return (
        "Partial summary:\n"
        f"{summary.strip()}\n\n"
        f"{_bullet_block('Takeaways from every part', takeaways)}\n\n"
        f"{_bullet_block('Tasks from every part', tasks)}\n\n"
        "Merge duplicates. Keep every distinct takeaway and concrete task."
    )


def _finalize(
    parsed: ParsedInsights,
    collected_takeaways: list[str],
    collected_tasks: list[str],
    transcript: str,
    *,
    summary_fallback: str,
) -> ParsedInsights:
    summary = parsed.summary.strip() or summary_fallback.strip() or transcript[:280].strip()
    return ParsedInsights(
        title=_clean_title(parsed.title, transcript),
        summary=summary,
        takeaways=merge_insight_lists(parsed.takeaways, collected_takeaways),
        tasks=merge_insight_lists(parsed.tasks, collected_tasks),
    )


def summarize_transcript(transcript: str, complete: CompleteFn) -> ParsedInsights:
    """Summarize the full transcript and collect takeaways and tasks.

    `complete(system, user)` returns the model text. It is injected so tests
    can run without calling a live model. The chunk loop is `reduce_transcript`:
    every original chunk contributes takeaways and tasks, and the last call
    merges them.
    """
    from .summarize import summarize_with_insights

    return summarize_with_insights(transcript, complete)


def resolve_timezone(name: str | None) -> tuple[ZoneInfo, str]:
    cleaned = (name or "").strip()
    if not cleaned:
        return ZoneInfo("UTC"), "UTC"
    try:
        return ZoneInfo(cleaned), cleaned
    except ZoneInfoNotFoundError:
        return ZoneInfo("UTC"), "UTC"


def clamp_days(days: int) -> int:
    try:
        value = int(days)
    except (TypeError, ValueError):
        value = 7
    return max(1, min(value, 31))


def week_dates(now: datetime, days: int, tz: ZoneInfo) -> list[date]:
    """Today and the previous `days - 1` dates in `tz`, newest first."""
    count = clamp_days(days)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    today = now.astimezone(tz).date()
    return [today - timedelta(days=offset) for offset in range(count)]


def parse_timestamp(value: str) -> datetime | None:
    text = (value or "").strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def group_insights_by_day(
    items: list[dict],
    *,
    now: datetime,
    days: int = 7,
    timezone_name: str | None = None,
) -> dict:
    tz, tz_name = resolve_timezone(timezone_name)
    dates = week_dates(now, days, tz)
    entries = [{"date": day.isoformat()} for day in dates]
    buckets: dict[str, dict[str, list]] = {
        entry["date"]: {"takeaways": [], "tasks": []} for entry in entries
    }
    sortable = []
    for item in items:
        recorded = parse_timestamp(str(item.get("recorded_at") or ""))
        if recorded is None:
            continue
        local_day = recorded.astimezone(tz).date().isoformat()
        if local_day not in buckets:
            continue
        position = item.get("position")
        sortable.append(
            (
                recorded,
                position if isinstance(position, int) else 0,
                item,
                local_day,
            )
        )
    # Newest recording first. Items from the same recording stay in position order.
    sortable.sort(key=lambda row: (-row[0].timestamp(), row[1]))
    for _recorded, _position, item, local_day in sortable:
        kind = item.get("kind")
        bucket = "takeaways" if kind == "takeaway" else "tasks" if kind == "task" else None
        if bucket is None:
            continue
        buckets[local_day][bucket].append(
            {
                "id": item.get("id"),
                "text": item.get("text") or "",
                "recording_id": item.get("recording_id"),
                "recording_title": item.get("recording_title"),
            }
        )
    return {
        "days": len(entries),
        "timezone": tz_name,
        "entries": [
            {
                "date": entry["date"],
                "takeaways": buckets[entry["date"]]["takeaways"],
                "tasks": buckets[entry["date"]]["tasks"],
            }
            for entry in entries
        ],
    }


def digest_window(now: datetime, days: int, tz: ZoneInfo) -> tuple[datetime, datetime]:
    dates = week_dates(now, days, tz)
    oldest = dates[-1]
    newest = dates[0]
    start = datetime.combine(oldest, time.min, tzinfo=tz).astimezone(timezone.utc)
    end = datetime.combine(newest + timedelta(days=1), time.min, tzinfo=tz).astimezone(
        timezone.utc
    )
    return start, end
