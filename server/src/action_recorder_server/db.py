from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator
from uuid import uuid4

from .config import DB_PATH, RECORDINGS_DIR, ensure_data_dirs

logger = logging.getLogger(__name__)


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect() -> sqlite3.Connection:
    ensure_data_dirs()
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


@contextmanager
def get_db() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with get_db() as conn:
        initialize(conn)


def initialize(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
            CREATE TABLE IF NOT EXISTS recordings (
                id TEXT PRIMARY KEY,
                title TEXT,
                status TEXT NOT NULL DEFAULT 'processing',
                created_at TEXT NOT NULL,
                duration_seconds REAL,
                audio_path TEXT NOT NULL,
                transcript TEXT,
                summary TEXT,
                error TEXT
            );

            CREATE TABLE IF NOT EXISTS threads (
                id TEXT PRIMARY KEY,
                title TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                id TEXT PRIMARY KEY,
                thread_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (thread_id) REFERENCES threads(id) ON DELETE CASCADE
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS recordings_fts USING fts5(
                recording_id UNINDEXED,
                title,
                transcript,
                summary
            );

            CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
                message_id UNINDEXED,
                thread_id UNINDEXED,
                thread_title,
                content
            );

            CREATE TABLE IF NOT EXISTS recording_insights (
                id TEXT PRIMARY KEY,
                recording_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                text TEXT NOT NULL,
                position INTEGER NOT NULL,
                recorded_at TEXT NOT NULL,
                FOREIGN KEY (recording_id) REFERENCES recordings(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_recording_insights_recording
                ON recording_insights (recording_id, position);
            CREATE INDEX IF NOT EXISTS idx_recording_insights_recorded
                ON recording_insights (recorded_at);
            """
    )
    columns = {row[1] for row in conn.execute("PRAGMA table_info(threads)")}
    if "recording_id" not in columns:
        conn.execute("ALTER TABLE threads ADD COLUMN recording_id TEXT")
    _backfill_fts(conn)


def row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return dict(row)


def create_recording(
    *,
    audio_path: str,
    duration_seconds: float | None = None,
) -> dict[str, Any]:
    recording_id = str(uuid4())
    created_at = utc_now()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO recordings (id, title, status, created_at, duration_seconds, audio_path)
            VALUES (?, ?, 'processing', ?, ?, ?)
            """,
            (recording_id, None, created_at, duration_seconds, audio_path),
        )
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
    return dict(row)


def _like_pattern(query: str) -> str:
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def list_recordings(query: str | None = None) -> list[dict[str, Any]]:
    needle = (query or "").strip()
    with get_db() as conn:
        if not needle:
            rows = conn.execute(
                "SELECT * FROM recordings ORDER BY created_at DESC"
            ).fetchall()
        else:
            like = _like_pattern(needle)
            rows = conn.execute(
                """
                SELECT * FROM recordings
                WHERE coalesce(title, '') LIKE ? ESCAPE '\\'
                   OR coalesce(transcript, '') LIKE ? ESCAPE '\\'
                   OR coalesce(summary, '') LIKE ? ESCAPE '\\'
                ORDER BY created_at DESC
                """,
                (like, like, like),
            ).fetchall()
    rows_out = [dict(r) for r in rows]
    _attach_insights(rows_out)
    return rows_out


def delete_recording(recording_id: str) -> bool:
    row = get_recording(recording_id)
    if not row:
        return False
    with get_db() as conn:
        conn.execute(
            "DELETE FROM recording_insights WHERE recording_id = ?",
            (recording_id,),
        )
        conn.execute(
            "DELETE FROM recordings_fts WHERE recording_id = ?",
            (recording_id,),
        )
        conn.execute("DELETE FROM recordings WHERE id = ?", (recording_id,))
    _delete_recording_index_safe(recording_id)
    audio_path = Path(row["audio_path"])
    try:
        resolved = audio_path.resolve()
        if resolved.is_file() and RECORDINGS_DIR.resolve() in resolved.parents:
            resolved.unlink()
    except OSError:
        pass
    return True


def get_recording(recording_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
    parsed = row_to_dict(row)
    if parsed is None:
        return None
    _attach_insights([parsed])
    return parsed


def replace_recording_insights(
    recording_id: str,
    *,
    takeaways: list[str],
    tasks: list[str],
) -> None:
    """Replace takeaways and tasks for one recording. Other recordings stay put."""
    with get_db() as conn:
        row = conn.execute(
            "SELECT created_at FROM recordings WHERE id = ?",
            (recording_id,),
        ).fetchone()
        if row is None:
            return
        recorded_at = row["created_at"]
        conn.execute(
            "DELETE FROM recording_insights WHERE recording_id = ?",
            (recording_id,),
        )
        position = 0
        for kind, items in (("takeaway", takeaways), ("task", tasks)):
            for raw in items:
                text = " ".join((raw or "").split()).strip()
                if not text:
                    continue
                conn.execute(
                    """
                    INSERT INTO recording_insights
                        (id, recording_id, kind, text, position, recorded_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (str(uuid4()), recording_id, kind, text, position, recorded_at),
                )
                position += 1


def insights_for_recording(recording_id: str) -> dict[str, list[dict[str, str]]]:
    grouped = insights_by_recording([recording_id])
    return grouped.get(recording_id, {"takeaways": [], "tasks": []})


def insights_by_recording(
    recording_ids: list[str],
) -> dict[str, dict[str, list[dict[str, str]]]]:
    result: dict[str, dict[str, list[dict[str, str]]]] = {
        recording_id: {"takeaways": [], "tasks": []} for recording_id in recording_ids
    }
    if not recording_ids:
        return result
    placeholders = ",".join("?" for _ in recording_ids)
    with get_db() as conn:
        rows = conn.execute(
            f"""
            SELECT id, recording_id, kind, text
            FROM recording_insights
            WHERE recording_id IN ({placeholders})
            ORDER BY position ASC
            """,
            recording_ids,
        ).fetchall()
    for row in rows:
        bucket = "takeaways" if row["kind"] == "takeaway" else "tasks" if row["kind"] == "task" else None
        group = result.get(row["recording_id"])
        if bucket is None or group is None:
            continue
        group[bucket].append({"id": row["id"], "text": row["text"]})
    return result


def _attach_insights(rows: list[dict[str, Any]]) -> None:
    grouped = insights_by_recording([row["id"] for row in rows if row.get("id")])
    for row in rows:
        bundle = grouped.get(row["id"], {"takeaways": [], "tasks": []})
        row["takeaways"] = bundle["takeaways"]
        row["tasks"] = bundle["tasks"]


def insights_digest(
    *,
    days: int = 7,
    timezone_name: str | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    from .services.insights import group_insights_by_day

    moment = now or datetime.now(timezone.utc)
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT i.id, i.recording_id, i.kind, i.text, i.position, i.recorded_at,
                   r.title AS recording_title
            FROM recording_insights i
            JOIN recordings r ON r.id = i.recording_id
            ORDER BY i.recorded_at ASC, i.position ASC
            """
        ).fetchall()
    return group_insights_by_day(
        [dict(row) for row in rows],
        now=moment,
        days=days,
        timezone_name=timezone_name,
    )


def update_recording(recording_id: str, **fields: Any) -> dict[str, Any] | None:
    if not fields:
        return get_recording(recording_id)

    should_index = bool({"title", "transcript", "summary"} & fields.keys())
    columns = ", ".join(f"{key} = ?" for key in fields)
    values = list(fields.values()) + [recording_id]
    with get_db() as conn:
        conn.execute(
            f"UPDATE recordings SET {columns} WHERE id = ?",
            values,
        )
        if should_index:
            row = conn.execute(
                "SELECT id, title, transcript, summary FROM recordings WHERE id = ?",
                (recording_id,),
            ).fetchone()
            if row:
                conn.execute(
                    "DELETE FROM recordings_fts WHERE recording_id = ?",
                    (recording_id,),
                )
                conn.execute(
                    """
                    INSERT INTO recordings_fts (recording_id, title, transcript, summary)
                    VALUES (?, ?, ?, ?)
                    """,
                    (
                        row["id"],
                        row["title"] or "",
                        row["transcript"] or "",
                        row["summary"] or "",
                    ),
                )
        updated = conn.execute(
            "SELECT * FROM recordings WHERE id = ?", (recording_id,)
        ).fetchone()
    if should_index and updated is not None:
        _index_recording_safe(recording_id)
    return row_to_dict(updated)


def fts_match_query(query: str) -> str | None:
    """Turn user text into a safe FTS5 query. Tokens are quoted so operators stay literal."""
    tokens = re.findall(r"\w+", query or "", flags=re.UNICODE)
    if not tokens:
        return None
    return " OR ".join(f'"{token}"' for token in tokens)


def search_recordings_bm25(
    query: str,
    limit: int = 20,
    *,
    start: str | None = None,
    end_exclusive: str | None = None,
) -> list[dict[str, Any]]:
    with get_db() as conn:
        return _search_recordings_bm25(
            conn, query, limit, start=start, end_exclusive=end_exclusive
        )


def search_messages_bm25(
    query: str,
    limit: int = 20,
    *,
    start: str | None = None,
    end_exclusive: str | None = None,
) -> list[dict[str, Any]]:
    with get_db() as conn:
        return _search_messages_bm25(
            conn, query, limit, start=start, end_exclusive=end_exclusive
        )


def recordings_created_between(
    start: str | None,
    end_exclusive: str | None,
) -> dict[str, str]:
    """Recording ids created in ``[start, end_exclusive)``, mapped to ``created_at``."""
    clause, params = _created_between("created_at", start, end_exclusive)
    sql = "SELECT id, created_at FROM recordings"
    if clause:
        sql += " WHERE " + clause[len(" AND ") :]
    with get_db() as conn:
        rows = conn.execute(sql, params).fetchall()
    return {row["id"]: row["created_at"] for row in rows}


def _created_between(
    column: str,
    start: str | None,
    end_exclusive: str | None,
) -> tuple[str, list[str]]:
    parts: list[str] = []
    params: list[str] = []
    if start:
        parts.append(f"{column} >= ?")
        params.append(start)
    if end_exclusive:
        parts.append(f"{column} < ?")
        params.append(end_exclusive)
    if not parts:
        return "", []
    return " AND " + " AND ".join(parts), params


def _search_recordings_bm25(
    conn: sqlite3.Connection,
    query: str,
    limit: int,
    *,
    start: str | None = None,
    end_exclusive: str | None = None,
) -> list[dict[str, Any]]:
    match = fts_match_query(query)
    if not match or limit <= 0:
        return []
    date_sql, date_params = _created_between("r.created_at", start, end_exclusive)
    try:
        rows = conn.execute(
            f"""
            SELECT
                r.id AS recording_id,
                r.title AS title,
                r.created_at AS created_at,
                bm25(recordings_fts) AS bm25_score,
                snippet(recordings_fts, 1, '[[', ']]', ' … ', 24) AS title_snippet,
                snippet(recordings_fts, 2, '[[', ']]', ' … ', 32) AS transcript_snippet,
                snippet(recordings_fts, 3, '[[', ']]', ' … ', 24) AS summary_snippet
            FROM recordings_fts
            JOIN recordings r ON r.id = recordings_fts.recording_id
            WHERE recordings_fts MATCH ?
            {date_sql}
            ORDER BY bm25(recordings_fts) ASC
            LIMIT ?
            """,
            (match, *date_params, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return _recordings_like_fallback(
            conn, query, limit, start=start, end_exclusive=end_exclusive
        )

    hits: list[dict[str, Any]] = []
    for row in rows:
        snippet = _pick_marked_snippet(
            row["transcript_snippet"],
            row["summary_snippet"],
            row["title_snippet"],
        )
        hits.append(
            _recording_hit(
                recording_id=row["recording_id"],
                title=row["title"] or "",
                snippet=snippet or (row["title"] or ""),
                bm25_score=row["bm25_score"],
                created_at=row["created_at"],
            )
        )
    return hits


def _search_messages_bm25(
    conn: sqlite3.Connection,
    query: str,
    limit: int,
    *,
    start: str | None = None,
    end_exclusive: str | None = None,
) -> list[dict[str, Any]]:
    match = fts_match_query(query)
    if not match or limit <= 0:
        return []
    date_sql, date_params = _created_between("m.created_at", start, end_exclusive)
    try:
        rows = conn.execute(
            f"""
            SELECT
                m.id AS message_id,
                m.thread_id AS thread_id,
                m.role AS role,
                m.created_at AS created_at,
                coalesce(t.title, '') AS title,
                bm25(messages_fts) AS bm25_score,
                snippet(messages_fts, 2, '[[', ']]', ' … ', 16) AS title_snippet,
                snippet(messages_fts, 3, '[[', ']]', ' … ', 32) AS content_snippet
            FROM messages_fts
            JOIN messages m ON m.id = messages_fts.message_id
            JOIN threads t ON t.id = m.thread_id
            WHERE messages_fts MATCH ?
            {date_sql}
            ORDER BY bm25(messages_fts) ASC
            LIMIT ?
            """,
            (match, *date_params, limit),
        ).fetchall()
    except sqlite3.OperationalError:
        return _messages_like_fallback(
            conn, query, limit, start=start, end_exclusive=end_exclusive
        )

    hits: list[dict[str, Any]] = []
    for row in rows:
        snippet = _pick_marked_snippet(row["content_snippet"], row["title_snippet"])
        hits.append(
            _message_hit(
                message_id=row["message_id"],
                thread_id=row["thread_id"],
                title=row["title"] or "",
                role=row["role"] or "user",
                snippet=snippet,
                bm25_score=row["bm25_score"],
                created_at=row["created_at"],
            )
        )
    return hits


def search_transcripts(query: str, limit: int = 10) -> list[dict[str, Any]]:
    """Recording rows in BM25 order. Hybrid retrieval for the agent lives elsewhere."""
    hits = search_recordings_bm25(query, limit=limit)
    ordered: list[dict[str, Any]] = []
    for hit in hits:
        row = get_recording(hit["recording_id"])
        if row:
            ordered.append(row)
    return ordered


def create_thread(
    title: str | None = None,
    recording_id: str | None = None,
) -> dict[str, Any]:
    thread_id = str(uuid4())
    now = utc_now()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO threads (id, title, created_at, updated_at, recording_id)
            VALUES (?, ?, ?, ?, ?)
            """,
            (thread_id, title, now, now, recording_id),
        )
        row = conn.execute(
            "SELECT * FROM threads WHERE id = ?", (thread_id,)
        ).fetchone()
    return dict(row)


def list_threads() -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            "SELECT * FROM threads ORDER BY updated_at DESC"
        ).fetchall()
    return [dict(r) for r in rows]


def find_thread_for_recording(recording_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT * FROM threads
            WHERE recording_id = ?
            ORDER BY updated_at DESC
            LIMIT 1
            """,
            (recording_id,),
        ).fetchone()
    return row_to_dict(row)


def get_thread(thread_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute(
            "SELECT * FROM threads WHERE id = ?", (thread_id,)
        ).fetchone()
    return row_to_dict(row)


def delete_thread(thread_id: str) -> bool:
    if not get_thread(thread_id):
        return False
    with get_db() as conn:
        conn.execute("DELETE FROM messages_fts WHERE thread_id = ?", (thread_id,))
        conn.execute("DELETE FROM messages WHERE thread_id = ?", (thread_id,))
        conn.execute("DELETE FROM threads WHERE id = ?", (thread_id,))
    _delete_thread_index_safe(thread_id)
    return True


def get_thread_messages(thread_id: str) -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT * FROM messages
            WHERE thread_id = ?
            ORDER BY created_at ASC
            """,
            (thread_id,),
        ).fetchall()
    return [dict(r) for r in rows]


def get_message(message_id: str) -> dict[str, Any] | None:
    with get_db() as conn:
        row = conn.execute(
            """
            SELECT m.*, t.title AS thread_title
            FROM messages m
            JOIN threads t ON t.id = m.thread_id
            WHERE m.id = ?
            """,
            (message_id,),
        ).fetchone()
    return row_to_dict(row)


def list_messages() -> list[dict[str, Any]]:
    with get_db() as conn:
        rows = conn.execute(
            """
            SELECT m.*, t.title AS thread_title
            FROM messages m
            JOIN threads t ON t.id = m.thread_id
            ORDER BY m.created_at ASC
            """
        ).fetchall()
    return [dict(row) for row in rows]


def add_message(thread_id: str, role: str, content: str) -> dict[str, Any]:
    message_id = str(uuid4())
    now = utc_now()
    with get_db() as conn:
        conn.execute(
            """
            INSERT INTO messages (id, thread_id, role, content, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (message_id, thread_id, role, content, now),
        )
        conn.execute(
            "UPDATE threads SET updated_at = ? WHERE id = ?",
            (now, thread_id),
        )
        thread = conn.execute(
            "SELECT title FROM threads WHERE id = ?", (thread_id,)
        ).fetchone()
        title_was_set = False
        stripped = content.strip()
        if role == "user" and thread and not thread["title"] and stripped:
            title = stripped.splitlines()[0][:80]
            conn.execute(
                "UPDATE threads SET title = ? WHERE id = ?",
                (title, thread_id),
            )
            title_was_set = True
        if title_was_set:
            _refresh_thread_fts(conn, thread_id)
        else:
            _upsert_message_fts(conn, message_id, thread_id, content)
        row = conn.execute(
            "SELECT * FROM messages WHERE id = ?", (message_id,)
        ).fetchone()
    return dict(row)


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _backfill_fts(conn: sqlite3.Connection) -> None:
    """Insert missing FTS rows from user tables. Never deletes recordings or messages."""
    conn.execute(
        """
        INSERT INTO recordings_fts (recording_id, title, transcript, summary)
        SELECT r.id, coalesce(r.title, ''), coalesce(r.transcript, ''), coalesce(r.summary, '')
        FROM recordings r
        WHERE NOT EXISTS (
            SELECT 1 FROM recordings_fts f WHERE f.recording_id = r.id
        )
        AND (
            coalesce(r.title, '') != ''
            OR coalesce(r.transcript, '') != ''
            OR coalesce(r.summary, '') != ''
        )
        """
    )
    conn.execute(
        """
        INSERT INTO messages_fts (message_id, thread_id, thread_title, content)
        SELECT m.id, m.thread_id, coalesce(t.title, ''), m.content
        FROM messages m
        JOIN threads t ON t.id = m.thread_id
        WHERE NOT EXISTS (
            SELECT 1 FROM messages_fts f WHERE f.message_id = m.id
        )
        """
    )


def _refresh_thread_fts(conn: sqlite3.Connection, thread_id: str) -> None:
    thread = conn.execute(
        "SELECT title FROM threads WHERE id = ?",
        (thread_id,),
    ).fetchone()
    title = (thread["title"] if thread and thread["title"] else "") or ""
    rows = conn.execute(
        "SELECT id, content FROM messages WHERE thread_id = ?",
        (thread_id,),
    ).fetchall()
    conn.execute("DELETE FROM messages_fts WHERE thread_id = ?", (thread_id,))
    conn.executemany(
        """
        INSERT INTO messages_fts (message_id, thread_id, thread_title, content)
        VALUES (?, ?, ?, ?)
        """,
        [(row["id"], thread_id, title, row["content"]) for row in rows],
    )


def _upsert_message_fts(
    conn: sqlite3.Connection,
    message_id: str,
    thread_id: str,
    content: str,
) -> None:
    thread = conn.execute(
        "SELECT title FROM threads WHERE id = ?",
        (thread_id,),
    ).fetchone()
    title = (thread["title"] if thread and thread["title"] else "") or ""
    conn.execute("DELETE FROM messages_fts WHERE message_id = ?", (message_id,))
    conn.execute(
        """
        INSERT INTO messages_fts (message_id, thread_id, thread_title, content)
        VALUES (?, ?, ?, ?)
        """,
        (message_id, thread_id, title, content),
    )


def _pick_marked_snippet(*snippets: str | None) -> str:
    fallback = ""
    for snippet in snippets:
        if not snippet or not str(snippet).strip():
            continue
        text = str(snippet)
        if not fallback:
            fallback = text
        if "[[" in text:
            return text.replace("[[", "").replace("]]", "").strip()
    return fallback.replace("[[", "").replace("]]", "").strip()


def _recording_hit(
    *,
    recording_id: str,
    title: str,
    snippet: str,
    bm25_score: float | None,
    created_at: str | None = None,
) -> dict[str, Any]:
    return {
        "key": f"recording:{recording_id}",
        "source_type": "recording",
        "recording_id": recording_id,
        "thread_id": None,
        "message_id": None,
        "title": title,
        "snippet": snippet,
        "chunk_index": None,
        "bm25_score": bm25_score,
        "created_at": created_at,
    }


def _message_hit(
    *,
    message_id: str,
    thread_id: str,
    title: str,
    role: str,
    snippet: str,
    bm25_score: float | None,
    created_at: str | None = None,
) -> dict[str, Any]:
    body = snippet.strip()
    if body and not body.lower().startswith(f"{role.lower()}:"):
        body = f"{role}: {body}"
    return {
        "key": f"chat:{message_id}",
        "source_type": "chat",
        "recording_id": None,
        "thread_id": thread_id,
        "message_id": message_id,
        "title": title,
        "snippet": body,
        "chunk_index": None,
        "bm25_score": bm25_score,
        "created_at": created_at,
    }


def _recordings_like_fallback(
    conn: sqlite3.Connection,
    query: str,
    limit: int,
    *,
    start: str | None = None,
    end_exclusive: str | None = None,
) -> list[dict[str, Any]]:
    like = _like_pattern(query.strip())
    date_sql, date_params = _created_between("created_at", start, end_exclusive)
    rows = conn.execute(
        f"""
        SELECT * FROM recordings
        WHERE (
            coalesce(transcript, '') LIKE ? ESCAPE '\\'
            OR coalesce(summary, '') LIKE ? ESCAPE '\\'
            OR coalesce(title, '') LIKE ? ESCAPE '\\'
        )
        {date_sql}
        ORDER BY created_at DESC
        LIMIT ?
        """,
        (like, like, like, *date_params, limit),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        snippet = _window(row["transcript"] or row["summary"] or row["title"] or "", query)
        hits.append(
            _recording_hit(
                recording_id=row["id"],
                title=row["title"] or "",
                snippet=snippet,
                bm25_score=None,
                created_at=row["created_at"],
            )
        )
    return hits


def _messages_like_fallback(
    conn: sqlite3.Connection,
    query: str,
    limit: int,
    *,
    start: str | None = None,
    end_exclusive: str | None = None,
) -> list[dict[str, Any]]:
    like = _like_pattern(query.strip())
    date_sql, date_params = _created_between("m.created_at", start, end_exclusive)
    rows = conn.execute(
        f"""
        SELECT m.*, coalesce(t.title, '') AS thread_title
        FROM messages m
        JOIN threads t ON t.id = m.thread_id
        WHERE (
            m.content LIKE ? ESCAPE '\\'
            OR coalesce(t.title, '') LIKE ? ESCAPE '\\'
        )
        {date_sql}
        ORDER BY m.created_at DESC
        LIMIT ?
        """,
        (like, like, *date_params, limit),
    ).fetchall()
    hits: list[dict[str, Any]] = []
    for row in rows:
        hits.append(
            _message_hit(
                message_id=row["id"],
                thread_id=row["thread_id"],
                title=row["thread_title"] or "",
                role=row["role"] or "user",
                snippet=_window(row["content"] or "", query),
                bm25_score=None,
                created_at=row["created_at"],
            )
        )
    return hits


def _window(text: str, query: str, size: int = 280) -> str:
    if not text:
        return ""
    lowered = text.lower()
    idx = lowered.find((query or "").strip().lower())
    if idx < 0:
        return text[:size]
    start = max(0, idx - 80)
    end = min(len(text), idx + size)
    return text[start:end]


def _index_recording_safe(recording_id: str) -> None:
    try:
        from .services.hybrid_search import index_recording

        index_recording(recording_id)
    except Exception as exc:
        logger.error(
            "Recording search index update failed for %s: %s",
            recording_id,
            _redact(exc),
        )


def _delete_recording_index_safe(recording_id: str) -> None:
    try:
        from .services.hybrid_search import delete_recording_index

        delete_recording_index(recording_id)
    except Exception as exc:
        logger.error(
            "Recording vector delete failed for %s: %s",
            recording_id,
            _redact(exc),
        )


def _delete_thread_index_safe(thread_id: str) -> None:
    try:
        from .services.hybrid_search import delete_thread_index

        delete_thread_index(thread_id)
    except Exception as exc:
        logger.error(
            "Thread vector delete failed for %s: %s",
            thread_id,
            _redact(exc),
        )


def _redact(exc: BaseException) -> str:
    from .services.embeddings import redact_secrets

    return redact_secrets(str(exc))
