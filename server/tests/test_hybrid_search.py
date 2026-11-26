from __future__ import annotations

import inspect
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from action_recorder_server import db
from action_recorder_server.services import agent as agent_mod
from action_recorder_server.services.hybrid_search import (
    build_message_chunks,
    build_recording_chunks,
    chunk_text,
    date_bounds,
    format_hits,
    hybrid_search,
    index_message,
    index_recording,
    reciprocal_rank_fusion,
)
from action_recorder_server.services.vector_store import SqliteVecStore


def _memory_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    db.initialize(conn)
    return conn


def _insert_recording(
    conn: sqlite3.Connection,
    recording_id: str,
    *,
    title: str,
    transcript: str,
    summary: str = "",
    created_at: str = "2020-01-01T00:00:00+00:00",
) -> None:
    conn.execute(
        """
        INSERT INTO recordings (id, title, status, created_at, audio_path, transcript, summary)
        VALUES (?, ?, 'ready', ?, ?, ?, ?)
        """,
        (recording_id, title, created_at, f"/tmp/{recording_id}.m4a", transcript, summary),
    )


class FusionTests(unittest.TestCase):
    def test_reciprocal_rank_fusion_scores_and_order(self) -> None:
        vector = [
            {"key": "a", "snippet": "vector-a"},
            {"key": "b", "snippet": "vector-b"},
        ]
        bm25 = [
            {"key": "b", "snippet": "bm25-b"},
            {"key": "c", "snippet": "bm25-c"},
        ]
        fused = reciprocal_rank_fusion([vector, bm25], k=60)
        scores = {item["key"]: item["rrf_score"] for item in fused}
        self.assertAlmostEqual(scores["a"], 1 / 61)
        self.assertAlmostEqual(scores["b"], (1 / 62) + (1 / 61))
        self.assertAlmostEqual(scores["c"], 1 / 62)
        self.assertEqual([item["key"] for item in fused], ["b", "a", "c"])
        # b is rank 1 on the keyword list and rank 2 on the vector list,
        # so the keyword snippet is the one that ranked it higher.
        self.assertEqual(fused[0]["snippet"], "bm25-b")
        self.assertEqual(fused[0]["ranks"], [2, 1])

    def test_tie_keeps_earlier_list_and_sorts_keys(self) -> None:
        fused = reciprocal_rank_fusion(
            [
                [{"key": "b", "snippet": "from-vector"}],
                [{"key": "a", "snippet": "from-bm25"}],
            ],
            k=60,
        )
        self.assertEqual([item["key"] for item in fused], ["a", "b"])
        self.assertAlmostEqual(fused[0]["rrf_score"], fused[1]["rrf_score"])
        self.assertEqual(fused[1]["snippet"], "from-vector")

    def test_better_bm25_rank_wins_the_snippet(self) -> None:
        fused = reciprocal_rank_fusion(
            [
                [{"key": "a", "snippet": "vector"}],
                [{"key": "a", "snippet": "keyword"}],
            ],
            k=60,
        )
        self.assertEqual(len(fused), 1)
        self.assertEqual(fused[0]["ranks"], [1, 1])
        self.assertEqual(fused[0]["snippet"], "vector")

        fused = reciprocal_rank_fusion(
            [
                [{"key": "other", "snippet": "x"}, {"key": "a", "snippet": "vector"}],
                [{"key": "a", "snippet": "keyword"}],
            ],
            k=60,
        )
        winner = next(item for item in fused if item["key"] == "a")
        self.assertEqual(winner["snippet"], "keyword")
        self.assertEqual(winner["ranks"], [2, 1])


