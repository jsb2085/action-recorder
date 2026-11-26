from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from action_recorder_server import db
from action_recorder_server.services.insights import (
    CHUNK_CHARS,
    group_insights_by_day,
    parse_model_insights,
    split_chunks,
    summarize_transcript,
)

MODEL_RESPONSE = """\
TITLE: Launch planning
SUMMARY: The team agreed to ship the beta on Friday and to cut the extra dashboard.
TAKEAWAYS:
- Beta ships Friday
- Dashboard is out of scope
TASKS:
- Email the beta list
- Remove the extra dashboard
"""

ALT_RESPONSE = """\
Title: Vendor review
Summary: The vendor call covered pricing and a follow-up demo.
KEY TAKEAWAYS:
- Pricing is still open
NEXT ACTIONS:
1. Book the follow-up demo
"""


class ParseInsightsTests(unittest.TestCase):
    def test_parses_summary_takeaways_and_tasks(self) -> None:
        parsed = parse_model_insights(MODEL_RESPONSE)
        self.assertEqual(parsed.title, "Launch planning")
        self.assertIn("ship the beta on Friday", parsed.summary)
        self.assertEqual(
            parsed.takeaways,
            ["Beta ships Friday", "Dashboard is out of scope"],
        )
        self.assertEqual(
            parsed.tasks,
            ["Email the beta list", "Remove the extra dashboard"],
        )

    def test_accepts_key_takeaways_and_next_actions(self) -> None:
        parsed = parse_model_insights(ALT_RESPONSE)
        self.assertEqual(parsed.title, "Vendor review")
        self.assertEqual(parsed.takeaways, ["Pricing is still open"])
        self.assertEqual(parsed.tasks, ["Book the follow-up demo"])

    def test_dedupes_repeated_items(self) -> None:
        parsed = parse_model_insights(
            "TAKEAWAYS:\n- Ship Friday\n- ship friday.\nTASKS:\n- Email the list\n"
        )
        self.assertEqual(parsed.takeaways, ["Ship Friday"])
        self.assertEqual(parsed.tasks, ["Email the list"])


class ChunkSummaryTests(unittest.TestCase):
    def test_collects_takeaways_from_every_chunk_then_merges(self) -> None:
        part = CHUNK_CHARS
        transcript = (
            ("ALPHA " * part)[:part]
            + ("BETA " * part)[:part]
            + ("GAMMA " * part)[:5000]
        )
        self.assertGreater(len(transcript), CHUNK_CHARS * 2)
        self.assertEqual(len(split_chunks(transcript)), 3)
        calls: list[str] = []

        def complete(system: str, user: str) -> str:
            calls.append(user)
            if "Takeaways from every part" in user:
                return (
                    "TITLE: Full recording\n"
                    "SUMMARY: Alpha, beta, and gamma were all covered.\n"
                    "TAKEAWAYS:\n- Alpha point\n- Beta point\n"
                    "TASKS:\n- Do alpha\n"
                )
            if "ALPHA" in user and "BETA" not in user:
                return "SUMMARY: Alpha only.\nTAKEAWAYS:\n- Alpha point\nTASKS:\n- Do alpha\n"
            if "BETA" in user and "GAMMA" not in user:
                return "SUMMARY: Beta only.\nTAKEAWAYS:\n- Beta point\nTASKS:\n- Do beta\n"
            if "GAMMA" in user:
                return "SUMMARY: Gamma only.\nTAKEAWAYS:\n- Gamma point\nTASKS:\n- Do gamma\n"
            raise AssertionError(f"unexpected chunk: {user[:80]!r}")

        parsed = summarize_transcript(transcript, complete)
        self.assertEqual(parsed.title, "Full recording")
        self.assertIn("gamma", parsed.summary.casefold())
        self.assertEqual(parsed.takeaways, ["Alpha point", "Beta point", "Gamma point"])
        self.assertEqual(parsed.tasks, ["Do alpha", "Do beta", "Do gamma"])
        chunk_calls = [call for call in calls if "Takeaways from every part" not in call]
        self.assertEqual(len(chunk_calls), 3)
        self.assertTrue(any("ALPHA" in call for call in chunk_calls))
        self.assertTrue(any("BETA" in call for call in chunk_calls))
        self.assertTrue(any("GAMMA" in call for call in chunk_calls))
        self.assertIn("- Gamma point", calls[-1])
        self.assertIn("- Do gamma", calls[-1])
        self.assertNotIn(transcript[:CHUNK_CHARS], calls[-1])


