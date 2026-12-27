"""Process an explicitly selected list of content sets sequentially."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

from delivery_receipt import atomic_json
from input_identity import read_json, validate_set


def batch_jobs(manifest, mode, live):
    raw = read_json(manifest)
    if raw.get("schema_version") != "a3-content-delivery-batch/v1" or not raw.get("jobs"):
        raise ValueError("A nonempty explicit batch manifest is required")
    if mode == "deliver" and not live:
        raise ValueError("Batch delivery requires --authorize-live")
    jobs, identities, states = [], set(), set()
    for item in raw["jobs"]:
        def path(key):
            value = item.get(key)
            if not isinstance(value, str) or not value:
                raise ValueError(f"Batch job lacks {key}")
            return (manifest.parent / value).resolve()
        input_path, config_path, state_path = path("input"), path("config"), path("state")
        approval = path("approval") if mode == "deliver" else None
        if not input_path.is_file() or not config_path.is_file() or (approval and not approval.is_file()):
            raise ValueError("A batch input, configuration or authorization file is missing")
        identity = read_json(input_path)
        key = (identity.get("content_id"), identity.get("offer_id"))
        if not all(isinstance(v, str) and v for v in key) or key in identities or state_path in states:
            raise ValueError("Batch content identities and state paths must be unique")
        identities.add(key)
        states.add(state_path)
        jobs.append((key, input_path, config_path, state_path, approval))
    return jobs


def execute_batch(manifest, mode, live=False, invoke=subprocess.run, skip_invalid=False):
    jobs = batch_jobs(manifest, mode, live)
    results = []
    for key, input_path, config_path, state_path, approval in jobs:
        if skip_invalid:
            try:
                validate_set(read_json(input_path), input_path.parent)
            except (ValueError, OSError, KeyError, TypeError) as exc:
                results.append({"content_id": key[0], "offer_id": key[1], "exit_code": 1,
                                "result": {"state": "INPUT_PENDING", "reason": str(exc)}})
                continue
        command = [sys.executable, str(Path(__file__).with_name("deliver.py")), mode,
                   "--input", str(input_path), "--config", str(config_path), "--state", str(state_path)]
        if approval:
            command += ["--authorize-live", "--approval", str(approval)]
        completed = invoke(command, capture_output=True, text=True, timeout=None)
        try:
            payload = json.loads(completed.stdout if completed.returncode == 0 else completed.stderr)
        except (TypeError, json.JSONDecodeError):
            payload = {"state": "NEEDS_REVIEW", "reason": "Child process returned no valid result"}
        results.append({"content_id": key[0], "offer_id": key[1],
                        "exit_code": completed.returncode, "result": payload})
        if completed.returncode:
            break
    return {"mode": mode, "requested": len(jobs), "processed": len(results), "results": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "deliver", "reconcile"))
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--authorize-live", action="store_true")
    parser.add_argument("--skip-invalid-inputs", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        result = execute_batch(args.manifest.resolve(), args.mode, args.authorize_live,
                               skip_invalid=args.skip_invalid_inputs)
        if args.output:
            atomic_json(args.output, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return int(any(r["exit_code"] for r in result["results"]))
    except (ValueError, OSError, KeyError, TypeError) as exc:
        print(json.dumps({"state": "NEEDS_REVIEW", "reason": str(exc)}), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
