"""Bounded source preparation using local FFmpeg/FFprobe executables."""
import hashlib
import json
import math
import subprocess
import time
from fractions import Fraction
from pathlib import Path

from camera_motion import build_filter

MCI = "minterpolate=fps=30:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:vsbmc=1"
MAX_PREPARED_BYTES = 25 * 1024 * 1024

class MediaConflict(ValueError):
    """Source media cannot be prepared without an editorial decision."""

def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for b in iter(lambda: f.read(1024*1024), b""):
            h.update(b)
    return h.hexdigest()

def run(args, timeout=1800):
    result = subprocess.run([str(x) for x in args], stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout, check=False)
    if result.returncode:
        raise MediaConflict("Media command failed: " + result.stderr.decode("utf-8", "replace")[-1500:])
    return result.stdout

def probe(path, *, ffprobe="ffprobe", count_frames=False):
    args = [ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe"]
    if count_frames:
        args.append("-count_frames")
    raw = run([*args, "-show_streams", "-show_format", "-of", "json", str(path)])
    return json.loads(raw)

def video_info(path, *, ffprobe="ffprobe", count_frames=False):
    data = probe(path, ffprobe=ffprobe, count_frames=count_frames)
    streams = [s for s in data["streams"] if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")]
    if len(streams) != 1:
        raise MediaConflict("Exactly one video stream is required")
    s = streams[0]
    try:
        rate = float(Fraction(s["avg_frame_rate"]))
        duration = float(s.get("duration") or data["format"]["duration"])
        w, h = int(s["width"]), int(s["height"])
    except (KeyError, ValueError, ZeroDivisionError, TypeError):
        raise MediaConflict("Incomplete video metadata") from None
    if not all(math.isfinite(x) and x > 0 for x in (rate, duration, w, h)):
        raise MediaConflict("Invalid video metadata")
    return {"codec":s["codec_name"], "width":w, "height":h, "fps":rate,
            "duration_s":duration, "sample_aspect_ratio":s.get("sample_aspect_ratio"),
            "frames":int(s["nb_read_frames"]) if count_frames and s.get("nb_read_frames") not in (None,"N/A") else None,
            "size_bytes":int(data["format"]["size"])}

def frame_continuity(path, *, ffmpeg="ffmpeg"):
    raw = run([ffmpeg, "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
               "-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"]).decode()
    hashes = [line.rsplit(",",1)[-1].strip() for line in raw.splitlines() if line and not line.startswith("#")]
    return {"frames":len(hashes), "adjacent_identical_pairs":sum(a == b for a,b in zip(hashes,hashes[1:]))}

def preparation_filter(shot, source_info, *, zoom_factor=1.10):
    """Construct the V5.3 MCI, trim and fixed-anchor transform chain."""
    w,h = source_info["width"],source_info["height"]
    if (w > 1280 or h > 1280 or source_info["fps"] > 30.001
        or source_info["duration_s"] > 6.001
        or source_info.get("size_bytes", 0) > MAX_PREPARED_BYTES):
        raise MediaConflict("Source exceeds the approved bounded media envelope")
    sar = source_info.get("sample_aspect_ratio")
    if sar not in (None, "N/A", "0:1", "1:1"):
        raise MediaConflict("Non-square pixels need an approved framing decision")
    if abs(w/h - 9/16) > 0.00001:
        raise MediaConflict("Source aspect ratio needs an approved crop or pad decision")
    trim = int(shot.get("trim_in_frame", 0))
    count = int(shot["frame_count"])
    if trim < 0 or count <= 0 or (trim+count)/30 > source_info["duration_s"] + 0.0005:
        raise MediaConflict("Requested trim exceeds source duration")
    filters = []
    if (w,h) != (720,1280):
        filters.append("scale=720:1280:flags=lanczos+accurate_rnd,setsar=1")
    rate = source_info["fps"]
    if abs(rate-30) > 0.001:
        # The padding only supplies MCI lookahead. Selected frames are bounded
        # by the measured source duration before the padding is added.
        filters.extend(["tpad=stop_mode=clone:stop_duration=0.25", MCI])
    filters.extend([f"trim=start_frame={trim}:end_frame={trim+count}","setpts=PTS-STARTPTS"])
    transform = build_filter(shot, zoom_factor=zoom_factor)
    if transform:
        filters.append(transform)
    else:
        filters.append("scale=720:1280:flags=lanczos+accurate_rnd,setsar=1,format=yuv420p")
    return ",".join(filters)

def prepare_shot(source, dest, shot, *, ffmpeg="ffmpeg", ffprobe="ffprobe",
                 expected_sha256=None, zoom_factor=1.10):
    """Prepare one shot. Never overwrite a retained source or existing artifact."""
    source, dest = Path(source).resolve(strict=True), Path(dest).resolve()
    if not source.is_file() or source == dest or dest.exists():
        raise MediaConflict("Source must be a file and destination must be new")
    digest = file_sha256(source)
    if expected_sha256 and digest != expected_sha256:
        raise MediaConflict("Source digest mismatch")
    info = video_info(source, ffprobe=ffprobe)
    vf = preparation_filter(shot, info, zoom_factor=zoom_factor)
    dest.parent.mkdir(parents=True, exist_ok=True)
    temp = dest.with_name(dest.stem + ".partial.mp4")
    if temp.exists():
        raise MediaConflict("Partial output already exists; reconcile before retry")
    t = time.monotonic()
    try:
        run([ffmpeg,"-nostdin","-hide_banner","-loglevel","error","-n","-xerror","-filter_threads","2",
             "-protocol_whitelist","file,pipe","-i",str(source),"-map","0:v:0","-an",
             "-vf",vf,"-frames:v",str(shot["frame_count"]),"-r","30","-fps_mode","cfr",
             "-c:v","libx264","-threads","2","-preset","fast","-crf","18",
             "-pix_fmt","yuv420p","-movflags","+faststart",str(temp)])
        elapsed = time.monotonic()-t
        q = video_info(temp, ffprobe=ffprobe, count_frames=True)
        expected = int(shot["frame_count"])
        if (q["codec"],q["width"],q["height"],q["fps"],q["frames"]) != ("h264",720,1280,30.0,expected):
            raise MediaConflict("Prepared stream does not match required frame profile")
        if q["size_bytes"] > MAX_PREPARED_BYTES:
            raise MediaConflict("Prepared clip exceeds worker upload limit")
        run([ffmpeg,"-nostdin","-v","error","-xerror","-i",str(temp),"-f","null","-"])
        continuity = frame_continuity(temp, ffmpeg=ffmpeg)
        if continuity["frames"] != expected or continuity["adjacent_identical_pairs"]:
            raise MediaConflict("Prepared clip has unexpected repeated or missing frames")
        output_sha = file_sha256(temp)
        temp.replace(dest)
    finally:
        if temp.exists():
            temp.unlink()
    return {"source_sha256":digest, "prepared_sha256":output_sha, "path":str(dest),
            "probe":q, "frame_continuity":continuity, "preparation_seconds":round(elapsed,3),
            "filter":vf, "full_decode_exit_code":0}
