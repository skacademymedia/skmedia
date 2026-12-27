"""Validate a real synthetic delivery journal against the packaged JSON Schema."""
import json
import tempfile
from datetime import datetime, timezone
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker
from test_delivery import FakeGoogle, config, fixture, validate_set, run

root = Path(__file__).resolve().parents[1]
schema = json.loads((root / "assets/delivery-receipt.schema.json").read_text(encoding="utf-8"))
Draft202012Validator.check_schema(schema)
validator = Draft202012Validator(schema, format_checker=FormatChecker())
with tempfile.TemporaryDirectory() as directory:
    path = Path(directory)
    data = validate_set(fixture(path), path)
    cfg = config()
    api = FakeGoogle(data)
    journal = path / "journal.json"
    run("deliver", data, cfg, journal, api, datetime(2027, 1, 8, 8, tzinfo=timezone.utc),
        "synthetic", lambda: None)
    receipt = json.loads(journal.read_text(encoding="utf-8"))
    validator.validate(receipt)
    invalid = dict(receipt)
    invalid.pop("binding")
    assert list(validator.iter_errors(invalid))
print(json.dumps({"schema": "Draft 2020-12", "valid_receipt": "PASS",
                  "invalid_receipt_rejected": "PASS", "live_writes": 0}))
