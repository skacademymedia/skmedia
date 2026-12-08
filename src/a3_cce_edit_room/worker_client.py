"""Pinned HTTPS client for the A3 Edit Room worker API.

The client has no credential discovery. Deployments provide the qualified
worker URL and bearer token through protected runtime bindings. Artifact bytes
are streamed into one private scratch directory and verified against the
worker's digest/length headers before being returned to the controller.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import tempfile
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Protocol

from .v3_media_limits import (
    MAX_FINAL_OUTPUT_BYTES,
    MAX_HTTP_REQUEST_BODY_BYTES,
    MAX_HTTP_REQUEST_SECONDS,
)


_BATCH_ID = re.compile(r"^erb-[0-9a-f]{32}$")
_JOB_ID = re.compile(r"^er-[0-9a-f]{32}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ASSET_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_MAX_JSON_BYTES = 1024 * 1024
_MAX_ARTIFACT_BYTES = MAX_FINAL_OUTPUT_BYTES
_MAX_UPLOAD_BYTES = MAX_HTTP_REQUEST_BODY_BYTES
_REQUIRED_WORKER_CAPABILITIES = frozenset({
    "status",
    "manifest_validation",
    "four_style_batch_job_submission",
    "job_status",
    "render_execution",
    "verified_artifact_download",
    "bounded_digest_verified_asset_ingest",
})


class WorkerClientError(RuntimeError):
    """Worker transport or response could not be safely accepted."""


class BatchAdmissionInterrupted(WorkerClientError):
    """The worker persisted a batch but did not finish child admission."""

    def __init__(self, batch_id: str) -> None:
        if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
            raise ValueError("batch_id is invalid")
        self.batch_id = batch_id
        super().__init__("worker batch admission was interrupted; reconcile the durable batch ID")


@dataclass(frozen=True, eq=False)
class AssetUploadReceipt(Mapping[str, Any]):
    content_id: str
    filename: str
    sha256: str
    size_bytes: int
    reused: bool

    def __getitem__(self, key: str) -> Any:
        values = {
            "stored": True,
            "reused": self.reused,
            "path": f"{self.content_id}/{self.filename}",
            "sha256": self.sha256,
            "size_bytes": self.size_bytes,
        }
        return values[key]

    def __iter__(self):
        return iter(("stored", "reused", "path", "sha256", "size_bytes"))

    def __len__(self) -> int:
        return 5

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Mapping) and dict(self.items()) == dict(other.items())


@dataclass(frozen=True, eq=False)
class BatchSubmissionReceipt(Mapping[str, Any]):
    batch_id: str
    content_id: str
    offer_id: str
    original_run_date_ist: str
    target_date: str
    eligible: bool
    reason: str
    jobs: tuple[Mapping[str, str], ...]
    status: str = "READY"

    def __getitem__(self, key: str) -> Any:
        values = {
            "batch_id": self.batch_id,
            "content_id": self.content_id,
            "offer_id": self.offer_id,
            "original_run_date_ist": self.original_run_date_ist,
            "target_date": self.target_date,
            "eligible": self.eligible,
            "reason": self.reason,
            "jobs": [dict(job) for job in self.jobs],
            "status": self.status,
        }
        return values[key]

    def __iter__(self):
        return iter(("batch_id", "content_id", "offer_id", "original_run_date_ist",
                     "target_date", "eligible", "reason", "jobs", "status"))

    def __len__(self) -> int:
        return 9

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Mapping) and dict(self.items()) == dict(other.items())


class WorkerHTTPResponse(Protocol):
    status: int
    headers: Mapping[str, str]

    def read(self, amount: int = -1) -> bytes: ...

    def close(self) -> None: ...


class WorkerTransport(Protocol):
    def open(self, method: str, url: str, headers: Mapping[str, str],
             body: bytes | None, timeout: float) -> WorkerHTTPResponse: ...


class _UrllibResponse:
    def __init__(self, response: Any) -> None:
        self._response = response
        self.status = int(getattr(response, "status", getattr(response, "code", 0)))
        self.headers = response.headers

    def read(self, amount: int = -1) -> bytes:
        return self._response.read(amount)

    def close(self) -> None:
        self._response.close()


class UrllibWorkerTransport:
    """TLS-verifying transport with redirects disabled."""

    def open(self, method: str, url: str, headers: Mapping[str, str],
             body: bytes | None, timeout: float) -> WorkerHTTPResponse:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443)
                or parsed.username or parsed.password or parsed.query or parsed.fragment):
            raise WorkerClientError("worker API URL is outside the pinned HTTPS origin")
        if method not in {"GET", "POST"}:
            raise WorkerClientError("unsupported worker HTTP method")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                                 hdrs: Any, newurl: str) -> None:
                return None

        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        opener = urllib.request.build_opener(NoRedirect())
        try:
            return _UrllibResponse(opener.open(request, timeout=timeout))
        except urllib.error.HTTPError as exc:
            return _UrllibResponse(exc)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise WorkerClientError(f"worker transport failed ({type(exc).__name__})") from None


class HttpWorkerAPIClient:
    """Concrete client for the admitted-batch and child-job API routes."""

    def __init__(self, base_url: str, bearer_token: str, scratch_dir: str | Path, *,
                 expected_hostname: str,
                 transport: WorkerTransport | None = None,
                 timeout_seconds: float = MAX_HTTP_REQUEST_SECONDS,
                 max_artifact_bytes: int = _MAX_ARTIFACT_BYTES,
                 max_upload_bytes: int = _MAX_UPLOAD_BYTES) -> None:
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.port not in (None, 443)
                or parsed.username or parsed.password or parsed.path not in ("", "/")
                or parsed.query or parsed.fragment):
            raise ValueError("worker base_url must be a bare HTTPS origin on port 443")
        if (not isinstance(expected_hostname, str) or not expected_hostname.strip()
                or parsed.hostname.lower() != expected_hostname.lower()):
            raise ValueError("worker origin does not match the separately qualified hostname")
        if not isinstance(bearer_token, str) or len(bearer_token) < 32:
            raise ValueError("worker bearer token must be at least 32 characters")
        if (bearer_token != bearer_token.strip()
                or bearer_token.lower().startswith("bearer ")
                or any(ord(character) <= 0x20 or ord(character) == 0x7F
                       for character in bearer_token)):
            raise ValueError("worker bearer token must be raw and contain no whitespace or Bearer prefix")
        if not 0 < timeout_seconds <= 120:
            raise ValueError("timeout_seconds must be between 0 and 120")
        if not 0 < max_artifact_bytes <= _MAX_ARTIFACT_BYTES:
            raise ValueError("max_artifact_bytes exceeds the configured hard bound")
        if (not isinstance(max_upload_bytes, int) or isinstance(max_upload_bytes, bool)
                or not 0 < max_upload_bytes <= _MAX_UPLOAD_BYTES):
            raise ValueError("max_upload_bytes exceeds the 128 MiB request-body limit")
        root = Path(scratch_dir)
        if root.is_symlink() or not root.is_dir():
            raise ValueError("scratch_dir must be an existing non-symlink directory")
        root = root.resolve(strict=True)
        os.chmod(root, 0o700)
        if stat.S_IMODE(root.stat().st_mode) & 0o077:
            raise ValueError("scratch_dir must be private")
        self._origin = f"https://{parsed.netloc}"
        self._token = bearer_token
        self._scratch = root
        self._transport = transport or UrllibWorkerTransport()
        self._timeout = timeout_seconds
        self._max_artifact_bytes = max_artifact_bytes
        self._max_upload_bytes = max_upload_bytes

    def get_status(self) -> Mapping[str, Any]:
        """Fetch and validate the protected worker API contract before use."""
        payload = self._json("GET", "/v1/status", expected=(200,))
        if payload.get("service") != "a3-cce-edit-room":
            raise WorkerClientError("worker status response identifies an unexpected service")
        capabilities = payload.get("capabilities")
        if (not isinstance(capabilities, list)
                or any(not isinstance(item, str) for item in capabilities)
                or not _REQUIRED_WORKER_CAPABILITIES <= set(capabilities)):
            raise WorkerClientError("worker status response lacks required CCE client capabilities")
        return payload

    def upload_asset(
        self, content_id: str, filename: str, local_file: str | Path, *,
        expected_sha256: str | None = None, asset_root: str | Path | None = None,
    ) -> AssetUploadReceipt:
        """Upload one immutable asset to the worker's bounded flat asset route.

        The body is read into memory only after enforcing the configured hard
        limit (at most 128 MiB), and the digest is computed over the exact body
        sent. The receipt must match the content ID, filename, digest, and size.
        """
        if not isinstance(content_id, str) or not _ASSET_PART.fullmatch(content_id) or ".." in content_id:
            raise ValueError("content_id is not a safe worker asset path component")
        if not isinstance(filename, str) or not _ASSET_PART.fullmatch(filename) or ".." in filename:
            raise ValueError("filename is not a safe worker asset path component")
        if expected_sha256 is not None and (
                not isinstance(expected_sha256, str) or not _SHA256.fullmatch(expected_sha256)):
            raise ValueError("expected_sha256 must be lowercase SHA-256 hex")

        supplied_path = Path(local_file)
        if asset_root is not None:
            root_input = Path(asset_root)
            if root_input.is_symlink() or not root_input.is_dir():
                raise WorkerClientError("worker asset root must be an existing non-symlink directory")
            try:
                root_absolute = Path(os.path.abspath(root_input))
                root = root_input.resolve(strict=True)
                root_info = root.lstat()
            except OSError as exc:
                raise WorkerClientError(f"worker asset root could not be verified ({type(exc).__name__})") from None
            if (root_absolute != root or not stat.S_ISDIR(root_info.st_mode)
                    or root_info.st_uid != os.getuid() or stat.S_IMODE(root_info.st_mode) != 0o700):
                raise WorkerClientError("worker asset root must be UID-owned with mode 0700 and no symlink components")
            if not supplied_path.is_absolute():
                supplied_path = root / supplied_path
            if ".." in supplied_path.parts:
                raise WorkerClientError("worker asset source path must not contain traversal")
            path = Path(os.path.abspath(supplied_path))
            if not path.is_relative_to(root) or path == root:
                raise WorkerClientError("worker asset source must be below the configured asset root")
            relative_parts = path.relative_to(root).parts
            current = root
            try:
                for index, part in enumerate(relative_parts):
                    current = current / part
                    item_info = current.lstat()
                    if stat.S_ISLNK(item_info.st_mode):
                        raise WorkerClientError("worker asset source path contains a symlink")
                    if index < len(relative_parts) - 1 and not stat.S_ISDIR(item_info.st_mode):
                        raise WorkerClientError("worker asset source parent is not a directory")
                resolved = path.resolve(strict=True)
            except WorkerClientError:
                raise
            except OSError as exc:
                raise WorkerClientError(f"worker asset source could not be verified ({type(exc).__name__})") from None
            if not resolved.is_relative_to(root) or resolved != path:
                raise WorkerClientError("worker asset source resolves outside the configured asset root")
        else:
            path = supplied_path
        try:
            descriptor = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError as exc:
            raise WorkerClientError(f"worker asset source could not be opened ({type(exc).__name__})") from None
        try:
            info = os.fstat(descriptor)
            if not stat.S_ISREG(info.st_mode):
                raise WorkerClientError("worker asset source must be a regular file")
            if info.st_size <= 0 or info.st_size > self._max_upload_bytes:
                raise WorkerClientError("worker asset size is outside the configured upload limit")
            body_parts: list[bytes] = []
            remaining = self._max_upload_bytes + 1
            with os.fdopen(descriptor, "rb", closefd=False) as stream:
                while remaining:
                    block = stream.read(min(1024 * 1024, remaining))
                    if not block:
                        break
                    body_parts.append(block)
                    remaining -= len(block)
            body = b"".join(body_parts)
        finally:
            os.close(descriptor)
        if not body or len(body) > self._max_upload_bytes or len(body) != info.st_size:
            raise WorkerClientError("worker asset changed or exceeded the configured upload limit")
        digest = hashlib.sha256(body).hexdigest()
        if expected_sha256 is not None and not hmac.compare_digest(digest, expected_sha256):
            raise WorkerClientError("worker asset bytes differ from the expected SHA-256")

        path_component = f"/v1/assets/{content_id}/{filename}"
        status, payload = self._json_with_status(
            "POST", path_component, body=body, expected=(200, 201),
            headers={
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(body)),
                "X-Content-SHA256": digest,
            },
        )
        expected_path = f"{content_id}/{filename}"
        if (set(payload) != {"stored", "reused", "path", "sha256", "size_bytes"}
                or payload.get("stored") is not True
                or type(payload.get("reused")) is not bool
                or payload.get("path") != expected_path
                or payload.get("sha256") != digest
                or type(payload.get("size_bytes")) is not int
                or payload.get("size_bytes") != len(body)
                or (status == 200) != payload.get("reused")
                or (status == 201) == payload.get("reused")):
            raise WorkerClientError("worker asset receipt does not match the uploaded bytes")
        return AssetUploadReceipt(content_id, filename, digest, len(body), payload["reused"])

    def submit_batch(
        self, manifests: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...],
        edit_revision: str,
    ) -> BatchSubmissionReceipt:
        """Submit the exact four manifests through POST /v1/batches."""
        if (not isinstance(manifests, (list, tuple)) or len(manifests) != 4
                or any(not isinstance(item, Mapping) for item in manifests)):
            raise ValueError("manifests must contain exactly four mapping objects")
        if not isinstance(edit_revision, str) or not edit_revision.strip():
            raise ValueError("edit_revision is required")
        try:
            body = json.dumps(
                {"manifests": list(manifests), "edit_revision": edit_revision},
                ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
            ).encode("utf-8")
        except (TypeError, ValueError):
            raise ValueError("batch submission is not valid finite JSON") from None
        if len(body) > _MAX_JSON_BYTES:
            raise ValueError("batch submission exceeds the worker's 1 MiB JSON body limit")

        status, payload = self._json_with_status(
            "POST", "/v1/batches", body=body, expected=(200, 202)
        )
        required = {
            "batch_id", "content_id", "offer_id", "original_run_date_ist",
            "target_date", "eligible", "reason", "jobs", "status",
        }
        if set(payload) != required:
            raise WorkerClientError("worker batch submission response has an invalid field set")
        if (not isinstance(payload["batch_id"], str) or not _BATCH_ID.fullmatch(payload["batch_id"])
                or not isinstance(payload["content_id"], str) or not _ASSET_PART.fullmatch(payload["content_id"])
                or not isinstance(payload["offer_id"], str) or not payload["offer_id"].strip()
                or not _canonical_date(payload["original_run_date_ist"])
                or not _canonical_date(payload["target_date"])
                or type(payload["eligible"]) is not bool
                or not isinstance(payload["reason"], str) or not payload["reason"].strip()
                or not isinstance(payload["jobs"], list)
                or not isinstance(payload["status"], str)
                or payload["status"] not in {"PENDING", "PARTIAL", "READY", "SKIPPED"}):
            raise WorkerClientError("worker batch submission response has invalid values")
        expected_status = 202 if payload["eligible"] else 200
        if status != expected_status:
            raise WorkerClientError("worker batch admission status conflicts with its eligibility receipt")
        jobs: list[Mapping[str, str]] = []
        seen: set[str] = set()
        for item in payload["jobs"]:
            if (not isinstance(item, Mapping) or set(item) != {"job_id", "state"}
                    or not isinstance(item["job_id"], str) or not _JOB_ID.fullmatch(item["job_id"])
                    or not isinstance(item["state"], str) or not item["state"]
                    or item["job_id"] in seen):
                raise WorkerClientError("worker batch submission response has an invalid child job")
            seen.add(item["job_id"])
            jobs.append(dict(item))
        valid_jobs = (
            payload["status"] == "READY" and payload["eligible"] and len(jobs) == 4
            or payload["status"] == "PENDING" and payload["eligible"] and not jobs
            or payload["status"] == "PARTIAL" and payload["eligible"] and len(jobs) <= 4
            or payload["status"] == "SKIPPED" and not payload["eligible"] and not jobs
        )
        if not valid_jobs:
            raise WorkerClientError("worker batch submission response has an invalid child job count")
        return BatchSubmissionReceipt(
            batch_id=payload["batch_id"], content_id=payload["content_id"],
            offer_id=payload["offer_id"],
            original_run_date_ist=payload["original_run_date_ist"],
            target_date=payload["target_date"], eligible=payload["eligible"],
            reason=payload["reason"], jobs=tuple(jobs), status=payload["status"],
        )

    def get_batch(self, batch_id: str):
        if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
            raise ValueError("invalid batch_id")
        payload = self._json("GET", f"/v1/batches/{batch_id}", expected=(200,))
        from .controller import AdmittedBatch

        original_date = payload.get("original_run_date", payload.get("original_run_date_ist"))
        try:
            return AdmittedBatch(
                batch_id=payload["batch_id"], content_id=payload["content_id"],
                offer_id=payload["offer_id"], original_run_date_ist=original_date,
                target_date=payload["target_date"], edit_revision=payload["edit_revision"],
                eligible=payload["eligible"], manifest_sha256=payload["manifest_sha256"],
                jobs=payload["jobs"], status=payload["status"],
            )
        except (KeyError, TypeError):
            raise WorkerClientError("worker batch response is missing required fields") from None

    def resume_batch(self, batch_id: str) -> None:
        if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
            raise ValueError("invalid batch_id")
        self._json("POST", f"/v1/batches/{batch_id}/resume", body=b"{}", expected=(200, 202))

    def get_job(self, job_id: str) -> Mapping[str, Any]:
        self._check_job(job_id)
        return self._json("GET", f"/v1/jobs/{job_id}", expected=(200,))

    def run_job(self, job_id: str) -> Mapping[str, Any]:
        self._check_job(job_id)
        return self._json("POST", f"/v1/jobs/{job_id}/run", body=b"{}", expected=(200, 202))

    def download_artifact(self, job_id: str):
        self._check_job(job_id)
        response = self._open("GET", f"/v1/jobs/{job_id}/artifact")
        try:
            if response.status != 200:
                raise WorkerClientError(f"worker artifact request returned HTTP {response.status}")
            headers = {str(k).lower(): str(v) for k, v in response.headers.items()}
            digest = headers.get("x-content-sha256", "")
            if not _SHA256.fullmatch(digest):
                raise WorkerClientError("worker artifact digest header is invalid")
            if headers.get("content-type", "").split(";", 1)[0].strip().lower() != "video/mp4":
                raise WorkerClientError("worker artifact content type is not video/mp4")
            try:
                expected_size = int(headers.get("content-length", "-1"))
            except ValueError:
                expected_size = -1
            if expected_size <= 0 or expected_size > self._max_artifact_bytes:
                raise WorkerClientError("worker artifact size is outside the configured limit")
            destination = self._scratch / f"{job_id}.mp4"
            if destination.is_symlink():
                raise WorkerClientError("artifact destination is a symlink")
            if destination.exists():
                self._verify_existing_artifact(destination, digest, expected_size)
                return self._artifact_result(destination, digest, expected_size)

            descriptor, temporary = tempfile.mkstemp(prefix=f".{job_id}.", suffix=".part",
                                                       dir=self._scratch)
            total = 0
            hasher = hashlib.sha256()
            try:
                with os.fdopen(descriptor, "wb") as output:
                    os.fchmod(output.fileno(), 0o600)
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        total += len(chunk)
                        if total > self._max_artifact_bytes or total > expected_size:
                            raise WorkerClientError("worker artifact exceeded its declared byte limit")
                        output.write(chunk)
                        hasher.update(chunk)
                    output.flush()
                    os.fsync(output.fileno())
                if total != expected_size or not hmac.compare_digest(hasher.hexdigest(), digest):
                    raise WorkerClientError("downloaded worker artifact failed byte verification")
                try:
                    os.link(temporary, destination, follow_symlinks=False)
                except FileExistsError:
                    self._verify_existing_artifact(destination, digest, expected_size)
                directory_fd = os.open(self._scratch, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
                try:
                    os.fsync(directory_fd)
                finally:
                    os.close(directory_fd)
            finally:
                try:
                    os.unlink(temporary)
                except FileNotFoundError:
                    pass
            return self._artifact_result(destination, digest, expected_size)
        finally:
            response.close()

    def _json(self, method: str, path: str, *, body: bytes | None = None,
              expected: tuple[int, ...],
              headers: Mapping[str, str] | None = None) -> Mapping[str, Any]:
        return self._json_with_status(method, path, body=body, expected=expected,
                                      headers=headers)[1]

    def _json_with_status(
        self, method: str, path: str, *, body: bytes | None = None,
        expected: tuple[int, ...], headers: Mapping[str, str] | None = None,
    ) -> tuple[int, Mapping[str, Any]]:
        response = self._open(method, path, body=body, headers=headers)
        try:
            data = response.read(_MAX_JSON_BYTES + 1)
            if len(data) > _MAX_JSON_BYTES:
                raise WorkerClientError("worker JSON response exceeded its configured size limit")
            try:
                payload = json.loads(data)
            except (UnicodeDecodeError, json.JSONDecodeError):
                raise WorkerClientError("worker API returned invalid JSON") from None
            if not isinstance(payload, dict):
                raise WorkerClientError("worker API returned a non-object response")
            if response.status not in expected:
                if (path == "/v1/batches" and response.status == 503
                        and payload.get("error") == "batch_admission_incomplete"
                        and isinstance(payload.get("batch_id"), str)
                        and _BATCH_ID.fullmatch(payload["batch_id"])):
                    raise BatchAdmissionInterrupted(payload["batch_id"])
                raise WorkerClientError(f"worker API returned HTTP {response.status}")
            return response.status, payload
        finally:
            response.close()

    def _open(self, method: str, path: str, *, body: bytes | None = None,
              headers: Mapping[str, str] | None = None) -> WorkerHTTPResponse:
        if not isinstance(path, str) or not path.startswith("/v1/") or "?" in path or "#" in path:
            raise ValueError("worker API path must be a fixed versioned route")
        if headers and any(str(name).lower() == "authorization" for name in headers):
            raise ValueError("Authorization is managed by the pinned worker client")
        request_headers = {"Authorization": f"Bearer {self._token}",
                           "Accept": "application/json", "Content-Type": "application/json"}
        if headers:
            request_headers.update(headers)
        return self._transport.open(
            method, self._origin + path, request_headers,
            body, self._timeout,
        )

    @staticmethod
    def _check_job(job_id: str) -> None:
        if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
            raise ValueError("invalid job_id")

    @staticmethod
    def _verify_existing_artifact(path: Path, digest: str, size: int) -> None:
        if path.is_symlink() or not path.is_file() or path.stat().st_size != size:
            raise WorkerClientError("existing scratch artifact conflicts with the worker receipt")
        hasher = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                hasher.update(block)
        if not hmac.compare_digest(hasher.hexdigest(), digest):
            raise WorkerClientError("existing scratch artifact digest conflicts with the worker receipt")

    @staticmethod
    def _artifact_result(path: Path, digest: str, size: int):
        from .controller import ArtifactDownload
        return ArtifactDownload(path, digest, size)


def _canonical_date(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        return date.fromisoformat(value).isoformat() == value
    except ValueError:
        return False
