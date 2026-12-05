import hashlib
import json
import math
import tempfile
import unittest
import wave
from pathlib import Path

from src.a3_cce_edit_room.audio import AudioPreparationError, prepare_audio


SAMPLE_RATE = 16000


def write_wave(path: Path, chunks: list[tuple[float, float]]) -> None:
    """Write (duration_seconds, amplitude) mono PCM fixture chunks."""

    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        frames = bytearray()
        for duration, amplitude in chunks:
            count = int(duration * SAMPLE_RATE)
            for index in range(count):
                sample = int(32767 * amplitude * math.sin(2 * math.pi * 440 * index / SAMPLE_RATE))
                frames.extend(sample.to_bytes(2, byteorder="little", signed=True))
        output.writeframes(frames)


class AudioPreparationTests(unittest.TestCase):
    def test_conservatively_trims_edges_and_internal_excess_silence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            output = root / "prepared.wav"
            write_wave(source, [(1.0, 0.0), (1.0, 0.25), (4.0, 0.0), (1.0, 0.25), (1.0, 0.0)])
            source_hash = hashlib.sha256(source.read_bytes()).hexdigest()

            report = prepare_audio(source, output)

            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), source_hash)
            self.assertTrue(report.source_unchanged)
            self.assertEqual(report.source_sha256, source_hash)
            self.assertEqual(report.channels, 1)
            self.assertEqual(report.sample_rate_hz, SAMPLE_RATE)
            self.assertLess(report.output_duration_seconds, report.source_duration_seconds)
            self.assertAlmostEqual(report.output_duration_seconds, 3.3, delta=0.08)
            self.assertGreater(len(report.detected_silence), 0)
            self.assertGreater(len(report.removed_silence), 0)
            self.assertGreaterEqual(len(report.retained_segments), 2)
            self.assertTrue(report.mechanical_non_silent_content_preserved)
            self.assertEqual(report.speech_completeness, "NOT_ASSESSED_FFMPEG_ONLY")
            self.assertEqual(report.caption_alignment, "NOT_ASSESSED")
            self.assertLessEqual(report.output_peak_dbfs, -0.1)
            self.assertTrue(output.exists())
            self.assertEqual(
                json.loads(output.with_suffix(".wav.report.json").read_text())["output_sha256"],
                report.output_sha256,
            )

    def test_short_audio_is_retained_without_silence_cut(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "short.wav"
            output = root / "short-prepared.wav"
            write_wave(source, [(0.3, 0.2)])

            report = prepare_audio(source, output)

            self.assertAlmostEqual(report.source_duration_seconds, 0.3, delta=0.01)
            self.assertAlmostEqual(report.output_duration_seconds, 0.3, delta=0.01)
            self.assertEqual(report.removed_silence, ())
            self.assertEqual(len(report.retained_segments), 1)
            self.assertLessEqual(report.output_peak_dbfs, -0.1)

    def test_wordless_tone_mechanics_do_not_claim_speech_validation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "tone.wav"
            output = root / "tone-prepared.wav"
            write_wave(source, [(1.2, 0.25)])

            report = prepare_audio(source, output)

            self.assertAlmostEqual(report.source_duration_seconds, report.output_duration_seconds, delta=0.01)
            self.assertTrue(report.mechanical_non_silent_content_preserved)
            self.assertEqual(report.speech_completeness, "NOT_ASSESSED_FFMPEG_ONLY")
            self.assertEqual(report.caption_alignment, "NOT_ASSESSED")
            self.assertTrue(report.output_sha256)

    def test_rejects_silent_source_and_does_not_create_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "silent.wav"
            output = root / "silent-prepared.wav"
            write_wave(source, [(1.0, 0.0)])

            with self.assertRaises(AudioPreparationError):
                prepare_audio(source, output)

            self.assertFalse(output.exists())


if __name__ == "__main__":
    unittest.main()
