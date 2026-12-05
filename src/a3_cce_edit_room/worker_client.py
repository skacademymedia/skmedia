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
_MAX_JSON_BYTES = 1024 * 1024
_MAX_ARTIFACT_BYTES = 2 * 1024 * 1024 * 1024


class WorkerClientError(RuntimeError):
    """Worker transport or response could not be safely accepted."""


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
        self._max_artifact_bytes = max_artifact_bytes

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
        finally:
            response.close()

    def _open(self, method: str, path: str, *, body: bytes | None = None) -> WorkerHTTPResponse:
        if not isinstance(path, str) or not path.startswith("/v1/") or "?" in path or "#" in path:
            raise ValueError("worker API path must be a fixed versioned route")
        return self._transport.open(
            method, self._origin + path,
            {"Authorization": f"Bearer {self._token}", "Accept": "application/json",
             "Content-Type": "application/json"},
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
