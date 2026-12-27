#!/usr/bin/env python3
"""Prepare a READY editorial package and optionally run the approved generic worker."""
import argparse
import json
import shutil
import time
from pathlib import Path

from execution_state import ExecutionReceipt, atomic_write_json, canonical_sha256, expected_job_id
from media_preparation import file_sha256

ROOT = Path(__file__).resolve().parents[1]
FONT_NAMES = {"Poppins SemiBold":"Poppins-SemiBold.ttf", "Poppins Bold":"Poppins-Bold.ttf",
              "Dancing Script SemiBold":"DancingScript-SemiBold.ttf"}

def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))

def font_files():
    manifest=read(ROOT/"assets/font-manifest.json")
    paths={}
    for family,name in FONT_NAMES.items():
        p=ROOT/"assets/fonts"/name
        if file_sha256(p)!=manifest[family]["sha256"]:
            raise ValueError("Bundled font digest mismatch")
        paths[family]=p
    return paths

def prepare(args):
    prepare_started=time.monotonic()
    from audio_timeline import validate_editorial, inspect_narration, compile_timeline
    from caption_renderer import generate_ass, verify_fonts
    from media_preparation import prepare_shot
    from sequence_builder import execution_identity, build_manifest
    decision=read(args.decision)
    validate_editorial(decision)
    config=read(args.config) if args.config else read(ROOT/"assets/execution-profile-v1.json")
    options=read(args.caption_options) if args.caption_options else {}
    mapping=read(args.sources)
    inputs={s["reference"]:s for s in decision["identity"]["source_inputs"] if s["kind"]=="source_shot"}
    if set(mapping)!=set(s["shot_id"] for s in decision["shots"]):
        raise ValueError("Source map must cover exactly the ordered editorial shots")
    # Caption and motion overrides are technical inputs and therefore part of identity.
    identity_config={"profile":config,"caption_options":options,
                     "font_manifest_sha256":file_sha256(ROOT/"assets/font-manifest.json"),
                     "caption_template_sha256":file_sha256(ROOT/"assets/caption-style-v1.ass"),
                     "caption_renderer_sha256":file_sha256(ROOT/"scripts/caption_renderer.py"),
                     "trim_in_frames":{k:v.get("trim_in_frame",0) for k,v in mapping.items()}}
    request,idem=execution_identity(decision,identity_config)
    root=Path(args.work).resolve()
    receipt_path=root/"execution-receipt.json"
    if root.exists() and any(root.iterdir()) and not receipt_path.exists():
        raise ValueError("Nonempty work directory lacks a matching receipt")
    root.mkdir(parents=True,exist_ok=True)
    receipt=ExecutionReceipt(receipt_path)
    dsha=canonical_sha256(decision); csha=canonical_sha256(identity_config)
    receipt.update(content_id=decision["identity"]["content_id"],style_id=decision["identity"]["style_id"],
        editorial_decision_sha256=dsha,render_configuration_sha256=csha,request_id=request,
        idempotency_key=idem,source_hashes={s["shot_id"]:inputs[s["source_ref"]]["sha256"] for s in decision["shots"]},
        state="PREPARING")
    timings=dict(receipt.data.get("stage_seconds",{}))
    t=time.monotonic()
    narration=inspect_narration(args.narration,decision,ffprobe=args.ffprobe)
    trims={sid:entry.get("trim_in_frame",0) for sid,entry in mapping.items()}
    timeline=compile_timeline(decision,narration,trim_in_frames=trims)
    scales=config.get("motion_scales_by_id",{})
    for shot in timeline["shots"]:
        original=next(s for s in decision["shots"] if s["shot_id"]==shot["shot_id"])
        src=Path(mapping[shot["shot_id"]]["path"]).resolve(strict=True)
        if file_sha256(src)!=inputs[original["source_ref"]]["sha256"]:
            raise ValueError("Source digest mismatch: "+shot["shot_id"])
        for motion in shot["motions"]:
            # The reference profile may supply measured magnification for an event.
            match=next((c for c in decision["camera"] if c["shot_id"]==shot["shot_id"] and
                        c["action"]==motion["action"] and
                        abs(c["start_s"]*30-motion["start_frame"])<=0.51),None)
            if match and match["id"] in scales: motion["zoom_end"]=scales[match["id"]]
    timings["inspection"]=round(time.monotonic()-t,3)
    statefile=root/"preparation-state.json"
    completed=read(statefile) if statefile.exists() else {}
    prepared=[]
    for i,shot in enumerate(timeline["shots"],1):
        sid=shot["shot_id"]; dest=root/"prepared"/f"clip{i:02d}.mp4"
        if sid in completed:
            r=completed[sid]
            if not dest.is_file() or file_sha256(dest)!=r["prepared_sha256"]:
                raise ValueError("Prepared checkpoint changed")
            r=dict(r,path=str(dest))
        else:
            r=prepare_shot(mapping[sid]["path"],dest,shot,ffmpeg=args.ffmpeg,ffprobe=args.ffprobe,
                           expected_sha256=inputs[shot["source_ref"]]["sha256"],
                           zoom_factor=config.get("zoom_factor",1.10))
            completed[sid]=r
            atomic_write_json(statefile,completed)
        prepared.append(r)
    timings["preparation"]=round(sum(r["preparation_seconds"] for r in prepared),3)
    t=time.monotonic()
    fonts=verify_fonts(font_files())
    segments={s["id"]:s["window"] for s in decision["narration"]["segments"]}
    cue_windows={}
    for cue in decision["typography"]:
        w=segments.get(cue["cue_id"])
        if not w: raise ValueError("Caption requires a matching timing segment")
        cue_windows[cue["cue_id"]]=(w["start_s"],w["end_s"])
    caption=root/"captions.ass"
    text=generate_ass(decision,cue_windows,fonts,
                      contrast_by_cue=options.get("contrast_by_cue"),
                      anchors_by_cue=options.get("anchors_by_cue"),
                      word_timing_by_cue=options.get("word_timing_by_cue"),
                      contrast_darkening=options.get("contrast_darkening"))
    if caption.exists():
        if caption.read_text(encoding="utf-8")!=text: raise ValueError("Caption checkpoint changed")
    else: caption.write_text(text,encoding="utf-8")
    timings["caption_generation"]=round(time.monotonic()-t,3)
    ext=Path(args.narration).suffix.lower()
    if ext not in (".mp3",".wav",".m4a"): raise ValueError("Unsupported narration format")
    audio=root/("narration"+ext)
    if audio.exists():
        if file_sha256(audio)!=narration["sha256"]: raise ValueError("Narration checkpoint changed")
    else: shutil.copyfile(args.narration,audio)
    manifest=build_manifest(request,timeline,prepared,audio,caption)
    atomic_write_json(root/"prepared-plan.json",{"manifest":manifest,"timeline":timeline,
        "prepared":[{"file":f"prepared/clip{i:02d}.mp4","sha256":r["prepared_sha256"]} for i,r in enumerate(prepared,1)],
        "audio_file":audio.name,"caption_file":caption.name,"narration_duration_s":narration["duration_s"],
        "caption_sha256":file_sha256(caption),"audio_sha256":narration["sha256"]})
    timings["prepare_wall_current_invocation"]=round(time.monotonic()-prepare_started,3)
    receipt.update(state="PREPARED",stage_seconds=timings)
    return {"state":"PREPARED","request_id":request}

