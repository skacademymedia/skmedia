"""Conservative, auditable speech-aware audio preparation.

The processor never modifies its input. It trims only intervals classified by
FFmpeg's ``silencedetect`` filter, leaves edge padding around those intervals,
and peak-normalizes decoded audio with a bounded deterministic volume filter.
Silero VAD protects probable speech spans from silence cuts. It does not perform
speech recognition, semantic speech-loss detection, or Tamil/Tanglish alignment;
those remain separate required acceptance checks.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .vad import (MODEL_REVISION, MODEL_SHA256, SpeechInterval,
                  VADProcessingError, detect_speech)


class AudioPreparationError(RuntimeError):
    """Audio could not be safely prepared and accepted."""


@dataclass(frozen=True)
class SilenceInterval:
    start_seconds: float
    end_seconds: float

    @property
    def duration_seconds(self) -> float:
        return max(0.0, self.end_seconds - self.start_seconds)


@dataclass(frozen=True)
class RetainedSegment:
    source_start_seconds: float
    source_end_seconds: float
    output_start_seconds: float
    output_end_seconds: float


@dataclass(frozen=True)
class AudioPreparationReport:
    source_path: str
    output_path: str
    source_sha256: str
    output_sha256: str
    output_size_bytes: int
    output_max_bytes: int
    source_duration_seconds: float
    output_duration_seconds: float
    expected_output_duration_seconds: float
    channels: int
    sample_rate_hz: int
    source_mean_volume_dbfs: float
    source_peak_dbfs: float
    output_mean_volume_dbfs: float
    output_peak_dbfs: float
    normalization_gain_db: float
    silence_threshold_dbfs: float
    detected_silence: tuple[SilenceInterval, ...]
    speech_intervals: tuple[SpeechInterval, ...]
    speech_detector: str
    vad_model_revision: str
    vad_model_sha256: str
    removed_silence: tuple[SilenceInterval, ...]
    retained_segments: tuple[RetainedSegment, ...]
    source_unchanged: bool
    mechanical_non_silent_content_preserved: bool
    speech_completeness: str
    caption_alignment: str
    clipping_check: str

    def to_dict(self) -> dict[str, Any]:
        def silence(item: SilenceInterval) -> dict[str, float]:
            return {
                "start_seconds": item.start_seconds,
                "end_seconds": item.end_seconds,
                "duration_seconds": item.duration_seconds,
            }

        return {
            "schema_version": "1.2",
            "source_path": self.source_path,
            "output_path": self.output_path,
            "source_sha256": self.source_sha256,
            "output_sha256": self.output_sha256,
            "output_size_bytes": self.output_size_bytes,
            "output_max_bytes": self.output_max_bytes,
            "source_duration_seconds": self.source_duration_seconds,
            "output_duration_seconds": self.output_duration_seconds,
            "expected_output_duration_seconds": self.expected_output_duration_seconds,
            "channels": self.channels,
            "sample_rate_hz": self.sample_rate_hz,
            "source_mean_volume_dbfs": self.source_mean_volume_dbfs,
            "source_peak_dbfs": self.source_peak_dbfs,
            "output_mean_volume_dbfs": self.output_mean_volume_dbfs,
            "output_peak_dbfs": self.output_peak_dbfs,
            "normalization_gain_db": self.normalization_gain_db,
            "silence_threshold_dbfs": self.silence_threshold_dbfs,
            "detected_silence": [silence(item) for item in self.detected_silence],
            "speech_intervals": [
                {
                    "start_seconds": item.start_seconds,
                    "end_seconds": item.end_seconds,
                    "duration_seconds": item.duration_seconds,
                    "peak_probability": item.peak_probability,
                }
                for item in self.speech_intervals
            ],
            "speech_detector": self.speech_detector,
            "vad_model_revision": self.vad_model_revision,
            "vad_model_sha256": self.vad_model_sha256,
            "removed_silence": [silence(item) for item in self.removed_silence],
            "retained_segments": [
                {
                    "source_start_seconds": segment.source_start_seconds,
                    "source_end_seconds": segment.source_end_seconds,
                    "output_start_seconds": segment.output_start_seconds,
                    "output_end_seconds": segment.output_end_seconds,
                }
                for segment in self.retained_segments
            ],
            "source_unchanged": self.source_unchanged,
            "mechanical_non_silent_content_preserved": self.mechanical_non_silent_content_preserved,
            "speech_completeness": self.speech_completeness,
            "caption_alignment": self.caption_alignment,
            "clipping_check": self.clipping_check,
        }


_SILENCE_START = re.compile(r"silence_start:\s*(-?\d+(?:\.\d+)?)")
_SILENCE_END = re.compile(r"silence_end:\s*(-?\d+(?:\.\d+)?)")
_MEAN_VOLUME = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
_MAX_VOLUME = re.compile(r"max_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")
_NEG_INF = re.compile(r"(?:mean|max)_volume:\s*-inf\s*dB")


def _run(args: list[str], *, timeout: float) -> subprocess.CompletedProcess[str]:
    try:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise AudioPreparationError(f"tool execution failed: {type(exc).__name__}") from exc
    if result.returncode != 0:
        detail = result.stderr[-1200:].strip()
        raise AudioPreparationError(f"command failed ({result.returncode}): {detail}")
    return result


def _require_tools() -> tuple[str, str]:
    ffmpeg = shutil.which("ffmpeg")
    ffprobe = shutil.which("ffprobe")
    if not ffmpeg or not ffprobe:
        raise AudioPreparationError("ffmpeg and ffprobe must both be installed")
    return ffmpeg, ffprobe


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _probe(ffprobe: str, source: Path, *, timeout: float) -> tuple[dict[str, Any], float]:
    result = _run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,channels,sample_rate,duration:format=duration",
            "-of",
            "json",
            str(source),
        ],
        timeout=timeout,
    )
    try:
        payload = json.loads(result.stdout)
        streams = payload["streams"]
        if len(streams) != 1:
            raise ValueError("expected one selected audio stream")
        stream = streams[0]
        duration_value = stream.get("duration") or payload.get("format", {}).get("duration")
        duration = float(duration_value)
        channels = int(stream["channels"])
        sample_rate = int(stream["sample_rate"])
        codec = str(stream["codec_name"])
    except (KeyError, TypeError, ValueError, IndexError, json.JSONDecodeError) as exc:
        raise AudioPreparationError("unsupported or malformed audio stream") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise AudioPreparationError("audio duration must be finite and positive")
    if channels not in (1, 2):
        raise AudioPreparationError(f"unsupported channel count: {channels}")
    if not 8000 <= sample_rate <= 192000:
        raise AudioPreparationError(f"unsupported sample rate: {sample_rate}")
    if not codec:
        raise AudioPreparationError("audio codec is unknown")
    return {"duration": duration, "channels": channels, "sample_rate": sample_rate}, duration


def _measure(ffmpeg: str, source: Path, *, timeout: float) -> tuple[float, float]:
    result = _run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-nostdin",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-af",
            "volumedetect",
            "-f",
            "null",
            "-",
        ],
        timeout=timeout,
    )
    mean = _MEAN_VOLUME.search(result.stderr)
    peak = _MAX_VOLUME.search(result.stderr)
    if not mean or not peak or _NEG_INF.search(result.stderr):
        raise AudioPreparationError("audio is silent or volume metrics are unavailable")
    mean_db = float(mean.group(1))
    peak_db = float(peak.group(1))
    if not math.isfinite(mean_db) or not math.isfinite(peak_db):
        raise AudioPreparationError("audio volume metrics are not finite")
    return mean_db, peak_db


def _detect_silence(
    ffmpeg: str,
    source: Path,
    *,
    threshold_dbfs: float,
    minimum_duration: float,
    source_duration: float,
    timeout: float,
) -> tuple[SilenceInterval, ...]:
    result = _run(
        [
            ffmpeg,
            "-hide_banner",
            "-nostats",
            "-nostdin",
            "-i",
            str(source),
            "-map",
            "0:a:0",
            "-vn",
            "-sn",
            "-dn",
            "-af",
            f"silencedetect=noise={threshold_dbfs}dB:d={minimum_duration:.6f}",
            "-f",
            "null",
            "-",
        ],
        timeout=timeout,
    )
    intervals: list[SilenceInterval] = []
    active_start: float | None = None
    for line in result.stderr.splitlines():
        start = _SILENCE_START.search(line)
        if start:
            active_start = max(0.0, float(start.group(1)))
            continue
        end = _SILENCE_END.search(line)
        if end and active_start is not None:
            end_value = min(source_duration, max(active_start, float(end.group(1))))
            intervals.append(SilenceInterval(active_start, end_value))
            active_start = None
    if active_start is not None:
        intervals.append(SilenceInterval(active_start, source_duration))
    return tuple(intervals)


def _merge_intervals(intervals: list[SilenceInterval], duration: float) -> list[SilenceInterval]:
    bounded = sorted(
        (SilenceInterval(max(0.0, item.start_seconds), min(duration, item.end_seconds)) for item in intervals),
        key=lambda item: item.start_seconds,
    )
    merged: list[SilenceInterval] = []
    for item in bounded:
        if item.end_seconds <= item.start_seconds:
            continue
        if merged and item.start_seconds <= merged[-1].end_seconds + 1e-6:
            merged[-1] = SilenceInterval(merged[-1].start_seconds, max(merged[-1].end_seconds, item.end_seconds))
        else:
            merged.append(item)
    return merged


def _choose_removed_silence(
    silences: tuple[SilenceInterval, ...],
    *,
    duration: float,
    minimum_silence: float,
    edge_padding: float,
    internal_threshold: float,
    internal_pause_keep: float,
) -> tuple[SilenceInterval, ...]:
    cuts: list[SilenceInterval] = []
    for silence in silences:
        length = silence.duration_seconds
        if length < minimum_silence:
            continue
        leading = silence.start_seconds <= 0.03
        trailing = silence.end_seconds >= duration - 0.03
        if leading and trailing:
            # Fully silent sources are rejected by the volume pass; do not
            # turn a questionable detection into a destructive full trim.
            continue
        if leading:
            cut_end = silence.end_seconds - edge_padding
            if cut_end > silence.start_seconds:
                cuts.append(SilenceInterval(silence.start_seconds, cut_end))
        elif trailing:
            cut_start = silence.start_seconds + edge_padding
            if silence.end_seconds > cut_start:
                cuts.append(SilenceInterval(cut_start, silence.end_seconds))
        elif length >= internal_threshold and length > internal_pause_keep:
            cuts.append(
                SilenceInterval(
                    silence.start_seconds + internal_pause_keep / 2,
                    silence.end_seconds - internal_pause_keep / 2,
                )
            )
    return tuple(_merge_intervals(cuts, duration))


def _exclude_speech_from_silence(
    silences: tuple[SilenceInterval, ...],
    speech: tuple[SpeechInterval, ...],
) -> tuple[SilenceInterval, ...]:
    """Return low-volume gaps after subtracting padded probable-speech spans."""
    result: list[SilenceInterval] = []
    for silence in silences:
        cursor = silence.start_seconds
        for interval in speech:
            if interval.end_seconds <= cursor:
                continue
            if interval.start_seconds >= silence.end_seconds:
                break
            if interval.start_seconds > cursor:
                result.append(SilenceInterval(cursor, min(interval.start_seconds, silence.end_seconds)))
            cursor = max(cursor, interval.end_seconds)
            if cursor >= silence.end_seconds:
                break
        if cursor < silence.end_seconds:
            result.append(SilenceInterval(cursor, silence.end_seconds))
    return tuple(item for item in result if item.end_seconds > item.start_seconds)


def _complement(duration: float, removed: tuple[SilenceInterval, ...]) -> tuple[tuple[float, float], ...]:
    kept: list[tuple[float, float]] = []
    cursor = 0.0
    for interval in removed:
        if interval.start_seconds > cursor:
            kept.append((cursor, interval.start_seconds))
        cursor = max(cursor, interval.end_seconds)
    if cursor < duration:
        kept.append((cursor, duration))
    return tuple((start, end) for start, end in kept if end - start > 0.001)


def _build_filter(segments: tuple[tuple[float, float], ...], gain_db: float) -> str:
    if not segments:
        raise AudioPreparationError("silence selection would remove the entire audio")
    if len(segments) == 1:
        start, end = segments[0]
        return (
            f"[0:a:0]atrim=start={start:.9f}:end={end:.9f},"
            f"asetpts=PTS-STARTPTS,volume={gain_db:.6f}dB[outa]"
        )
    chains = []
    labels = []
    for index, (start, end) in enumerate(segments):
        label = f"a{index}"
        labels.append(f"[{label}]")
        chains.append(
            f"[0:a:0]atrim=start={start:.9f}:end={end:.9f},asetpts=PTS-STARTPTS[{label}]"
        )
    chains.append(
        f"{''.join(labels)}concat=n={len(segments)}:v=0:a=1,"
        f"volume={gain_db:.6f}dB[outa]"
    )
    return ";".join(chains)


def prepare_audio(
    source_path: str | os.PathLike[str],
    output_path: str | os.PathLike[str],
    *,
    silence_threshold_dbfs: float = -55.0,
    minimum_silence_seconds: float = 0.75,
    edge_padding_seconds: float = 0.25,
    internal_silence_threshold_seconds: float = 3.0,
    internal_pause_keep_seconds: float = 0.8,
    target_peak_dbfs: float = -1.5,
    maximum_gain_db: float = 12.0,
    timeout_seconds: float = 600.0,
    max_output_bytes: int = 536_870_912,
) -> AudioPreparationReport:
    """Prepare an immutable source as PCM WAV and write an audit sidecar.

    Silence is defined only as audio below ``silence_threshold_dbfs`` for at
    least ``minimum_silence_seconds``. Leading/trailing removals retain an
    edge pad. Long internal detected silences retain a centered pause. Every
    source interval outside those detected silence cuts remains in the output.
    """

    source = Path(source_path).expanduser().resolve(strict=True)
    destination = Path(output_path).expanduser().resolve(strict=False)
    if not source.is_file():
        raise AudioPreparationError("source must be a regular local file")
    if source == destination:
        raise AudioPreparationError("source and output paths must differ")
    if destination.suffix.lower() != ".wav":
        raise AudioPreparationError("output must use the .wav extension")
    if destination.exists():
        raise AudioPreparationError("refusing to overwrite an existing output")
    if not destination.parent.is_dir():
        raise AudioPreparationError("output directory must already exist")
    if minimum_silence_seconds <= 0 or edge_padding_seconds < 0:
        raise AudioPreparationError("silence durations must be positive and edge padding non-negative")
    if internal_silence_threshold_seconds <= 0 or internal_pause_keep_seconds < 0:
        raise AudioPreparationError("internal pause settings are invalid")
    if not -12.0 <= target_peak_dbfs <= -0.5:
        raise AudioPreparationError("target_peak_dbfs must be between -12 dBFS and -0.5 dBFS")
    if maximum_gain_db < 0 or timeout_seconds <= 0:
        raise AudioPreparationError("gain cap and timeout must be non-negative/positive")
    if type(max_output_bytes) is not int or not 1_048_576 <= max_output_bytes <= 8_589_934_592:
        raise AudioPreparationError("max_output_bytes must be between 1 MiB and 8 GiB")

    ffmpeg, ffprobe = _require_tools()
    source_hash_before = _sha256(source)
    metadata, source_duration = _probe(ffprobe, source, timeout=timeout_seconds)
    source_mean, source_peak = _measure(ffmpeg, source, timeout=timeout_seconds)
    if source_peak <= silence_threshold_dbfs:
        raise AudioPreparationError("audio peak is below the configured non-silence threshold")
    silences = _detect_silence(
        ffmpeg,
        source,
        threshold_dbfs=silence_threshold_dbfs,
        minimum_duration=minimum_silence_seconds,
        source_duration=source_duration,
        timeout=timeout_seconds,
    )
    try:
        speech = detect_speech(
            source,
            ffmpeg_bin=ffmpeg,
            duration_seconds=source_duration,
            timeout_seconds=timeout_seconds,
        )
    except VADProcessingError as exc:
        raise AudioPreparationError(f"speech-aware detection failed: {exc}") from exc
    silence_without_speech = _exclude_speech_from_silence(silences, speech)
    removed = _choose_removed_silence(
        silence_without_speech,
        duration=source_duration,
        minimum_silence=minimum_silence_seconds,
        edge_padding=edge_padding_seconds,
        internal_threshold=internal_silence_threshold_seconds,
        internal_pause_keep=internal_pause_keep_seconds,
    )
    source_segments = _complement(source_duration, removed)
    expected_duration = sum(end - start for start, end in source_segments)
    if not source_segments or expected_duration < 0.05:
        raise AudioPreparationError("silence selection would leave no usable audio")

    gain_db = min(maximum_gain_db, target_peak_dbfs - source_peak)
    if not math.isfinite(gain_db):
        raise AudioPreparationError("normalization gain is not finite")
    filter_graph = _build_filter(source_segments, gain_db)
    temporary_name = f".{destination.stem}.{uuid.uuid4().hex}.tmp.wav"
    temporary_output = destination.parent / temporary_name
    sidecar = destination.with_suffix(destination.suffix + ".report.json")
    temporary_report = destination.parent / f".{sidecar.name}.{uuid.uuid4().hex}.tmp"
    if sidecar.exists():
        raise AudioPreparationError("refusing to overwrite an existing audit sidecar")
    try:
        _run(
            [
                ffmpeg,
                "-hide_banner",
                "-nostats",
                "-nostdin",
                "-y",
                "-i",
                str(source),
                "-filter_complex",
                filter_graph,
                "-map",
                "[outa]",
                "-map_metadata",
                "-1",
                "-map_chapters",
                "-1",
                "-ar",
                str(metadata["sample_rate"]),
                "-ac",
                str(metadata["channels"]),
                "-c:a",
                "pcm_s24le",
                "-threads",
                "1",
                "-fs",
                str(max_output_bytes),
                str(temporary_output),
            ],
            timeout=timeout_seconds,
        )
        try:
            output_size_bytes = temporary_output.stat().st_size
        except OSError as exc:
            raise AudioPreparationError("prepared audio output is missing or unreadable") from exc
        if output_size_bytes >= max_output_bytes:
            raise AudioPreparationError("prepared audio reached its configured output byte cap")
        output_metadata, output_duration = _probe(ffprobe, temporary_output, timeout=timeout_seconds)
        if output_metadata["channels"] != metadata["channels"]:
            raise AudioPreparationError("channel count changed during processing")
        if output_metadata["sample_rate"] != metadata["sample_rate"]:
            raise AudioPreparationError("sample rate changed during processing")
        if abs(output_duration - expected_duration) > max(0.08, 2 / metadata["sample_rate"]):
            raise AudioPreparationError(
                f"rendered duration mismatch: expected {expected_duration:.6f}, got {output_duration:.6f}"
            )
        output_mean, output_peak = _measure(ffmpeg, temporary_output, timeout=timeout_seconds)
        if output_peak > -0.1:
            raise AudioPreparationError(f"output peak is too close to clipping: {output_peak:.2f} dBFS")
        source_hash_after = _sha256(source)
        if source_hash_before != source_hash_after:
            raise AudioPreparationError("source changed during processing")

        retained: list[RetainedSegment] = []
        output_cursor = 0.0
        for start, end in source_segments:
            segment_duration = end - start
            retained.append(
                RetainedSegment(start, end, output_cursor, output_cursor + segment_duration)
            )
            output_cursor += segment_duration

        report = AudioPreparationReport(
            source_path=str(source),
            output_path=str(destination),
            source_sha256=source_hash_before,
            output_sha256=_sha256(temporary_output),
            output_size_bytes=output_size_bytes,
            output_max_bytes=max_output_bytes,
            source_duration_seconds=source_duration,
            output_duration_seconds=output_duration,
            expected_output_duration_seconds=expected_duration,
            channels=metadata["channels"],
            sample_rate_hz=metadata["sample_rate"],
            source_mean_volume_dbfs=source_mean,
            source_peak_dbfs=source_peak,
            output_mean_volume_dbfs=output_mean,
            output_peak_dbfs=output_peak,
            normalization_gain_db=gain_db,
            silence_threshold_dbfs=silence_threshold_dbfs,
            detected_silence=silences,
            speech_intervals=speech,
            speech_detector="Silero VAD ONNX CPU / 16 kHz / threshold 0.5 / 0.2 s pad",
            vad_model_revision=MODEL_REVISION,
            vad_model_sha256=MODEL_SHA256,
            removed_silence=removed,
            retained_segments=tuple(retained),
            source_unchanged=True,
            mechanical_non_silent_content_preserved=True,
            speech_completeness="VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED",
            caption_alignment="NOT_ASSESSED",
            clipping_check="PASS_PEAK_BELOW_-0.1_DBFS",
        )

        with temporary_report.open("x", encoding="utf-8") as stream:
            json.dump(report.to_dict(), stream, ensure_ascii=False, sort_keys=True, indent=2)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary_output, destination)
        try:
            os.replace(temporary_report, sidecar)
        except OSError:
            destination.unlink(missing_ok=True)
            raise
        return report
    except Exception:
        temporary_output.unlink(missing_ok=True)
        temporary_report.unlink(missing_ok=True)
        raise
