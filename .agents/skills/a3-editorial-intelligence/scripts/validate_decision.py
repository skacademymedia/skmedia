#!/usr/bin/env python3
"""Validate an internal editorial decision package. Requires jsonschema."""
import argparse
import json
import re
from pathlib import Path
from jsonschema import Draft202012Validator

ROOT = Path(__file__).resolve().parents[1]

def validate(package):
    schema = json.loads((ROOT / "assets/editorial-decision.schema.json").read_text(encoding="utf-8"))
    Draft202012Validator.check_schema(schema)
    errors = [f"{e.json_path}: {e.message}" for e in Draft202012Validator(schema).iter_errors(package)]
    if errors:
        return errors
    def check(condition, message):
        if not condition:
            errors.append(message)
    def norm(s):
        return " ".join(s.replace(";", ",").split())
    def index(rows, key, label):
        ids = [r[key] for r in rows]
        check(len(ids) == len(set(ids)), f"Duplicate {label} IDs")
        return {r[key]: r for r in rows}
    n, shots, camera = package["narration"], package["shots"], package["camera"]
    segments = index(n["segments"], "id", "segment")
    events = index(n["events"], "id", "event")
    shot_index = index(shots, "shot_id", "shot")
    index(camera, "id", "camera")
    index(package["typography"], "cue_id", "cue")
    duration = n["duration_s"]
    ready = package["review"]["status"] == "READY"
    def valid_window(w, label):
        check(w["start_s"] <= w["end_s"], f"{label}: reversed window")
        if duration is not None:
            check(w["end_s"] <= duration + 0.001, f"{label}: exceeds narration")
    for s in segments.values():
        valid_window(s["window"], s["id"])
    for e in events.values():
        valid_window(e["window"], e["id"])
        check(e["segment_id"] in segments, f"{e['id']}: unknown segment")
        if e["kind"] == "verified_audio_join":
            check(e["confidence"] == "verified", f"{e['id']}: join must be verified")
    for i, s in enumerate(shots):
        sid = s["shot_id"]
        valid_window(s["start_window"], sid + " start")
        valid_window(s["end_window"], sid + " end")
        check(s["start_s"] < s["end_s"], f"{sid}: nonpositive duration")
        check(s["start_window"]["start_s"] <= s["start_s"] <= s["start_window"]["end_s"], f"{sid}: start outside window")
        check(s["end_window"]["start_s"] <= s["end_s"] <= s["end_window"]["end_s"], f"{sid}: end outside window")
        check(abs(s["selected_duration_s"] - (s["end_s"] - s["start_s"])) <= 0.001, f"{sid}: duration mismatch")
        check(s["selected_duration_s"] <= s["source_duration_s"] + 0.001, f"{sid}: insufficient source")
        check(all(x in segments for x in s["segment_ids"]), f"{sid}: unknown segment")
        if i:
            check(abs(s["start_s"] - shots[i-1]["end_s"]) <= 0.001, f"{sid}: gap or overlap")
            check(s["cut_event_id"] in events, f"{sid}: missing cut event")
        elif s["cut_event_id"] is not None:
            check(s["cut_event_id"] in events, f"{sid}: unknown cut event")
    for c in camera:
        check(c["shot_id"] in shot_index, f"{c['id']}: unknown shot")
        check(c["start_s"] <= c["end_s"], f"{c['id']}: reversed camera interval")
        if c["shot_id"] in shot_index:
            s = shot_index[c["shot_id"]]
            check(s["start_s"] <= c["start_s"] <= c["end_s"] <= s["end_s"] + 0.001, f"{c['id']}: outside shot")
        if c["action"] in ("ZOOM_IN", "ZOOM_OUT", "REFRAME"):
            check(c["event_id"] in events, f"{c['id']}: movement needs audio event")
        elif c["event_id"] is not None:
            check(c["event_id"] in events, f"{c['id']}: unknown event")
    for cue in package["typography"]:
        check(";" not in cue["text"], f"{cue['cue_id']}: displayed semicolon")
        for span in cue["keyword_spans"] + cue["script_spans"]:
            check(span in cue["text"], f"{cue['cue_id']}: span not in cue")
    if ready:
        identity = package["identity"]
        check(bool(identity["content_id"] and identity["style_id"]), "READY needs content and style identity")
        kinds = [x["kind"] for x in identity["source_inputs"]]
        check("audio_doc" in kinds and "narration" in kinds and kinds.count("source_shot") == 6 and "director" in kinds, "READY needs approved source references")
        check(all(x["sha256"] for x in identity["source_inputs"] if x["kind"] in ("narration", "source_shot")), "READY needs media hashes")
        source_refs = {x["reference"] for x in identity["source_inputs"] if x["kind"] == "source_shot"}
        check(len(source_refs) == 6 and all(s["source_ref"] in source_refs for s in shots), "READY needs six distinct referenced shot sources")
        check(all(any(c["shot_id"] == s["shot_id"] for c in camera) for s in shots), "READY needs a camera decision or HOLD for each shot")
        check(bool(n["approved_dialogue"] and duration and segments and events), "READY needs narration and timing evidence")
        check(len(shots) == 6, "READY needs six ordered shots")
        if shots and duration:
            check(abs(shots[0]["start_s"]) <= 0.001 and abs(shots[-1]["end_s"] - duration) <= 0.001, "READY shots must cover narration")
        check(bool(package["typography"]), "READY needs caption decisions")
        if n["approved_dialogue"]:
            check(norm(" ".join(s["text"] for s in n["segments"])) == norm(n["approved_dialogue"]), "Segments must preserve approved dialogue")
            check(norm(" ".join(c["text"] for c in package["typography"])) == norm(n["approved_dialogue"]), "Captions must preserve approved dialogue")
    return errors

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("package", type=Path)
    args = parser.parse_args()
    problems = validate(json.loads(args.package.read_text(encoding="utf-8")))
    print(json.dumps({"status": "FAIL" if problems else "PASS", "errors": problems}, indent=2))
    raise SystemExit(bool(problems))
