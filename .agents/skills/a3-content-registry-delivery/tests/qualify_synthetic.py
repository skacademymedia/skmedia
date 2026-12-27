"""Produce a deterministic integration receipt using only a fake Google API."""
import argparse
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from test_delivery import FakeGoogle, config, fixture
from deliver import run
from delivery_receipt import atomic_json
from google_adapter import GoogleError
from input_identity import validate_set


def qualify():
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        data = validate_set(fixture(root), root)
        cfg = config()
        cfg.update(accounts=["SYNTHETIC_1", "SYNTHETIC_2", "SYNTHETIC_3", "SYNTHETIC_4"],
                   accounts_verified=True, account_source_reference="synthetic",
                   downstream_access_reference="synthetic")
        api = FakeGoogle(data)
        api.accounts = cfg["accounts"]
        state = root / "receipt.json"
        clock = datetime(2027, 1, 8, 8, tzinfo=timezone.utc)
        def execute(mode):
            return run(mode, data, cfg, state, api, clock, "synthetic" if mode == "deliver" else None,
                       (lambda: None) if mode == "deliver" else None)
        plan = execute("plan")
        assert plan["target_date"] == "2027-01-11" and len(plan["records"]) == 16
        assert api.uploads == 0 and api.appends == 0
        api.fail_upload_at = 2
        try:
            execute("deliver")
            raise AssertionError("Expected upload interruption")
        except GoogleError:
            pass
        after_upload = {"uploads": api.uploads, "rows": len(api.rows)}
        api.partial_write = True
        try:
            execute("deliver")
            raise AssertionError("Expected partial write")
        except ValueError:
            pass
        after_partial = {"uploads": api.uploads, "rows": len(api.rows)}
        assert after_upload == {"uploads": 2, "rows": 0}
        assert after_partial == {"uploads": 4, "rows": 8}
        reconcile = execute("reconcile")
        assert reconcile["missing_count"] == 8
        result = execute("deliver")
        assert result["state"] == "RECORDS_VERIFIED"
        assert (api.uploads, len(api.rows)) == (4, 16)
        before = (api.uploads, api.appends, len(api.rows))
        execute("deliver")
        assert before == (api.uploads, api.appends, len(api.rows))
        assert len({r["MEDIA_LINK"] for r in api.rows}) == 4
        return {"scope": "synthetic media bytes and fake Google API only", "result": "PASS",
                "completion": "2027-01-08 Friday IST", "target_date": plan["target_date"],
                "style_times": sorted({r["POSTING_TIME"] for r in api.rows}),
                "after_second_upload_interruption": after_upload, "after_partial_write": after_partial,
                "reconcile_missing": reconcile["missing_count"], "final_unique_uploads": api.uploads,
                "final_records": len(api.rows), "repeat_new_uploads": api.uploads - before[0],
                "repeat_new_rows": len(api.rows) - before[2], "live_writes": 0}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    result = qualify()
    if args.output:
        atomic_json(args.output, result)
    print(json.dumps(result, indent=2))
