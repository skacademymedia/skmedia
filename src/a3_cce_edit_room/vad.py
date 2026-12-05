"""Pinned, CPU-only Silero ONNX voice activity detection.

VAD marks likely speech spans so silence removal can preserve detected speech,
including low-level phonemes that FFmpeg's amplitude detector might classify as
silence. VAD is not ASR and cannot prove that every spoken word survives.
"""

from __future__ import annotations

import hashlib
import math
import os
import selectors
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime


MODEL_SHA256 = "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"
MODEL_REVISION = "446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4"
SAMPLE_RATE = 16_000
FRAME_SAMPLES = 512
CONTEXT_SAMPLES = 64
FRAME_SECONDS = FRAME_SAMPLES / SAMPLE_RATE


class VADProcessingError(RuntimeError):
    """Speech activity could not be safely measured."""


@dataclass(frozen=True)
class SpeechInterval:
    start_seconds: float
    end_seconds: float
    peak_probability: float

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.end_seconds - self.start_seconds)


def default_model_path() -> Path:
    return Path(__file__).with_name("models") / "silero_vad.onnx"


def _model_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


class SileroVAD:
    """Run one streaming Silero v5 ONNX session over one audio stream."""

    def __init__(self, model_path: str | os.PathLike[str] | None = None) -> None:
        path = Path(model_path) if model_path is not None else default_model_path()
        if not path.is_file():
            raise VADProcessingError("pinned Silero ONNX model is missing")
        digest = _model_sha256(path)
        if digest != MODEL_SHA256:
            raise VADProcessingError("pinned Silero ONNX model digest mismatch")
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = 1
        options.inter_op_num_threads = 1
        options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
        try:
            self._session = onnxruntime.InferenceSession(
                str(path), sess_options=options, providers=["CPUExecutionProvider"]
            )
        except Exception as exc:
            raise VADProcessingError("Silero ONNX session initialization failed") from exc
        self.model_sha256 = digest
        self._state = np.zeros((2, 1, 128), dtype=np.float32)
        self._context = np.zeros((1, CONTEXT_SAMPLES), dtype=np.float32)

    def score(self, samples: np.ndarray) -> float:
        if samples.shape != (FRAME_SAMPLES,) or samples.dtype != np.float32:
            raise VADProcessingError("VAD input frame must contain 512 float32 samples")
        if not np.isfinite(samples).all():
            raise VADProcessingError("VAD input contains non-finite samples")
        combined = np.concatenate((self._context, samples.reshape(1, -1)), axis=1)
        try:
            outputs = self._session.run(
                None,
                {
                    "input": combined,
                    "state": self._state,
                    "sr": np.asarray(SAMPLE_RATE, dtype=np.int64),
                },
            )
            probability = float(np.asarray(outputs[0]).reshape(-1)[0])
            state = np.asarray(outputs[1], dtype=np.float32)
        except Exception as exc:
            raise VADProcessingError("Silero VAD inference failed") from exc
        if not math.isfinite(probability) or state.shape != (2, 1, 128):
            raise VADProcessingError("Silero VAD returned invalid output")
        self._context = combined[:, -CONTEXT_SAMPLES:].copy()
        self._state = state.copy()
        return min(1.0, max(0.0, probability))


def _intervals_from_scores(
    scores: list[float],
    *,
    threshold: float,
    min_speech_seconds: float,
    merge_gap_seconds: float,
    padding_seconds: float,
    duration_seconds: float,
) -> tuple[SpeechInterval, ...]:
    raw: list[tuple[int, int, float]] = []
    start: int | None = None
    peak = 0.0
    for index, score in enumerate((*scores, 0.0)):
        if index < len(scores) and score >= threshold:
            if start is None:
                start = index
                peak = score
            else:
                peak = max(peak, score)
        elif start is not None:
            raw.append((start, index, peak))
            start = None
            peak = 0.0

    merged: list[tuple[int, int, float]] = []
    merge_frames = int(merge_gap_seconds / FRAME_SECONDS)
    for item in raw:
        if merged and item[0] - merged[-1][1] <= merge_frames:
            old = merged[-1]
            merged[-1] = (old[0], item[1], max(old[2], item[2]))
        else:
            merged.append(item)

    padding_frames = int(math.ceil(padding_seconds / FRAME_SECONDS))
    result: list[SpeechInterval] = []
    for first, last, peak in merged:
        if (last - first) * FRAME_SECONDS < min_speech_seconds:
            continue
        start_s = max(0.0, (first - padding_frames) * FRAME_SECONDS)
        end_s = min(duration_seconds, (last + padding_frames) * FRAME_SECONDS)
        if end_s > start_s:
            result.append(SpeechInterval(start_s, end_s, peak))
    return tuple(result)