def render(args):
    from worker_client import WorkerClient, WorkerHTTPError
    from font_attestation import verify_worker_attestation
    root=Path(args.work).resolve(strict=True)
    receipt=ExecutionReceipt(root/"execution-receipt.json")
    if not receipt.path.is_file(): raise ValueError("Missing preparation receipt")
    plan=read(root/"prepared-plan.json")
    manifest=plan["manifest"]; request=receipt.data["request_id"]; idem=receipt.data["idempotency_key"]
    if manifest["request_id"]!=request or receipt.data["state"] not in ("PREPARED","RENDERING","SUCCEEDED"):
        raise ValueError("Invalid prepared checkpoint")
    assets=[]
    for i,item in enumerate(plan["prepared"],1):
        name=f"clip{i:02d}.mp4"
        if item["file"]!="prepared/"+name: raise ValueError("Unexpected prepared path")
        assets.append((name,root/item["file"],item["sha256"]))
    if plan["audio_file"] not in ("narration.mp3","narration.wav","narration.m4a") or plan["caption_file"]!="captions.ass":
        raise ValueError("Unexpected asset name")
    assets.extend([(plan["audio_file"],root/plan["audio_file"],plan["audio_sha256"]),
                   ("captions.ass",root/"captions.ass",plan["caption_sha256"])])
    if len(assets)!=8 or any(file_sha256(p)!=sha for _,p,sha in assets):
        raise ValueError("Prepared asset digest mismatch")
    font_profile=verify_worker_attestation(args.worker_font_attestation,ROOT/"assets/font-manifest.json",
                                          args.confirmed_worker_image)
    receipt.update(**font_profile)
    client=WorkerClient.from_env()
    times=dict(receipt.data.get("stage_seconds",{}))
    t=time.monotonic(); client.health(); client.status()
    times["worker_preflight"]=round(time.monotonic()-t,3)
    jid=expected_job_id(request,idem)
    try:
        current=client.job_status(jid)
        if current.get("request_id")!=request: raise ValueError("Existing job identity mismatch")
        exists=True
    except WorkerHTTPError as exc:
        if exc.status!=404: raise
        exists=False
    t=time.monotonic()
    if not exists:
        for name,path,_ in assets: client.upload_asset(request,name,path)
    times["upload"]=round(time.monotonic()-t,3)
    t=time.monotonic(); client.validate_manifest(manifest)
    actual=client.ensure_job(manifest,idem)
    if actual!=jid: raise ValueError("Job identity mismatch")
    times["manifest_validation_and_submission"]=round(time.monotonic()-t,3)
    t=time.monotonic()
    receipt.update(state="RENDERING",worker_job_id=jid,stage_seconds=times)
    client.run_job(jid)
    status=client.wait_job(jid)
    if status.get("state")!="SUCCEEDED": raise ValueError("Worker job did not succeed")
    times["render_and_poll"]=round(time.monotonic()-t,3)
    t=time.monotonic(); artifact=client.download_artifact(jid,root/"final.mp4")
    times["retrieval"]=round(time.monotonic()-t,3)
    receipt.update(state="SUCCEEDED",worker_job_id=jid,artifact_sha256=artifact["sha256"],
                   artifact_size_bytes=artifact["size_bytes"],stage_seconds=times)
    return {"state":"SUCCEEDED","job_id":jid,"artifact_sha256":artifact["sha256"]}

