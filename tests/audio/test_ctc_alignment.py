import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from a3_cce_edit_room.ctc_alignment import CTCAlignmentError, align_ctc_words


def log_emissions(rows):
    return np.log(np.asarray(rows, dtype=np.float64))


class CTCAlignmentTests(unittest.TestCase):
    def test_aligns_exact_tamil_and_english_words_from_ctc_path(self):
        rows = [
            [0.98, 0.01, 0.01],
            [0.01, 0.98, 0.01],
            [0.01, 0.98, 0.01],
            [0.98, 0.01, 0.01],
            [0.01, 0.01, 0.98],
            [0.98, 0.01, 0.01],
        ]
        result = align_ctc_words(
            log_emissions(rows), [1, 2], [0, 1], ["வணக்கம்", "doctor"],
            blank_id=0, frame_step_seconds=0.1, audio_duration_seconds=0.6,
            minimum_token_score=0.8,
        )
        self.assertEqual([item["word"] for item in result], ["வணக்கம்", "doctor"])
        self.assertAlmostEqual(result[0]["start"], 0.1)
        self.assertAlmostEqual(result[0]["end"], 0.3)
        self.assertAlmostEqual(result[1]["start"], 0.4)
        self.assertAlmostEqual(result[1]["end"], 0.5)
        self.assertGreaterEqual(result[0]["alignment_score"], 0.8)

    def test_repeated_ctc_tokens_require_an_observed_blank_frame(self):
        rows = [
            [0.01, 0.98],
            [0.98, 0.01],
            [0.01, 0.98],
            [0.98, 0.01],
        ]
        result = align_ctc_words(
            log_emissions(rows), [1, 1], [0, 1], ["same", "same"],
            blank_id=0, frame_step_seconds=0.1, audio_duration_seconds=0.4,
            minimum_token_score=0.8,
        )
        self.assertLess(result[0]["end"], result[1]["start"])

    def test_rejects_low_confidence_invalid_mapping_or_insufficient_frames(self):
        low_score = log_emissions([[0.34, 0.33, 0.33]] * 4)
        with self.assertRaisesRegex(CTCAlignmentError, "alignment-score threshold"):
            align_ctc_words(
                low_score, [1], [0], ["word"], blank_id=0,
                frame_step_seconds=0.1, audio_duration_seconds=0.4,
                minimum_token_score=0.8,
            )

        good = log_emissions([[0.01, 0.98, 0.01]] * 3)
        with self.assertRaisesRegex(CTCAlignmentError, "cover each approved word"):
            align_ctc_words(
                good, [1], [1], ["one", "two"], blank_id=0,
                frame_step_seconds=0.1, audio_duration_seconds=0.3,
                minimum_token_score=0.8,
            )
        with self.assertRaisesRegex(CTCAlignmentError, "cannot represent"):
            align_ctc_words(
                good[:1], [1, 2], [0, 0], ["word"], blank_id=0,
                frame_step_seconds=0.1, audio_duration_seconds=0.1,
                minimum_token_score=0.8,
            )

    def test_rejects_unnormalized_raw_logits(self):
        with self.assertRaisesRegex(CTCAlignmentError, "normalized log probabilities"):
            align_ctc_words(
                [[0.0, 0.0], [0.0, 0.0]], [1], [0], ["word"], blank_id=0,
                frame_step_seconds=0.1, audio_duration_seconds=0.2,
                minimum_token_score=0.1,
            )


if __name__ == "__main__":
    unittest.main()
