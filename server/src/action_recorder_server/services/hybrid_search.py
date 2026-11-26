"""Hybrid retrieval over recordings and chat messages.

Keyword rank comes from SQLite FTS5 ``bm25()``. Semantic rank comes from
sqlite-vec nearest neighbors over OpenAI embeddings. The two lists are merged
with reciprocal rank fusion (Cormack, Clarke, and Buettcher, 2009):

    score(item) = sum over lists  1 / (k + rank)

with k = 60. Rank is 1-based. An item missing from a list adds nothing from
that list. Higher scores are better. BM25 scores are not compared across the
recording and chat indexes, because the corpora differ; each BM25 list is its
own fusion input. Vector hits are collapsed to one parent (a recording or a
chat message) before fusion, keeping the closest passage as the snippet.
"""

from __future__ import annotations

import hashlib
import logging
import re
import threading
from datetime import datetime, timedelta
from typing import Any, Callable

from .. import db
from ..config import get_settings
from .embeddings import embed_texts, redact_secrets
from .vector_store import SqliteVecStore

logger = logging.getLogger(__name__)

RRF_K = 60
DEFAULT_LIMIT = 8
CHUNK_CHARS = 1200
CHUNK_OVERLAP = 200
SNIPPET_CHARS = 700
MAX_EMBED_CHARS = 8000

_index_lock = threading.Lock()
_backfill_guard = threading.Lock()
_backfill_started = False

EmbedFn = Callable[[list[str]], list[list[float]]]


