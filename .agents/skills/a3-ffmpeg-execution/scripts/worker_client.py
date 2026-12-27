"""Pinned HTTPS client for the generic A3 media worker. No automatic mutation retries."""
from __future__ import annotations
import hashlib
import http.client
import json
import os
import re
import ssl
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

try:
    from .execution_state import canonical_bytes, expected_job_id
except ImportError:
    from execution_state import canonical_bytes, expected_job_id

ORIGIN = "https://ffmpeg.skartsacademy.com"
MAX_JSON = 1024 * 1024
MAX_UPLOAD = 128 * 1024 * 1024
MAX_ARTIFACT = 100 * 1024 * 1024
JOB = re.compile(r"er-[0-9a-f]{32}\Z")
SEGMENT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
DIGEST = re.compile(r"[0-9a-f]{64}\Z")
IDEMPOTENCY = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,127}\Z")


class WorkerError(RuntimeError):
    """Sanitized worker error, with no response bodies or credentials."""


class WorkerHTTPError(WorkerError):
    def __init__(self, status):
        self.status = status
        super().__init__("worker HTTP " + str(status))


class UncertainJob(WorkerError):
    def __init__(self, job_id):
        self.job_id = job_id
        super().__init__("Job outcome uncertain; reconcile " + job_id)


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _segment(value):
    if not isinstance(value, str) or not SEGMENT.fullmatch(value) or value in (".", ".."):
        raise ValueError("invalid asset/request identifier")
    return value


def _job(value):
    if not isinstance(value, str) or not JOB.fullmatch(value):
        raise ValueError("invalid job identifier")
    return value


