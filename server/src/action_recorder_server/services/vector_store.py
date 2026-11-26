"""sqlite-vec index for chat messages and recording passages.

Vectors and chunk metadata live in ``server/data/vectors.sqlite``. That file
is only a search index. Deleting rows here never deletes recordings, threads,
or chat messages.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

import sqlite_vec

from ..config import VECTOR_DB_PATH


class SqliteVecStore:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or VECTOR_DB_PATH

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(self.path)
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.enable_load_extension(True)
            sqlite_vec.load(conn)
            conn.enable_load_extension(False)
            conn.execute("PRAGMA journal_mode = WAL").fetchone()
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def hashes_for_recording(self, recording_id: str) -> dict[str, tuple[int, str]]:
        return self._hashes("recording_id", recording_id)

    def hashes_for_message(self, message_id: str) -> dict[str, tuple[int, str]]:
        return self._hashes("message_id", message_id)

    def _hashes(self, column: str, value: str) -> dict[str, tuple[int, str]]:
        if column not in {"recording_id", "message_id", "thread_id"}:
            raise ValueError(f"Unsupported chunk column: {column}")
        with self._connect() as conn:
            if not _table_exists(conn, "search_chunks"):
                return {}
            rows = conn.execute(
                f"""
                SELECT id, chunk_key, content_hash
                FROM search_chunks
                WHERE {column} = ?
                """,
                (value,),
            ).fetchall()
        return {row["chunk_key"]: (row["id"], row["content_hash"]) for row in rows}

    def replace_chunks(
        self,
        delete_ids: list[int],
        rows: list[tuple[dict[str, Any], list[float]]],
    ) -> None:
        """Drop stale index rows, then insert newly embedded chunks."""
        if not delete_ids and not rows:
            return
        with self._connect() as conn:
            if rows:
                dimension = len(rows[0][1])
                if any(len(vector) != dimension for _, vector in rows):
                    raise ValueError("Embedding vectors have inconsistent dimensions")
                _ensure_schema(conn, dimension)
            elif not _table_exists(conn, "search_chunks"):
                return
            for chunk_id in delete_ids:
                conn.execute("DELETE FROM vec_chunks WHERE rowid = ?", (chunk_id,))
                conn.execute("DELETE FROM search_chunks WHERE id = ?", (chunk_id,))
            for chunk, vector in rows:
                cursor = conn.execute(
                    """
                    INSERT INTO search_chunks (
                        chunk_key, source_type, recording_id, thread_id, message_id,
                        chunk_index, section, title, text, content_hash, embedding_model
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk["chunk_key"],
                        chunk["source_type"],
                        chunk.get("recording_id"),
                        chunk.get("thread_id"),
                        chunk.get("message_id"),
                        chunk["chunk_index"],
                        chunk["section"],
                        chunk.get("title") or "",
                        chunk["text"],
                        chunk["content_hash"],
                        chunk["embedding_model"],
                    ),
                )
                conn.execute(
                    """
                    INSERT INTO vec_chunks(rowid, embedding, source_type)
                    VALUES (?, ?, ?)
                    """,
                    (
                        cursor.lastrowid,
                        sqlite_vec.serialize_float32(vector),
                        chunk["source_type"],
                    ),
                )

    def delete_recording(self, recording_id: str) -> None:
        self._delete_where("recording_id", recording_id)

    def delete_message(self, message_id: str) -> None:
        self._delete_where("message_id", message_id)

    def delete_thread(self, thread_id: str) -> None:
        self._delete_where("thread_id", thread_id)

    def delete_source_type(self, source_type: str) -> int:
        """Remove every chunk of one source. Returns how many rows were deleted."""
        with self._connect() as conn:
            if not _table_exists(conn, "search_chunks"):
                return 0
            ids = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM search_chunks WHERE source_type = ?",
                    (source_type,),
                ).fetchall()
            ]
            for chunk_id in ids:
                conn.execute("DELETE FROM vec_chunks WHERE rowid = ?", (chunk_id,))
            conn.execute(
                "DELETE FROM search_chunks WHERE source_type = ?",
                (source_type,),
            )
        return len(ids)

    def _delete_where(self, column: str, value: str) -> None:
        if column not in {"recording_id", "message_id", "thread_id"}:
            raise ValueError(f"Unsupported chunk column: {column}")
        with self._connect() as conn:
            if not _table_exists(conn, "search_chunks"):
                return
            ids = [
                row["id"]
                for row in conn.execute(
                    f"SELECT id FROM search_chunks WHERE {column} = ?",
                    (value,),
                ).fetchall()
            ]
            for chunk_id in ids:
                conn.execute("DELETE FROM vec_chunks WHERE rowid = ?", (chunk_id,))
            conn.execute(
                f"DELETE FROM search_chunks WHERE {column} = ?",
                (value,),
            )

    def search(
        self,
        vector: list[float],
        *,
        limit: int,
        source_type: str | None = None,
    ) -> list[dict[str, Any]]:
        """Nearest chunks. OpenAI embeddings are unit length, so L2 rank matches cosine rank."""
        if limit <= 0 or not vector:
            return []
        with self._connect() as conn:
            if not _table_exists(conn, "vec_chunks"):
                return []
            dimension = _read_dimension(conn)
            if dimension is None or len(vector) != dimension:
                return []
            query = sqlite_vec.serialize_float32(vector)
            if source_type:
                rows = conn.execute(
                    """
                    SELECT
                        c.chunk_key, c.source_type, c.recording_id, c.thread_id,
                        c.message_id, c.chunk_index, c.section, c.title, c.text,
                        v.distance AS distance
                    FROM vec_chunks v
                    JOIN search_chunks c ON c.id = v.rowid
                    WHERE v.embedding MATCH ? AND k = ? AND v.source_type = ?
                    """,
                    (query, int(limit), source_type),
                ).fetchall()
            else:
                rows = conn.execute(
                    """
                    SELECT
                        c.chunk_key, c.source_type, c.recording_id, c.thread_id,
                        c.message_id, c.chunk_index, c.section, c.title, c.text,
                        v.distance AS distance
                    FROM vec_chunks v
                    JOIN search_chunks c ON c.id = v.rowid
                    WHERE v.embedding MATCH ? AND k = ?
                    """,
                    (query, int(limit)),
                ).fetchall()
        return [dict(row) for row in rows]

    def count(self, source_type: str | None = None) -> int:
        with self._connect() as conn:
            if not _table_exists(conn, "search_chunks"):
                return 0
            if source_type:
                row = conn.execute(
                    "SELECT COUNT(*) AS n FROM search_chunks WHERE source_type = ?",
                    (source_type,),
                ).fetchone()
            else:
                row = conn.execute("SELECT COUNT(*) AS n FROM search_chunks").fetchone()
        return int(row["n"]) if row else 0

    def counts(self) -> dict[str, int]:
        with self._connect() as conn:
            if not _table_exists(conn, "search_chunks"):
                return {}
            rows = conn.execute(
                """
                SELECT source_type, COUNT(*) AS n
                FROM search_chunks
                GROUP BY source_type
                """
            ).fetchall()
        return {row["source_type"]: row["n"] for row in rows}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type IN ('table', 'virtual') AND name = ?",
        (name,),
    ).fetchone()
    return row is not None


