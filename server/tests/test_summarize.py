"""Summary chunking without calling OpenAI."""

from __future__ import annotations

import unittest

from action_recorder_server.services.summarize import (
    SUMMARY_CHUNK_CHARS,
    chunk_text,
    parse_title_summary,
    reduce_transcript,
)


class ChunkTextTests(unittest.TestCase):
    def test_boundaries(self) -> None:
        self.assertEqual(chunk_text("a" * SUMMARY_CHUNK_CHARS), ["a" * SUMMARY_CHUNK_CHARS])
        self.assertEqual(
            chunk_text("a" * (SUMMARY_CHUNK_CHARS + 1)),
            ["a" * SUMMARY_CHUNK_CHARS, "a"],
        )
        longer = "a" * (SUMMARY_CHUNK_CHARS * 2 + 1)
        chunks = chunk_text(longer)
        self.assertEqual(
            [len(chunk) for chunk in chunks],
            [SUMMARY_CHUNK_CHARS, SUMMARY_CHUNK_CHARS, 1],
        )
        self.assertEqual("".join(chunks), longer)


class ReduceTranscriptTests(unittest.TestCase):
    def test_transcript_over_40k_is_reduced_in_full(self) -> None:
        transcript = ("A" * 20_000) + ("B" * 20_000) + ("C" * 5_000)
        self.assertGreater(len(transcript), 40_000)
        expected = chunk_text(transcript)
        self.assertEqual(
            [len(chunk) for chunk in expected],
            [20_000, 20_000, 5_000],
        )
        self.assertTrue(expected[0].startswith("A") and set(expected[0]) == {"A"})
        self.assertTrue(set(expected[1]) == {"B"})
        self.assertTrue(expected[2].startswith("C") and set(expected[2]) == {"C"})

        calls: list[tuple[str, bool]] = []

        def fake(text: str, final: bool) -> str:
            calls.append((text, final))
            if final:
                return "TITLE: Whole recording\nSUMMARY: Covered the entire transcript."
            found = [letter for letter in "ABC" if letter in text]
            head = "".join(found)
            return head + ("." * (9_000 - len(head)))

        result = reduce_transcript(transcript, fake)

        self.assertEqual(
            [len(text) for text, _final in calls[:3]],
            [20_000, 20_000, 5_000],
        )
        self.assertEqual([final for _text, final in calls[:3]], [False, False, False])
        # Three 9_000-character partials joined with blank lines are still over
        # 20_000, so the loop runs again and then one combine pass.
        self.assertEqual(len(calls), 6)
        self.assertEqual([final for _text, final in calls], [False, False, False, False, False, True])
        self.assertTrue(all(len(text) <= SUMMARY_CHUNK_CHARS for text, _final in calls))
        final_text = calls[-1][0]
        self.assertIn("A", final_text)
        self.assertIn("B", final_text)
        self.assertIn("C", final_text)
        self.assertNotEqual(final_text, transcript[:SUMMARY_CHUNK_CHARS])
        self.assertEqual(result, "TITLE: Whole recording\nSUMMARY: Covered the entire transcript.")

    def test_short_transcript_is_one_final_call(self) -> None:
        calls: list[bool] = []

        def fake(text: str, final: bool) -> str:
            calls.append(final)
            self.assertEqual(text, "hello")
            return "TITLE: Hello\nSUMMARY: Hello."

        result = reduce_transcript("hello", fake)
        self.assertEqual(calls, [True])
        self.assertIn("SUMMARY:", result)

    def test_raises_when_summaries_never_converge(self) -> None:
        def grow(text: str, final: bool) -> str:
            return text + "MORE"

        with self.assertRaises(RuntimeError):
            reduce_transcript("A" * 25_000, grow)


class ParseTitleTests(unittest.TestCase):
    def test_title_comes_from_final_summary_and_is_capped(self) -> None:
        title, summary = parse_title_summary(
            "A complete summary of the whole hour together.",
            "IGNORE " * 50,
        )
        self.assertEqual(title, "A complete summary of the whole")
        self.assertTrue(summary.startswith("A complete summary"))

        long_title = "TITLE: " + ("Word " * 40) + "\nSUMMARY: All of it."
        title, summary = parse_title_summary(long_title, "transcript")
        self.assertEqual(len(title), 120)
        self.assertEqual(summary, "All of it.")


if __name__ == "__main__":
    unittest.main()
