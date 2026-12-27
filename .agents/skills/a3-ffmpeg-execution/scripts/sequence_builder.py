"""Build only the generic worker manifest from verified prepared assets."""
from pathlib import Path
from media_preparation import file_sha256
from execution_state import canonical_sha256

def execution_identity(decision, configuration):
    key = canonical_sha256({"decision":decision,"configuration":configuration,"skill_version":"1.0"})
    return "a3e-" + key[:40], "a3e-" + key

def build_manifest(request_id, timeline, prepared, narration_path, captions_path):
    if len(prepared) != 6 or any(timeline["transition_overlaps_frames"]):
        raise ValueError("This contract requires six ordered hard-cut shots")
    clips=[]
    for i,(shot,receipt) in enumerate(zip(timeline["shots"],prepared),1):
        path=Path(receipt["path"])
        digest=file_sha256(path)
        if digest != receipt["prepared_sha256"] or receipt["probe"]["frames"] != shot["frame_count"]:
            raise ValueError("Prepared source identity or frame count mismatch")
        clips.append({"path":f"{request_id}/clip{i:02d}.mp4","sha256":digest,
                      "trim_in_s":0.0,"trim_out_s":round(shot["frame_count"]/30,6)})
    # Correct decimal representation only, keeping the exact frame total.
    clips[-1]["trim_out_s"]=round(timeline["duration_s"]-sum(c["trim_out_s"] for c in clips[:-1]),6)
    return {"schema_version":"a3-media-render/v1","request_id":request_id,"clips":clips,
            "transitions":[{"type":"cut"} for _ in range(5)],
            "narration":{"path":f"{request_id}/{Path(narration_path).name}","sha256":file_sha256(narration_path)},
            "subtitles":{"path":f"{request_id}/captions.ass","sha256":file_sha256(captions_path)},
            "output":{"path":f"{request_id}/final.mp4","width":1080,"height":1920,"fps":30}}
