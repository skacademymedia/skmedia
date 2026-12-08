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
from pathlib import Path
from typing import Any, Mapping, Protocol


_BATCH_ID = re.compile(r"^erb-[0-9a-f]{32}$")
_JOB_ID = re.compile(r"^er-[0-9a-f]{32}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ASSET_COMPONENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_MAX_JSON_BYTES = 1024 * 1024
_MAX_UPLOAD_BYTES = 128 * 1024 * 1024
_MAX_ARTIFACT_BYTES = 2 * 1024 * 1024 * 1024


class WorkerClientError(RuntimeError):
    """Worker transport or response could not be safely accepted."""


class BatchAdmissionInterrupted(WorkerClientError):
    """The worker durably recorded admission and supplied a resume identifier."""

    def __init__(self, batch_id: str) -> None:
        if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
            raise ValueError("batch_id is invalid")
        self.batch_id = batch_id
        super().__init__(f"worker batch admission is incomplete; resume batch_id {batch_id}")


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
                 timeout_seconds: float = 30.0,
                 max_upload_bytes: int = _MAX_UPLOAD_BYTES,
                 max_artifact_bytes: int = _MAX_ARTIFACT_BYTES) -> None:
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
        if not 0 < timeout_seconds <= 120:
            raise ValueError("timeout_seconds must be between 0 and 120")
        if type(max_upload_bytes) is not int or not 0 < max_upload_bytes <= _MAX_UPLOAD_BYTES:
            raise ValueError("max_upload_bytes exceeds the public hard upload bound")
        if not 0 < max_artifact_bytes <= _MAX_ARTIFACT_BYTES:
            raise ValueError("max_artifact_bytes exceeds the configured hard bound")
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
        self._max_upload_bytes = max_upload_bytes
        self._max_artifact_bytes = max_artifact_bytes

    def get_status(self) -> Mapping[str, Any]:
        """Fetch the protected worker capability/status response."""
        return self._json("GET", "/v1/status", expected=(200,))

    def upload_asset(self, content_id: str, filename: str, file_path: str | Path) -> Mapping[str, Any]:
        """Upload one bounded asset and accept only a matching idempotent receipt."""
        content_id = self._asset_component(content_id, "content_id")
        filename = self._asset_component(filename, "filename")
        source = Path(file_path)
        if source.is_symlink():
            raise ValueError("asset source must not be a symlink")
        try:
            descriptor = os.open(source, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        except OSError as exc:
            raise WorkerClientError(f"asset source could not be opened ({type(exc).__name__})") from None
        try:
            with os.fdopen(descriptor, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_size <= 0 or info.st_size > self._max_upload_bytes:
                    raise WorkerClientError("asset source size or type is outside the configured upload limit")
                chunks: list[bytes] = []
                digest = hashlib.sha256()
                total = 0
                while True:
                    chunk = stream.read(min(1024 * 1024, self._max_upload_bytes + 1 - total))
                    if not chunk:
                        break
                    total += len(chunk)
                    if total > self._max_upload_bytes:
                        raise WorkerClientError("asset source exceeded the configured upload limit")
                    digest.update(chunk)
                    chunks.append(chunk)
                if total != info.st_size:
                    raise WorkerClientError("asset source changed while it was being read")
                body = b"".join(chunks)
        except OSError as exc:
            raise WorkerClientError(f"asset source read failed ({type(exc).__name__})") from None

        sha256 = digest.hexdigest()
        expected_path = f"{content_id}/{filename}"
        response = self._open(
            "POST", f"/v1/assets/{content_id}/{filename}", body=body,
            content_type="application/octet-stream",
            extra_headers={"Content-Length": str(total), "X-Content-SHA256": sha256},
        )
        try:
            payload = self._decode_object(response)
            if response.status not in (200, 201):
                raise WorkerClientError(f"worker asset upload returned HTTP {response.status}")
            if (payload.get("stored") is not True or type(payload.get("reused")) is not bool
                    or payload.get("path") != expected_path or payload.get("sha256") != sha256
                    or type(payload.get("size_bytes")) is not int or payload.get("size_bytes") != total):
                raise WorkerClientError("worker asset receipt does not match the uploaded bytes")
            return payload
        finally:
            response.close()

    def submit_batch(self, manifests: list[Mapping[str, Any]], edit_revision: str) -> Mapping[str, Any]:
        """Submit four manifests and preserve a durable ID from interrupted admission."""
        if (not isinstance(manifests, list) or len(manifests) != 4
                or any(not isinstance(manifest, Mapping) for manifest in manifests)):
            raise ValueError("batch submission requires exactly four manifest objects")
        if not isinstance(edit_revision, str) or not edit_revision or len(edit_revision) > 256:
            raise ValueError("edit_revision must be a non-empty string of at most 256 characters")
        try:
            body = json.dumps(
                {"manifests": manifests, "edit_revision": edit_revision},
                ensure_ascii=False, sort_keys=True, separators=(",", ":"),
            ).encode("utf-8")
        except (TypeError, ValueError, UnicodeEncodeError):
            raise ValueError("batch submission is not JSON serializable") from None
        if len(body) > _MAX_JSON_BYTES:
            raise ValueError("batch submission exceeds the worker JSON request limit")

        response = self._open("POST", "/v1/batches", body=body)
        try:
            payload = self._decode_object(response)
            if response.status == 503 and payload.get("error") == "batch_admission_incomplete":
                batch_id = payload.get("batch_id")
                if isinstance(batch_id, str) and _BATCH_ID.fullmatch(batch_id):
                    raise BatchAdmissionInterrupted(batch_id)
            if response.status not in (200, 202):
                raise WorkerClientError(f"worker batch submission returned HTTP {response.status}")
            batch_id = payload.get("batch_id")
            if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
                raise WorkerClientError("worker batch response has an invalid batch_id")
            if not isinstance(payload.get("eligible"), bool) or not isinstance(payload.get("jobs"), list):
                raise WorkerClientError("worker batch response is missing admission fields")
            return payload
        finally:
            response.close()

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
              expected: tuple[int, ...]) -> Mapping[str, Any]:
        response = self._open(method, path, body=body)
        try:
            if response.status not in expected:
                raise WorkerClientError(f"worker API returned HTTP {response.status}")
            return self._decode_object(response)
        finally:
            response.close()

    @staticmethod
    def _decode_object(response: WorkerHTTPResponse) -> Mapping[str, Any]:
        data = response.read(_MAX_JSON_BYTES + 1)
        if len(data) > _MAX_JSON_BYTES:
            raise WorkerClientError("worker JSON response exceeded its configured size limit")
        try:
            payload = json.loads(data)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise WorkerClientError("worker API returned invalid JSON") from None
        if not isinstance(payload, dict):
            raise WorkerClientError("worker API returned a non-object response")
        return payload

    @staticmethod
    def _asset_component(value: str, label: str) -> str:
        if not isinstance(value, str) or not _ASSET_COMPONENT.fullmatch(value) or ".." in value:
            raise ValueError(f"{label} is not a safe worker asset path component")
        return value

    def _open(self, method: str, path: str, *, body: bytes | None = None,
              content_type: str = "application/json",
              extra_headers: Mapping[str, str] | None = None) -> WorkerHTTPResponse:
        if not isinstance(path, str) or not path.startswith("/v1/") or "?" in path or "#" in path:
            raise ValueError("worker API path must be a fixed versioned route")
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json",
                   "Content-Type": content_type}
        if extra_headers:
            headers.update(extra_headers)
        return self._transport.open(
            method, self._origin + path, headers, body, self._timeout,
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
