"""Authenticated worker API with durable, local render-job receipts.

The API does not fetch URLs, expose a shell, or write to Google. Render jobs
are enabled only when explicit asset, output, and state directories are
configured. Deploy behind an authorized TLS proxy; the built-in server is HTTP.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import hashlib
import json
import os
import re
import stat
import tempfile
import threading
import time
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import socket
from typing import Any
import urllib.parse

from .calendar import IST
from .dashboard import build_dashboard_summary, render_dashboard_html
from .v3_media_limits import (
    MAX_FINAL_OUTPUT_BYTES,
    MAX_FFMPEG_STAGE_SECONDS,
    MAX_HTTP_REQUEST_SECONDS,
    JOB_PREFLIGHT_VALIDATION_VERSION,
)


MAX_BODY = 1_048_576
MAX_ASSET_UPLOAD_BYTES = 128 * 1024 * 1024
JOB_PATH = re.compile(r"^/v1/jobs/(er-[0-9a-f]{32})$")
RUN_PATH = re.compile(r"^/v1/jobs/(er-[0-9a-f]{32})/run$")
RETRY_PATH = re.compile(r"^/v1/jobs/(er-[0-9a-f]{32})/stages/(render_[0-9]{2})/retry$")
ARTIFACT_PATH = re.compile(r"^/v1/jobs/(er-[0-9a-f]{32})/artifact$")
BATCH_ID_PATH = re.compile(r"^/v1/batches/(erb-[0-9a-f]{32})$")
BATCH_RESUME_PATH = re.compile(r"^/v1/batches/(erb-[0-9a-f]{32})/resume$")
ASSET_PATH = re.compile(r"^/v1/assets/([A-Za-z0-9][A-Za-z0-9_.-]{0,127})/([A-Za-z0-9][A-Za-z0-9_.-]{0,127})$")
ASSET_LOCK = threading.Lock()


def _route_log_label(path: str) -> str:
    """Return a route template without content IDs, filenames or query data."""
    route = path.split("?", 1)[0].split("#", 1)[0] if isinstance(path, str) else ""
    if route in {"/health", "/v1/status", "/v1/manifests/validate", "/v1/batches",
                 "/", "/dashboard", "/v1/dashboard-summary"}:
        return route
    if ASSET_PATH.fullmatch(route):
        return "/v1/assets/{content_id}/{filename}"
    if BATCH_RESUME_PATH.fullmatch(route):
        return "/v1/batches/{batch_id}/resume"
    if BATCH_ID_PATH.fullmatch(route):
        return "/v1/batches/{batch_id}"
    if RETRY_PATH.fullmatch(route):
        return "/v1/jobs/{job_id}/stages/{stage}/retry"
    if RUN_PATH.fullmatch(route):
        return "/v1/jobs/{job_id}/run"
    if ARTIFACT_PATH.fullmatch(route):
        return "/v1/jobs/{job_id}/artifact"
    if JOB_PATH.fullmatch(route):
        return "/v1/jobs/{job_id}"
    return "<unmatched>"


def _asset_ingest_limits() -> tuple[int, int] | None:
    """Return usable per-file/store limits under the immutable 128 MiB cap."""
    try:
        max_file = int(os.environ.get("EDIT_ROOM_MAX_UPLOAD_BYTES", "0"))
        max_store = int(os.environ.get("EDIT_ROOM_MAX_ASSET_STORE_BYTES", "0"))
    except ValueError:
        return None
    if (max_file <= 0 or max_store <= 0 or max_file > max_store
            or max_file > MAX_ASSET_UPLOAD_BYTES):
        return None
    return max_file, max_store


class RequestDeadlineExceeded(Exception):
    """An HTTP request exceeded the configured wall-clock deadline."""


class DeadlineReader:
    """Buffered request-body reader that rechecks a wall deadline per socket read."""

    def __init__(self, handler: "Handler", stream: Any):
        self.handler = handler
        self.stream = stream
        self.buffer = bytearray()

    def _fill(self) -> bool:
        try:
            self.handler._set_read_deadline_timeout()
            chunk = self.stream.read1(65_536)
        except TimeoutError:
            if time.monotonic() >= self.handler._request_deadline:
                raise RequestDeadlineExceeded from None
            raise
        if time.monotonic() >= self.handler._request_deadline:
            raise RequestDeadlineExceeded
        if chunk:
            self.buffer.extend(chunk)
            return True
        return False

    def read(self, size: int = -1) -> bytes:
        if size < 0:
            raise ValueError("deadline reader requires a bounded read")
        result = bytearray()
        while len(result) < size:
            if not self.buffer and not self._fill():
                break
            take = min(size - len(result), len(self.buffer))
            result.extend(self.buffer[:take])
            del self.buffer[:take]
        return bytes(result)

    def read1(self, size: int = -1) -> bytes:
        if size < 0:
            size = 65_536
        if not self.buffer and not self._fill():
            return b""
        take = min(size, len(self.buffer))
        result = bytes(self.buffer[:take])
        del self.buffer[:take]
        return result

    def readline(self, limit: int = -1) -> bytes:
        if limit < 0:
            limit = 65_537
        result = bytearray()
        while len(result) < limit:
            if not self.buffer and not self._fill():
                break
            newline = self.buffer.find(b"\n", 0, min(len(self.buffer), limit - len(result)))
            if newline >= 0:
                take = newline + 1
            else:
                take = min(len(self.buffer), limit - len(result))
            result.extend(self.buffer[:take])
            del self.buffer[:take]
            if newline >= 0:
                break
        return bytes(result)

    def close(self) -> None:
        self.stream.close()


def _admission_now() -> datetime:
    """Use the worker's own clock for admission; callers cannot backdate work."""
    return datetime.now(IST)


