"""Compile absolute editorial seconds to frame boundaries without cumulative drift."""
import hashlib
import importlib.util
import math
from pathlib import Path
from media_preparation import probe, file_sha256

FPS = 30

def validate_editorial(decision):
    # Vendored unchanged from Skill 01 V1.0 with its exact schema.
    from editorial_validation import validate
    errors = validate(decision)
    if errors or decision["review"]["status"] != "READY":
        raise ValueError("Editorial decision is not READY or valid: " + str(errors))

def inspect_narration(path, decision, *, ffprobe="ffprobe"):
    path = Path(path).resolve(strict=True)
    inputs = [s for s in decision["identity"]["source_inputs"] if s["kind"] == "narration"]
    if len(inputs) != 1 or file_sha256(path) != inputs[0]["sha256"]:
        raise ValueError("Narration identity mismatch")
    data = probe(path, ffprobe=ffprobe)
    audio = [s for s in data["streams"] if s.get("codec_type") == "audio"]
    if len(audio) != 1:
        raise ValueError("Exactly one narration audio stream is required")
    duration = float(audio[0].get("duration") or data["format"]["duration"])
    declared = decision["narration"]["duration_s"]
    if not math.isfinite(duration) or not 0 < duration <= 30 or abs(duration-declared) > 0.05:
        raise ValueError("Narration duration does not match the approved timeline or worker limit")
    if path.stat().st_size > 20*1024*1024:
        raise ValueError("Narration exceeds worker limit")
    return {"path":str(path),"sha256":inputs[0]["sha256"],"duration_s":duration}

def frame_at(seconds):
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError("Invalid timeline time")
    return math.floor(seconds*FPS + 0.5)

def overlap_accounting(lengths, overlaps):
    """Account for explicitly approved transition overlap, in whole frames."""
    if len(overlaps) != len(lengths)-1 or any(type(x) is not int or x <= 0 for x in lengths):
        raise ValueError("Invalid sequence lengths")
    if any(type(x) is not int or x < 0 or x >= min(lengths[i:i+2])
           for i,x in enumerate(overlaps)):
        raise ValueError("Invalid transition overlap")
    return sum(lengths)-sum(overlaps)

def compile_timeline(decision, narration, *, trim_in_frames=None):
    validate_editorial(decision)
    shots = decision["shots"]
    # Round absolute boundaries once. The final ceiling preserves the complete audio.
    bounds = [frame_at(s["start_s"]) for s in shots]
    bounds.append(math.ceil(narration["duration_s"]*FPS-1e-8))
    if bounds[0] != 0 or any(a >= b for a,b in zip(bounds,bounds[1:])):
        raise ValueError("Noncontiguous or empty frame allocation")
    if abs(decision["narration"]["duration_s"]-narration["duration_s"]) > 0.05:
        raise ValueError("Narration timing conflict")
    out = []
    trims = trim_in_frames or {}
    for i,s in enumerate(shots):
        a,b = bounds[i:i+2]
        if i and abs(a/FPS-s["start_s"]) > 0.5/FPS+1e-6:
            raise ValueError("Cut exceeds frame quantization tolerance")
        trim = trims.get(s["shot_id"], 0)
        if type(trim) is not int or trim < 0:
            raise ValueError("Invalid source trim")
        if (trim+b-a)/FPS > s["source_duration_s"]+0.0005:
            raise ValueError("Source duration cannot cover " + s["shot_id"])
        moves = []
        for c in sorted((x for x in decision["camera"] if x["shot_id"]==s["shot_id"]),
                        key=lambda x:(x["start_s"],x["end_s"])):
            if c["action"] == "CUT":
                continue
            start,end=frame_at(c["start_s"]),frame_at(c["end_s"])
            if not a <= start <= end <= b:
                raise ValueError("Camera instruction falls outside shot")
            moves.append({"action":c["action"],"start_frame":start,"end_frame":end,
                          "focus_normalized":c["focus_normalized"]})
        active = [m for m in moves if m["action"] != "HOLD"]
        anchor = active[0]["focus_normalized"] if active else None
        if active and anchor is None:
            raise ValueError("Movement needs an approved focal point")
        out.append({"shot_id":s["shot_id"],"source_ref":s["source_ref"],
                    "start_frame":a,"end_frame":b,"frame_count":b-a,
                    "trim_in_frame":trim,"anchor":anchor,"motions":moves})
    total = overlap_accounting([s["frame_count"] for s in out],[0]*(len(out)-1))
    if total != bounds[-1] or not 0 < total <= 900:
        raise ValueError("Timeline exceeds worker duration or has drift")
    return {"fps":FPS,"total_frames":total,"duration_s":total/FPS,
            "transition_overlaps_frames":[0]*(len(out)-1),"shots":out}
