"""Unit tests for text_chunker and audio_player."""

from __future__ import annotations

import threading
import unittest

import numpy as np

from audio_player import StreamingTTSPlayer, build_wakeup_buffer
from text_chunker import chunk_text_for_tts, normalize_clipboard_text


class _DummyEngine:
    sample_rate = 24000

    def stream_chunks(self, text_chunks: list[str], cancel_event: threading.Event):
        if False:
            yield np.zeros(1, dtype=np.float32)


class TestTextChunker(unittest.TestCase):
    def test_empty_and_whitespace(self) -> None:
        self.assertEqual(normalize_clipboard_text("   \n\t  "), "")
        self.assertEqual(chunk_text_for_tts("   \n\t  "), [])

    def test_first_chunk_stays_short_for_fast_ttfa(self) -> None:
        text = (
            "Hello there, this is a very long opening sentence with several clauses, "
            "designed to verify that the first chunk is kept short for fast startup, "
            "even before the period arrives. And here is a second sentence."
        )
        chunks = chunk_text_for_tts(text, first_chunk_max_chars=120, max_chunk_chars=320)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertLessEqual(len(chunks[0]), 120)

    def test_merges_short_trailing_sentences_within_limit(self) -> None:
        text = "First sentence. Second short one. Third short one."
        chunks = chunk_text_for_tts(text, first_chunk_max_chars=120, max_chunk_chars=320)
        self.assertEqual(chunks[0], "First sentence.")
        self.assertEqual(chunks[1], "Second short one. Third short one.")

    def test_preserves_abbreviations_and_initials(self) -> None:
        text = "Dr. Smith arrived. He waved."
        chunks = chunk_text_for_tts(text, first_chunk_max_chars=120, max_chunk_chars=320)
        self.assertEqual(chunks, ["Dr. Smith arrived.", "He waved."])

    def test_preserves_numbered_list_items(self) -> None:
        text = "1. First item. 2. Second item."
        chunks = chunk_text_for_tts(text, first_chunk_max_chars=120, max_chunk_chars=320)
        self.assertEqual(chunks, ["1. First item.", "2. Second item."])

    def test_filters_unspeakable_markdown_lines(self) -> None:
        self.assertEqual(chunk_text_for_tts("---"), [])
        self.assertEqual(
            chunk_text_for_tts("---\nHello world.\n***"),
            ["Hello world."],
        )

    def test_strips_markdown_asterisks(self) -> None:
        text = (
            "Your sources don't cover **cutting or pruning**.\n"
            "* **Disabling layers:** This skips *updating* them."
        )
        chunks = chunk_text_for_tts(text, first_chunk_max_chars=120, max_chunk_chars=320)
        self.assertEqual(
            chunks,
            [
                "Your sources don't cover cutting or pruning.",
                "Disabling layers: This skips updating them.",
            ],
        )


class TestAudioPlayerHelpers(unittest.TestCase):
    def test_wakeup_buffer_shape_and_fade(self) -> None:
        buf = build_wakeup_buffer(24000)
        self.assertEqual(buf.ndim, 2)
        self.assertEqual(buf.shape[1], 1)
        self.assertLess(abs(float(buf[0, 0])), 1e-7)
        self.assertLess(abs(float(buf[-1, 0])), 1e-7)
        peak = float(np.max(np.abs(buf)))
        self.assertLessEqual(peak, 1.1e-4)
        self.assertGreater(peak, 5e-5)

    def test_session_cancellation(self) -> None:
        player = StreamingTTSPlayer(_DummyEngine())
        self.assertFalse(player.is_playing)
        session_event = player.begin_read_session()
        self.assertTrue(player.is_playing)
        self.assertFalse(session_event.is_set())
        player.stop()
        self.assertTrue(session_event.is_set())
        self.assertFalse(player.is_playing)


if __name__ == "__main__":
    unittest.main()

