"""Resumable, identity-bound Google Drive delivery with local verification.

All network access is injected through ``DriveTransport`` and authentication
through ``DriveAuth``. The implementation never changes Drive sharing and does
not write to the Posting Engine or any registry. Session URLs are bearer-like
capabilities and are kept only in a private SQLite receipt database.
"""
from __future__ import annotations

import hashlib
import fcntl
import json
import os
import re
import sqlite3
import stat
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping, Protocol


DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.file"
_ALLOWED_HOSTS = frozenset({"www.googleapis.com", "upload.googleapis.com"})
_CHUNK_GRANULARITY = 256 * 1024
_DEFAULT_CHUNK_SIZE = 8 * 1024 * 1024
_DEFAULT_DOWNLOAD_CHUNK_SIZE = 4 * 1024 * 1024
_MAX_JSON_BYTES = 1 * 1024 * 1024
_MAX_DOWNLOAD_BYTES = 4 * 1024 * 1024
_MAX_SEARCH_PAGES = 100


class DriveDeliveryError(RuntimeError):
    """Sanitized delivery error; never contains bearer/session credentials."""


class DriveConflict(DriveDeliveryError):
    """A durable or remote object conflicts with the requested identity."""


class UploadInterrupted(DriveDeliveryError):
    """An upload may have progressed; reconcile the same upload ID before retry."""


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes


class DriveAuth(Protocol):
    def access_token(self, scopes: tuple[str, ...]) -> str:
        """Return a token for the requested scope; callers must not log it."""


class DriveTransport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        *,
        timeout: float,
        max_response_bytes: int,
    ) -> HttpResponse:
        """Make one non-redirecting HTTPS request and bound its response."""


class UrllibDriveTransport:
    """TLS-verifying transport restricted to fixed Google API upload hosts."""

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        *,
        timeout: float,
        max_response_bytes: int,
    ) -> HttpResponse:
        if method not in {"GET", "POST", "PUT"}:
            raise DriveDeliveryError("HTTP method is outside the Drive delivery allowlist")
        _validate_https_url(url)
        if max_response_bytes <= 0 or max_response_bytes > _MAX_DOWNLOAD_BYTES:
            raise ValueError("response limit is outside the configured bound")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req: Any, fp: Any, code: int, msg: str, hdrs: Any, newurl: str) -> None:
                return None

        opener = urllib.request.build_opener(NoRedirect())
        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        try:
            with opener.open(request, timeout=timeout) as response:
                response_body = response.read(max_response_bytes + 1)
                result = HttpResponse(response.status, dict(response.headers.items()), response_body)
        except urllib.error.HTTPError as exc:
            # HTTPError carries the response for 308 and ordinary error statuses.
            response_body = exc.read(max_response_bytes + 1)
            result = HttpResponse(exc.code, dict(exc.headers.items()) if exc.headers else {}, response_body)
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise UploadInterrupted(f"Drive transport failed ({type(exc).__name__}); reconcile this upload ID") from None

        if len(result.body) > max_response_bytes:
            raise DriveDeliveryError("Drive response exceeded the configured size limit")
        if 300 <= result.status < 400 and result.status != 308:
            # 308 is the Drive resumable-upload protocol's "Resume Incomplete"
            # response, not an HTTP redirect to follow.
            raise DriveDeliveryError("Drive redirect refused")
        return result


@dataclass(frozen=True)
class DeliveryReceipt:
    upload_id: str
    drive_file_id: str
    name: str
    content_id: str
    style_id: str
    edit_revision: str
    sha256: str
    size: int
    status: str


