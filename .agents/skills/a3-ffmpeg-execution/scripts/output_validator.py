"""Technical output checks. Visual editorial acceptance remains a separate review."""
import json
import math
import re
import subprocess
import time
from fractions import Fraction
from pathlib import Path

from media_preparation import file_sha256, frame_continuity, probe, run

def _duration(stream, container):
    try:
        value = float(stream.get("duration") or container.get("duration"))
        return value if math.isfinite(value) and value > 0 else None
    except (TypeError, ValueError):
        return None

def _analysis(path, ffmpeg):
    # Info-level diagnostics are needed for blackdetect and volumedetect.
    cmd = [ffmpeg, "-nostdin", "-hide_banner", "-v", "info", "-xerror",
           "-protocol_whitelist", "file,pipe", "-i", str(path),
           "-map", "0:v:0", "-map", "0:a:0",
           "-vf", "blackdetect=d=0.04:pix_th=0.10:pic_th=0.98",
           "-af", "volumedetect", "-f", "null", "-"]
    p = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                       timeout=1800, check=False)
    text = p.stderr.decode("utf-8", "replace")
    if p.returncode:
        raise ValueError("Full decode failed")
    intervals = [{"start_s":float(a),"end_s":float(b),"duration_s":float(c)}
                 for a,b,c in re.findall(r"black_start:([\d.]+)\s+black_end:([\d.]+)\s+black_duration:([\d.]+)",text)]
    levels = {}
    for name in ("mean_volume", "max_volume"):
        found = re.search(name + r":\s*(-?inf|[-\d.]+)\s*dB", text)
        levels[name] = float(found.group(1)) if found and "inf" not in found.group(1) else None
    return intervals, levels

def _timestamps(path, ffprobe):
    raw = run([ffprobe, "-v", "error", "-protocol_whitelist", "file,pipe",
               "-select_streams", "v:0", "-show_entries",
               "frame=best_effort_timestamp_time", "-of", "json", str(path)])
    return [float(x["best_effort_timestamp_time"]) for x in json.loads(raw)["frames"]]

def validate_output(path, *, expected_frames, narration_duration_s,
                    ffmpeg="ffmpeg", ffprobe="ffprobe"):
    """Return machine checks and explicitly pending visual checks.

    All paths refer to local files. The caller must separately compare the
    worker-reported checksum and assess captions and framing at playback speed.
    """
    started = time.monotonic()
    checks = {}
    result = {"status":"FAIL", "checks":checks, "manual_review":{
        "status":"REQUIRED", "items":["caption placement, glyph fit and legibility",
        "camera motion and framing", "semantic cut alignment and source order",
        "spoken completeness and synchronization"]}}
    def check(name, passed, detail=None):
        checks[name] = {"status":"PASS" if passed else "FAIL", "detail":detail}
    try:
        path = Path(path)
        if not path.is_file() or expected_frames < 1 or not math.isfinite(narration_duration_s) or narration_duration_s <= 0:
            check("inputs", False, "Missing file or invalid expectations")
            return result
        result["sha256"] = file_sha256(path)
        result["size_bytes"] = path.stat().st_size
        data = probe(path, ffprobe=ffprobe)
        streams = data.get("streams", [])
        videos = [s for s in streams if s.get("codec_type") == "video" and not s.get("disposition",{}).get("attached_pic")]
        audios = [s for s in streams if s.get("codec_type") == "audio"]
        check("streams", len(videos)==1 and len(audios)==1, {"video":len(videos),"audio":len(audios)})
        if len(videos)!=1 or len(audios)!=1: return result
        v,a = videos[0],audios[0]
        try: fps = Fraction(v.get("avg_frame_rate","0/1"))
        except (ValueError, ZeroDivisionError): fps = Fraction(0)
        check("video_profile", (v.get("codec_name"),v.get("width"),v.get("height"),fps)==("h264",1080,1920,30),
              {"codec":v.get("codec_name"),"width":v.get("width"),"height":v.get("height"),"fps":str(fps)})
        check("audio_codec", a.get("codec_name")=="aac", a.get("codec_name"))
        check("container", "mp4" in data.get("format",{}).get("format_name","").split(","),data.get("format",{}).get("format_name"))
        vd,ad = _duration(v,data.get("format",{})),_duration(a,data.get("format",{}))
        # One frame of video rounding, plus a small tolerance for AAC padding.
        check("av_duration", vd is not None and ad is not None and
              abs(vd-expected_frames/30)<=0.04 and abs(ad-narration_duration_s)<=0.05 and
              vd+0.005>=narration_duration_s and abs(vd-ad)<=0.07,
              {"video_s":vd,"audio_s":ad,"narration_s":narration_duration_s,"expected_video_s":expected_frames/30})
        if any(c["status"]=="FAIL" for c in checks.values()): return result
        black,levels = _analysis(path,ffmpeg)
        check("full_decode",True,"FFmpeg -xerror completed")
        check("black_frames",not black,black)
        mean,peak = levels.get("mean_volume"),levels.get("max_volume")
        check("audio_signal",mean is not None and peak is not None and peak > -60,
              levels)
        continuity = frame_continuity(path,ffmpeg=ffmpeg)
        check("frame_continuity",continuity["frames"]==expected_frames and continuity["adjacent_identical_pairs"]==0,continuity)
        ts = _timestamps(path,ffprobe)
        maximum = max((abs((b-a)-1/30) for a,b in zip(ts,ts[1:])),default=float("inf"))
        check("frame_timestamps",len(ts)==expected_frames and bool(ts) and abs(ts[0])<0.001 and maximum<=0.00001,
              {"frames":len(ts),"max_interval_error_s":maximum if math.isfinite(maximum) else None})
        result["status"] = "PASS" if all(c["status"]=="PASS" for c in checks.values()) else "FAIL"
        return result
    except (OSError,ValueError,KeyError,subprocess.SubprocessError) as exc:
        check("analysis",False,type(exc).__name__+": "+str(exc)[:300])
        return result
    finally:
        result["verification_seconds"] = round(time.monotonic()-started,3)