class Handler(BaseHTTPRequestHandler):
    server_version = "A3EditRoom/0.2"
    sys_version = ""

    def setup(self) -> None:
        super().setup()
        self.rfile = DeadlineReader(self, self.rfile)

    def handle_one_request(self) -> None:
        self._request_deadline = time.monotonic() + self.server.total_request_timeout_seconds
        try:
            super().handle_one_request()
        except RequestDeadlineExceeded:
            self.close_connection = True
            try:
                self.connection.settimeout(self.server.request_timeout_seconds)
                self._json(408, {"error": "request_deadline_exceeded"},
                           enforce_deadline=False)
            except OSError:
                pass
        except TimeoutError:
            self.close_connection = True

    def _set_read_deadline_timeout(self) -> None:
        remaining = self._request_deadline - time.monotonic()
        if remaining <= 0:
            raise RequestDeadlineExceeded
        self.connection.settimeout(min(self.server.request_timeout_seconds, remaining))

    def _safe_log(self, result: str) -> None:
        # Never format BaseHTTPRequestHandler arguments: parse errors may embed
        # an attacker-controlled request target or other raw request text.
        command = getattr(self, "command", "")
        method = command if command in {"GET", "POST"} else "<invalid-method>"
        label = _route_log_label(getattr(self, "path", ""))
        print(f"{self.log_date_time_string()} {method} {label} {result}")

    def log_request(self, code: Any = "-", size: Any = "-") -> None:
        try:
            status = int(code)
        except (TypeError, ValueError):
            status = 0
        self._safe_log(str(status) if 100 <= status <= 599 else "-")

    def log_error(self, fmt: str, *args: Any) -> None:
        self._safe_log("ERR")

    def log_message(self, fmt: str, *args: Any) -> None:
        # Suppress raw formatted messages; log_request/log_error are sanitized.
        return

    def _json(self, status: int, payload: dict[str, Any], *,
              enforce_deadline: bool = True) -> None:
        body = json.dumps(payload, separators=(",", ":"), ensure_ascii=False).encode()
        if enforce_deadline:
            self._set_read_deadline_timeout()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _html(self, status: int, body: bytes) -> None:
        self._set_read_deadline_timeout()
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Vary", "Authorization")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; "
                         "frame-ancestors 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self) -> bool:
        expected = os.environ.get("EDIT_ROOM_API_TOKEN", "")
        supplied = self.headers.get("Authorization", "")
        return bool(expected) and hmac.compare_digest(supplied, f"Bearer {expected}")

    @staticmethod
    def _dashboard_auth_configured() -> bool:
        username = os.environ.get("EDIT_ROOM_DASHBOARD_USER", "")
        password = os.environ.get("EDIT_ROOM_DASHBOARD_PASSWORD", "")
        worker_token = os.environ.get("EDIT_ROOM_API_TOKEN", "")
        if not username or not password:
            return False
        return not hmac.compare_digest(
            password.encode("utf-8", errors="surrogatepass"),
            worker_token.encode("utf-8", errors="surrogatepass"),
        )

    def _dashboard_authorized(self) -> bool:
        expected_user = os.environ.get("EDIT_ROOM_DASHBOARD_USER", "")
        expected_password = os.environ.get("EDIT_ROOM_DASHBOARD_PASSWORD", "")
        if not self._dashboard_auth_configured():
            return False
        authorization = self.headers.get("Authorization", "")
        if len(authorization) > 4096:
            return False
        scheme, separator, encoded = authorization.partition(" ")
        if not separator or scheme.lower() != "basic" or not encoded:
            return False
        try:
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return False
        supplied_user, separator, supplied_password = decoded.partition(":")
        if not separator:
            return False
        try:
            user_match = hmac.compare_digest(supplied_user.encode("utf-8"),
                                             expected_user.encode("utf-8"))
            password_match = hmac.compare_digest(supplied_password.encode("utf-8"),
                                                  expected_password.encode("utf-8"))
        except UnicodeEncodeError:
            return False
        return bool(user_match & password_match)

    def _dashboard_unauthorized(self) -> None:
        body = b'{"error":"unauthorized"}'
        self._set_read_deadline_timeout()
        self.send_response(401)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Authorization")
        self.send_header("WWW-Authenticate", 'Basic realm="Edit Room Dashboard", charset="UTF-8"')
        self.end_headers()
        self.wfile.write(body)

    def _body_object(self) -> dict[str, Any] | None:
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length < 0 or length > MAX_BODY:
            self._json(413, {"error": "invalid_body_size"})
            return None
        try:
            payload = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            self._json(400, {"error": "invalid_json"})
            return None
        if not isinstance(payload, dict):
            self._json(400, {"error": "json_object_required"})
            return None
        return payload

    def _job_runner(self) -> Any | None:
        return getattr(self.server, "job_runner", None)

    def _job_status(self, job_id: str) -> dict[str, Any] | None:
        try:
            return self._job_runner().status(job_id)
        except KeyError:
            self._json(404, {"error": "job_not_found"})
        except (ValueError, OSError):
            self._json(422, {"error": "invalid_job_id"})
        return None

    def _job_is_admitted(self, runner: Any, job_id: str) -> bool:
        from .batch import BatchContractError, is_job_in_ready_batch
        try:
            return is_job_in_ready_batch(runner, job_id)
        except BatchContractError:
            return False

    def do_GET(self) -> None:
        self._set_read_deadline_timeout()
        if self.path == "/health":
            self._json(200, {"ok": True, "service": "a3-cce-edit-room", "mode": "worker"})
            return
        if self.path in {"/", "/dashboard", "/v1/dashboard-summary"}:
            if not self._dashboard_auth_configured():
                self._json(503, {"error": "dashboard_auth_not_configured"})
                return
            if not self._dashboard_authorized():
                self._dashboard_unauthorized()
                return
            summary = build_dashboard_summary(self._job_runner())
            if self.path == "/v1/dashboard-summary":
                self._json(200, summary)
            else:
                self._html(200, render_dashboard_html(summary))
            return
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return
        if self.path == "/v1/status":
            runner = self._job_runner()
            capabilities = ["health", "status", "manifest_validation"]
            if runner is not None:
                capabilities.extend(["four_style_batch_job_submission", "job_status", "render_execution",
                                     "safe_failed_stage_retry", "four_style_batch_admission",
                                     "verified_artifact_download"])
                if _asset_ingest_limits() is not None:
                    capabilities.append("bounded_digest_verified_asset_ingest")
            self._json(200, {
                "service": "a3-cce-edit-room",
                "capabilities": capabilities,
                "disabled_until_qualified": ["google_registry_read", "drive_upload",
                                             "posting_registry_write", "production_schedule"],
            })
            return
        match = JOB_PATH.fullmatch(self.path)
        if match:
            if self._job_runner() is None:
                self._json(503, {"error": "render_worker_not_configured"})
                return
            status = self._job_status(match.group(1))
            if status is not None:
                self._json(200, status)
            return
        artifact_match = ARTIFACT_PATH.fullmatch(self.path)
        if artifact_match:
            runner = self._job_runner()
            if runner is None:
                self._json(503, {"error": "render_worker_not_configured"})
                return
            status = self._job_status(artifact_match.group(1))
            if status is not None:
                self._send_artifact(runner, status)
            return
        batch_match = BATCH_ID_PATH.fullmatch(self.path)
        if batch_match:
            runner = self._job_runner()
            if runner is None:
                self._json(503, {"error": "render_worker_not_configured"})
                return
            from .batch import BatchContractError, get_batch
            try:
                batch = get_batch(runner, batch_match.group(1))
            except KeyError:
                self._json(404, {"error": "batch_not_found"})
                return
            except BatchContractError as exc:
                self._json(422, {"error": "batch_receipt_unavailable", "detail": str(exc)[:300]})
                return
            self._json(200, batch)
            return
        self._json(404, {"error": "not_found"})

    def do_POST(self) -> None:
        self._set_read_deadline_timeout()
        if not self._authorized():
            self._json(401, {"error": "unauthorized"})
            return

        asset_match = ASSET_PATH.fullmatch(self.path)
        if asset_match:
            runner = self._job_runner()
            if runner is None:
                self._json(503, {"error": "render_worker_not_configured"})
                return
            self._upload_asset(runner, *asset_match.groups())
            return

        if self.path == "/v1/manifests/validate":
            payload = self._body_object()
            if payload is None:
                return
            from .render import ManifestError, validate_manifest
            try:
                normalized = validate_manifest(payload)
            except ManifestError as exc:
                self._json(422, {"valid": False, "error": str(exc)[:300]})
                return
            self._json(200, {
                "valid": True,
                "content_id": normalized["content_id"],
                "style_id": normalized["style_id"],
                "duration_s": normalized["duration_s"],
            })
            return

        if self.path == "/v1/batches":
            runner = self._job_runner()
            if runner is None:
                self._json(503, {"error": "render_worker_not_configured"})
                return
            payload = self._body_object()
            if payload is None:
                return
            if set(payload) != {"manifests", "edit_revision"}:
                self._json(400, {"error": "manifests_and_edit_revision_required"})
                return
            if (not isinstance(payload["manifests"], list)
                    or not isinstance(payload["edit_revision"], str)):
                self._json(400, {"error": "invalid_batch_submission"})
                return
            from .batch import (BatchContractError, begin_batch_admission,
                                mark_batch_admission_pending)
            try:
                admission = begin_batch_admission(
                    runner, payload["manifests"], run_at=_admission_now(),
                    edit_revision=payload["edit_revision"],
                )
            except (ValueError, BatchContractError) as exc:
                self._json(422, {"error": "batch_admission_rejected", "detail": str(exc)[:300]})
                return
            if admission.eligible and admission.status == "PARTIAL":
                mark_batch_admission_pending(runner, admission.batch_id)
                admission = type(admission)(
                    admission.batch_id, admission.content_id, admission.offer_id,
                    admission.original_run_date_ist, admission.target_date,
                    admission.eligible, admission.reason, (), "PENDING",
                )
            self._json(200 if not admission.eligible else 202, {
                "batch_id": admission.batch_id,
                "content_id": admission.content_id,
                "offer_id": admission.offer_id,
                "original_run_date_ist": admission.original_run_date_ist,
                "target_date": admission.target_date,
                "eligible": admission.eligible,
                "reason": admission.reason,
                "jobs": [{"job_id": job["job_id"], "state": job["state"]}
                         for job in admission.jobs],
                "status": admission.status,
            })
            if admission.eligible:
                _queue_batch_admission(self.server, runner, admission.batch_id)
            return

        resume_match = BATCH_RESUME_PATH.fullmatch(self.path)
        if resume_match:
            runner = self._job_runner()
            if runner is None:
                self._json(503, {"error": "render_worker_not_configured"})
                return
            from .batch import (BatchContractError, get_batch,
                                mark_batch_admission_pending)
            batch_id = resume_match.group(1)
            try:
                admission = get_batch(runner, batch_id, refresh_children=False)
            except KeyError:
                self._json(404, {"error": "batch_not_found"})
                return
            except BatchContractError as exc:
                self._json(409, {"error": "batch_resume_rejected", "detail": str(exc)[:300]})
                return
            if not admission["eligible"]:
                self._json(200, {"batch_id": batch_id, "status": admission["status"]})
                return
            mark_batch_admission_pending(runner, batch_id)
            admission["status"] = "PENDING"
            self._json(202, {"batch_id": batch_id, "status": admission["status"]})
            _queue_batch_admission(self.server, runner, batch_id)
            return

        if (RUN_PATH.fullmatch(self.path) is None
                and RETRY_PATH.fullmatch(self.path) is None):
            self._json(404, {"error": "not_found"})
            return
        runner = self._job_runner()
        if runner is None:
            self._json(503, {"error": "render_worker_not_configured"})
            return

        run_match = RUN_PATH.fullmatch(self.path)
        if run_match:
            job_id = run_match.group(1)
            if not self._job_is_admitted(runner, job_id):
                self._json(409, {"error": "job_not_bound_to_ready_batch"})
                return
            current = self._job_status(job_id)
            if current is None:
                return
            if current["state"] == "SUCCEEDED":
                self._json(200, current)
                return
            if current["state"] != "PENDING":
                self._json(409, {"error": "job_requires_reconciliation",
                                 "state": current["state"]})
                return
            active = getattr(self.server, "active_job_ids", None)
            if active is None:
                active = set()
                self.server.active_job_ids = active
            lock = getattr(self.server, "active_job_lock", None)
            if lock is None:
                lock = threading.Lock()
                self.server.active_job_lock = lock
            with lock:
                if active and job_id not in active:
                    self._json(409, {"error": "worker_busy",
                                     "detail": "run one style job at a time"})
                    return
                if job_id not in active:
                    active.add(job_id)
                    thread = threading.Thread(target=self._run_job_background,
                                              args=(runner, job_id, active, lock),
                                              daemon=True, name=f"edit-room-{job_id[-8:]}")
                    try:
                        thread.start()
                    except RuntimeError:
                        active.discard(job_id)
                        self._json(503, {"error": "job_worker_unavailable"})
                        return
            self._json(202, {"job_id": job_id, "state": "RUNNING",
                             "status_path": f"/v1/jobs/{job_id}"})
            return

        retry_match = RETRY_PATH.fullmatch(self.path)
        if retry_match:
            job_id, stage_name = retry_match.groups()
            if not self._job_is_admitted(runner, job_id):
                self._json(409, {"error": "job_not_bound_to_ready_batch"})
                return
            try:
                runner.retry_failed_stage(job_id, stage_name)
            except KeyError:
                self._json(404, {"error": "job_not_found"})
                return
            except Exception as exc:
                from .jobs import StageBlocked
                if isinstance(exc, StageBlocked):
                    self._json(409, {"error": "stage_retry_blocked", "detail": str(exc)[:300]})
                else:
                    self._json(422, {"error": "stage_retry_rejected"})
                return
            status = self._job_status(job_id)
            if status is not None:
                self._json(200, status)
            return

        self._json(404, {"error": "not_found"})

    def _upload_asset(self, runner: Any, content_id: str, filename: str) -> None:
        if ".." in content_id or ".." in filename:
            self._json(400, {"error": "invalid_asset_name"})
            return
        limits = _asset_ingest_limits()
        if limits is None:
            self._json(503, {"error": "asset_ingest_not_configured"})
            return
        max_file, max_store = limits
        if self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower() != "application/octet-stream":
            self._json(415, {"error": "application_octet_stream_required"})
            return
        expected_digest = self.headers.get("X-Content-SHA256", "")
        if re.fullmatch(r"[0-9a-f]{64}", expected_digest) is None:
            self._json(400, {"error": "valid_sha256_header_required"})
            return
        try:
            length = int(self.headers.get("Content-Length", "-1"))
        except ValueError:
            length = -1
        if length <= 0 or length > max_file:
            self._json(413, {"error": "asset_size_out_of_bounds"})
            return

        try:
            root = Path(runner.asset_root).resolve(strict=True)
            target_dir = root / content_id
            target_dir.mkdir(mode=0o750, parents=True, exist_ok=True)
            resolved_dir = target_dir.resolve(strict=True)
            if not resolved_dir.is_relative_to(root) or resolved_dir.is_symlink():
                raise OSError("asset path escaped the configured root")
            target = resolved_dir / filename
            if target.is_symlink():
                self._json(409, {"error": "asset_target_is_symlink"})
                return

            with ASSET_LOCK:
                current_bytes = 0
                for base, dirs, files in os.walk(root, followlinks=False):
                    base_path = Path(base)
                    if any((base_path / directory).is_symlink() for directory in dirs):
                        self._json(409, {"error": "asset_store_contains_symlink"})
                        return
                    for entry in files:
                        path = base_path / entry
                        info = path.lstat()
                        if path.is_symlink() or not path.is_file():
                            self._json(409, {"error": "asset_store_contains_nonregular_file"})
                            return
                        current_bytes += info.st_size

                if target.exists():
                    if target.is_file() and self._sha256_path(target) == expected_digest:
                        self._json(200, {"stored": True, "reused": True,
                                         "path": f"{content_id}/{filename}",
                                         "sha256": expected_digest, "size_bytes": length})
                    else:
                        self._json(409, {"error": "asset_exists_with_different_bytes"})
                    return
                if current_bytes + length > max_store:
                    self._json(413, {"error": "asset_store_capacity_exceeded"})
                    return

                temp_name = ""
                try:
                    with tempfile.NamedTemporaryFile(mode="wb", dir=resolved_dir,
                                                     prefix=".upload-", delete=False) as stream:
                        temp_name = stream.name
                        digest = hashlib.sha256()
                        remaining = length
                        while remaining:
                            chunk = self.rfile.read(min(1024 * 1024, remaining))
                            if not chunk:
                                raise OSError("request body ended before Content-Length")
                            stream.write(chunk)
                            digest.update(chunk)
                            remaining -= len(chunk)
                    if not hmac.compare_digest(digest.hexdigest(), expected_digest):
                        self._json(422, {"error": "asset_sha256_mismatch"})
                        return
                    os.chmod(temp_name, 0o440)
                    os.link(temp_name, target, follow_symlinks=False)
                    self._json(201, {"stored": True, "reused": False,
                                     "path": f"{content_id}/{filename}",
                                     "sha256": expected_digest, "size_bytes": length})
                except FileExistsError:
                    if not target.is_symlink() and target.is_file() and self._sha256_path(target) == expected_digest:
                        self._json(200, {"stored": True, "reused": True,
                                         "path": f"{content_id}/{filename}",
                                         "sha256": expected_digest, "size_bytes": length})
                    else:
                        self._json(409, {"error": "asset_exists_with_different_bytes"})
                finally:
                    if temp_name:
                        try:
                            os.unlink(temp_name)
                        except FileNotFoundError:
                            pass
        except (OSError, ValueError) as exc:
            # Filesystem paths/details are intentionally omitted from responses.
            self._json(503, {"error": "asset_storage_unavailable",
                             "detail": type(exc).__name__})

    @staticmethod
    def _sha256_path(path: Path) -> str:
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(chunk)
        return digest.hexdigest()

    def _send_artifact(self, runner: Any, receipt: dict[str, Any]) -> None:
        if receipt.get("preflight_validation_version") != JOB_PREFLIGHT_VALIDATION_VERSION:
            self._json(409, {"error": "current_v3_preflight_not_proven"})
            return
        if receipt.get("state") != "SUCCEEDED":
            self._json(409, {"error": "render_not_accepted", "state": receipt.get("state")})
            return
        final = next((stage for stage in receipt.get("stages", [])
                      if stage.get("stage_name") == "render_05"), None)
        if not final or final.get("status") != "SUCCEEDED":
            self._json(409, {"error": "final_stage_not_accepted"})
            return
        digest = final.get("output_sha256")
        size = final.get("output_size_bytes")
        if (not isinstance(digest, str) or re.fullmatch(r"[0-9a-f]{64}", digest) is None
                or not isinstance(size, int) or size <= 0):
            self._json(409, {"error": "final_artifact_receipt_invalid"})
            return
        headers_sent = False
        try:
            output_root = Path(runner.output_root).resolve(strict=True)
            candidate = Path(final.get("output_path", ""))
            if candidate.is_symlink():
                raise OSError("artifact is a symlink")
            resolved = candidate.resolve(strict=True)
            if not resolved.is_relative_to(output_root):
                raise OSError("artifact escaped the configured output root")
            fd = os.open(resolved, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size != size:
                    raise OSError("artifact receipt size/type mismatch")
                hasher = hashlib.sha256()
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    self._set_read_deadline_timeout()
                    hasher.update(block)
                if not hmac.compare_digest(hasher.hexdigest(), digest):
                    raise OSError("artifact digest changed")
                stream.seek(0)
                filename = urllib.parse.quote(resolved.name, safe="._-")
                self._set_read_deadline_timeout()
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(size))
                self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{filename}")
                self.send_header("X-Content-SHA256", digest)
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                headers_sent = True
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    try:
                        self._set_read_deadline_timeout()
                    except RequestDeadlineExceeded:
                        self.close_connection = True
                        return
                    self.wfile.write(block)
        except (OSError, ValueError) as exc:
            if not headers_sent:
                self._json(409, {"error": "artifact_integrity_check_failed",
                                 "detail": type(exc).__name__})

    @staticmethod
    def _run_job_background(runner: Any, job_id: str, active: set[str], lock: threading.Lock) -> None:
        try:
            runner.run(job_id)
        except Exception as exc:
            # The durable receipt contains the reconciliation state; log type only.
            print(f"render job ended: {type(exc).__name__}", flush=True)
        finally:
            with lock:
                active.discard(job_id)


