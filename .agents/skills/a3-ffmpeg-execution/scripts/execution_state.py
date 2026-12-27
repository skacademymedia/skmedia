"""Nonsecret, atomic execution receipts and worker identity helpers."""
from __future__ import annotations
import hashlib
import json
import os
import tempfile
from pathlib import Path


def canonical_bytes(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
                      allow_nan=False).encode("utf-8")


def canonical_sha256(value):
    return hashlib.sha256(canonical_bytes(value)).hexdigest()


def expected_job_id(request_id, idempotency_key):
    return "er-" + canonical_sha256({"request_id": request_id,
                                     "idempotency_key": idempotency_key})[:32]


def atomic_write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".receipt-", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(canonical_bytes(value) + b"\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(name, path)
    finally:
        if os.path.exists(name):
            os.unlink(name)


class ExecutionReceipt:
    """Allowlisted fields only. Never record environment or HTTP headers."""
    FIELDS = {"content_id", "style_id", "source_hashes", "editorial_decision_sha256",
              "skill_version", "render_configuration_sha256", "worker_job_id",
              "artifact_sha256", "artifact_size_bytes", "technical_verification",
              "worker_image_id", "worker_font_profile_sha256",
              "stage_seconds", "recoverable_errors", "request_id", "idempotency_key",
              "state"}

    def __init__(self, path):
        self.path = Path(path)
        self.data = {"schema_version": "a3-execution-receipt/v1", "skill_version": "1.0"}
        if self.path.exists():
            previous = json.loads(self.path.read_text(encoding="utf-8"))
            if (not isinstance(previous, dict) or previous.get("schema_version") != self.data["schema_version"]
                or previous.get("skill_version") != self.data["skill_version"]
                or not set(previous) <= self.FIELDS | {"schema_version"}):
                raise ValueError("invalid existing execution receipt")
            self.data = previous

    def update(self, **values):
        if not set(values) <= self.FIELDS:
            raise ValueError("unsupported receipt field")
        for key in ("worker_job_id", "request_id", "idempotency_key", "editorial_decision_sha256", "render_configuration_sha256",
                    "worker_image_id", "worker_font_profile_sha256"):
            if key in values and key in self.data and self.data[key] != values[key]:
                raise ValueError("execution receipt identity conflict")
        self.data.update(values)
        atomic_write_json(self.path, self.data)
        return self.data
