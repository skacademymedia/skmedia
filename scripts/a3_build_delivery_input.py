#!/usr/bin/env python3
"""Build Skill 03 input from explicit, verified Skill 02 handoff evidence.

This adapter never creates or edits execution receipts. Its handoff JSON must
name each verified artifact and supply authoritative identity/completion
evidence that the Skill 02 receipt schema does not carry.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL03 = ROOT / ".agents/skills/a3-content-registry-delivery/scripts"
sys.path.insert(0, str(SKILL03))
from input_identity import STYLES, validate_set  # noqa: E402


HANDOFF_SCHEMA = "a3-skill02-delivery-handoff/v1"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def build_delivery_input(handoff: dict, handoff_path: Path, output_path: Path) -> dict:
    if not isinstance(handoff, dict) or handoff.get("schema_version") != HANDOFF_SCHEMA:
        raise ValueError("Unsupported or missing Skill 02 handoff schema")
    identity = handoff.get("identity")
    if not isinstance(identity, dict):
        raise ValueError("Missing authoritative identity")
    for key in ("content_id", "offer_id", "content_type"):
        if not isinstance(identity.get(key), str) or not identity[key].strip():
            raise ValueError(f"Missing identity.{key}")
    identity_evidence = identity.get("evidence")
    if not isinstance(identity_evidence, dict) or any(
        not isinstance(identity_evidence.get(key), str) or not identity_evidence[key].strip()
        for key in ("content_id", "offer_id", "content_type")
    ):
        raise ValueError("Each identity field requires an explicit evidence reference")

    styles = handoff.get("styles")
    if not isinstance(styles, list) or len(styles) != len(STYLES):
        raise ValueError("Handoff must contain exactly four styles")
    if {item.get("style_id") for item in styles if isinstance(item, dict)} != set(STYLES):
        raise ValueError("Handoff must contain exactly one of each approved style")

    handoff_dir = handoff_path.resolve().parent
    output_dir = output_path.resolve().parent

    def bind_path(value, label):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"Missing {label}")
        source = (handoff_dir / value).resolve()
        try:
            return str(source.relative_to(output_dir))
        except ValueError:
            return str(source)

    entries = []
    for item in styles:
        style_id = item["style_id"]
        completion = item.get("completion")
        if not isinstance(completion, dict):
            raise ValueError(f"Missing completion evidence for {style_id}")
        verified_at = completion.get("verified_at")
        evidence = completion.get("evidence")
        if not isinstance(verified_at, str) or not verified_at.strip():
            raise ValueError(f"Missing verified_at for {style_id}")
        if not isinstance(evidence, str) or not evidence.strip():
            raise ValueError(f"Missing completion evidence reference for {style_id}")
        entries.append({
            "style_id": style_id,
            "offer_id": identity["offer_id"],
            "content_type": identity["content_type"],
            "video": bind_path(item.get("video"), f"video for {style_id}"),
            "execution_receipt": bind_path(item.get("execution_receipt"), f"execution_receipt for {style_id}"),
            "technical_verification": bind_path(item.get("technical_verification"), f"technical_verification for {style_id}"),
            "verified_at": verified_at,
            "completion_evidence": evidence,
        })
    result = {
        "schema_version": "a3-content-delivery-input/v1",
        "content_id": identity["content_id"],
        "offer_id": identity["offer_id"],
        "content_type": identity["content_type"],
        "identity_evidence": identity_evidence,
        "styles": entries,
    }
    # This checks receipt state, technical checks, identity, timestamp, file
    # digest and size before the delivery input can be emitted.
    validate_set(result, output_dir)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--handoff", required=True, help="Authoritative handoff JSON")
    parser.add_argument("--output", required=True, help="Destination Skill 03 input JSON")
    args = parser.parse_args()
    source, target = Path(args.handoff), Path(args.output)
    try:
        result = build_delivery_input(read_json(source), source, target)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n", encoding="utf-8")
        print(json.dumps({"state": "VALIDATED", "styles": len(result["styles"]),
                          "schema_version": result["schema_version"]}))
    except Exception as exc:
        print(json.dumps({"state": "BLOCKED", "error_type": type(exc).__name__,
                          "message": str(exc)[:250]}))
        raise SystemExit(2)


if __name__ == "__main__":
    main()
