import math
import tempfile
import unittest
import wave
from pathlib import Path

import numpy as np

from src.a3_cce_edit_room.vad import (
    FRAME_SAMPLES,
    FRAME_SECONDS,
    MODEL_SHA256,
    SileroVAD,
    SpeechInterval,
    VADProcessingError,
    _intervals_from_scores,
    detect_speech,
)
from tests.audio.test_audio import synthetic_voice, write_voice_timeline


class SileroVADTests(unittest.TestCase):
    def test_pinned_model_loads_and_distinguishes_voice_fixture_from_silence(self):
        detector = SileroVAD()
        self.assertEqual(detector.model_sha256, MODEL_SHA256)
        silence_probability = detector.score(np.zeros(FRAME_SAMPLES, dtype=np.float32))

        voice = synthetic_voice(0.8).astype(np.float32) / 32768.0
        scores = []
        detector = SileroVAD()
        for start in range(0, len(voice), FRAME_SAMPLES):
            frame = voice[start:start + FRAME_SAMPLES]
            if len(frame) < FRAME_SAMPLES:
                frame = np.pad(frame, (0, FRAME_SAMPLES - len(frame)))
            scores.append(detector.score(frame.astype(np.float32)))

        self.assertLess(silence_probability, 0.5)
        self.assertGreater(max(scores), 0.5)
        self.assertTrue(all(math.isfinite(score) for score in scores))

    def test_score_to_interval_filter_merges_short_gaps_and_adds_padding(self):
        scores = [0.0] * 6 + [0.9] * 5 + [0.1] * 2 + [0.8] * 4 + [0.0] * 8
        spans = _intervals_from_scores(
            scores,
            threshold=0.5,
            min_speech_seconds=0.05,
            merge_gap_seconds=0.10,
            padding_seconds=FRAME_SECONDS,
            duration_seconds=len(scores) * FRAME_SECONDS,
        )
        self.assertEqual(len(spans), 1)
        self.assertAlmostEqual(spans[0].start_seconds, 5 * FRAME_SECONDS)
        self.assertAlmostEqual(spans[0].end_seconds, 18 * FRAME_SECONDS)
        self.assertGreaterEqual(spans[0].peak_probability, 0.9)

    def test_streaming_decode_returns_probability_tagged_speech_span(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "voice.wav"
            write_voice_timeline(source, [(0.6, False), (1.2, True), (0.7, False)])

            spans = detect_speech(source, duration_seconds=2.5, timeout_seconds=30)

        self.assertTrue(spans)
        self.assertTrue(all(isinstance(item, SpeechInterval) for item in spans))
        self.assertTrue(all(0 <= item.start_seconds < item.end_seconds <= 2.5 for item in spans))
        self.assertTrue(any(item.start_seconds < 1.8 and item.end_seconds > 0.6 for item in spans))
        self.assertTrue(all(item.peak_probability >= 0.5 for item in spans))

    def test_silence_only_input_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "silent.wav"
            with wave.open(str(source), "wb") as output:
                output.setnchannels(1)
                output.setsampwidth(2)
                output.setframerate(16_000)
                output.writeframes(bytes(16_000 * 2))

            with self.assertRaisesRegex(VADProcessingError, "no probable speech"):
                detect_speech(source, duration_seconds=1.0, timeout_seconds=30)


if __name__ == "__main__":
    unittest.main()