def chunk_text(
    text: str,
    *,
    size: int = CHUNK_CHARS,
    overlap: int = CHUNK_OVERLAP,
) -> list[str]:
    """Split text into overlapping windows with stable, deterministic boundaries.

    The same text always yields the same chunks. Windows break on whitespace
    when a break falls in the second half of the window. Each next window
    starts ``overlap`` characters before the previous cut.
    """
    if size <= 0:
        raise ValueError("size must be positive")
    if overlap < 0 or overlap >= size:
        raise ValueError("overlap must be >= 0 and < size")
    cleaned = text.strip()
    if not cleaned:
        return []
    if len(cleaned) <= size:
        return [cleaned]

    chunks: list[str] = []
    start = 0
    length = len(cleaned)
    while start < length:
        end = min(start + size, length)
        if end < length:
            split = cleaned.rfind(" ", start + (size // 2), end)
            if split != -1:
                end = split
        piece = cleaned[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= length:
            break
        next_start = end - overlap
        if next_start <= start:
            next_start = end
        start = next_start
    return chunks


def content_hash(model: str, embed_text: str) -> str:
    payload = f"{model}\n{embed_text}".encode()
    return hashlib.sha256(payload).hexdigest()


def build_recording_chunks(row: dict[str, Any], *, model: str) -> list[dict[str, Any]]:
    recording_id = row["id"]
    title = (row.get("title") or "").strip()
    summary = (row.get("summary") or "").strip()
    transcript = (row.get("transcript") or "").strip()
    chunks: list[dict[str, Any]] = []
    if title:
        chunks.extend(
            _section_chunks(
                passages=chunk_text(title),
                section="title",
                title=title,
                source_type="recording",
                recording_id=recording_id,
                thread_id=None,
                message_id=None,
                model=model,
                key_prefix=f"recording:{recording_id}:title",
            )
        )
    if summary:
        chunks.extend(
            _section_chunks(
                passages=chunk_text(summary),
                section="summary",
                title=title,
                source_type="recording",
                recording_id=recording_id,
                thread_id=None,
                message_id=None,
                model=model,
                key_prefix=f"recording:{recording_id}:summary",
            )
        )
    if transcript:
        chunks.extend(
            _section_chunks(
                passages=chunk_text(transcript),
                section="transcript",
                title=title,
                source_type="recording",
                recording_id=recording_id,
                thread_id=None,
                message_id=None,
                model=model,
                key_prefix=f"recording:{recording_id}:transcript",
            )
        )
    return chunks


def build_message_chunks(row: dict[str, Any], *, model: str) -> list[dict[str, Any]]:
    content = (row.get("content") or "").strip()
    if not content:
        return []
    message_id = row["id"]
    thread_id = row["thread_id"]
    title = (row.get("thread_title") or row.get("title") or "").strip()
    role = row.get("role") or "user"
    passages = chunk_text(content)
    chunks: list[dict[str, Any]] = []
    for index, passage in enumerate(passages):
        shown = f"{role}: {passage}"
        header = f"Thread: {title}\n" if title else ""
        embed_text = f"{header}{shown}"
        chunks.append(
            _chunk(
                chunk_key=f"chat:{message_id}:{index}",
                source_type="chat",
                recording_id=None,
                thread_id=thread_id,
                message_id=message_id,
                chunk_index=index,
                section="message",
                title=title,
                text=shown,
                embed_text=embed_text,
                model=model,
            )
        )
    return chunks


def reciprocal_rank_fusion(
    ranked_lists: list[list[dict[str, Any]]],
    *,
    k: int = RRF_K,
) -> list[dict[str, Any]]:
    """Fuse ranked hit lists. Each hit must include ``key``.

    ``ranks`` on each result is a list of 1-based ranks aligned with
    ``ranked_lists`` (None when that list did not contain the key). The payload
    is copied from the list that ranked the item best. Equal ranks keep the
    earlier list, so put the vector list first when a vector passage should
    win a tie.
    """
    if k < 0:
        raise ValueError("k must be >= 0")
    scores: dict[str, float] = {}
    positions: dict[str, list[int | None]] = {}
    payloads: dict[str, dict[str, Any]] = {}
    best_rank: dict[str, tuple[int, int]] = {}
    width = len(ranked_lists)

    for list_index, hits in enumerate(ranked_lists):
        for rank, hit in enumerate(hits, start=1):
            key = hit["key"]
            scores[key] = scores.get(key, 0.0) + (1.0 / (k + rank))
            ranks = positions.setdefault(key, [None] * width)
            current = ranks[list_index]
            if current is None or rank < current:
                ranks[list_index] = rank
            previous = best_rank.get(key)
            if previous is None or rank < previous[0] or (
                rank == previous[0] and list_index < previous[1]
            ):
                best_rank[key] = (rank, list_index)
                payloads[key] = dict(hit)

    fused: list[dict[str, Any]] = []
    for key, score in scores.items():
        item = dict(payloads[key])
        item["rrf_score"] = score
        item["ranks"] = positions[key]
        fused.append(item)
    fused.sort(key=lambda item: (-item["rrf_score"], str(item["key"])))
    return fused


def date_bounds(
    start_date: str | None,
    end_date: str | None,
) -> tuple[str | None, str | None]:
    """Inclusive YYYY-MM-DD dates as a half-open UTC timestamp window.

    Recordings store ``created_at`` as UTC ISO-8601, so ``2026-11-25`` matches
    every timestamp that day and nothing on the next day.
    """

    def parse(value: str | None) -> str | None:
        if value is None or not str(value).strip():
            return None
        try:
            parsed = datetime.strptime(str(value).strip()[:10], "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError("Dates must be YYYY-MM-DD") from exc
        return parsed.date().isoformat()

    start = parse(start_date)
    end = parse(end_date)
    if start and end and start > end:
        raise ValueError("start_date must be on or before end_date")
    end_exclusive = None
    if end:
        end_exclusive = (datetime.strptime(end, "%Y-%m-%d").date() + timedelta(days=1)).isoformat()
    return start, end_exclusive


def hybrid_search(
    query: str,
    *,
    limit: int = DEFAULT_LIMIT,
    source: str | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    store: SqliteVecStore | None = None,
    embed: EmbedFn | None = None,
) -> list[dict[str, Any]]:
    """Return one ranked list of recording passages and, for keywords, chats.

    The vector index contains recordings only. Chat messages are never embedded.
    ``source`` may be ``None`` (recordings plus chat keyword hits), ``"recording"``,
    or ``"chat"`` (keyword hits only). ``start_date`` and ``end_date`` are
    inclusive YYYY-MM-DD bounds. When set, vector hits are limited to recordings
    created in that window, and keyword hits use the same window.
    """
    if source not in (None, "recording", "chat"):
        raise ValueError("source must be None, 'recording', or 'chat'")
    needle = (query or "").strip()
    if not needle or limit <= 0:
        return []
    start, end_exclusive = date_bounds(start_date, end_date)
    created_at: dict[str, str] | None = None
    recording_ids: set[str] | None = None
    if start or end_exclusive:
        created_at = db.recordings_created_between(start, end_exclusive)
        recording_ids = set(created_at)

    store = store or SqliteVecStore()
    embed = embed or embed_texts
    vector_k = max(limit * 8, 40)
    keyword_k = max(limit * 3, 20)

    vector_hits = _vector_parent_hits(
        needle,
        source=source,
        limit=vector_k,
        store=store,
        embed=embed,
        recording_ids=recording_ids,
        created_at=created_at,
    )
    recording_hits: list[dict[str, Any]] = []
    message_hits: list[dict[str, Any]] = []
    if source in (None, "recording"):
        recording_hits = db.search_recordings_bm25(
            needle, limit=keyword_k, start=start, end_exclusive=end_exclusive
        )
    if source in (None, "chat"):
        message_hits = db.search_messages_bm25(
            needle, limit=keyword_k, start=start, end_exclusive=end_exclusive
        )

    fused = reciprocal_rank_fusion(
        [vector_hits, recording_hits, message_hits],
        k=RRF_K,
    )
    results: list[dict[str, Any]] = []
    for hit in fused[:limit]:
        ranks = hit.get("ranks") or [None, None, None]
        bm25_rank = next((rank for rank in ranks[1:] if rank is not None), None)
        results.append(
            {
                "key": hit["key"],
                "source_type": hit.get("source_type"),
                "recording_id": hit.get("recording_id"),
                "thread_id": hit.get("thread_id"),
                "message_id": hit.get("message_id"),
                "title": hit.get("title") or "",
                "snippet": hit.get("snippet") or "",
                "chunk_index": hit.get("chunk_index"),
                "created_at": hit.get("created_at"),
                "rrf_score": hit["rrf_score"],
                "vector_rank": ranks[0] if ranks else None,
                "bm25_rank": bm25_rank,
            }
        )
    return results


def format_hits(hits: list[dict[str, Any]], *, empty: str) -> str:
    if not hits:
        return empty
    lines = [
        "Hybrid search (reciprocal rank fusion of vector similarity and BM25), best first:"
    ]
    for index, hit in enumerate(hits, start=1):
        title = hit.get("title") or "(untitled)"
        if hit.get("source_type") == "chat":
            where = (
                f"source=chat | thread_id={hit.get('thread_id')} | "
                f"message_id={hit.get('message_id')} | thread={title}"
            )
        else:
            where = (
                f"source=recording | recording_id={hit.get('recording_id')} | title={title}"
            )
        chunk = hit.get("chunk_index")
        chunk_bit = f" | chunk={chunk}" if chunk is not None else ""
        created = str(hit.get("created_at") or "")[:10]
        date_bit = f" | created={created}" if created else ""
        lines.append(
            f"{index}. {where}{chunk_bit}{date_bit} | rrf={hit.get('rrf_score', 0):.4f} | "
            f"vector_rank={_rank_label(hit.get('vector_rank'))} | "
            f"bm25_rank={_rank_label(hit.get('bm25_rank'))}"
        )
        lines.append(f"   {hit.get('snippet') or ''}")
    return "\n".join(lines)


def index_recording(
    recording_id: str,
    *,
    store: SqliteVecStore | None = None,
    embed: EmbedFn | None = None,
    model: str | None = None,
) -> None:
    with _index_lock:
        _index_recording(recording_id, store=store, embed=embed, model=model)


def index_message(
    message_id: str,
    *,
    store: SqliteVecStore | None = None,
    embed: EmbedFn | None = None,
    model: str | None = None,
) -> None:
    """Drop any chat vectors for this message. Chats are not embedded."""
    del embed, model
    (store or SqliteVecStore()).delete_message(message_id)


def delete_recording_index(recording_id: str, *, store: SqliteVecStore | None = None) -> None:
    (store or SqliteVecStore()).delete_recording(recording_id)


def delete_thread_index(thread_id: str, *, store: SqliteVecStore | None = None) -> None:
    (store or SqliteVecStore()).delete_thread(thread_id)


def backfill_search_index() -> None:
    """Index recordings that are missing or stale, and drop chat vectors.

    Chat messages stay in SQLite and in the keyword index. They are not stored
    in the vector database. A failed recording is logged and skipped. Existing
    recordings, threads, and messages are never deleted.
    """
    db.init_db()
    recordings = db.list_recordings()
    removed = SqliteVecStore().delete_source_type("chat")
    logger.info(
        "Search backfill starting (%s recordings, removed %s chat vectors)",
        len(recordings),
        removed,
    )
    for row in recordings:
        try:
            index_recording(row["id"])
        except Exception as exc:
            logger.error(
                "Backfill skipped recording %s: %s",
                row["id"],
                redact_secrets(str(exc)),
            )
    logger.info("Search backfill finished")


def start_backfill() -> None:
    global _backfill_started
    with _backfill_guard:
        if _backfill_started:
            return
        _backfill_started = True
    threading.Thread(
        target=_run_backfill,
        name="search-backfill",
        daemon=True,
    ).start()


def _run_backfill() -> None:
    try:
        backfill_search_index()
        counts = SqliteVecStore().counts()
        print(f"Search backfill finished counts={counts}", flush=True)
    except Exception as exc:
        message = redact_secrets(str(exc))
        logger.error("Search backfill failed: %s", message)
        print(f"Search backfill failed: {message}", flush=True)


def _index_recording(
    recording_id: str,
    *,
    store: SqliteVecStore | None,
    embed: EmbedFn | None,
    model: str | None,
) -> None:
    row = db.get_recording(recording_id)
    if not row:
        return
    store = store or SqliteVecStore()
    embed = embed or embed_texts
    model = model or get_settings().openai_embedding_model
    desired = build_recording_chunks(row, model=model)
    _sync_chunks(
        desired,
        existing=store.hashes_for_recording(recording_id),
        store=store,
        embed=embed,
        label=f"recording {recording_id}",
    )


def _sync_chunks(
    desired: list[dict[str, Any]],
    *,
    existing: dict[str, tuple[int, str]],
    store: SqliteVecStore,
    embed: EmbedFn,
    label: str,
) -> None:
    desired_by_key = {chunk["chunk_key"]: chunk for chunk in desired}
    delete_ids: list[int] = []
    to_embed: list[dict[str, Any]] = []
    for key, (chunk_id, digest) in existing.items():
        updated = desired_by_key.get(key)
        if updated is None or updated["content_hash"] != digest:
            delete_ids.append(chunk_id)
    for chunk in desired:
        previous = existing.get(chunk["chunk_key"])
        if previous is None or previous[1] != chunk["content_hash"]:
            to_embed.append(chunk)
    if not delete_ids and not to_embed:
        return
    vectors: list[list[float]] = []
    if to_embed:
        try:
            vectors = embed([chunk["embed_text"][:MAX_EMBED_CHARS] for chunk in to_embed])
        except Exception as exc:
            logger.error("Embedding failed for %s: %s", label, redact_secrets(str(exc)))
            return
        if len(vectors) != len(to_embed):
            logger.error("Embedding failed for %s: unexpected vector count", label)
            return
    store.replace_chunks(delete_ids, list(zip(to_embed, vectors, strict=True)))
    logger.info(
        "Indexed %s (%s chunks, %s embedded)",
        label,
        len(desired),
        len(to_embed),
    )


def _vector_parent_hits(
    query: str,
    *,
    source: str | None,
    limit: int,
    store: SqliteVecStore,
    embed: EmbedFn,
    recording_ids: set[str] | None = None,
    created_at: dict[str, str] | None = None,
) -> list[dict[str, Any]]:
    try:
        vectors = embed([query[:MAX_EMBED_CHARS]])
    except Exception as exc:
        logger.error("Query embedding failed: %s", redact_secrets(str(exc)))
        return []
    if not vectors:
        return []
    if source == "chat":
        return []
    try:
        rows = _recording_vector_rows(
            store, vectors[0], limit=limit, recording_ids=recording_ids
        )
    except Exception as exc:
        logger.error("Vector search failed: %s", redact_secrets(str(exc)))
        return []

    parents: list[dict[str, Any]] = []
    seen: set[str] = set()
    for row in rows:
        if row.get("source_type") == "chat":
            key = f"chat:{row.get('message_id')}"
        else:
            key = f"recording:{row.get('recording_id')}"
        if key in seen:
            continue
        seen.add(key)
        section = row.get("section") or "text"
        snippet = _clip(f"[{section}] {row.get('text') or ''}")
        parents.append(
            {
                "key": key,
                "source_type": row.get("source_type"),
                "recording_id": row.get("recording_id"),
                "thread_id": row.get("thread_id"),
                "message_id": row.get("message_id"),
                "title": row.get("title") or "",
                "snippet": snippet,
                "chunk_index": row.get("chunk_index"),
                "created_at": (created_at or {}).get(row.get("recording_id") or ""),
            }
        )
    return parents


def _recording_vector_rows(
    store: SqliteVecStore,
    vector: list[float],
    *,
    limit: int,
    recording_ids: set[str] | None,
) -> list[dict[str, Any]]:
    """Nearest recording chunks, optionally limited to a set of recording ids.

    sqlite-vec returns the global nearest neighbors. When a date window is set,
    keep expanding the neighbor list until the window is filled or every
    recording chunk has been considered, so a closer recording from another day
    cannot hide an in-range one.
    """
    if recording_ids is not None and not recording_ids:
        return []
    total = store.count("recording")
    if total <= 0 or limit <= 0:
        return []
    if recording_ids is None:
        return store.search(vector, limit=min(limit, total), source_type="recording")
    step = max(limit, 40)
    k = min(total, step)
    while True:
        rows = store.search(vector, limit=k, source_type="recording")
        matched = [row for row in rows if row.get("recording_id") in recording_ids]
        if len(matched) >= limit or k >= total or len(rows) < k:
            return matched[:limit]
        k = min(total, max(k + 1, k * 4))


def _section_chunks(
    *,
    passages: list[str],
    section: str,
    title: str,
    source_type: str,
    recording_id: str | None,
    thread_id: str | None,
    message_id: str | None,
    model: str,
    key_prefix: str,
) -> list[dict[str, Any]]:
    chunks: list[dict[str, Any]] = []
    for index, passage in enumerate(passages):
        header = f"Title: {title}\n" if title else ""
        embed_text = f"{header}Section: {section}\n{passage}"
        chunks.append(
            _chunk(
                chunk_key=f"{key_prefix}:{index}",
                source_type=source_type,
                recording_id=recording_id,
                thread_id=thread_id,
                message_id=message_id,
                chunk_index=index,
                section=section,
                title=title,
                text=passage,
                embed_text=embed_text,
                model=model,
            )
        )
    return chunks


def _chunk(
    *,
    chunk_key: str,
    source_type: str,
    recording_id: str | None,
    thread_id: str | None,
    message_id: str | None,
    chunk_index: int,
    section: str,
    title: str,
    text: str,
    embed_text: str,
    model: str,
) -> dict[str, Any]:
    return {
        "chunk_key": chunk_key,
        "source_type": source_type,
        "recording_id": recording_id,
        "thread_id": thread_id,
        "message_id": message_id,
        "chunk_index": chunk_index,
        "section": section,
        "title": title,
        "text": text,
        "embed_text": embed_text,
        "content_hash": content_hash(model, embed_text),
        "embedding_model": model,
    }


def _clip(text: str) -> str:
    compact = re.sub(r"\s+", " ", text).strip()
    if len(compact) <= SNIPPET_CHARS:
        return compact
    return compact[:SNIPPET_CHARS].rstrip() + "…"


def _rank_label(rank: Any) -> str:
    if rank is None:
        return "-"
    return str(rank)