class _ReceiptStore:
    """Private, durable, single-file SQLite receipt store."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        parent_mode = stat.S_IMODE(self.path.parent.stat().st_mode)
        if parent_mode & 0o077:
            raise DriveDeliveryError("receipt directory must be private (mode 0700 or stricter)")
        if not self.path.exists():
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_RDWR, 0o600)
            os.close(fd)
        if not self.path.is_file() or self.path.is_symlink():
            raise DriveDeliveryError("receipt path must be a regular, non-symlink file")
        os.chmod(self.path, 0o600)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    @contextmanager
    def _connection(self):
        db = self._connect()
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self) -> None:
        with self._connection() as db:
            db.execute(
                """CREATE TABLE IF NOT EXISTS uploads (
                    upload_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    folder_id TEXT NOT NULL,
                    content_id TEXT NOT NULL,
                    style_id TEXT NOT NULL,
                    edit_revision TEXT NOT NULL,
                    expected_sha256 TEXT NOT NULL,
                    file_size INTEGER NOT NULL,
                    mime_type TEXT NOT NULL,
                    session_url TEXT,
                    acknowledged_bytes INTEGER NOT NULL DEFAULT 0,
                    drive_file_id TEXT,
                    status TEXT NOT NULL,
                    updated_at REAL NOT NULL
                )"""
            )
            try:
                db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS uploads_one_file_per_edit
                             ON uploads(content_id,style_id,edit_revision)""")
            except sqlite3.IntegrityError:
                raise DriveDeliveryError(
                    "existing Drive receipts contain duplicate content/style/revision identities"
                ) from None
        os.chmod(self.path, 0o600)

    def prepare(self, identity: Mapping[str, Any]) -> sqlite3.Row:
        with self._connection() as db:
            row = db.execute("SELECT * FROM uploads WHERE upload_id = ?", (identity["upload_id"],)).fetchone()
            expected = {
                "upload_id": identity["upload_id"],
                "name": identity["name"],
                "folder_id": identity["folder_id"],
                "content_id": identity["content_id"],
                "style_id": identity["style_id"],
                "edit_revision": identity["edit_revision"],
                "expected_sha256": identity["sha256"],
                "file_size": identity["size"],
                "mime_type": identity["mime_type"],
            }
            if row is not None:
                if any(row[k] != v for k, v in expected.items()):
                    raise DriveConflict("upload ID is already bound to different delivery inputs")
                return row
            try:
                db.execute(
                    """INSERT INTO uploads (
                        upload_id,name,folder_id,content_id,style_id,edit_revision,
                        expected_sha256,file_size,mime_type,status,updated_at
                    ) VALUES (?,?,?,?,?,?,?,?,?,'prepared',?)""",
                    (
                        identity["upload_id"], identity["name"], identity["folder_id"],
                        identity["content_id"], identity["style_id"], identity["edit_revision"],
                        identity["sha256"], identity["size"], identity["mime_type"], time.time(),
                    ),
                )
            except sqlite3.IntegrityError:
                raise DriveConflict(
                    "content/style/revision already has another durable Drive receipt"
                ) from None
            return db.execute("SELECT * FROM uploads WHERE upload_id = ?", (identity["upload_id"],)).fetchone()

    def update(self, upload_id: str, **fields: Any) -> None:
        allowed = {"session_url", "acknowledged_bytes", "drive_file_id", "status"}
        if not fields or set(fields) - allowed:
            raise ValueError("invalid receipt update fields")
        assignments = ",".join(f"{key} = ?" for key in fields)
        values = list(fields.values()) + [time.time(), upload_id]
        with self._connection() as db:
            db.execute(f"UPDATE uploads SET {assignments}, updated_at = ? WHERE upload_id = ?", values)
        os.chmod(self.path, 0o600)

    def get(self, upload_id: str) -> sqlite3.Row:
        with self._connection() as db:
            row = db.execute("SELECT * FROM uploads WHERE upload_id = ?", (upload_id,)).fetchone()
        if row is None:
            raise DriveDeliveryError("missing durable upload receipt")
        return row


