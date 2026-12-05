"""Strict manifest checks and a deterministic FFmpeg argv compiler.

This module only compiles an already-approved edit manifest.  It does not fetch
assets, inspect media, invoke FFmpeg, or make editorial decisions.
"""

from __future__ import annotations

import math
import hashlib
import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any, Mapping, Sequence


PHYSICAL_SLOTS = (
    "S1_S1", "S1_S2", "S2_S1", "S2_S2",
    "S3_S1", "S3_S2", "S4_S1", "S4_S2",
)
OCCUPIED_COUNT = 6
JUNCTIONS = ("cut", "xfade", "cut", "xfade", "cut")
DEFAULT_XFADE_SECONDS = 0.30
DEFAULT_TOLERANCE_SECONDS = 0.12
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


class ManifestError(ValueError):
    """Raised when a render manifest cannot be safely compiled."""


def slot_selection_sha256(*, content_id: str, offer_id: str, style_id: str,
                          revision: str, approval_ref: str,
                          source_record_sha256: str,
                          occupied_slots: Sequence[str]) -> str:
    """Digest the exact content/style slot-map approval claim."""
    value = {
        "approval_ref": approval_ref,
        "content_id": content_id,
        "offer_id": offer_id,
        "occupied_slots": list(occupied_slots),
        "revision": revision,
        "source_record_sha256": source_record_sha256,
        "style_id": style_id,
    }
    encoded = json.dumps(value, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _need(condition: bool, message: str) -> None:
    if not condition:
        raise ManifestError(message)


def bind_and_verify_assets(
    manifest: Mapping[str, Any], *, asset_root: str | Path, output_root: str | Path
) -> dict[str, Any]:
    """Bind relative manifest paths to approved roots and verify SHA-256 bytes.

    This must run before rendering. It rejects path traversal, symlink escapes,
    missing files, digest mismatches, output collisions, and pre-existing stage
    artifacts. No URLs are accepted or fetched.
    """
    validate_manifest(manifest)
    assets = Path(asset_root).resolve(strict=True)
    outputs = Path(output_root).resolve(strict=True)
    result = deepcopy(dict(manifest))

    def bind_file(reference: Any, expected_digest: str, field: str) -> str:
        _need(isinstance(reference, str) and reference.strip(), f"{field} is required")
        rel = Path(reference)
        _need(not rel.is_absolute() and ".." not in rel.parts,
              f"{field} must be a relative path under the asset root")
        resolved = (assets / rel).resolve(strict=True)
        _need(resolved.is_relative_to(assets), f"{field} resolves outside the asset root")
        _need(resolved.is_file(), f"{field} must resolve to a regular file")
        digest = hashlib.sha256()
        with resolved.open("rb") as source:
            for block in iter(lambda: source.read(1024 * 1024), b""):
                digest.update(block)
        _need(hmac_safe_digest(digest.hexdigest(), expected_digest), f"{field} SHA-256 mismatch")
        return str(resolved)

    for slot in result["slots"]:
        if slot["occupied"]:
            clip = slot["clip"]
            clip["path"] = bind_file(clip["path"], clip["sha256"], f"{slot['slot_id']}.clip")
    for field in ("audio", "subtitle"):
        media = result["shared_media"][field]
        media["path"] = bind_file(media["path"], media["sha256"], f"shared_media.{field}")

    output = Path(result["export"]["output_path"])
    _need(not output.is_absolute() and ".." not in output.parts,
          "export.output_path must be relative to the output root")
    bound_output = outputs / output
    _need(bound_output.resolve(strict=False).is_relative_to(outputs),
          "export.output_path resolves outside the output root")
    _need(not bound_output.exists(), "export output already exists; reconcile before retry")
    for stage_index in range(1, 5):
        stage = _stage_path(str(bound_output), stage_index)
        _need(not Path(stage).exists(), "a render stage artifact already exists; reconcile before retry")
    result["export"]["output_path"] = str(bound_output)
    return result


def hmac_safe_digest(actual: str, expected: str) -> bool:
    # Constant-time digest comparison avoids content-dependent early exit.
    import hmac
    return hmac.compare_digest(actual, expected)


def _finite_number(value: Any, field: str) -> float:
    _need(isinstance(value, (int, float)) and not isinstance(value, bool),
          f"{field} must be a number")
    number = float(value)
    _need(math.isfinite(number), f"{field} must be finite")
    return number


def _safe_filter_path(path: Any, field: str) -> str:
    _need(isinstance(path, str) and path != "", f"{field} must be a non-empty path")
    # Filtergraph syntax is distinct from shell syntax. Restrict paths interpolated
    # into that syntax instead of trying to guess every FFmpeg escape interaction.
    _need(not any(ch in path for ch in "\\'\"[];,:\n\r"),
          f"{field} contains characters unsafe for FFmpeg filter syntax")
    return path


def validate_manifest(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Validate and normalize the minimum compiler contract.

    A manifest has eight explicit physical slot records in approved order. Exactly
    six contain clip data and exactly two explicitly say ``occupied: false``.
    This prevents a missing URL from being mistaken for an intentional blank.
    """
    _need(isinstance(manifest, Mapping), "manifest must be an object")
    _need(manifest.get("schema_version") == "a3-cce-edit-manifest/v2",
          "unsupported manifest schema_version")
    content_id = manifest.get("content_id")
    offer_id = manifest.get("offer_id")
    style_id = manifest.get("style_id")
    _need(isinstance(content_id, str) and content_id.strip(), "content_id is required")
    _need(isinstance(offer_id, str) and offer_id.strip(), "offer_id is required")
    _need(style_id in {"STYLE_01", "STYLE_02", "STYLE_03", "STYLE_04"},
          "style_id must be STYLE_01 through STYLE_04")

    slots = manifest.get("slots")
    _need(isinstance(slots, Sequence) and not isinstance(slots, (str, bytes)) and len(slots) == 8,
          "slots must contain all eight physical positions")
    _need(tuple(s.get("slot_id") if isinstance(s, Mapping) else None for s in slots) == PHYSICAL_SLOTS,
          "slots must be in the approved eight-position physical order")

    occupied: list[dict[str, Any]] = []
    blanks = 0
    for slot in slots:
        _need(isinstance(slot, Mapping), "each slot must be an object")
        occupied_flag = slot.get("occupied")
        _need(type(occupied_flag) is bool, f"{slot['slot_id']}.occupied must be explicit boolean")
        if not occupied_flag:
            blanks += 1
            _need(set(slot.keys()) == {"slot_id", "occupied"},
                  f"blank {slot['slot_id']} must not carry clip fields")
            continue
        clip = slot.get("clip")
        _need(isinstance(clip, Mapping), f"occupied {slot['slot_id']} requires clip metadata")
        asset = clip.get("path")
        _need(isinstance(asset, str) and asset.strip(), f"{slot['slot_id']} clip path is required")
        digest = clip.get("sha256")
        _need(isinstance(digest, str) and SHA256_RE.fullmatch(digest),
              f"{slot['slot_id']} requires a lowercase SHA-256 digest")
        source_duration = _finite_number(clip.get("source_duration_s"),
                                         f"{slot['slot_id']}.source_duration_s")
        trim_in = _finite_number(clip.get("trim_in_s"), f"{slot['slot_id']}.trim_in_s")
        trim_out = _finite_number(clip.get("trim_out_s"), f"{slot['slot_id']}.trim_out_s")
        _need(source_duration > 0 and 0 <= trim_in < trim_out <= source_duration,
              f"{slot['slot_id']} trim must be within source duration")
        occupied.append({"slot_id": slot["slot_id"], "clip": dict(clip),
                         "duration_s": trim_out - trim_in})
    _need(len(occupied) == OCCUPIED_COUNT and blanks == 2,
          "each style requires exactly six occupied slots and two explicit blanks")

    approval = manifest.get("approved_slot_map")
    _need(isinstance(approval, Mapping), "approved_slot_map evidence is required")
    approval_ref = approval.get("approval_ref")
    revision = approval.get("revision")
    source_record_digest = approval.get("source_record_sha256")
    selected_slots = approval.get("occupied_slots")
    _need(isinstance(approval_ref, str) and 1 <= len(approval_ref.strip()) <= 200,
          "approved_slot_map.approval_ref must be a non-empty provider reference")
    _need(isinstance(revision, str) and 1 <= len(revision.strip()) <= 100,
          "approved_slot_map.revision is required")
    _need(isinstance(source_record_digest, str) and SHA256_RE.fullmatch(source_record_digest),
          "approved_slot_map requires a source-record SHA-256")
    _need(isinstance(selected_slots, Sequence) and not isinstance(selected_slots, (str, bytes)),
          "approved_slot_map.occupied_slots must be an ordered list")
    selected_slots = tuple(selected_slots)
    actual_occupied_slots = tuple(item["slot_id"] for item in occupied)
    _need(len(selected_slots) == OCCUPIED_COUNT
          and all(isinstance(item, str) for item in selected_slots)
          and len(set(selected_slots)) == OCCUPIED_COUNT,
          "approved_slot_map must select six distinct physical slots")
    _need(selected_slots == actual_occupied_slots,
          "occupied slots differ from the content-specific approved slot map")
    selection_digest = approval.get("selection_sha256")
    expected_selection_digest = slot_selection_sha256(
        content_id=content_id,
        offer_id=offer_id,
        style_id=style_id,
        revision=revision,
        approval_ref=approval_ref,
        source_record_sha256=source_record_digest,
        occupied_slots=selected_slots,
    )
    _need(isinstance(selection_digest, str)
          and hmac_safe_digest(selection_digest, expected_selection_digest),
          "approved_slot_map selection digest does not match its identity and occupied slots")

    junctions = manifest.get("junctions")
    _need(isinstance(junctions, Sequence) and not isinstance(junctions, (str, bytes))
          and len(junctions) == 5, "junctions must declare all five clip boundaries")
    normalized_junctions: list[dict[str, Any]] = []
    for index, (junction, expected) in enumerate(zip(junctions, JUNCTIONS), start=1):
        _need(isinstance(junction, Mapping), f"junction {index} must be an object")
        _need(junction.get("type") == expected,
              f"junction {index} must be {expected} under the approved default layout")
        if expected == "xfade":
            duration = _finite_number(junction.get("duration_s"),
                                      f"junction {index}.duration_s")
            _need(0.15 <= duration <= 0.5,
                  f"junction {index} xfade must be benchmark-range 0.15 to 0.50 seconds")
            normalized_junctions.append({"type": expected, "duration_s": duration})
        else:
            _need("duration_s" not in junction, f"cut junction {index} must not have duration_s")
            normalized_junctions.append({"type": expected})

    media = manifest.get("shared_media")
    _need(isinstance(media, Mapping), "shared_media is required")
    audio = media.get("audio")
    subtitle = media.get("subtitle")
    _need(isinstance(audio, Mapping), "shared audio reference is required")
    _need(isinstance(subtitle, Mapping), "shared subtitle reference is required")
    audio_path = _need_path(audio.get("path"), "shared_media.audio.path")
    audio_digest = audio.get("sha256")
    _need(isinstance(audio_digest, str) and SHA256_RE.fullmatch(audio_digest),
          "shared audio requires a lowercase SHA-256 digest")
    audio_duration = _finite_number(audio.get("duration_s"), "shared_media.audio.duration_s")
    _need(audio_duration > 0, "shared audio duration must be positive")
    subtitle_path = _safe_filter_path(subtitle.get("path"), "shared_media.subtitle.path")
    subtitle_digest = subtitle.get("sha256")
    _need(isinstance(subtitle_digest, str) and SHA256_RE.fullmatch(subtitle_digest),
          "shared subtitle requires a lowercase SHA-256 digest")
    expected_video_duration = sum(item["duration_s"] for item in occupied)
    overlap = sum(item.get("duration_s", 0.0) for item in normalized_junctions)
    video_duration = expected_video_duration - overlap
    _need(video_duration > 0, "xfades reduce total video duration to a non-positive value")
    tolerance = _finite_number(manifest.get("duration_tolerance_s", DEFAULT_TOLERANCE_SECONDS),
                               "duration_tolerance_s")
    _need(0 <= tolerance <= 0.5, "duration_tolerance_s must be between 0 and 0.5 seconds")
    _need(abs(video_duration - audio_duration) <= tolerance,
          f"compiled video duration {video_duration:.3f}s differs from shared audio "
          f"{audio_duration:.3f}s beyond tolerance {tolerance:.3f}s")

    export = manifest.get("export")
    _need(isinstance(export, Mapping), "export is required")
    output = export.get("output_path")
    _need(isinstance(output, str) and output.strip() and output.lower().endswith(".mp4"),
          "export.output_path must be a non-empty .mp4 path")
    width = export.get("width")
    height = export.get("height")
    fps = export.get("fps")
    _need(width == 1080 and height == 1920,
          "export must use approved 1080x1920 vertical output pending consumer confirmation")
    _need(fps == 30, "export.fps must be 30 pending consumer confirmation")

    return {
        "content_id": content_id,
        "offer_id": offer_id,
        "style_id": style_id,
        "approved_slot_map": {
            "approval_ref": approval_ref,
            "revision": revision,
            "source_record_sha256": source_record_digest,
            "occupied_slots": list(selected_slots),
            "selection_sha256": selection_digest,
        },
        "clips": occupied,
        "junctions": normalized_junctions,
        "audio_path": audio_path,
        "audio_duration_s": audio_duration,
        "subtitle_path": subtitle_path,
        "output_path": output,
        "width": width,
        "height": height,
        "fps": fps,
        "duration_s": video_duration,
        "duration_tolerance_s": tolerance,
    }


def _need_path(value: Any, field: str) -> str:
    _need(isinstance(value, str) and value.strip(), f"{field} must be a non-empty path")
    return value


def compile_ffmpeg_plan(manifest: Mapping[str, Any]) -> tuple[tuple[str, ...], ...]:
    """Compile a serial FFmpeg argv plan; never join vectors into a shell command.

    FFmpeg's concat filter drops frame-rate metadata in supported builds, which
    makes a later xfade fail its constant-frame-rate input requirement. Each
    junction is therefore encoded to a scratch MP4 and reopened for the next
    junction. The caller must reserve unique stage paths and reconcile them on
    recovery before rerunning a stage.
    """
    data = validate_manifest(manifest)
    def normalize(label: str, output_label: str, clip_index: int | None = None) -> str:
        if clip_index is None:
            trim = "setpts=PTS-STARTPTS,"
        else:
            clip = data["clips"][clip_index]["clip"]
            trim = (f"trim=start={clip['trim_in_s']:.6f}:end={clip['trim_out_s']:.6f},"
                    "setpts=PTS-STARTPTS,")
        return (
            f"[{label}]" + trim
            + f"scale={data['width']}:{data['height']}:force_original_aspect_ratio=decrease,"
            + f"pad={data['width']}:{data['height']}:(ow-iw)/2:(oh-ih)/2,"
            + f"setsar=1,settb=1/{data['fps']},fps={data['fps']},"
            + f"format=yuv420p[{output_label}]"
        )

    first_clip = data["clips"][0]["clip"]["path"]
    accumulated = first_clip
    current_duration = data["clips"][0]["duration_s"]
    plans: list[tuple[str, ...]] = []
    for index, junction in enumerate(data["junctions"], start=1):
        final = index == len(data["junctions"])
        clip = data["clips"][index]["clip"]
        output = data["output_path"] if final else _stage_path(data["output_path"], index)
        first_source_clip = 0 if not plans else None
        graph = [
            normalize("0:v:0", "0out", first_source_clip),
            normalize("1:v:0", "1out", index),
        ]
        if junction["type"] == "cut":
            graph.append("[0out][1out]concat=n=2:v=1:a=0[vout]")
            current_duration += data["clips"][index]["duration_s"]
        else:
            fade_s = junction["duration_s"]
            offset = current_duration - fade_s
            _need(offset >= 0, f"xfade at boundary {index} starts before prior sequence")
            graph.append(
                f"[0out][1out]xfade=transition=fade:duration={fade_s:.6f}:"
                f"offset={offset:.6f}[vout]"
            )
            current_duration += data["clips"][index]["duration_s"] - fade_s
        if final:
            graph.append(
                f"[vout]subtitles=filename='{data['subtitle_path']}',format=yuv420p[vfinal]"
            )

        args: list[str] = ["ffmpeg", "-hide_banner", "-nostdin", "-n",
                           "-i", accumulated, "-i", clip["path"]]
        if final:
            args.extend(("-i", data["audio_path"]))
        args.extend(("-filter_complex", ";".join(graph), "-map",
                     "[vfinal]" if final else "[vout]"))
        if final:
            args.extend(("-map", "2:a:0"))
        args.extend(("-r", str(data["fps"]), "-c:v", "libx264", "-preset", "medium",
                     "-crf", "18", "-pix_fmt", "yuv420p"))
        if final:
            args.extend(("-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart"))
        else:
            args.append("-an")
        args.extend(("-progress", "pipe:1", output))
        plans.append(tuple(args))
        accumulated = output
    return tuple(plans)


def _stage_path(output_path: str, stage: int) -> str:
    from pathlib import Path
    target = Path(output_path)
    return str(target.with_name(f"{target.stem}.stage-{stage:02d}.mp4"))
