"""Validate the Skill 02 receipt and its separately evidenced source binding."""
import hashlib
import json
from datetime import datetime
from pathlib import Path

STYLES = tuple(f"STYLE_0{i}" for i in range(1, 5))
REQUIRED_CHECKS = {"audio_codec", "audio_signal", "av_duration", "black_frames", "container",
                   "frame_continuity", "frame_timestamps", "full_decode", "streams", "video_profile"}


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def required_text(value, label):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Missing {label}")
    return value.strip()


def validate_set(data, base=Path(".")):
    if data.get("schema_version") != "a3-content-delivery-input/v1":
        raise ValueError("Unsupported delivery input schema")
    identity = {k: required_text(data.get(k), k) for k in
                ("content_id", "offer_id", "content_type")}
    entries = data.get("styles", [])
    if (not isinstance(entries, list) or len(entries) != 4 or
            any(not isinstance(e, dict) for e in entries) or {e.get("style_id") for e in entries} != set(STYLES)):
        raise ValueError("Exactly one of each STYLE_01 through STYLE_04 is required")
    results = []
    for entry in sorted(entries, key=lambda e: e["style_id"]):
        def resolve(key):
            return (base / required_text(entry.get(key), key)).resolve()
        video, receipt_path, verification_path = (
            resolve("video"), resolve("execution_receipt"), resolve("technical_verification"))
        receipt, verification = read_json(receipt_path), read_json(verification_path)
        if receipt.get("schema_version") != "a3-execution-receipt/v1":
            raise ValueError("Unsupported Skill 02 receipt schema")
        if (receipt.get("state"), receipt.get("technical_verification"),
            verification.get("status")) != ("SUCCEEDED", "PASS", "PASS"):
            raise ValueError("Skill 02 execution or technical verification did not pass")
        checks = verification.get("checks")
        if not isinstance(checks, dict) or not REQUIRED_CHECKS.issubset(checks) or any(
                not isinstance(c, dict) or c.get("status") != "PASS" for c in checks.values()):
            raise ValueError("Skill 02 technical checks are incomplete or failed")
        profile = checks["video_profile"].get("detail", {})
        if not isinstance(profile, dict):
            raise ValueError("Skill 02 video profile is missing")
        if (profile.get("codec"), profile.get("width"), profile.get("height"), str(profile.get("fps"))) != (
                "h264", 1080, 1920, "30"):
            raise ValueError("Skill 02 video profile differs from the approved output")
        if checks["audio_codec"].get("detail") != "aac":
            raise ValueError("Skill 02 audio codec differs from the approved output")
        if receipt.get("content_id") != identity["content_id"] or receipt.get("style_id") != entry["style_id"]:
            raise ValueError("Skill 02 content or style identity mismatch")
        # The v1 receipt does not carry offer ID or a completion timestamp.
        # The upstream binding supplies them with an explicit evidence reference.
        if entry.get("offer_id") != identity["offer_id"] or entry.get("content_type") != identity["content_type"]:
            raise ValueError("Upstream offer or content type binding mismatch")
        completed = datetime.fromisoformat(required_text(entry.get("verified_at"), "verified_at").replace("Z", "+00:00"))
        if completed.tzinfo is None or completed.utcoffset() is None:
            raise ValueError("verified_at must have a timezone offset")
        evidence = required_text(entry.get("completion_evidence"), "completion_evidence")
        if not video.is_file() or video.suffix.lower() != ".mp4":
            raise ValueError("Final MP4 is missing")
        digest, size = sha256_file(video), video.stat().st_size
        if (digest != receipt.get("artifact_sha256") or digest != verification.get("sha256")
                or size != receipt.get("artifact_size_bytes") or size != verification.get("size_bytes")):
            raise ValueError("Final MP4 hash or size differs from Skill 02 evidence")
        results.append(dict(style_id=entry["style_id"], video=str(video), sha256=digest,
                            size=size, verified_at=completed.isoformat(),
                            completion_evidence=evidence, execution_receipt=str(receipt_path),
                            receipt_sha256=sha256_file(receipt_path),
                            verification_sha256=sha256_file(verification_path),
                            worker_job_id=receipt.get("worker_job_id")))
    if len({r["sha256"] for r in results}) != 4:
        raise ValueError("Four distinct style artifacts are required")
    return dict(**identity, styles=results)