def verify(args):
    from output_validator import validate_output
    root=Path(args.work).resolve(strict=True)
    receipt=ExecutionReceipt(root/"execution-receipt.json")
    if receipt.data.get("state")!="SUCCEEDED": raise ValueError("No successful render")
    plan=read(root/"prepared-plan.json")
    result=validate_output(root/"final.mp4",expected_frames=plan["timeline"]["total_frames"],
        narration_duration_s=plan["narration_duration_s"],ffmpeg=args.ffmpeg,ffprobe=args.ffprobe)
    if result.get("sha256")!=receipt.data.get("artifact_sha256"): raise ValueError("Artifact digest mismatch")
    atomic_write_json(root/"technical-verification.json",result)
    times=dict(receipt.data.get("stage_seconds",{})); times["verification"]=result["verification_seconds"]
    receipt.update(technical_verification=result["status"],stage_seconds=times)
    if result["status"]!="PASS": raise ValueError("Technical verification failed")
    return {"state":"TECHNICALLY_VERIFIED","manual_review":"REQUIRED"}

def main():
    ap=argparse.ArgumentParser()
    sub=ap.add_subparsers(dest="command",required=True)
    p=sub.add_parser("prepare")
    for name in ("decision","sources","narration","work"): p.add_argument("--"+name,required=True)
    p.add_argument("--config"); p.add_argument("--caption-options")
    for p in (p,sub.add_parser("verify")):
        p.add_argument("--ffmpeg",default="ffmpeg"); p.add_argument("--ffprobe",default="ffprobe")
    sub.choices["verify"].add_argument("--work",required=True)
    p=sub.add_parser("render"); p.add_argument("--work",required=True)
    p.add_argument("--authorize-worker",action="store_true",required=True)
    p.add_argument("--worker-font-attestation",required=True)
    p.add_argument("--confirmed-worker-image",required=True)
    args=ap.parse_args()
    try:
        result={"prepare":prepare,"render":render,"verify":verify}[args.command](args)
        print(json.dumps(result))
    except Exception as exc:
        # Avoid dumping environment, request headers or subprocess command lines.
        print(json.dumps({"state":"BLOCKED","error_type":type(exc).__name__,"message":str(exc)[:250]}))
        raise SystemExit(1)

if __name__=="__main__": main()
