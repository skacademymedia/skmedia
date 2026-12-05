"""Validate, durably admit, and recover one four-style production batch."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, time
from pathlib import Path
from typing import Any, Mapping, Sequence

from .calendar import IST, STYLES, CalendarContractError, decide_target
from .render import ManifestError, validate_manifest


class BatchContractError(ValueError):
    """The four style manifests do not form one eligible content batch."""


class BatchInterrupted(BatchContractError):
    """Some child receipts may exist; resume by the durable batch ID."""

    def __init__(self, batch_id: str) -> None:
        self.batch_id = batch_id
        super().__init__(f"batch admission is incomplete; resume batch_id {batch_id}")


@dataclass(frozen=True)
class BatchAdmission:
    batch_id: str
    content_id: str
    offer_id: str
    original_run_date_ist: str
    target_date: str
    eligible: bool
    reason: str
    jobs: tuple[Mapping[str, Any], ...]
    status: str


class _BatchLedger:
    """Durable original-date and child-job map stored beside worker receipts."""

    def __init__(self, runner: Any) -> None:
        state_path = getattr(runner, "state_path", None)
        if not isinstance(state_path, (str, Path)) or str(state_path) == ":memory:":
            raise BatchContractError("batch admission requires the worker's durable SQLite state path")
        base = Path(state_path)
        if not base.parent.is_dir():
            raise BatchContractError("worker state directory is unavailable for batch receipts")
        self.path = base.with_name("batches.sqlite3")
        if self.path.is_symlink():
            raise BatchContractError("batch ledger path must not be a symlink")
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA busy_timeout=30000")
        db.execute("PRAGMA synchronous=FULL")
        return db

    @contextmanager
    def _connection(self):
        db = self._connect()
        try:
            yield db
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("""CREATE TABLE IF NOT EXISTS batches (
                batch_id TEXT PRIMARY KEY,
                content_id TEXT NOT NULL,
                offer_id TEXT NOT NULL,
                original_run_date TEXT NOT NULL,
                target_date TEXT NOT NULL,
                edit_revision TEXT NOT NULL,
                eligible INTEGER NOT NULL,
                reason TEXT NOT NULL,
                manifests_json TEXT NOT NULL,
                manifest_sha256 TEXT NOT NULL,
                jobs_json TEXT NOT NULL,
                status TEXT NOT NULL,
                last_error TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )""")
            try:
                db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS one_eligible_batch_per_ist_date
                             ON batches(original_run_date) WHERE eligible=1""")
            except sqlite3.IntegrityError:
                raise BatchContractError(
                    "existing batch ledger has multiple eligible batches on one IST date"
                ) from None
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def record(self, record: Mapping[str, Any]) -> dict[str, Any]:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM batches WHERE batch_id=?", (record["batch_id"],)).fetchone()
            if row is None:
                try:
                    db.execute("""INSERT INTO batches(
                        batch_id,content_id,offer_id,original_run_date,target_date,edit_revision,
                        eligible,reason,manifests_json,manifest_sha256,jobs_json,status,last_error,
                        created_at,updated_at
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?,'PENDING',NULL,?,?)""",
                               (record["batch_id"], record["content_id"], record["offer_id"],
                                record["original_run_date"], record["target_date"], record["edit_revision"],
                                int(record["eligible"]), record["reason"], record["manifests_json"],
                                record["manifest_sha256"], "{}", record["now"], record["now"]))
                except sqlite3.IntegrityError:
                    db.execute("ROLLBACK")
                    raise BatchContractError(
                        "an eligible batch is already admitted for this original IST date"
                    ) from None
                db.execute("COMMIT")
                return self.get(record["batch_id"])
            immutable = ("content_id", "offer_id", "original_run_date", "target_date",
                         "edit_revision", "eligible", "reason", "manifests_json", "manifest_sha256")
            for key in immutable:
                expected = int(record[key]) if key == "eligible" else record[key]
                if row[key] != expected:
                    db.execute("ROLLBACK")
                    raise BatchContractError("batch_id is already bound to different immutable input")
            db.execute("COMMIT")
        return self.get(record["batch_id"])

    def get(self, batch_id: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute("SELECT * FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
        if row is None:
            raise KeyError(batch_id)
        value = dict(row)
        value["eligible"] = bool(value["eligible"])
        value["manifests"] = json.loads(value.pop("manifests_json"))
        value["jobs"] = json.loads(value.pop("jobs_json"))
        return value

    def set_job(self, batch_id: str, style_id: str, receipt: Mapping[str, Any]) -> None:
        with self._connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT jobs_json FROM batches WHERE batch_id=?", (batch_id,)).fetchone()
            if row is None:
                db.execute("ROLLBACK")
                raise KeyError(batch_id)
            jobs = json.loads(row["jobs_json"])
            previous = jobs.get(style_id)
            if previous and previous["job_id"] != receipt["job_id"]:
                db.execute("ROLLBACK")
                raise BatchContractError("style already maps to a different durable job ID")
            jobs[style_id] = {"job_id": receipt["job_id"], "state": receipt["state"]}
            db.execute("UPDATE batches SET jobs_json=?,updated_at=? WHERE batch_id=?",
                       (json.dumps(jobs, sort_keys=True, separators=(",", ":")),
                        _now(), batch_id))
            db.execute("COMMIT")

    def set_status(self, batch_id: str, status: str, error: str | None = None) -> None:
        with self._connection() as db:
            db.execute("UPDATE batches SET status=?,last_error=?,updated_at=? WHERE batch_id=?",
                       (status, error, _now(), batch_id))


def _now() -> str:
    return datetime.now(IST).isoformat(timespec="seconds")


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)


def validate_batch_manifests(manifests: Sequence[Mapping[str, Any]]) -> tuple[dict[str, Any], ...]:
    """Require four styles, 24 distinct clips, and shared narration/captions."""
    if not isinstance(manifests, Sequence) or isinstance(manifests, (str, bytes)) or len(manifests) != 4:
        raise BatchContractError("a batch must contain exactly four style manifests")
    try:
        normalized = tuple(validate_manifest(item) for item in manifests)
    except ManifestError as exc:
        raise BatchContractError(f"style manifest rejected: {exc}") from exc

    by_style = {item["style_id"]: item for item in normalized}
    if len(by_style) != 4 or set(by_style) != set(STYLES):
        raise BatchContractError("batch must contain STYLE_01 through STYLE_04 exactly once")
    ordered_normalized = tuple(by_style[style] for style in STYLES)
    raw_by_style = {item["style_id"]: item for item in manifests}
    ordered_raw = tuple(dict(raw_by_style[style]) for style in STYLES)
    if len({item["content_id"] for item in ordered_normalized}) != 1:
        raise BatchContractError("all four styles must use one CONTENT_ID")
    if len({item["offer_id"] for item in ordered_normalized}) != 1:
        raise BatchContractError("all four styles must use one OFFER_ID")

    raw_audio = {(item["shared_media"]["audio"]["path"],
                  item["shared_media"]["audio"]["sha256"],
                  item["shared_media"]["audio"]["duration_s"]) for item in ordered_raw}
    raw_subtitles = {(item["shared_media"]["subtitle"]["path"],
                      item["shared_media"]["subtitle"]["sha256"]) for item in ordered_raw}
    if len(raw_audio) != 1:
        raise BatchContractError("all styles must reference the same shared narration bytes and duration")
    if len(raw_subtitles) != 1:
        raise BatchContractError("all styles must reference the same accepted subtitle bytes")
    clip_paths: list[str] = []
    clip_hashes: list[str] = []
    for item in ordered_raw:
        for slot in item["slots"]:
            if slot["occupied"]:
                clip_paths.append(slot["clip"]["path"])
                clip_hashes.append(slot["clip"]["sha256"])
    if len(clip_paths) != 24 or len(set(clip_paths)) != 24 or len(set(clip_hashes)) != 24:
        raise BatchContractError("four styles must use 24 distinct source clip paths and digests")
    output_paths = [item["export"]["output_path"] for item in ordered_raw]
    if len(set(output_paths)) != 4:
        raise BatchContractError("each style requires a unique output path")
    return ordered_raw


def _admission(runner: Any, ordered: Sequence[Mapping[str, Any]], *,
               run_date: str, target_date: str, eligible: bool,
               reason: str, edit_revision: str, batch_id: str) -> BatchAdmission:
    content_id = ordered[0]["content_id"]
    offer_id = ordered[0]["offer_id"]
    if not eligible:
        return BatchAdmission(batch_id, content_id, offer_id, run_date, target_date,
                              False, reason, (), "SKIPPED")
    frozen_revision = f"{run_date}:{edit_revision}"
    ledger = _BatchLedger(runner)
    try:
        for manifest in ordered:
            receipt = runner.create_or_get(manifest, edit_revision=frozen_revision)
            ledger.set_job(batch_id, manifest["style_id"], receipt)
        ledger.set_status(batch_id, "READY")
    except Exception as exc:
        ledger.set_status(batch_id, "PARTIAL", type(exc).__name__)
        raise BatchInterrupted(batch_id) from None
    latest = ledger.get(batch_id)
    jobs = tuple(latest["jobs"][style] for style in STYLES)
    return BatchAdmission(batch_id, content_id, offer_id, run_date, target_date,
                          True, reason, jobs, latest["status"])


def admit_batch(runner: Any, manifests: Sequence[Mapping[str, Any]], *,
                run_at: datetime, edit_revision: str) -> BatchAdmission:
    """Persist the admitted date and four child receipts before returning.

    The caller must retain ``batch_id``. A later recovery uses ``resume_batch``
    to recover the frozen original date and manifest bytes from the worker ledger.
    """
    if not isinstance(edit_revision, str) or not edit_revision.strip():
        raise BatchContractError("edit_revision is required")
    ordered = validate_batch_manifests(manifests)
    try:
        decision = decide_target(run_at)
    except CalendarContractError as exc:
        raise BatchContractError(str(exc)) from exc
    content_id = ordered[0]["content_id"]
    offer_id = ordered[0]["offer_id"]
    manifests_json = _canonical(list(ordered))
    manifest_sha = hashlib.sha256(manifests_json.encode("utf-8")).hexdigest()
    identity = {
        "content_id": content_id,
        "offer_id": offer_id,
        "run_date": decision.original_run_date_ist.isoformat(),
        "target_date": decision.target_date.isoformat(),
        "edit_revision": edit_revision,
        "manifest_sha256": manifest_sha,
    }
    batch_id = "erb-" + hashlib.sha256(_canonical(identity).encode("utf-8")).hexdigest()[:32]
    ledger = _BatchLedger(runner)
    ledger.record({
        "batch_id": batch_id,
        "content_id": content_id,
        "offer_id": offer_id,
        "original_run_date": decision.original_run_date_ist.isoformat(),
        "target_date": decision.target_date.isoformat(),
        "edit_revision": edit_revision,
        "eligible": decision.eligible,
        "reason": decision.reason,
        "manifests_json": manifests_json,
        "manifest_sha256": manifest_sha,
        "now": _now(),
    })
    if not decision.eligible:
        ledger.set_status(batch_id, "SKIPPED", decision.reason)
        return BatchAdmission(batch_id, content_id, offer_id,
                              decision.original_run_date_ist.isoformat(),
                              decision.target_date.isoformat(), False,
                              decision.reason, (), "SKIPPED")
    return _admission(runner, ordered,
                      run_date=decision.original_run_date_ist.isoformat(),
                      target_date=decision.target_date.isoformat(), eligible=True,
                      reason="eligible", edit_revision=edit_revision, batch_id=batch_id)


def get_batch(runner: Any, batch_id: str) -> Mapping[str, Any]:
    """Read a durable batch receipt and refresh any known child job states."""
    ledger = _BatchLedger(runner)
    value = ledger.get(batch_id)
    if value["eligible"]:
        for style, stored in tuple(value["jobs"].items()):
            try:
                receipt = runner.status(stored["job_id"])
            except (AttributeError, KeyError):
                continue
            ledger.set_job(batch_id, style, receipt)
        value = ledger.get(batch_id)
    value.pop("manifests", None)
    return value


def is_job_in_ready_batch(runner: Any, job_id: str) -> bool:
    """Authorize work only when its child receipt belongs to a complete batch."""
    ledger = _BatchLedger(runner)
    with ledger._connection() as db:
        rows = db.execute(
            "SELECT jobs_json FROM batches WHERE eligible=1 AND status='READY'"
        ).fetchall()
    matches = 0
    for row in rows:
        jobs = json.loads(row["jobs_json"])
        if any(isinstance(item, dict) and item.get("job_id") == job_id
               for item in jobs.values()):
            matches += 1
    return matches == 1


def resume_batch(runner: Any, batch_id: str) -> BatchAdmission:
    """Resume child receipt creation from persisted manifests/date, never today."""
    if not isinstance(batch_id, str) or not batch_id.startswith("erb-") or len(batch_id) != 36:
        raise BatchContractError("invalid batch_id")
    ledger = _BatchLedger(runner)
    record = ledger.get(batch_id)
    if not record["eligible"]:
        return BatchAdmission(batch_id, record["content_id"], record["offer_id"],
                              record["original_run_date"], record["target_date"],
                              False, record["reason"], (), "SKIPPED")
    ordered = validate_batch_manifests(record["manifests"])
    manifests_json = _canonical(list(ordered))
    if hashlib.sha256(manifests_json.encode("utf-8")).hexdigest() != record["manifest_sha256"]:
        raise BatchContractError("durable batch manifest digest does not match its receipt")
    run_at = datetime.combine(
        datetime.fromisoformat(record["original_run_date"]).date(), time(10, 0), tzinfo=IST
    )
    try:
        decision = decide_target(run_at)
    except CalendarContractError as exc:
        raise BatchContractError("persisted original run date no longer satisfies admission rules") from exc
    if decision.target_date.isoformat() != record["target_date"]:
        raise BatchContractError("persisted D+10 target date does not match the batch receipt")
    return _admission(runner, ordered,
                      run_date=record["original_run_date"],
                      target_date=record["target_date"], eligible=True,
                      reason="eligible", edit_revision=record["edit_revision"], batch_id=batch_id)