class WeekGroupingTests(unittest.TestCase):
    def test_groups_onto_local_days_and_keeps_empty_days(self) -> None:
        now = datetime(2026, 11, 26, 1, 0, tzinfo=timezone.utc)
        items = [
            {
                "id": "t1",
                "recording_id": "rec-standup",
                "recording_title": "Standup",
                "kind": "takeaway",
                "text": "Ship Friday",
                "position": 0,
                "recorded_at": "2026-11-25T15:00:00+00:00",
            },
            {
                "id": "task1",
                "recording_id": "rec-standup",
                "recording_title": "Standup",
                "kind": "task",
                "text": "Email the list",
                "position": 1,
                "recorded_at": "2026-11-25T15:00:00+00:00",
            },
            {
                "id": "t-late",
                "recording_id": "rec-evening",
                "recording_title": "Evening note",
                "kind": "takeaway",
                "text": "Still Tuesday locally",
                "position": 0,
                "recorded_at": "2026-11-25T02:00:00+00:00",
            },
            {
                "id": "t-old",
                "recording_id": "rec-old",
                "recording_title": "Last week edge",
                "kind": "task",
                "text": "Review notes",
                "position": 0,
                "recorded_at": "2026-11-20T03:00:00+00:00",
            },
            {
                "id": "t-outside",
                "recording_id": "rec-outside",
                "recording_title": "October",
                "kind": "takeaway",
                "text": "Too old",
                "position": 0,
                "recorded_at": "2026-10-01T12:00:00+00:00",
            },
        ]
        digest = group_insights_by_day(
            items,
            now=now,
            days=7,
            timezone_name="America/Denver",
        )
        self.assertEqual(digest["days"], 7)
        self.assertEqual(digest["timezone"], "America/Denver")
        dates = [entry["date"] for entry in digest["entries"]]
        self.assertEqual(
            dates,
            [
                "2026-11-25",
                "2026-11-24",
                "2026-11-23",
                "2026-11-22",
                "2026-11-21",
                "2026-11-20",
                "2026-11-19",
            ],
        )
        today = digest["entries"][0]
        self.assertEqual([item["text"] for item in today["takeaways"]], ["Ship Friday"])
        self.assertEqual(today["tasks"][0]["recording_id"], "rec-standup")
        self.assertEqual(today["tasks"][0]["recording_title"], "Standup")
        tuesday = digest["entries"][1]
        self.assertEqual(tuesday["takeaways"][0]["text"], "Still Tuesday locally")
        self.assertEqual(tuesday["tasks"], [])
        for entry in digest["entries"][2:6]:
            self.assertEqual(entry["takeaways"], [])
            self.assertEqual(entry["tasks"], [])
        oldest = digest["entries"][-1]
        self.assertEqual(oldest["date"], "2026-11-19")
        self.assertEqual(oldest["tasks"][0]["text"], "Review notes")
        flat = [
            item["text"]
            for entry in digest["entries"]
            for item in entry["takeaways"] + entry["tasks"]
        ]
        self.assertNotIn("Too old", flat)


class WeekQueryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "insights.db"
        self.patch = patch("action_recorder_server.db.DB_PATH", self.db_path)
        self.index_patch = patch("action_recorder_server.db._index_recording_safe")
        self.delete_index_patch = patch(
            "action_recorder_server.db._delete_recording_index_safe"
        )
        self.patch.start()
        self.index_patch.start()
        self.delete_index_patch.start()
        db.init_db()

    def tearDown(self) -> None:
        self.delete_index_patch.stop()
        self.index_patch.stop()
        self.patch.stop()
        self.tmp.cleanup()

    def _recording(self, title: str, created_at: str) -> str:
        row = db.create_recording(audio_path=str(Path(self.tmp.name) / f"{title}.m4a"))
        db.update_recording(
            row["id"],
            title=title,
            summary="Saved summary",
            status="ready",
            created_at=created_at,
        )
        return row["id"]

    def test_query_groups_items_and_includes_empty_days(self) -> None:
        standup = self._recording("Standup", "2026-11-25T15:00:00+00:00")
        evening = self._recording("Evening note", "2026-11-25T02:00:00+00:00")
        edge = self._recording("Last week edge", "2026-11-20T03:00:00+00:00")
        outside = self._recording("October", "2026-10-01T12:00:00+00:00")
        db.replace_recording_insights(
            standup,
            takeaways=["Ship Friday"],
            tasks=["Email the list"],
        )
        db.replace_recording_insights(
            evening,
            takeaways=["Still Tuesday locally"],
            tasks=[],
        )
        db.replace_recording_insights(edge, takeaways=[], tasks=["Review notes"])
        db.replace_recording_insights(outside, takeaways=["Too old"], tasks=["Ignore me"])

        digest = db.insights_digest(
            days=7,
            timezone_name="America/Denver",
            now=datetime(2026, 11, 26, 1, 0, tzinfo=timezone.utc),
        )
        self.assertEqual([entry["date"] for entry in digest["entries"]][0], "2026-11-25")
        self.assertEqual(len(digest["entries"]), 7)
        self.assertEqual(digest["entries"][0]["takeaways"][0]["recording_id"], standup)
        self.assertEqual(digest["entries"][0]["tasks"][0]["text"], "Email the list")
        self.assertEqual(
            digest["entries"][1]["takeaways"][0]["recording_title"],
            "Evening note",
        )
        for entry in digest["entries"][2:6]:
            self.assertEqual(entry["takeaways"], [])
            self.assertEqual(entry["tasks"], [])
        self.assertEqual(digest["entries"][-1]["tasks"][0]["recording_id"], edge)
        texts = [
            item["text"]
            for entry in digest["entries"]
            for item in entry["takeaways"] + entry["tasks"]
        ]
        self.assertNotIn("Too old", texts)

        detail = db.get_recording(standup)
        assert detail is not None
        self.assertEqual([item["text"] for item in detail["takeaways"]], ["Ship Friday"])
        self.assertEqual([item["text"] for item in detail["tasks"]], ["Email the list"])

        db.delete_recording(standup)
        self.assertEqual(db.insights_for_recording(standup), {"takeaways": [], "tasks": []})
        remaining = db.get_recording(evening)
        assert remaining is not None
        self.assertEqual(remaining["title"], "Evening note")


if __name__ == "__main__":
    unittest.main()