def _read_dimension(conn: sqlite3.Connection) -> int | None:
    if not _table_exists(conn, "vec_meta"):
        return None
    row = conn.execute(
        "SELECT value FROM vec_meta WHERE key = 'dim'"
    ).fetchone()
    if row is None:
        return None
    return int(row["value"])


def _ensure_schema(conn: sqlite3.Connection, dimension: int) -> None:
    current = _read_dimension(conn)
    if current == dimension and _table_exists(conn, "vec_chunks"):
        return
    if current is not None and current != dimension:
        conn.execute("DROP TABLE IF EXISTS vec_chunks")
        conn.execute("DROP TABLE IF EXISTS search_chunks")
        conn.execute("DROP TABLE IF EXISTS vec_meta")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS vec_meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS search_chunks (
            id INTEGER PRIMARY KEY,
            chunk_key TEXT NOT NULL UNIQUE,
            source_type TEXT NOT NULL,
            recording_id TEXT,
            thread_id TEXT,
            message_id TEXT,
            chunk_index INTEGER NOT NULL,
            section TEXT NOT NULL,
            title TEXT,
            text TEXT NOT NULL,
            content_hash TEXT NOT NULL,
            embedding_model TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_search_chunks_recording ON search_chunks(recording_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_search_chunks_message ON search_chunks(message_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_search_chunks_thread ON search_chunks(thread_id)"
    )
    if not _table_exists(conn, "vec_chunks"):
        conn.execute(
            f"""
            CREATE VIRTUAL TABLE vec_chunks USING vec0(
                embedding float[{int(dimension)}],
                source_type text partition key
            )
            """
        )
    conn.execute(
        """
        INSERT INTO vec_meta (key, value) VALUES ('dim', ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """,
        (str(int(dimension)),),
    )