class BoundedThreadingHTTPServer(ThreadingHTTPServer):
    """Bound worker threads and idle socket reads for the private worker API."""

    daemon_threads = True
    request_queue_size = 32
    max_handlers = 8
    request_timeout_seconds = 60

    def __init__(self, server_address: tuple[str, int], handler_class: type[BaseHTTPRequestHandler],
                 *, total_request_timeout_seconds: int = MAX_HTTP_REQUEST_SECONDS):
        if (type(total_request_timeout_seconds) is not int
                or not 1 <= total_request_timeout_seconds <= MAX_HTTP_REQUEST_SECONDS):
            raise ValueError("total request timeout must be 1 to 120 seconds")
        self.total_request_timeout_seconds = total_request_timeout_seconds
        self._request_slots = threading.BoundedSemaphore(self.max_handlers)
        self._batch_admission_lock = threading.Lock()
        self._batch_admission_active: set[str] = set()
        super().__init__(server_address, handler_class)

    def get_request(self) -> tuple[socket.socket, Any]:
        request, client_address = super().get_request()
        request.settimeout(self.request_timeout_seconds)
        return request, client_address

    def process_request(self, request: socket.socket, client_address: Any) -> None:
        if not self._request_slots.acquire(blocking=False):
            try:
                request.sendall(b"HTTP/1.1 503 Service Unavailable\r\n"
                                b"Connection: close\r\nContent-Length: 0\r\n\r\n")
            except OSError:
                pass
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, client_address)
        except BaseException:
            self._request_slots.release()
            raise

    def process_request_thread(self, request: socket.socket, client_address: Any) -> None:
        try:
            super().process_request_thread(request, client_address)
        finally:
            self._request_slots.release()

