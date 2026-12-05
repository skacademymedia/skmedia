import hashlib
import json
import math
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from src.a3_cce_edit_room import audio as audio_module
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


def synthetic_voice(duration: float, seed: int = 1) -> np.ndarray:
    """Deterministic formant-like speech fixture; not a linguistic sample."""
    count = int(duration * SAMPLE_RATE)
    t = np.arange(count, dtype=np.float64) / SAMPLE_RATE
    signal = np.zeros(count, dtype=np.float64)
    syllables = max(1, int(duration / 0.55))
    for index in range(syllables):
        center = (index + 0.5) * duration / syllables
        f1 = (500.0, 700.0, 350.0, 550.0)[index % 4]
        f2 = (1500.0, 1200.0, 2100.0, 1700.0)[index % 4]
        envelope = np.maximum(0.0, 1.0 - np.abs(t - center) / (duration / syllables * 0.46))
        for harmonic in range(1, 31):
            frequency = harmonic * 120.0
            weight = (
                np.exp(-0.5 * ((frequency - f1) / 110.0) ** 2)
                + 0.9 * np.exp(-0.5 * ((frequency - f2) / 180.0) ** 2)
                + 0.25 * np.exp(-0.5 * ((frequency - 2700.0) / 250.0) ** 2)
            ) / harmonic
            signal += 0.16 * weight * envelope * np.sin(2 * np.pi * frequency * t)
    rng = np.random.default_rng(seed)
    for index in range(syllables + 1):
        start = int((index + 0.25) * duration / syllables * SAMPLE_RATE)
        end = min(count, start + int(0.06 * SAMPLE_RATE))
        if end > start:
            signal[start:end] += 0.015 * rng.normal(size=end - start)
    peak = max(float(np.max(np.abs(signal))), 1e-12)
    return np.clip(signal / peak * 0.25 * 32767, -32768, 32767).astype("<i2")


def write_voice_timeline(path: Path, chunks: list[tuple[float, bool]]) -> None:
    frames = np.zeros(sum(int(duration * SAMPLE_RATE) for duration, _ in chunks), dtype=np.int16)
    cursor = 0
    for index, (duration, is_voice) in enumerate(chunks):
        count = int(duration * SAMPLE_RATE)
        if is_voice:
            voice = synthetic_voice(duration, seed=index + 10)
            frames[cursor:cursor + count] = np.clip(voice, -32768, 32767).astype(np.int16)
        cursor += count
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(frames.astype("<i2").tobytes())


class AudioPreparationTests(unittest.TestCase):
    def test_conservatively_trims_edges_and_internal_excess_silence(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            output = root / "prepared.wav"
            write_voice_timeline(source, [(1.0, False), (1.0, True), (4.0, False),
                                          (1.0, True), (1.0, False)])
            source_hash = hashlib.sha256(source.read_bytes()).hexdigest()

            report = prepare_audio(source, output)

            self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), source_hash)
            self.assertTrue(report.source_unchanged)
            self.assertEqual(report.source_sha256, source_hash)
            self.assertEqual(report.channels, 1)
            self.assertEqual(report.sample_rate_hz, SAMPLE_RATE)
            self.assertLess(report.output_duration_seconds, report.source_duration_seconds)
            self.assertAlmostEqual(report.output_duration_seconds, 3.48, delta=0.12)
            self.assertGreater(len(report.detected_silence), 0)
            self.assertGreater(len(report.removed_silence), 0)
            self.assertGreaterEqual(len(report.retained_segments), 2)
            for removed in report.removed_silence:
                for speech in report.speech_intervals:
                    self.assertTrue(removed.end_seconds <= speech.start_seconds
                                    or removed.start_seconds >= speech.end_seconds)
            self.assertTrue(report.mechanical_non_silent_content_preserved)
            self.assertEqual(report.speech_completeness, "VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED")
            self.assertEqual(report.caption_alignment, "NOT_ASSESSED")
            self.assertTrue(report.speech_intervals)
            self.assertEqual(report.vad_model_revision,
                             "446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4")
            self.assertEqual(report.vad_model_sha256,
                             "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31")
            self.assertLessEqual(report.output_peak_dbfs, -0.1)
            self.assertTrue(output.exists())
            sidecar = json.loads(output.with_suffix(".wav.report.json").read_text())
            self.assertEqual(sidecar["schema_version"], "1.2")
            self.assertEqual(sidecar["output_sha256"], report.output_sha256)
            self.assertEqual(sidecar["output_size_bytes"], output.stat().st_size)
            self.assertEqual(sidecar["output_max_bytes"], 536_870_912)

    def test_prepared_audio_output_cap_is_enforced_and_partial_is_removed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.wav"
            output = root / "prepared.wav"
            write_voice_timeline(source, [(0.5, True)])
            cap = 1_048_576
            launches = []
            original_run = audio_module._run

            def bounded_run(args, *, timeout):
                if "-filter_complex" in args:
                    launches.append(tuple(args))
                    cap_index = args.index("-fs")
                    self.assertEqual(args[cap_index + 1], str(cap))
                    Path(args[-1]).write_bytes(bytes(cap))
                    return subprocess.CompletedProcess(args, 0, stdout="", stderr="")
                return original_run(args, timeout=timeout)

            with patch.object(audio_module, "_run", side_effect=bounded_run):
                with self.assertRaisesRegex(AudioPreparationError, "output byte cap"):
                    prepare_audio(source, output, max_output_bytes=cap)
            self.assertEqual(len(launches), 1)
            self.assertFalse(output.exists())
            self.assertFalse(output.with_suffix(".wav.report.json").exists())

    def test_short_audio_is_retained_without_silence_cut(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "short.wav"
            output = root / "short-prepared.wav"
            write_voice_timeline(source, [(0.6, True)])

            report = prepare_audio(source, output)

            self.assertAlmostEqual(report.source_duration_seconds, 0.6, delta=0.01)
            self.assertAlmostEqual(report.output_duration_seconds, 0.6, delta=0.01)
            self.assertEqual(report.removed_silence, ())
            self.assertEqual(len(report.retained_segments), 1)
            self.assertLessEqual(report.output_peak_dbfs, -0.1)

    def test_tone_only_source_fails_closed_if_vad_finds_no_speech(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "tone.wav"
            output = root / "tone-prepared.wav"
            write_wave(source, [(1.2, 0.25)])

            try:
                report = prepare_audio(source, output)
            except AudioPreparationError as exc:
                self.assertIn("speech-aware detection failed", str(exc))
                self.assertFalse(output.exists())
            else:
                # Silero may conservatively mark a synthetic tone as probable
                # speech. In that case the report must disclose VAD-only scope.
                self.assertAlmostEqual(report.source_duration_seconds,
                                       report.output_duration_seconds, delta=0.01)
                self.assertEqual(report.speech_completeness,
                                 "VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED")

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