class GoogleDriveDelivery:
    """Resumable uploader; destination folder and all identities are explicit."""

    def __init__(
        self,
        auth: DriveAuth,
        transport: DriveTransport,
        receipt_db: str | Path,
        *,
        output_root: str | Path,
        timeout: float = 30.0,
        chunk_size: int = _DEFAULT_CHUNK_SIZE,
        download_chunk_size: int = _DEFAULT_DOWNLOAD_CHUNK_SIZE,
    ) -> None:
        if timeout <= 0 or timeout > 120:
            raise ValueError("timeout must be between 0 and 120 seconds")
        if chunk_size < _CHUNK_GRANULARITY or chunk_size % _CHUNK_GRANULARITY:
            raise ValueError("upload chunk size must be a positive 256 KiB multiple")
        if download_chunk_size <= 0 or download_chunk_size > _MAX_DOWNLOAD_BYTES:
            raise ValueError("download chunk size must be within the response bound")
        self._auth = auth
        self._transport = transport
        self._receipts = _ReceiptStore(receipt_db)
        root = Path(output_root)
        if root.is_symlink():
            raise ValueError("output_root must not be a symlink")
        self._output_root = root.resolve(strict=True)
        if not self._output_root.is_dir():
            raise ValueError("output_root must be an existing directory")
        self._timeout = timeout
        self._chunk_size = chunk_size
        self._download_chunk_size = download_chunk_size

    def deliver(
        self,
        *,
        upload_id: str,
        local_file: str | Path,
        name: str,
        folder_id: str,
        content_id: str,
        style_id: str,
        edit_revision: str,
        expected_sha256: str,
        mime_type: str = "video/mp4",
    ) -> DeliveryReceipt:
        """Upload once by stable identity, resume safely, then verify downloaded bytes."""
        source = Path(local_file)
        if not source.is_file() or source.is_symlink():
            raise ValueError("local output must be a regular, non-symlink file")
        source = source.resolve(strict=True)
        if not source.is_relative_to(self._output_root):
            raise ValueError("local output must be beneath the configured output_root")
        if not isinstance(mime_type, str) or mime_type != "video/mp4":
            raise ValueError("only the approved video/mp4 upload type is supported")
        identity = _validate_identity(
            upload_id=upload_id,
            name=name,
            folder_id=folder_id,
            content_id=content_id,
            style_id=style_id,
            edit_revision=edit_revision,
            expected_sha256=expected_sha256,
            size=source.stat().st_size,
            mime_type=mime_type,
        )
        actual_sha = _file_sha256(source)
        if actual_sha != expected_sha256:
            raise DriveConflict("local file SHA-256 does not match the expected digest")
        with self._delivery_lock():
            return self._deliver_locked(identity, source)

    @contextmanager
    def _delivery_lock(self):
        """Serialize remote reconciliation/effects across processes sharing receipts."""
        lock_path = self._receipts.path.parent / ".drive-delivery.lock"
        flags = (os.O_CREAT | os.O_RDWR | getattr(os, "O_CLOEXEC", 0)
                 | getattr(os, "O_NOFOLLOW", 0))
        descriptor: int | None = None
        try:
            descriptor = os.open(lock_path, flags, 0o600)
            if not stat.S_ISREG(os.fstat(descriptor).st_mode):
                raise DriveDeliveryError("Drive delivery lock must be a regular file")
            os.fchmod(descriptor, 0o600)
            deadline = time.monotonic() + 120.0
            while True:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise DriveDeliveryError("timed out waiting for the Drive delivery lock")
                    time.sleep(0.05)
            yield
        except OSError as exc:
            raise DriveDeliveryError(f"Drive delivery lock unavailable ({type(exc).__name__})") from None
        finally:
            if descriptor is not None:
                try:
                    fcntl.flock(descriptor, fcntl.LOCK_UN)
                except OSError:
                    pass
                os.close(descriptor)

    def _deliver_locked(self, identity: Mapping[str, Any], source: Path) -> DeliveryReceipt:
        upload_id = identity["upload_id"]
        row = self._receipts.prepare(identity)

        # Reconcile any prior completed or uncertain external effect first.
        matches = self._find_by_identity(identity)
        if len(matches) > 1:
            self._receipts.update(upload_id, status="conflict")
            raise DriveConflict("multiple Drive files carry this content/style/revision identity")
        if matches:
            remote_props = matches[0].get("appProperties")
            if not isinstance(remote_props, dict) or remote_props.get("a3UploadId") != upload_id:
                self._receipts.update(upload_id, status="conflict")
                raise DriveConflict("Drive already contains this content/style/revision under a different upload ID")
            remote_id = _resource_id(str(matches[0].get("id", "")), "Drive file ID")
            self._receipts.update(upload_id, drive_file_id=remote_id, status="verifying")
            return self._verify_and_accept(identity, remote_id)

        row = self._receipts.get(upload_id)
        if row["status"] == "accepted" and row["drive_file_id"]:
            # Search found no exact appProperties identity, so silently trusting the local
            # accepted receipt could mask remote deletion or appProperties drift.
            self._receipts.update(upload_id, status="conflict")
            raise DriveConflict("accepted receipt has no matching Drive appProperties identity")

        session_url = row["session_url"]
        offset = 0
        if session_url:
            probe = self._probe_session(session_url, identity["size"])
            if probe[0] == "complete":
                file_id = _response_file_id(probe[1])
                self._receipts.update(upload_id, drive_file_id=file_id, status="verifying")
                return self._verify_and_accept(identity, file_id)
            if probe[0] == "expired":
                self._receipts.update(upload_id, session_url=None, acknowledged_bytes=0, status="session_expired")
                session_url = None
            else:
                offset = probe[1]
                self._receipts.update(upload_id, acknowledged_bytes=offset, status="uploading")

        if not session_url:
            session_url = self._start_session(identity)
            self._receipts.update(upload_id, session_url=session_url, acknowledged_bytes=0, status="uploading")
            offset = 0

        try:
            result = self._upload_chunks(source, identity["size"], session_url, offset, upload_id)
        except UploadInterrupted:
            self._receipts.update(upload_id, status="interrupted")
            raise

        if result is None:
            raise UploadInterrupted("resumable upload ended without a final Drive receipt; reconcile this upload ID")
        file_id = _response_file_id(result)
        self._receipts.update(upload_id, drive_file_id=file_id, status="verifying")
        return self._verify_and_accept(identity, file_id)

    def _token(self) -> str:
        try:
            token = self._auth.access_token((DRIVE_SCOPE,))
        except Exception as exc:
            raise DriveDeliveryError(f"Drive authentication failed ({type(exc).__name__})") from None
        if not isinstance(token, str) or not token:
            raise DriveDeliveryError("Drive auth provider returned no access token")
        return token

    def _request(
        self,
        method: str,
        url: str,
        *,
        body: bytes | None = None,
        extra_headers: Mapping[str, str] | None = None,
        max_response_bytes: int = _MAX_JSON_BYTES,
    ) -> HttpResponse:
        _validate_https_url(url)
        headers = {"Authorization": f"Bearer {self._token()}", "Accept": "application/json"}
        if extra_headers:
            headers.update(extra_headers)
        try:
            response = self._transport.request(
                method, url, headers, body, timeout=self._timeout,
                max_response_bytes=max_response_bytes,
            )
        except Exception as exc:
            raise UploadInterrupted(f"Drive transport failed ({type(exc).__name__}); reconcile this upload ID") from None
        if len(response.body) > max_response_bytes:
            raise DriveDeliveryError("Drive response exceeded the configured size limit")
        if 300 <= response.status < 400 and response.status != 308:
            raise DriveDeliveryError("Drive redirect refused")
        return response

    def _json(self, response: HttpResponse) -> Mapping[str, Any]:
        try:
            data = json.loads(response.body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise DriveDeliveryError("Drive returned invalid JSON") from None
        if not isinstance(data, dict):
            raise DriveDeliveryError("Drive returned a non-object response")
        return data

    def _find_by_identity(self, identity: Mapping[str, Any]) -> list[Mapping[str, Any]]:
        upload = _escape_q(identity["upload_id"])
        content = _escape_q(identity["content_id"])
        style = _escape_q(identity["style_id"])
        revision = _escape_q(identity["edit_revision"])
        exact_upload = f"appProperties has {{ key='a3UploadId' and value='{upload}' }}"
        same_edit = (
            f"(appProperties has {{ key='a3ContentId' and value='{content}' }} "
            f"and appProperties has {{ key='a3StyleId' and value='{style}' }} "
            f"and appProperties has {{ key='a3EditRevision' and value='{revision}' }})"
        )
        query = f"({exact_upload} or {same_edit}) and trashed = false"
        page_token: str | None = None
        found: list[Mapping[str, Any]] = []
        for _ in range(_MAX_SEARCH_PAGES):
            params = {
                "q": query,
                "pageSize": "100",
                "fields": "nextPageToken,files(id,name,mimeType,size,md5Checksum,parents,appProperties,trashed)",
                "spaces": "drive",
                "corpora": "allDrives",
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            url = "https://www.googleapis.com/drive/v3/files?" + urllib.parse.urlencode(params)
            response = self._request("GET", url)
            if response.status != 200:
                raise DriveDeliveryError(f"Drive identity lookup returned HTTP {response.status}")
            payload = self._json(response)
            if payload.get("incompleteSearch") is True:
                raise DriveDeliveryError("Drive identity lookup was incomplete; refusing possible duplicate creation")
            files = payload.get("files", [])
            if not isinstance(files, list) or any(not isinstance(item, dict) for item in files):
                raise DriveDeliveryError("Drive identity lookup returned malformed file metadata")
            for item in files:
                props = item.get("appProperties")
                if not isinstance(props, dict):
                    raise DriveDeliveryError("Drive identity lookup returned file metadata without appProperties")
                by_upload = props.get("a3UploadId") == identity["upload_id"]
                by_edit = (
                    props.get("a3ContentId") == identity["content_id"]
                    and props.get("a3StyleId") == identity["style_id"]
                    and props.get("a3EditRevision") == identity["edit_revision"]
                )
                if by_upload or by_edit:
                    found.append(item)
            if len(found) > 1:
                return found
            page_token = payload.get("nextPageToken")
            if not page_token:
                return found
        raise DriveDeliveryError("Drive identity lookup exceeded the pagination safety bound")

    def _start_session(self, identity: Mapping[str, Any]) -> str:
        props = {
            "a3UploadId": identity["upload_id"],
            "a3ContentId": identity["content_id"],
            "a3StyleId": identity["style_id"],
            "a3EditRevision": identity["edit_revision"],
            "a3Sha256": identity["sha256"],
        }
        metadata = {
            "name": identity["name"],
            "mimeType": identity["mime_type"],
            "parents": [identity["folder_id"]],
            "appProperties": props,
        }
        init_params = urllib.parse.urlencode({
            "uploadType": "resumable",
            "supportsAllDrives": "true",
            "fields": "id,name,mimeType,size,md5Checksum,parents,appProperties",
        })
        url = "https://www.googleapis.com/upload/drive/v3/files?" + init_params
        response = self._request(
            "POST", url,
            body=json.dumps(metadata, separators=(",", ":")).encode("utf-8"),
            extra_headers={
                "Content-Type": "application/json; charset=UTF-8",
                "X-Upload-Content-Type": identity["mime_type"],
                "X-Upload-Content-Length": str(identity["size"]),
            },
        )
        if response.status not in (200, 201):
            if response.status >= 500 or response.status in (408, 429):
                raise UploadInterrupted(f"Drive session creation returned HTTP {response.status}; reconcile this upload ID")
            raise DriveDeliveryError(f"Drive session creation returned HTTP {response.status}")
        location = _header(response.headers, "Location")
        if not location:
            raise DriveDeliveryError("Drive did not return a resumable session location")
        _validate_https_url(location)
        return location

    def _probe_session(self, session_url: str, total: int) -> tuple[str, Any]:
        try:
            response = self._request(
                "PUT", session_url,
                extra_headers={"Content-Length": "0", "Content-Range": f"bytes */{total}"},
                max_response_bytes=_MAX_JSON_BYTES,
            )
        except UploadInterrupted:
            raise
        if response.status in (404, 410):
            return ("expired", None)
        if response.status in (200, 201):
            return ("complete", self._json(response))
        if response.status == 308:
            return ("offset", _acknowledged_offset(_header(response.headers, "Range"), total))
        if response.status >= 500 or response.status in (408, 429):
            raise UploadInterrupted(f"Drive session probe returned HTTP {response.status}; reconcile this upload ID")
        raise DriveDeliveryError(f"Drive session probe returned HTTP {response.status}")

    def _upload_chunks(
        self, source: Path, total: int, session_url: str, offset: int, upload_id: str
    ) -> Mapping[str, Any] | None:
        with source.open("rb") as stream:
            while offset < total:
                stream.seek(offset)
                end = min(total - 1, offset + self._chunk_size - 1)
                chunk = stream.read(end - offset + 1)
                if len(chunk) != end - offset + 1:
                    raise DriveConflict("local file changed or truncated during upload")
                response = self._request(
                    "PUT", session_url,
                    body=chunk,
                    extra_headers={
                        "Content-Type": "application/octet-stream",
                        "Content-Length": str(len(chunk)),
                        "Content-Range": f"bytes {offset}-{end}/{total}",
                    },
                    max_response_bytes=_MAX_JSON_BYTES,
                )
                if response.status in (200, 201):
                    return self._json(response)
                if response.status == 308:
                    new_offset = _acknowledged_offset(_header(response.headers, "Range"), total)
                    if new_offset <= offset:
                        raise UploadInterrupted("Drive acknowledged no upload progress; reconcile this upload ID")
                    offset = new_offset
                    self._receipts.update(upload_id, acknowledged_bytes=offset, status="uploading")
                    continue
                if response.status >= 500 or response.status in (408, 429):
                    raise UploadInterrupted(f"Drive chunk upload returned HTTP {response.status}; reconcile this upload ID")
                raise DriveDeliveryError(f"Drive chunk upload returned HTTP {response.status}")
        return None

    def _verify_and_accept(self, identity: Mapping[str, Any], file_id: str) -> DeliveryReceipt:
        metadata = self._get_metadata(file_id)
        props = metadata.get("appProperties")
        expected_props = {
            "a3UploadId": identity["upload_id"],
            "a3ContentId": identity["content_id"],
            "a3StyleId": identity["style_id"],
            "a3EditRevision": identity["edit_revision"],
            "a3Sha256": identity["sha256"],
        }
        if not isinstance(props, dict) or any(props.get(k) != v for k, v in expected_props.items()):
            self._receipts.update(identity["upload_id"], status="conflict")
            raise DriveConflict("Drive appProperties do not match the requested delivery identity")
        if metadata.get("name") != identity["name"] or metadata.get("mimeType") != identity["mime_type"]:
            self._receipts.update(identity["upload_id"], status="conflict")
            raise DriveConflict("Drive file name or MIME type differs from the requested identity")
        parents = metadata.get("parents")
        if not isinstance(parents, list) or identity["folder_id"] not in parents:
            self._receipts.update(identity["upload_id"], status="conflict")
            raise DriveConflict("Drive file is not in the explicitly authorized folder")
        try:
            remote_size = int(metadata.get("size", -1))
        except (TypeError, ValueError):
            remote_size = -1
        if remote_size != identity["size"]:
            self._receipts.update(identity["upload_id"], status="conflict")
            raise DriveConflict("Drive file size differs from the local output")
        remote_sha = self._download_sha256(file_id, remote_size)
        if remote_sha != identity["sha256"]:
            self._receipts.update(identity["upload_id"], status="conflict")
            raise DriveConflict("downloaded Drive bytes do not match the expected SHA-256")
        self._receipts.update(identity["upload_id"], drive_file_id=file_id, status="accepted")
        return DeliveryReceipt(
            upload_id=identity["upload_id"], drive_file_id=file_id, name=identity["name"],
            content_id=identity["content_id"], style_id=identity["style_id"],
            edit_revision=identity["edit_revision"], sha256=identity["sha256"],
            size=identity["size"], status="accepted",
        )

    def _get_metadata(self, file_id: str) -> Mapping[str, Any]:
        encoded = urllib.parse.quote(_resource_id(file_id, "Drive file ID"), safe="")
        params = urllib.parse.urlencode({
            "fields": "id,name,mimeType,size,md5Checksum,parents,appProperties,trashed",
            "supportsAllDrives": "true",
        })
        response = self._request("GET", f"https://www.googleapis.com/drive/v3/files/{encoded}?{params}")
        if response.status != 200:
            raise DriveDeliveryError(f"Drive metadata verification returned HTTP {response.status}")
        value = self._json(response)
        if value.get("id") != file_id or value.get("trashed") is True:
            raise DriveConflict("Drive metadata identity is missing or trashed")
        return value

    def _download_sha256(self, file_id: str, total: int) -> str:
        encoded = urllib.parse.quote(_resource_id(file_id, "Drive file ID"), safe="")
        url = f"https://www.googleapis.com/drive/v3/files/{encoded}?alt=media&supportsAllDrives=true"
        digest = hashlib.sha256()
        offset = 0
        while offset < total:
            end = min(total - 1, offset + self._download_chunk_size - 1)
            response = self._request(
                "GET", url,
                extra_headers={"Range": f"bytes={offset}-{end}"},
                max_response_bytes=min(_MAX_DOWNLOAD_BYTES, end - offset + 1),
            )
            if response.status != 206:
                raise DriveDeliveryError(f"Drive media download returned HTTP {response.status} instead of 206")
            expected_range = f"bytes {offset}-{end}/{total}"
            if _header(response.headers, "Content-Range") != expected_range:
                raise DriveDeliveryError("Drive media response range did not match the requested bytes")
            if len(response.body) != end - offset + 1:
                raise DriveDeliveryError("Drive media response length did not match the requested range")
            digest.update(response.body)
            offset = end + 1
        return digest.hexdigest()


def _validate_identity(**identity: Any) -> dict[str, Any]:
    upload_id = _resource_id(identity["upload_id"], "upload ID")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,124}", upload_id):
        raise ValueError("upload ID must use 1-124 letters, digits, underscores, or hyphens")
    folder_id = _resource_id(identity["folder_id"], "authorized folder ID")
    for key in ("name", "content_id", "style_id", "edit_revision"):
        value = identity[key]
        limit = 255 if key == "name" else 124
        if not isinstance(value, str) or not value.strip() or len(value) > limit:
            raise ValueError(f"{key} must be non-empty and at most {limit} characters")
        if any(unicodedata.category(char) == "Cc" for char in value):
            raise ValueError(f"{key} must not contain control characters")
    digest = identity["expected_sha256"]
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("expected SHA-256 must be 64 lowercase hexadecimal characters")
    size = identity["size"]
    if not isinstance(size, int) or size <= 0:
        raise ValueError("source media must have a positive size")
    return {
        "upload_id": upload_id,
        "name": identity["name"],
        "folder_id": folder_id,
        "content_id": identity["content_id"],
        "style_id": identity["style_id"],
        "edit_revision": identity["edit_revision"],
        "sha256": digest,
        "size": size,
        "mime_type": identity["mime_type"],
    }


def _resource_id(value: str, label: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError(f"{label} must be a non-empty string of at most 256 characters")
    if "/" in value or "\\" in value or value in (".", ".."):
        raise ValueError(f"{label} must not contain path separators or traversal segments")
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError(f"{label} must not contain control characters")
    return value


def _escape_q(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _validate_https_url(url: str) -> None:
    parsed = urllib.parse.urlsplit(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS or parsed.port not in (None, 443):
        raise DriveDeliveryError("Drive URL is outside the fixed HTTPS host allowlist")
    if parsed.username or parsed.password or parsed.fragment:
        raise DriveDeliveryError("malformed Drive URL")


def _header(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    return next((value for key, value in headers.items() if key.lower() == target), None)


def _acknowledged_offset(range_header: str | None, total: int) -> int:
    if not range_header:
        return 0
    match = re.fullmatch(r"bytes=0-(\d+)", range_header.strip())
    if not match:
        raise DriveDeliveryError("Drive returned an invalid resumable range")
    offset = int(match.group(1)) + 1
    if offset > total:
        raise DriveDeliveryError("Drive acknowledged bytes beyond the source file")
    return offset


def _response_file_id(payload: Mapping[str, Any]) -> str:
    return _resource_id(str(payload.get("id", "")), "Drive file ID")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()