def _configured_runner() -> tuple[Any, int] | None:
    state_path = os.environ.get("EDIT_ROOM_STATE_PATH")
    asset_root = os.environ.get("EDIT_ROOM_ASSET_ROOT")
    output_root = os.environ.get("EDIT_ROOM_OUTPUT_ROOT")
    configured = (state_path, asset_root, output_root)
    if not any(configured):
        return None
    if not all(configured):
        raise SystemExit("configure EDIT_ROOM_STATE_PATH, EDIT_ROOM_ASSET_ROOT, and "
                         "EDIT_ROOM_OUTPUT_ROOT together")
    try:
        stage_timeout = int(os.environ.get(
            "EDIT_ROOM_STAGE_TIMEOUT_SECONDS", str(MAX_FFMPEG_STAGE_SECONDS)))
        max_output_bytes = int(os.environ.get(
            "EDIT_ROOM_MAX_OUTPUT_BYTES", str(MAX_FINAL_OUTPUT_BYTES)))
        max_output_store_bytes = int(os.environ.get("EDIT_ROOM_MAX_OUTPUT_STORE_BYTES",
                                                    str(17_179_869_184)))
        request_timeout = int(os.environ.get(
            "EDIT_ROOM_MAX_REQUEST_SECONDS", str(MAX_HTTP_REQUEST_SECONDS)))
    except ValueError:
        raise SystemExit("render timeout and output-byte caps must be integers") from None
    from .jobs import JobRunner
    os.makedirs(os.path.dirname(os.path.abspath(state_path)), exist_ok=True)
    runner = JobRunner(state_path, asset_root=asset_root, output_root=output_root,
                       stage_timeout_seconds=stage_timeout,
                       max_output_bytes=max_output_bytes,
                       max_output_store_bytes=max_output_store_bytes)
    return runner, request_timeout