def detect_speech(
    source_path: str | os.PathLike[str],
    *,
    ffmpeg_bin: str | None = None,
    duration_seconds: float,
    timeout_seconds: float = 600.0,
    threshold: float = 0.5,
    min_speech_seconds: float = 0.08,
    merge_gap_seconds: float = 0.24,
    padding_seconds: float = 0.20,
    model_path: str | os.PathLike[str] | None = None,
) -> tuple[SpeechInterval, ...]:
    """Decode to mono 16 kHz float audio and return padded probable-speech spans.

    PCM is streamed through a bounded pipe and processed one 32 ms model frame
    at a time. Only frame scores are retained; audio is never buffered whole in
    RAM. A VAD timeout, model mismatch, malformed frame or no speech fails
    closed so amplitude-only cuts cannot silently replace speech-aware review.
    """

    source = Path(source_path).resolve(strict=True)
    if not source.is_file():
        raise VADProcessingError("audio source must be a regular file")
    if not math.isfinite(duration_seconds) or duration_seconds <= 0:
        raise VADProcessingError("audio duration must be finite and positive")
    if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
        raise VADProcessingError("VAD timeout must be positive")
    if not 0.05 <= threshold <= 0.99:
        raise VADProcessingError("VAD threshold is outside the safe range")
    if min_speech_seconds <= 0 or merge_gap_seconds < 0 or padding_seconds < 0:
        raise VADProcessingError("speech interval controls are invalid")
    ffmpeg = ffmpeg_bin or shutil.which("ffmpeg")
    if not ffmpeg:
        raise VADProcessingError("ffmpeg is required for VAD resampling")

    detector = SileroVAD(model_path)
    process: subprocess.Popen[bytes] | None = None
    scores: list[float] = []
    remainder = bytearray()
    eof = False
    deadline = time.monotonic() + timeout_seconds
    try:
        process = subprocess.Popen(
            [
                ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(source),
                "-map", "0:a:0", "-vn", "-sn", "-dn", "-ac", "1", "-ar", str(SAMPLE_RATE),
                "-f", "f32le", "-acodec", "pcm_f32le", "pipe:1",
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            bufsize=0,
        )
        assert process.stdout is not None
        os.set_blocking(process.stdout.fileno(), False)
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            while not eof:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise VADProcessingError("speech detection timed out")
                events = selector.select(min(remaining, 0.5))
                if not events:
                    if process.poll() is not None:
                        # The next read observes EOF and drains the final bytes.
                        continue
                    continue
                try:
                    chunk = os.read(process.stdout.fileno(), 64 * 1024)
                except BlockingIOError:
                    continue
                if not chunk:
                    eof = True
                    continue
                remainder.extend(chunk)
                while len(remainder) >= FRAME_SAMPLES * 4:
                    frame = bytes(remainder[:FRAME_SAMPLES * 4])
                    del remainder[:FRAME_SAMPLES * 4]
                    samples = np.frombuffer(frame, dtype="<f4").astype(np.float32, copy=False)
                    scores.append(detector.score(samples))
        try:
            return_code = process.wait(timeout=max(0.01, deadline - time.monotonic()))
        except subprocess.TimeoutExpired as exc:
            raise VADProcessingError("audio decode timed out") from exc
        if return_code != 0:
            raise VADProcessingError(f"audio decode failed with exit code {return_code}")
        if remainder:
            padded = bytes(remainder) + bytes(FRAME_SAMPLES * 4 - len(remainder))
            samples = np.frombuffer(padded, dtype="<f4").astype(np.float32, copy=False)
            scores.append(detector.score(samples))
    except VADProcessingError:
        raise
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise VADProcessingError(f"speech detection failed: {type(exc).__name__}") from exc
    finally:
        if process is not None:
            if process.poll() is None:
                process.kill()
                process.wait()
            if process.stdout is not None:
                process.stdout.close()

    intervals = _intervals_from_scores(
        scores,
        threshold=threshold,
        min_speech_seconds=min_speech_seconds,
        merge_gap_seconds=merge_gap_seconds,
        padding_seconds=padding_seconds,
        duration_seconds=duration_seconds,
    )
    if not intervals:
        raise VADProcessingError("no probable speech was detected; manual review required")
    return intervals
