"""Owner-approved CCE media limits and measured-fixture validation helpers.

The V3 Owner-approved limits are authoritative for the mission. The older
``Candidate`` symbol and helper names remain available for source compatibility;
``CCE_APPROVED_ENVELOPE`` is the current profile. Local validation does not
prove that a deployed VPS or public proxy enforces these values.
"""

from __future__ import annotations

from dataclasses import dataclass
from fractions import Fraction
import math
from typing import Any, Mapping, Sequence


MIB = 1024 * 1024


class MediaEnvelopeError(ValueError):
    """A measured media item exceeds the explicitly selected candidate profile."""


@dataclass(frozen=True)
class CandidateCceMediaEnvelope:
    expected_width: int = 720
    expected_height: int = 1280
    max_width: int = 1280
    max_height: int = 1280
    max_fps: float = 30.0
    expected_clip_duration_s: float = 5.0
    max_clip_duration_s: float = 6.0
    max_source_video_bytes: int = 25 * MIB
    clips_per_style: int = 6
    styles_per_batch: int = 4
    max_aggregate_source_video_bytes: int = 600 * MIB
    max_narration_duration_s: float = 30.0
    max_narration_bytes: int = 20 * MIB
    output_width: int = 1080
    output_height: int = 1920
    output_fps: int = 30
    max_final_output_bytes: int = 100 * MIB
    max_request_body_bytes: int = 128 * MIB
    http_request_deadline_s: int = 120
    ffmpeg_stage_deadline_s: int = 300
    render_deadline_s: int = 900
    concurrent_renders: int = 1
    # Candidate internal budgets are stated separately from the source profile.
    max_metadata_bytes: int = MIB
    max_subtitle_bytes: int = 256 * 1024
    render_stages_per_style: int = 5

    @property
    def source_asset_store_bytes(self) -> int:
        return self.max_aggregate_source_video_bytes + self.max_narration_bytes

    @property
    def output_stage_store_bytes(self) -> int:
        # The renderer retains four intermediate stage receipts and the final
        # stage for each style; budget every stage at the final-file ceiling.
        return (self.styles_per_batch * self.render_stages_per_style
                * self.max_final_output_bytes)

    @property
    def maximum_planned_working_bytes(self) -> int:
        # Asset store + all retained stage files + one bounded active stage,
        # one serial intake temp file, a cleaned narration copy, metadata, and
        # subtitle. This is a planning bound, not a filesystem quota.
        return (self.source_asset_store_bytes + self.output_stage_store_bytes
                + self.max_final_output_bytes + self.max_source_video_bytes
                + self.max_narration_bytes + self.max_metadata_bytes
                + self.max_subtitle_bytes)


CceMediaEnvelope = CandidateCceMediaEnvelope
CCE_APPROVED_ENVELOPE = CandidateCceMediaEnvelope()
CCE_CANDIDATE_ENVELOPE = CCE_APPROVED_ENVELOPE  # compatibility alias


