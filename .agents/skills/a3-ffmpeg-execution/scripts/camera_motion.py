"""Fixed-anchor V5.3 camera paths and deterministic FFmpeg filters.

Frame positions are absolute timeline frames, with end exclusive. A motion's
end state is reached at end_frame and held until the next instruction. Ordinary
zoom keeps the same source/output normalized anchor. Reframes explicitly move
the anchor using the same smooth curve, at an already enlarged scale.
"""
import math

MID = (2880, 5120)
OUT = (720, 1280)

class MotionConflict(ValueError):
    """The requested movement cannot be executed without changing the decision."""

def point(value):
    if isinstance(value, dict):
        value = (value.get("x"), value.get("y"))
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise MotionConflict("A verified normalized focal point is required")
    try:
        x, y = map(float, value)
    except (TypeError, ValueError):
        raise MotionConflict("Invalid focal point") from None
    if not all(math.isfinite(v) and 0 <= v <= 1 for v in (x, y)):
        raise MotionConflict("Focal point is outside the source")
    return x, y

def smootherstep(t):
    t = max(0.0, min(1.0, t))
    return t**3 * (t*(6*t-15)+10)

def _smooth(start, duration):
    p = f"clip((on-{start})/{duration},0,1)"
    return f"({p})*({p})*({p})*(({p})*(({p})*6-15)+10)"

def compile_path(shot, *, zoom_factor=1.10):
    """Return a continuous scale/anchor path from supplied editorial actions."""
    if not math.isfinite(zoom_factor) or not 1 < zoom_factor <= 1.12:
        raise MotionConflict("Zoom factor must be in (1, 1.12]")
    first, last = int(shot["start_frame"]), int(shot["end_frame"])
    if last <= first or last-first != int(shot["frame_count"]):
        raise MotionConflict("Invalid shot frame bounds")
    motions = shot.get("motions", [])
    active = [m for m in motions if m["action"] != "HOLD"]
    anchor = shot.get("anchor")
    if anchor is None and active:
        anchor = active[0].get("focus_normalized")
    anchor = point(anchor) if anchor is not None else (0.5, 0.5)
    scale, position, end_previous = 1.0, anchor, first
    segments = []
    for m in motions:
        action = m["action"]
        start, end = int(m["start_frame"]), int(m["end_frame"])
        if start < end_previous or start < first or end > last or end < start:
            raise MotionConflict("Overlapping or out-of-shot motion")
        if action == "HOLD":
            end_previous = end
            continue
        if end == start or action not in ("ZOOM_IN", "ZOOM_OUT", "REFRAME"):
            raise MotionConflict("Unsupported or zero-duration motion")
        requested = m.get("focus_normalized")
        target = point(requested) if requested is not None else position
        if action in ("ZOOM_IN", "ZOOM_OUT") and target != position:
            raise MotionConflict("Zoom would move the fixed anchor")
        if action == "REFRAME" and (requested is None or scale <= 1):
            raise MotionConflict("Reframe needs an explicit focal point and enlarged framing")
        if action == "ZOOM_IN":
            next_scale = float(m.get("zoom_end", zoom_factor))
            if not scale < next_scale <= 1.12:
                raise MotionConflict("Invalid zoom-in scale")
        elif action == "ZOOM_OUT":
            next_scale = float(m.get("zoom_end", 1.0))
            if not 1 <= next_scale < scale:
                raise MotionConflict("Invalid zoom-out scale")
        else:
            next_scale = scale
        segments.append({"start": start-first, "end": end-first,
                         "scale_start": scale, "scale_end": next_scale,
                         "anchor_start": position, "anchor_end": target})
        scale, position, end_previous = next_scale, target, end
    return {"frame_count": last-first, "anchor": anchor, "segments": segments}

def sample_path(path, frame):
    """Evaluate a compiled path in local frame coordinates for feasibility checks."""
    scale, pos = 1.0, path["anchor"]
    for seg in path["segments"]:
        if frame < seg["start"]:
            break
        t = smootherstep((frame-seg["start"])/(seg["end"]-seg["start"]))
        scale = seg["scale_start"] + (seg["scale_end"]-seg["scale_start"])*t
        pos = tuple(a+(b-a)*t for a,b in zip(seg["anchor_start"], seg["anchor_end"]))
        if frame < seg["end"]:
            break
    return scale, pos

def build_filter(shot, *, zoom_factor=1.10):
    """Return the zoom/crop FFmpeg chain, or None for a stable HOLD."""
    path = compile_path(shot, zoom_factor=zoom_factor)
    if not path["segments"]:
        return None
    # Check every frame before rendering. The inverse mapping remains within
    # source bounds when 1 <= zoom and normalized anchors remain in [0,1].
    for frame in range(path["frame_count"]):
        z, (ax, ay) = sample_path(path, frame)
        if not (1 <= z <= 1.12 and 0 <= ax <= 1 and 0 <= ay <= 1):
            raise MotionConflict("Motion exceeds source bounds")
    z = "1"
    ax, ay = map(lambda v: f"{v:.10f}", path["anchor"])
    for seg in path["segments"]:
        ease = _smooth(seg["start"], seg["end"]-seg["start"])
        delta = seg["scale_end"]-seg["scale_start"]
        if delta:
            z += f"+({delta:.10f})*({ease})"
        dx = seg["anchor_end"][0]-seg["anchor_start"][0]
        dy = seg["anchor_end"][1]-seg["anchor_start"][1]
        if dx:
            ax += f"+({dx:.10f})*({ease})"
        if dy:
            ay += f"+({dy:.10f})*({ease})"
    # Same inverse-coordinate model and 4x 4:4:4 intermediate as V5.3.
    return (f"scale={MID[0]}:{MID[1]}:flags=lanczos+accurate_rnd,format=yuv444p,"
            f"zoompan=z='{z}':x='({ax})*(iw-iw/zoom)':y='({ay})*(ih-ih/zoom)'"
            f":d=1:fps=30:s={MID[0]}x{MID[1]},"
            f"scale={OUT[0]}:{OUT[1]}:flags=lanczos+accurate_rnd+full_chroma_int,"
            "setsar=1,format=yuv420p")