class ChunkTests(unittest.TestCase):
    def test_chunk_text_overlap_is_stable(self) -> None:
        self.assertEqual(chunk_text("   "), [])
        self.assertEqual(chunk_text("short note"), ["short note"])
        text = " ".join(f"w{i:04d}" for i in range(400))
        first = chunk_text(text, size=500, overlap=80)
        second = chunk_text(text, size=500, overlap=80)
        self.assertEqual(first, second)
        self.assertGreater(len(first), 1)
        self.assertIn("w0000", first[0])
        self.assertIn("w0399", first[-1])
        self.assertTrue(set(first[0].split()) & set(first[1].split()))

    def test_recording_and_message_chunk_ids(self) -> None:
        transcript = " ".join(f"w{i:04d}" for i in range(400))
        row = {
            "id": "rec-1",
            "title": "Budget review",
            "summary": "Talked about the quarterly budget.",
            "transcript": transcript,
        }
        chunks = build_recording_chunks(row, model="text-embedding-3-small")
        again = build_recording_chunks(row, model="text-embedding-3-small")
        self.assertEqual(
            [chunk["chunk_key"] for chunk in chunks],
            [chunk["chunk_key"] for chunk in again],
        )
        self.assertEqual(
            [chunk["content_hash"] for chunk in chunks],
            [chunk["content_hash"] for chunk in again],
        )
        self.assertEqual(chunks[0]["chunk_key"], "recording:rec-1:title:0")
        transcript_keys = [
            chunk["chunk_key"]
            for chunk in chunks
            if chunk["section"] == "transcript"
        ]
        self.assertGreater(len(transcript_keys), 1)
        self.assertEqual(
            transcript_keys,
            [f"recording:rec-1:transcript:{index}" for index in range(len(transcript_keys))],
        )
        other_model = build_recording_chunks(row, model="other-model")
        self.assertEqual(other_model[0]["chunk_key"], chunks[0]["chunk_key"])
        self.assertNotEqual(other_model[0]["content_hash"], chunks[0]["content_hash"])

        message = build_message_chunks(
            {
                "id": "msg-1",
                "thread_id": "thread-1",
                "role": "user",
                "content": "where did I leave the budget notes",
                "thread_title": "Budget",
            },
            model="text-embedding-3-small",
        )
        self.assertEqual(message[0]["chunk_key"], "chat:msg-1:0")
        self.assertEqual(message[0]["source_type"], "chat")
        self.assertEqual(message[0]["thread_id"], "thread-1")
        self.assertIn("Thread: Budget", message[0]["embed_text"])
        self.assertEqual(build_message_chunks({"id": "m", "thread_id": "t", "content": "  "}, model="m"), [])