def validate_candidate_source_video(
    video: Mapping[str, Any], *, duration_s: float, file_size_bytes: int,
    decoded_frames: Sequence[Mapping[str, Any]], slot_id: str,
    envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> dict[str, Any]:
    """Validate ffprobe-measured video stream facts and bytes against a candidate.

    ``video`` must come from a real media probe and ``decoded_frames`` from a
    bounded per-frame probe after full decode. A filename or manifest claim is
    not sufficient. Every decoded frame must have one stable portrait geometry
    and a presentation-time gap within the candidate FPS ceiling. Other portrait
    resolutions within the maximum are accepted by this candidate profile.
    """
    if not isinstance(video, Mapping):
        raise MediaEnvelopeError(f"{slot_id} measured video stream is malformed")
    width, height = video.get("width"), video.get("height")
    if type(width) is not int or type(height) is not int:
        raise MediaEnvelopeError(f"{slot_id} measured dimensions are missing")
    if width < 1 or height <= width or width > envelope.max_width or height > envelope.max_height:
        raise MediaEnvelopeError(f"{slot_id} dimensions exceed the candidate portrait profile")
    if (not isinstance(duration_s, (int, float)) or isinstance(duration_s, bool)
            or not 0 < float(duration_s) <= envelope.max_clip_duration_s):
        raise MediaEnvelopeError(f"{slot_id} duration exceeds the candidate clip limit")
    if (not isinstance(decoded_frames, Sequence) or isinstance(decoded_frames, (str, bytes))
            or len(decoded_frames) < 2):
        raise MediaEnvelopeError(f"{slot_id} requires at least two fully decoded frame measurements")
    maximum_frames = math.ceil(envelope.max_clip_duration_s * envelope.max_fps) + 1
    if len(decoded_frames) > maximum_frames:
        raise MediaEnvelopeError(f"{slot_id} decoded frame count exceeds the candidate duration/FPS envelope")
    decoded_dimensions: set[tuple[int, int]] = set()
    decoded_times: list[float] = []
    for frame in decoded_frames:
        if not isinstance(frame, Mapping):
            raise MediaEnvelopeError(f"{slot_id} decoded frame facts are malformed")
        frame_width, frame_height = frame.get("width"), frame.get("height")
        timestamp = frame.get("timestamp_seconds")
        if (type(frame_width) is not int or type(frame_height) is not int
                or frame_width < 1 or frame_height <= frame_width
                or frame_width > envelope.max_width or frame_height > envelope.max_height):
            raise MediaEnvelopeError(f"{slot_id} decoded frame dimensions exceed the candidate profile")
        if (not isinstance(timestamp, (int, float)) or isinstance(timestamp, bool)
                or not math.isfinite(float(timestamp)) or timestamp < 0
                or timestamp > duration_s + 0.05):
            raise MediaEnvelopeError(f"{slot_id} decoded frame timestamp is outside the candidate clip")
        decoded_dimensions.add((frame_width, frame_height))
        decoded_times.append(float(timestamp))
    if len(decoded_dimensions) != 1:
        raise MediaEnvelopeError(f"{slot_id} decoded frame geometry changes within the clip")
    if any(right <= left for left, right in zip(decoded_times, decoded_times[1:])):
        raise MediaEnvelopeError(f"{slot_id} decoded frame timestamps are not strictly increasing")
    frame_rates = [1.0 / (right - left)
                   for left, right in zip(decoded_times, decoded_times[1:])]
    max_decoded_fps = max(frame_rates)
    if max_decoded_fps > envelope.max_fps + 0.05:
        raise MediaEnvelopeError(f"{slot_id} decoded frame rate exceeds the candidate maximum")
    rates: dict[str, Fraction] = {}
    for field in ("avg_frame_rate", "r_frame_rate"):
        raw_fps = video.get(field)
        if raw_fps in (None, "", "N/A"):
            continue
        try:
            fps = Fraction(str(raw_fps))
        except (ValueError, ZeroDivisionError, TypeError):
            raise MediaEnvelopeError(f"{slot_id} measured {field} is malformed") from None
        if fps <= 0 or float(fps) > envelope.max_fps:
            raise MediaEnvelopeError(f"{slot_id} {field} exceeds the candidate maximum frame rate")
        rates[field] = fps
    if not rates:
        raise MediaEnvelopeError(f"{slot_id} measured frame rate is missing")
    max_fps = max(rates.values())
    if (type(file_size_bytes) is not int or file_size_bytes <= 0
            or file_size_bytes > envelope.max_source_video_bytes):
        raise MediaEnvelopeError(f"{slot_id} bytes exceed the candidate per-file limit")
    if not isinstance(video.get("codec_name"), str) or not video["codec_name"].strip():
        raise MediaEnvelopeError(f"{slot_id} codec identity is missing from the measured stream")
    return {
        "slot_id": slot_id,
        "codec_name": video["codec_name"],
        "width": width,
        "height": height,
        "frame_rate": f"{max_fps.numerator}/{max_fps.denominator}",
        "frame_rate_fps": float(max_fps),
        "decoded_frame_count": len(decoded_frames),
        "maximum_decoded_frame_rate_fps": max_decoded_fps,
        "decoded_resolution": next(iter(decoded_dimensions)),
        "measured_frame_rates": {
            name: f"{fps.numerator}/{fps.denominator}" for name, fps in rates.items()
        },
        "duration_seconds": float(duration_s),
        "file_size_bytes": file_size_bytes,
        "matches_expected_resolution": (width, height) == (
            envelope.expected_width, envelope.expected_height
        ),
    }


def validate_candidate_batch_video_sizes(
    file_sizes: Sequence[int], *, envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> dict[str, int]:
    """Check the explicit 24-clip batch count, per-file ceiling, and total bytes."""
    expected_count = envelope.clips_per_style * envelope.styles_per_batch
    if (not isinstance(file_sizes, Sequence) or isinstance(file_sizes, (str, bytes))
            or len(file_sizes) != expected_count):
        raise MediaEnvelopeError(f"candidate batch requires exactly {expected_count} source videos")
    if any(type(size) is not int or size <= 0 or size > envelope.max_source_video_bytes
           for size in file_sizes):
        raise MediaEnvelopeError("candidate batch contains a source outside the per-file limit")
    total = sum(file_sizes)
    if total > envelope.max_aggregate_source_video_bytes:
        raise MediaEnvelopeError("candidate aggregate source-video limit exceeded")
    return {"clip_count": expected_count, "aggregate_source_video_bytes": total}


def validate_candidate_narration(
    *, duration_s: float, file_size_bytes: int,
    envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> None:
    if (not isinstance(duration_s, (int, float)) or isinstance(duration_s, bool)
            or not 0 < float(duration_s) <= envelope.max_narration_duration_s):
        raise MediaEnvelopeError("narration duration exceeds the candidate limit")
    if (type(file_size_bytes) is not int or file_size_bytes <= 0
            or file_size_bytes > envelope.max_narration_bytes):
        raise MediaEnvelopeError("narration bytes exceed the candidate limit")


def validate_candidate_request_body(
    size_bytes: int, *, envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> None:
    if type(size_bytes) is not int or size_bytes <= 0 or size_bytes > envelope.max_request_body_bytes:
        raise MediaEnvelopeError("request body exceeds the candidate limit")


def validate_candidate_text_artifacts(
    *, metadata_bytes: int, subtitle_bytes: int,
    envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> None:
    if type(metadata_bytes) is not int or metadata_bytes < 0 or metadata_bytes > envelope.max_metadata_bytes:
        raise MediaEnvelopeError("metadata exceeds the candidate limit")
    if type(subtitle_bytes) is not int or subtitle_bytes < 0 or subtitle_bytes > envelope.max_subtitle_bytes:
        raise MediaEnvelopeError("subtitle exceeds the candidate limit")


def validate_candidate_output_sizes(
    final_output_sizes: Sequence[int], *, retained_stage_sizes: Sequence[int] | None = None,
    envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> dict[str, int]:
    """Bound four final files and all retained render stages separately."""
    expected_outputs = envelope.styles_per_batch
    if (not isinstance(final_output_sizes, Sequence)
            or isinstance(final_output_sizes, (str, bytes))
            or len(final_output_sizes) != expected_outputs):
        raise MediaEnvelopeError(f"candidate batch requires {expected_outputs} final outputs")
    if any(type(size) is not int or size <= 0 or size > envelope.max_final_output_bytes
           for size in final_output_sizes):
        raise MediaEnvelopeError("a final output exceeds the candidate per-reel limit")
    if retained_stage_sizes is None:
        retained_stage_sizes = final_output_sizes
    if (not isinstance(retained_stage_sizes, Sequence)
            or isinstance(retained_stage_sizes, (str, bytes))
            or len(retained_stage_sizes) > envelope.styles_per_batch * envelope.render_stages_per_style):
        raise MediaEnvelopeError("retained render-stage list exceeds the candidate stage count")
    if any(type(size) is not int or size < 0 or size > envelope.max_final_output_bytes
           for size in retained_stage_sizes):
        raise MediaEnvelopeError("a retained render stage exceeds its candidate storage budget")
    stage_total = sum(retained_stage_sizes)
    if stage_total > envelope.output_stage_store_bytes:
        raise MediaEnvelopeError("aggregate retained render-stage storage exceeds the candidate budget")
    return {
        "final_output_count": len(final_output_sizes),
        "final_output_bytes": sum(final_output_sizes),
        "retained_stage_count": len(retained_stage_sizes),
        "retained_stage_bytes": stage_total,
    }


def validate_candidate_working_storage(
    available_bytes: int, *, envelope: CandidateCceMediaEnvelope = CCE_APPROVED_ENVELOPE,
) -> None:
    """Check a measured filesystem free-space value against the planning bound."""
    if type(available_bytes) is not int or available_bytes < envelope.maximum_planned_working_bytes:
        raise MediaEnvelopeError("available working storage is below the candidate planning bound")
