"""Validate operator-supplied libass selection evidence for the deployed worker."""
import json
import re
from pathlib import Path
from execution_state import canonical_sha256

ORIGIN = "https://ffmpeg.skartsacademy.com"

def verify_worker_attestation(path, manifest_path, confirmed_image):
    att = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    fonts = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
    expected = {name:entry["sha256"] for name,entry in fonts.items()}
    if (att.get("origin") != ORIGIN or att.get("method") != "LIBASS_FONTSELECT"
        or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(att.get("worker_image_id", "")))
        or att.get("font_sha256") != expected or att.get("worker_image_id") != confirmed_image):
        raise ValueError("Verified current worker font selections are required")
    return {"worker_image_id":att["worker_image_id"],
            "worker_font_profile_sha256":canonical_sha256(
                {"origin":ORIGIN,"image":att["worker_image_id"],"fonts":expected})}