class WorkerClient:
    def __init__(self, url, token, *, opener=None, timeout=120):
        if not isinstance(url, str) or url not in (ORIGIN, ORIGIN + "/"):
            raise ValueError("worker URL must equal the approved HTTPS origin")
        if not isinstance(token, str) or len(token) < 32 or any(c.isspace() for c in token):
            raise ValueError("invalid worker token binding")
        if not 0 < timeout <= 120:
            raise ValueError("invalid request timeout")
        self._token = token
        self._timeout = timeout
        self._opener = opener or urllib.request.build_opener(
            NoRedirect(), urllib.request.HTTPSHandler(context=ssl.create_default_context()))

    @classmethod
    def from_env(cls):
        return cls(os.environ.get("EDIT_ROOM_WORKER_URL", ""),
                   os.environ.get("EDIT_ROOM_WORKER_TOKEN", ""))

    def _open(self, method, path, body=None, headers=None):
        if not path.startswith("/v1/") and path != "/health":
            raise ValueError("invalid endpoint")
        h = {"Authorization": "Bearer " + self._token, "Accept": "application/json"}
        h.update(headers or {})
        req = urllib.request.Request(ORIGIN + path, data=body, headers=h, method=method)
        try:
            return self._opener.open(req, timeout=self._timeout)
        except urllib.error.HTTPError as exc:
            code = exc.code
            exc.close()
            raise WorkerHTTPError(code) from None
        except (urllib.error.URLError, TimeoutError, OSError):
            raise WorkerError("worker transport failed") from None

    def _json(self, method, path, payload=None, headers=None):
        h = {"Content-Type": "application/json"} if payload is not None else {}
        h.update(headers or {})
        try:
            with self._open(method, path, canonical_bytes(payload) if payload is not None else None, h) as r:
                data = r.read(MAX_JSON + 1)
        except (OSError, TimeoutError, http.client.HTTPException):
            raise WorkerError("worker response interrupted") from None
        if len(data) > MAX_JSON:
            raise WorkerError("worker JSON exceeds limit")
        try:
            obj = json.loads(data)
        except (ValueError, UnicodeError):
            raise WorkerError("invalid worker JSON") from None
        if not isinstance(obj, dict):
            raise WorkerError("invalid worker response")
        return obj

    def health(self):
        return self._json("GET", "/health")

    def status(self):
        return self._json("GET", "/v1/status")

    def upload_asset(self, request_id, filename, path):
        request_id, filename = _segment(request_id), _segment(filename)
        path = Path(path)
        if not path.is_file() or path.is_symlink():
            raise ValueError("asset must be a regular nonsymlink file")
        limit = 25 * 1024 * 1024 if filename.lower().endswith((".mp4", ".mov")) else MAX_UPLOAD
        if filename.lower().endswith((".mp3", ".wav", ".m4a")):
            limit = 20 * 1024 * 1024
        if path.stat().st_size > limit:
            raise ValueError("asset exceeds worker limit")
        with path.open("rb") as f:
            data = f.read(limit + 1)
        if not data or len(data) > limit:
            raise ValueError("invalid asset size")
        digest = hashlib.sha256(data).hexdigest()
        with self._open("POST", f"/v1/assets/{request_id}/{filename}", data,
                        {"Content-Type": "application/octet-stream",
                         "X-Content-SHA256": digest}) as r:
            raw = r.read(MAX_JSON + 1)
        try:
            receipt = json.loads(raw)
        except (ValueError, UnicodeError):
            raise WorkerError("invalid asset receipt") from None
        if (len(raw) > MAX_JSON or receipt.get("stored") is not True or
            receipt.get("path") != f"{request_id}/{filename}" or
            receipt.get("sha256") != digest or receipt.get("size_bytes") != len(data)):
            raise WorkerError("asset receipt mismatch")
        return receipt

    def validate_manifest(self, manifest):
        r = self._json("POST", "/v1/manifests/validate", manifest)
        if r.get("valid") is not True or r.get("request_id") != manifest.get("request_id"):
            raise WorkerError("manifest validation failed")
        return r

    def job_status(self, job_id):
        return self._json("GET", "/v1/jobs/" + _job(job_id))

    def ensure_job(self, manifest, idempotency_key):
        request_id = _segment(manifest["request_id"])
        if not isinstance(idempotency_key, str) or not IDEMPOTENCY.fullmatch(idempotency_key):
            raise ValueError("invalid idempotency key")
        jid = expected_job_id(request_id, idempotency_key)
        # An exact idempotent POST also checks the immutable manifest digest.
        # A status read alone cannot prove that the same key bound the same input.
        try:
            r = self._json("POST", "/v1/jobs", manifest, {"Idempotency-Key": idempotency_key})
        except WorkerError as exc:
            if isinstance(exc, WorkerHTTPError) and exc.status < 500:
                raise
            try:
                current = self.job_status(jid)
                if current.get("request_id") != request_id or current.get("idempotency_key") != idempotency_key:
                    raise UncertainJob(jid)
                r = self._json("POST", "/v1/jobs", manifest, {"Idempotency-Key": idempotency_key})
            except WorkerError:
                raise UncertainJob(jid) from None
        if r.get("job_id") != jid or r.get("request_id") != request_id:
            raise UncertainJob(jid)
        return jid

    def run_job(self, job_id):
        jid = _job(job_id)
        current = self.job_status(jid)
        if current.get("state") in ("RUNNING", "SUCCEEDED"):
            return current
        if current.get("state") != "PENDING":
            raise WorkerError("job requires explicit reconciliation")
        try:
            return self._json("POST", f"/v1/jobs/{jid}/run", {})
        except WorkerError:
            try:
                current = self.job_status(jid)
                if current.get("state") in ("RUNNING", "SUCCEEDED"):
                    return current
            except WorkerError:
                pass
            raise UncertainJob(jid) from None

    def wait_job(self, job_id, timeout=900, interval=3):
        if not 0 < timeout <= 1200 or not 0 < interval <= 30:
            raise ValueError("invalid polling limits")
        end = time.monotonic() + timeout
        uncertain_since = None
        while True:
            current = self.job_status(job_id)
            if current.get("state") in ("SUCCEEDED", "FAILED"):
                return current
            if current.get("state") == "UNCERTAIN":
                # A worker can briefly report uncertainty during stage admission.
                # Observe only. Never restart or retry a stage from this state.
                if uncertain_since is None:
                    uncertain_since = time.monotonic()
                if time.monotonic() - uncertain_since >= 120:
                    raise UncertainJob(job_id)
            elif current.get("state") in ("PENDING", "RUNNING"):
                uncertain_since = None
            else:
                raise UncertainJob(job_id)
            if time.monotonic() >= end:
                raise UncertainJob(job_id)
            time.sleep(min(interval, max(0, end - time.monotonic())))

    def download_artifact(self, job_id, destination, expected_sha256=None):
        jid = _job(job_id)
        if expected_sha256 is not None and not DIGEST.fullmatch(expected_sha256):
            raise ValueError("invalid expected digest")
        status = self.job_status(jid)
        stages = [s for s in status.get("stages", []) if s.get("stage_name", "").startswith("render_")]
        if status.get("state") != "SUCCEEDED" or not stages:
            raise WorkerError("job artifact not accepted")
        final = max(stages, key=lambda s: s.get("ordinal", -1))
        digest, size = final.get("output_sha256"), final.get("output_size_bytes")
        if (final.get("status") != "SUCCEEDED" or not isinstance(digest, str) or
            not DIGEST.fullmatch(digest) or type(size) is not int or not 0 < size <= MAX_ARTIFACT or
            expected_sha256 is not None and digest != expected_sha256):
            raise WorkerError("invalid artifact receipt")
        destination = Path(destination)
        destination.parent.mkdir(parents=True, exist_ok=True)
        if destination.exists():
            if destination.is_file() and not destination.is_symlink() and destination.stat().st_size == size:
                h = hashlib.sha256()
                with destination.open("rb") as f:
                    for block in iter(lambda: f.read(1024 * 1024), b""):
                        h.update(block)
                if h.hexdigest() == digest:
                    return {"sha256": digest, "size_bytes": size, "reused": True}
            raise WorkerError("refusing to overwrite existing artifact")
        fd, name = tempfile.mkstemp(prefix=".artifact-", dir=destination.parent)
        try:
            with os.fdopen(fd, "wb") as out, self._open("GET", f"/v1/jobs/{jid}/artifact") as r:
                if r.headers.get("X-Content-SHA256") != digest or r.headers.get("Content-Length") != str(size):
                    raise WorkerError("artifact headers mismatch")
                h, total = hashlib.sha256(), 0
                for block in iter(lambda: r.read(1024 * 1024), b""):
                    total += len(block)
                    if total > size:
                        raise WorkerError("artifact exceeds declared size")
                    h.update(block)
                    out.write(block)
                out.flush()
                os.fsync(out.fileno())
            if total != size or h.hexdigest() != digest:
                raise WorkerError("artifact integrity mismatch")
            # Hard-link the verified temporary file without replacing an existing result.
            os.link(name, destination)
            return {"sha256": digest, "size_bytes": size, "reused": False}
        finally:
            if os.path.exists(name):
                os.unlink(name)
