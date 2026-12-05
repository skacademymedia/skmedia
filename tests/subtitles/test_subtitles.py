from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from a3_cce_edit_room.subtitles import (
    SubtitleAlignmentError, align_approved_text, render_ass, render_srt,
)


class SubtitleAlignmentTests(unittest.TestCase):
    def test_matches_exact_approved_unicode_and_renders_srt_ass(self):
        words = [
            {"word": "வணக்கம்,", "start": 0.2, "end": 0.8},
            {"word": "world!", "start": 0.85, "end": 1.2},
        ]
        cues = align_approved_text("வணக்கம் world", words, audio_duration_s=1.3)
        self.assertEqual(len(cues), 1)
        self.assertEqual(cues[0].text, "வணக்கம் world")
        self.assertIn("00:00:00,200 --> 00:00:01,200", render_srt(cues))
        ass = render_ass(cues)
        self.assertIn("Noto Sans Tamil", ass)
        self.assertIn("வணக்கம் world", ass)

    def test_rejects_transcription_mismatch_instead_of_rewriting_approved_text(self):
        words = [{"word": "நலமா", "start": 0.0, "end": 0.7}]
        with self.assertRaisesRegex(SubtitleAlignmentError, "review required"):
            align_approved_text("நலமா நண்பரே", words, audio_duration_s=2.0)

    def test_rejects_missing_or_overlapping_timestamps(self):
        with self.assertRaisesRegex(SubtitleAlignmentError, "overlaps"):
            align_approved_text("alpha beta", [
                {"word": "alpha", "start": 0.0, "end": 0.8},
                {"word": "beta", "start": 0.7, "end": 1.0},
            ], audio_duration_s=2.0)

    def test_rejects_phrase_that_exceeds_line_bounds(self):
        words = [{"word": "supersuperlong", "start": 0.0, "end": 1.0}]
        with self.assertRaisesRegex(SubtitleAlignmentError, "single word exceeds"):
            align_approved_text("supersuperlong", words, audio_duration_s=2.0,
                                max_chars=8, max_lines=1)

    def test_rejects_timestamp_after_measured_audio_duration(self):
        with self.assertRaisesRegex(SubtitleAlignmentError, "ends after the prepared narration"):
            align_approved_text("alpha", [{"word": "alpha", "start": 1.0, "end": 1.5}],
                                audio_duration_s=1.2)


if __name__ == "__main__":
    unittest.main()