def _queue_batch_admission(server: Any, runner: Any, batch_id: str) -> None:
    """Run child receipt creation after the durable batch ID is sent to caller."""
    lock = getattr(server, "_batch_admission_lock", None)
    active = getattr(server, "_batch_admission_active", None)
    if lock is None or active is None:
        return
    with lock:
        # Media probing can decode all 24 source clips. Keep admission work
        # serialized per server; a durable PENDING batch can be resumed again
        # after the active admission releases this slot.
        if batch_id in active or active:
            return
        active.add(batch_id)

    def work() -> None:
        try:
            from .batch import mark_batch_admission_failed, resume_batch
            resume_batch(runner, batch_id)
        except Exception as exc:
            try:
                from .batch import mark_batch_admission_failed
                mark_batch_admission_failed(runner, batch_id, type(exc).__name__)
            except Exception:
                pass
        finally:
            with lock:
                active.discard(batch_id)

    worker = threading.Thread(target=work, name="edit-room-batch-admission", daemon=True)
    try:
        worker.start()
    except RuntimeError:
        with lock:
            active.discard(batch_id)


def main() -> None:
    if len(os.environ.get("EDIT_ROOM_API_TOKEN", "")) < 32:
        raise SystemExit("EDIT_ROOM_API_TOKEN must be configured with at least 32 characters")
    os.makedirs(os.environ.get("XDG_CACHE_HOME", "/tmp/.cache"), exist_ok=True)
    bind = os.environ.get("EDIT_ROOM_BIND", "0.0.0.0")
    port = int(os.environ.get("EDIT_ROOM_PORT", "8780"))
    configured = _configured_runner()
    if configured is None:
        runner, request_timeout = None, int(os.environ.get(
            "EDIT_ROOM_MAX_REQUEST_SECONDS", str(MAX_HTTP_REQUEST_SECONDS)))
    else:
        runner, request_timeout = configured
    server = BoundedThreadingHTTPServer((bind, port), Handler,
                                        total_request_timeout_seconds=request_timeout)
    server.job_runner = runner
    print(f"A3 CCE Edit Room worker listening on {bind}:{port}", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