class Bm25Tests(unittest.TestCase):
    def test_bm25_orders_by_score_and_backfill_keeps_rows(self) -> None:
        conn = _memory_db()
        repeated = " ".join(["apple"] * 5 + ["other"] * 5)
        once = " ".join(["apple"] * 1 + ["other"] * 9)
        _insert_recording(conn, "rec-many", title="Many", transcript=repeated, summary="fruit")
        _insert_recording(
            conn,
            "rec-once",
            title="Once",
            transcript=once,
            summary="fruit",
            created_at="2020-01-02T00:00:00+00:00",
        )
        conn.execute(
            """
            INSERT INTO threads (id, title, created_at, updated_at)
            VALUES ('thr-1', 'Fruit chat', '2020-01-01T00:00:00+00:00', '2020-01-01T00:00:00+00:00')
            """
        )
        conn.execute(
            """
            INSERT INTO messages (id, thread_id, role, content, created_at)
            VALUES ('msg-many', 'thr-1', 'user', ?, '2020-01-01T00:00:00+00:00')
            """,
            (" ".join(["apple"] * 5 + ["extra"] * 5),),
        )
        conn.execute(
            """
            INSERT INTO messages (id, thread_id, role, content, created_at)
            VALUES ('msg-once', 'thr-1', 'assistant', ?, '2020-01-02T00:00:00+00:00')
            """,
            (" ".join(["apple"] * 1 + ["extra"] * 9),),
        )
        db._backfill_fts(conn)
        db._backfill_fts(conn)

        self.assertEqual(conn.execute("SELECT COUNT(*) FROM recordings").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM recordings_fts").fetchone()[0], 2)
        self.assertEqual(conn.execute("SELECT COUNT(*) FROM messages_fts").fetchone()[0], 2)

        recordings = db._search_recordings_bm25(conn, 'apple OR "banana" (*', 5)
        self.assertEqual(recordings[0]["recording_id"], "rec-many")
        self.assertLess(recordings[0]["bm25_score"], recordings[1]["bm25_score"])
        self.assertIn("apple", recordings[0]["snippet"].lower())
        self.assertEqual(recordings[0]["key"], "recording:rec-many")

        dated = db._search_recordings_bm25(
            conn, "apple", 5, start="2020-01-02", end_exclusive="2020-01-03"
        )
        self.assertEqual([hit["recording_id"] for hit in dated], ["rec-once"])

        messages = db._search_messages_bm25(conn, "apple", 5)
        self.assertEqual(messages[0]["message_id"], "msg-many")
        self.assertLess(messages[0]["bm25_score"], messages[1]["bm25_score"])
        self.assertEqual(messages[0]["source_type"], "chat")
        self.assertEqual(messages[0]["thread_id"], "thr-1")
        self.assertTrue(messages[0]["snippet"].lower().startswith("user:"))

    def test_match_query_quotes_operators(self) -> None:
        self.assertEqual(db.fts_match_query('apple OR "drop table"'), '"apple" OR "OR" OR "drop" OR "table"')
        self.assertIsNone(db.fts_match_query("..."))


class VectorAndIndexTests(unittest.TestCase):
    def test_sqlite_vec_search_and_idempotent_index(self) -> None:
        with TemporaryDirectory() as tmp:
            store = SqliteVecStore(Path(tmp) / "vectors.sqlite")
            self.assertEqual(store.search([1.0, 0.0, 0.0, 0.0], limit=3), [])
            store.replace_chunks(
                [],
                [
                    (_chunk("recording:r1:transcript:0", "recording", recording_id="r1", text="alpha"), [1.0, 0.0, 0.0, 0.0]),
                    (_chunk("chat:m1:0", "chat", message_id="m1", thread_id="t1", text="beta"), [0.0, 1.0, 0.0, 0.0]),
                ],
            )
            nearest = store.search([0.9, 0.1, 0.0, 0.0], limit=2, source_type="recording")
            self.assertEqual([row["chunk_key"] for row in nearest], ["recording:r1:transcript:0"])
            mixed = store.search([0.2, 0.9, 0.0, 0.0], limit=2)
            self.assertEqual(mixed[0]["source_type"], "chat")

            calls = {"n": 0}

            def fake_embed(texts: list[str]) -> list[list[float]]:
                calls["n"] += 1
                return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

            row = {
                "id": "r1",
                "title": "Hello",
                "summary": "Short summary",
                "transcript": "hello world from the recorder",
                "status": "ready",
            }
            index_store = SqliteVecStore(Path(tmp) / "index.sqlite")
            with patch(
                "action_recorder_server.services.hybrid_search.db.get_recording",
                return_value=row,
            ):
                index_recording("r1", store=index_store, embed=fake_embed, model="test-model")
                first = calls["n"]
                index_recording("r1", store=index_store, embed=fake_embed, model="test-model")
            self.assertGreaterEqual(first, 1)
            self.assertEqual(calls["n"], first)
            indexed = index_store.search([1.0, 0.0, 0.0, 0.0], limit=5, source_type="recording")
            self.assertTrue(any(hit["recording_id"] == "r1" for hit in indexed))

            changed = dict(row, transcript="hello world from the recorder and then something new")
            with patch(
                "action_recorder_server.services.hybrid_search.db.get_recording",
                return_value=changed,
            ):
                index_recording("r1", store=index_store, embed=fake_embed, model="test-model")
            self.assertGreater(calls["n"], first)
            index_store.delete_recording("r1")
            self.assertEqual(
                index_store.search([1.0, 0.0, 0.0, 0.0], limit=5, source_type="recording"),
                [],
            )

    def test_chats_are_not_stored_in_the_vector_index(self) -> None:
        with TemporaryDirectory() as tmp:
            store = SqliteVecStore(Path(tmp) / "vectors.sqlite")
            store.replace_chunks(
                [],
                [
                    (_chunk("recording:r1:transcript:0", "recording", recording_id="r1", text="alpha"), [1.0, 0.0, 0.0, 0.0]),
                    (_chunk("chat:m1:0", "chat", message_id="m1", thread_id="t1", text="beta"), [0.0, 1.0, 0.0, 0.0]),
                ],
            )

            def fail_embed(texts: list[str]) -> list[list[float]]:
                raise AssertionError(f"chats must not be embedded: {texts}")

            self.assertEqual(store.counts().get("chat"), 1)
            index_message("m1", store=store, embed=fail_embed, model="test-model")
            self.assertNotIn("chat", store.counts())
            store.replace_chunks(
                [],
                [
                    (_chunk("chat:m2:0", "chat", message_id="m2", thread_id="t1", text="gamma"), [0.0, 0.0, 1.0, 0.0]),
                ],
            )
            self.assertEqual(store.delete_source_type("chat"), 1)
            self.assertNotIn("chat", store.counts())
            remaining = store.search([1.0, 0.0, 0.0, 0.0], limit=5, source_type="recording")
            self.assertEqual([row["chunk_key"] for row in remaining], ["recording:r1:transcript:0"])

    def test_date_window_keeps_the_in_range_recording(self) -> None:
        self.assertEqual(date_bounds("2020-01-03", "2020-01-03"), ("2020-01-03", "2020-01-04"))
        with self.assertRaises(ValueError):
            date_bounds("2020-02-01", "2020-01-01")
        with TemporaryDirectory() as tmp:
            store = SqliteVecStore(Path(tmp) / "vectors.sqlite")
            store.replace_chunks(
                [],
                [
                    (_chunk("recording:old:transcript:0", "recording", recording_id="old", text="closer"), [1.0, 0.0, 0.0, 0.0]),
                    (_chunk("recording:new:transcript:0", "recording", recording_id="new", text="later"), [0.0, 1.0, 0.0, 0.0]),
                ],
            )

            def embed(texts: list[str]) -> list[list[float]]:
                return [[1.0, 0.0, 0.0, 0.0] for _ in texts]

            with (
                patch(
                    "action_recorder_server.services.hybrid_search.db.recordings_created_between",
                    return_value={"new": "2020-01-03T12:00:00+00:00"},
                ),
                patch(
                    "action_recorder_server.services.hybrid_search.db.search_recordings_bm25",
                    return_value=[],
                ),
                patch(
                    "action_recorder_server.services.hybrid_search.db.search_messages_bm25",
                    return_value=[],
                ),
            ):
                hits = hybrid_search(
                    "apple",
                    start_date="2020-01-03",
                    end_date="2020-01-03",
                    store=store,
                    embed=embed,
                    limit=5,
                )
            self.assertEqual([hit["recording_id"] for hit in hits], ["new"])
            self.assertEqual(hits[0]["created_at"], "2020-01-03T12:00:00+00:00")
            rendered = format_hits(hits, empty="none")
            self.assertIn("created=2020-01-03", rendered)


class HybridToolTests(unittest.TestCase):
    def test_hybrid_search_merges_lists(self) -> None:
        vector = [
            {
                "key": "recording:1",
                "source_type": "recording",
                "recording_id": "1",
                "thread_id": None,
                "message_id": None,
                "title": "Apples",
                "snippet": "vector passage",
                "chunk_index": 2,
            }
        ]
        recordings = [
            {
                "key": "recording:1",
                "source_type": "recording",
                "recording_id": "1",
                "thread_id": None,
                "message_id": None,
                "title": "Apples",
                "snippet": "bm25 passage",
                "chunk_index": None,
            },
            {
                "key": "recording:2",
                "source_type": "recording",
                "recording_id": "2",
                "thread_id": None,
                "message_id": None,
                "title": "Other",
                "snippet": "only keywords",
                "chunk_index": None,
            },
        ]
        messages = [
            {
                "key": "chat:9",
                "source_type": "chat",
                "recording_id": None,
                "thread_id": "thread-9",
                "message_id": "9",
                "title": "Fruit thread",
                "snippet": "user: apples",
                "chunk_index": None,
            }
        ]
        with (
            patch(
                "action_recorder_server.services.hybrid_search._vector_parent_hits",
                return_value=vector,
            ),
            patch(
                "action_recorder_server.services.hybrid_search.db.search_recordings_bm25",
                return_value=recordings,
            ) as recordings_bm25,
            patch(
                "action_recorder_server.services.hybrid_search.db.search_messages_bm25",
                return_value=messages,
            ) as messages_bm25,
        ):
            hits = hybrid_search("apples", limit=5)
            recording_only = hybrid_search("apples", limit=5, source="recording")
        self.assertEqual([hit["key"] for hit in hits], ["recording:1", "chat:9", "recording:2"])
        self.assertEqual(hits[0]["vector_rank"], 1)
        self.assertEqual(hits[0]["bm25_rank"], 1)
        self.assertEqual(hits[0]["snippet"], "vector passage")
        self.assertEqual(hits[1]["source_type"], "chat")
        self.assertEqual(hits[1]["thread_id"], "thread-9")
        rendered = format_hits(hits, empty="none")
        self.assertIn("source=recording", rendered)
        self.assertIn("recording_id=1", rendered)
        self.assertIn("source=chat", rendered)
        self.assertIn("message_id=9", rendered)
        self.assertIn("thread_id=thread-9", rendered)
        self.assertEqual([hit["key"] for hit in recording_only], ["recording:1", "recording:2"])
        self.assertGreaterEqual(messages_bm25.call_count, 1)
        recordings_bm25.assert_called()

    def test_agent_tools_use_hybrid_search(self) -> None:
        self.assertIn("hybrid_search", agent_mod.SYSTEM_PROMPT)
        source = inspect.getsource(agent_mod.get_agent)
        self.assertIn("hybrid_search", source)
        self.assertIn("list_recordings", source)
        self.assertIn("get_transcript", source)
        self.assertIn("search_transcripts", source)
        with patch(
            "action_recorder_server.services.agent.run_hybrid_search",
            return_value=[],
        ) as run:
            empty = agent_mod.search_transcripts("budget")
            agent_mod.hybrid_search("budget")
        self.assertIn("No matching recordings", empty)
        self.assertEqual(run.call_args_list[0].args, ("budget",))
        self.assertEqual(
            run.call_args_list[0].kwargs,
            {"source": "recording", "start_date": None, "end_date": None},
        )
        self.assertEqual(run.call_args_list[1].args, ("budget",))
        self.assertEqual(
            run.call_args_list[1].kwargs,
            {"start_date": None, "end_date": None},
        )


def _chunk(
    chunk_key: str,
    source_type: str,
    *,
    recording_id: str | None = None,
    thread_id: str | None = None,
    message_id: str | None = None,
    text: str,
) -> dict:
    return {
        "chunk_key": chunk_key,
        "source_type": source_type,
        "recording_id": recording_id,
        "thread_id": thread_id,
        "message_id": message_id,
        "chunk_index": 0,
        "section": "transcript" if source_type == "recording" else "message",
        "title": "Title",
        "text": text,
        "content_hash": "hash",
        "embedding_model": "test",
    }


if __name__ == "__main__":
    unittest.main()
