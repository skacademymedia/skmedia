"""Bounded, approval-bound Google Drive source-media ingestion.

The downloader consumes a file ID only after a caller has verified the live
CCE registry schema, content mapping, slot approval and source revision. It
never accepts a URL or remote filename as a download target.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile
import fcntl
from contextlib import contextmanager
from typing import Any, BinaryIO, Mapping, Protocol
import urllib.error
import urllib.parse
import urllib.request

from .calendar import STYLES
from .cce_media_schema import CceMediaRegistryReader, VerifiedMediaAsset
from .google_workspace import AuthProvider, ReadOnlyGoogleWorkspace


DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
_MEDIA_SCOPES = frozenset({DRIVE_READONLY_SCOPE, DRIVE_FILE_SCOPE})
_RESOURCE_ID = re.compile(r"[A-Za-z0-9_-]{1,256}\Z")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\Z")
_SHA256 = re.compile(r"[0-9a-fA-F]{64}\Z")
_MD5 = re.compile(r"[0-9a-fA-F]{32}\Z")
_MAX_CHUNK_BYTES = 1024 * 1024


class SourceIngestError(RuntimeError):
    """Safe error raised when an approved source asset cannot be verified."""


class DriveMediaTransport(Protocol):
    def copy_to(self, url: str, headers: Mapping[str, str], timeout: float,
                destination: BinaryIO, byte_limit: int) -> tuple[int, str, str]:
        """Copy media bytes to the supplied file and return size, SHA-256 and MD5."""


class UrllibDriveMediaTransport:
    """TLS-verifying media GET restricted to the fixed Google Drive API host."""

    def copy_to(self, url: str, headers: Mapping[str, str], timeout: float,
                destination: BinaryIO, byte_limit: int) -> tuple[int, str, str]:
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname != "www.googleapis.com"
                or parsed.port not in (None, 443) or parsed.username or parsed.password
                or parsed.fragment):
            raise SourceIngestError("media URL is outside the fixed HTTPS Google host")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req: Any, fp: Any, code: int, msg: str,
                                 hdrs: Any, newurl: str) -> None:
                return None

        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        opener = urllib.request.build_opener(NoRedirect)
        digest = hashlib.sha256()
        md5 = hashlib.md5(usedforsecurity=False)
        size = 0
        try:
            with opener.open(request, timeout=timeout) as response:
                if response.status != 200:
                    raise SourceIngestError("Google Drive media request returned an unexpected status")
                content_length = response.headers.get("Content-Length")
                if content_length is not None:
                    if not content_length.isascii() or not content_length.isdigit():
                        raise SourceIngestError("Google Drive returned an invalid media length")
                    if int(content_length) > byte_limit:
                        raise SourceIngestError("source media exceeds the configured file-size cap")
                while True:
                    block = response.read(min(_MAX_CHUNK_BYTES, byte_limit - size + 1))
                    if not block:
                        break
                    size += len(block)
                    if size > byte_limit:
                        raise SourceIngestError("source media exceeds the configured file-size cap")
                    destination.write(block)
                    digest.update(block)
                    md5.update(block)
        except urllib.error.HTTPError as exc:
            raise SourceIngestError(f"Google Drive media request returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise SourceIngestError(f"Google Drive media transfer failed ({type(exc).__name__})") from None
        return size, digest.hexdigest(), md5.hexdigest()


class GoogleDriveMediaClient:
    """GET-only media client requiring an explicitly approved OAuth scope."""

    def __init__(self, auth: AuthProvider, *, scope: str,
                 transport: DriveMediaTransport | None = None,
                 timeout: float = 120.0) -> None:
        if scope not in _MEDIA_SCOPES:
            raise ValueError("choose an explicitly approved Google Drive media scope")
        if timeout <= 0 or timeout > 600:
            raise ValueError("timeout must be between 0 and 600 seconds")
        self._auth = auth
        self._scope = scope
        self._transport = transport or UrllibDriveMediaTransport()
        self._timeout = timeout

    def download(self, file_id: str, destination: BinaryIO, byte_limit: int) -> tuple[int, str, str]:
        if not isinstance(file_id, str) or not _RESOURCE_ID.fullmatch(file_id):
            raise ValueError("source Drive file ID is malformed")
        if not isinstance(byte_limit, int) or isinstance(byte_limit, bool) or byte_limit <= 0:
            raise ValueError("byte_limit must be a positive integer")
        token = self._auth.access_token((self._scope,))
        if not isinstance(token, str) or not token:
            raise SourceIngestError("Google authentication returned no access token")
        encoded_id = urllib.parse.quote(file_id, safe="")
        url = f"https://www.googleapis.com/drive/v3/files/{encoded_id}?alt=media"
        return self._transport.copy_to(
            url,
            {"Authorization": f"Bearer {token}", "Accept": "application/octet-stream"},
            self._timeout,
            destination,
            byte_limit,
        )


@dataclass(frozen=True)
class IngestedMedia:
    content_id: str
    style_id: str
    slot_position: int
    drive_file_id: str
    path: Path
    size_bytes: int
    sha256: str
    approval_reference: str
    source_revision: str
    schema_digest: str
    source_row_sha256: str
    verification_reference: str


@dataclass(frozen=True)
class CceContentMediaIngestion:
    """Ordered, per-file receipts for one verified 24-clip CCE content map."""

    content_id: str
    schema_digest: str
    registry_range: str
    verification_reference: str
    media: tuple[IngestedMedia, ...]


class CceContentMediaIngestor:
    """Compose a live read-only slot-map check with bounded per-file intake.

    A failure after one or more downloads leaves those per-file receipts in
    place. Retrying the same content rereads the current slot map and reuses a
    completed slot only after validating its receipt, metadata and bytes. This
    class never overwrites a prior slot to simulate an all-or-nothing transaction.
    """

    def __init__(self, registry: CceMediaRegistryReader,
                 ingestor: DriveSourceIngestor) -> None:
        self._registry = registry
        self._ingestor = ingestor

    def ingest_content(
        self,
        content_id: str,
        *,
        expected_sha256_by_drive_id: Mapping[str, str] | None = None,
    ) -> CceContentMediaIngestion:
        slot_map = self._registry.load_content_slot_map(content_id)
        if not slot_map.is_registry_verified() or slot_map.content_id != content_id:
            raise SourceIngestError("CCE registry did not return a verified map for this content")
        rows = {
            (row["style_id"], row["slot_position"]): row
            for row in slot_map.rows
        }
        if len(rows) != 32:
            raise SourceIngestError("verified CCE map must contain exactly 32 physical positions")
        occupied_ids = {
            row["source_file_id"] for row in rows.values() if row["occupied"]
        }
        if expected_sha256_by_drive_id is None:
            expected: dict[str, str] = {}
        elif not isinstance(expected_sha256_by_drive_id, Mapping):
            raise ValueError("expected checksums must be a Drive-ID-to-SHA-256 mapping")
        else:
            expected = dict(expected_sha256_by_drive_id)
        if set(expected) - occupied_ids:
            raise ValueError("expected checksums contain a file outside the verified CCE map")
        for file_id, digest in expected.items():
            if not isinstance(file_id, str) or not _RESOURCE_ID.fullmatch(file_id):
                raise ValueError("expected checksum map contains a malformed Drive ID")
            if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
                raise ValueError("expected checksum map contains an invalid SHA-256")

        receipts: list[IngestedMedia] = []
        for style in STYLES:
            for position in range(1, 9):
                row = rows[(style, position)]
                if not row["occupied"]:
                    continue
                file_id = row["source_file_id"]
                asset = slot_map.asset_for(
                    style, position,
                    expected_sha256=expected.get(file_id),
                )
                receipt = self._ingestor.ingest(asset)
                if (
                    receipt.content_id != content_id
                    or receipt.style_id != style
                    or receipt.slot_position != position
                    or receipt.drive_file_id != file_id
                    or receipt.source_row_sha256 != asset.source_row_sha256
                ):
                    raise SourceIngestError("ingestion receipt differs from the verified CCE media row")
                receipts.append(receipt)
        if len(receipts) != 24 or len({item.drive_file_id for item in receipts}) != 24:
            raise SourceIngestError("verified CCE ingestion must produce 24 unique source media receipts")
        return CceContentMediaIngestion(
            content_id=content_id,
            schema_digest=slot_map.schema_digest,
            registry_range=slot_map.registry_range,
            verification_reference=slot_map.verification_reference,
            media=tuple(receipts),
        )


class DriveSourceIngestor:
    """Download one approved audio/video file into a capped, content-bound store."""

    def __init__(self, workspace: ReadOnlyGoogleWorkspace, media: GoogleDriveMediaClient,
                 asset_root: str | Path, *, max_file_bytes: int,
                 max_total_bytes: int) -> None:
        if max_file_bytes <= 0 or max_total_bytes < max_file_bytes:
            raise ValueError("asset-store limits must be positive and total must cover one file")
        self._workspace = workspace
        self._media = media
        self._root = Path(asset_root).absolute()
        self._max_file_bytes = max_file_bytes
        self._max_total_bytes = max_total_bytes

    def ingest(self, asset: VerifiedMediaAsset) -> IngestedMedia:
        _validate_asset(asset)
        root = self._prepare_root()
        content_dir = self._safe_directory(root / asset.content_id, root)
        style_dir = self._safe_directory(content_dir / asset.style_id, root)
        slot_dir = style_dir / f"slot_{asset.slot_position:02d}"
        lock_path = style_dir / f".slot_{asset.slot_position:02d}.lock"
        with _slot_lock(lock_path):
            _remove_orphan_stage_dirs(style_dir, asset.slot_position)
            return self._ingest_locked(asset, root, style_dir, slot_dir)

    def _ingest_locked(
        self, asset: VerifiedMediaAsset, root: Path, style_dir: Path, slot_dir: Path
    ) -> IngestedMedia:
        metadata = self._workspace.drive_file_metadata(asset.drive_file_id)
        if metadata.get("id") != asset.drive_file_id:
            raise SourceIngestError("Drive metadata identity differs from the approved source record")
        capabilities = metadata.get("capabilities")
        if not isinstance(capabilities, Mapping) or capabilities.get("canDownload") is not True:
            raise SourceIngestError("approved Drive file is not currently downloadable")
        mime_type = metadata.get("mimeType")
        if not isinstance(mime_type, str) or not mime_type.startswith(("video/", "audio/")):
            raise SourceIngestError("source media must be an audio or video file")
        name = metadata.get("name")
        if not isinstance(name, str) or not name.strip() or len(name) > 255:
            raise SourceIngestError("Drive source filename is missing or invalid")
        if "/" in name or "\\" in name or any(ord(char) < 32 for char in name):
            raise SourceIngestError("Drive source filename contains unsafe characters")
        size = _metadata_size(metadata.get("size"))
        if size > self._max_file_bytes:
            raise SourceIngestError("source media exceeds the configured file-size cap")
        expected_sha = asset.expected_sha256
        if expected_sha is not None and (
            not isinstance(expected_sha, str) or not _SHA256.fullmatch(expected_sha)
        ):
            raise ValueError("expected_sha256 must contain exactly 64 hexadecimal characters")
        if slot_dir.exists() or slot_dir.is_symlink():
            self._stored_bytes(root)
            return self._reuse_existing_slot(
                asset, slot_dir, name=name, mime_type=mime_type, size=size,
                metadata_md5=metadata.get("md5Checksum"), expected_sha=expected_sha,
            )
        if self._stored_bytes(root) + size > self._max_total_bytes:
            raise SourceIngestError("source media would exceed the configured asset-store cap")
        staged_dir = Path(tempfile.mkdtemp(prefix=f".slot_{asset.slot_position:02d}-", dir=style_dir))
        os.chmod(staged_dir, 0o700)
        suffix = Path(name).suffix
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", suffix):
            suffix = ".bin"
        destination_path = staged_dir / f"source{suffix.lower()}"
        try:
            fd = os.open(destination_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
            with os.fdopen(fd, "wb") as stream:
                actual_size, digest, md5 = self._media.download(
                    asset.drive_file_id, stream, self._max_file_bytes
                )
                stream.flush()
                os.fsync(stream.fileno())
            if actual_size != size:
                raise SourceIngestError("downloaded byte count differs from verified Drive metadata")
            if expected_sha and digest.lower() != expected_sha.lower():
                raise SourceIngestError("downloaded source media does not match the approved SHA-256")
            expected_md5 = metadata.get("md5Checksum")
            if expected_md5 and (not isinstance(expected_md5, str) or md5.lower() != expected_md5.lower()):
                raise SourceIngestError("downloaded source media does not match Drive's checksum")
            receipt = {
                "receipt_version": 1,
                "content_id": asset.content_id,
                "style_id": asset.style_id,
                "slot_position": asset.slot_position,
                "drive_file_id": asset.drive_file_id,
                "source_name": name,
                "mime_type": mime_type,
                "size_bytes": actual_size,
                "sha256": digest,
                "md5_checksum": md5,
                "approval_reference": asset.approval_reference,
                "source_revision": asset.source_revision,
                "schema_digest": asset.schema_digest,
                "source_row_sha256": asset.source_row_sha256,
                "verification_reference": asset.verification_reference,
                "registry_range": asset.registry_range,
            }
            receipt_path = staged_dir / "source-receipt.json"
            with receipt_path.open("x", encoding="utf-8") as stream:
                json.dump(receipt, stream, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
                stream.write("\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.chmod(receipt_path, 0o600)
            if self._stored_bytes(root) > self._max_total_bytes:
                raise SourceIngestError("ingested media would exceed the configured asset-store cap")
            os.rename(staged_dir, slot_dir)
            final_path = slot_dir / destination_path.name
            return IngestedMedia(
                asset.content_id, asset.style_id, asset.slot_position, asset.drive_file_id,
                final_path, actual_size, digest, asset.approval_reference, asset.source_revision,
                asset.schema_digest, asset.source_row_sha256, asset.verification_reference,
            )
        except Exception:
            if staged_dir.exists():
                for child in staged_dir.iterdir():
                    if child.is_file() and not child.is_symlink():
                        child.unlink()
                staged_dir.rmdir()
            raise

    def _reuse_existing_slot(
        self,
        asset: VerifiedMediaAsset,
        slot_dir: Path,
        *,
        name: str,
        mime_type: str,
        size: int,
        metadata_md5: Any,
        expected_sha: str | None,
    ) -> IngestedMedia:
        if slot_dir.is_symlink() or not slot_dir.is_dir():
            raise SourceIngestError("existing ingestion slot is not a regular directory")
        _require_private_directory(slot_dir, "existing ingestion slot")
        suffix = Path(name).suffix
        if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", suffix):
            suffix = ".bin"
        source_path = slot_dir / f"source{suffix.lower()}"
        receipt_path = slot_dir / "source-receipt.json"
        children = tuple(slot_dir.iterdir())
        if len(children) != 2 or {child.name for child in children} != {
            source_path.name, receipt_path.name,
        }:
            raise SourceIngestError("existing ingestion slot contains unexpected files")
        for path in (source_path, receipt_path):
            if path.is_symlink() or not path.is_file():
                raise SourceIngestError("existing ingestion slot contains a non-regular file")
            if not stat.S_ISREG(path.stat(follow_symlinks=False).st_mode):
                raise SourceIngestError("existing ingestion slot contains a non-regular file")
            file_stat = path.stat(follow_symlinks=False)
            if file_stat.st_uid != os.geteuid() or file_stat.st_nlink != 1 or file_stat.st_mode & 0o077:
                raise SourceIngestError("existing ingestion slot files must be private and owned by this user")
        if source_path.stat().st_size != size or size > self._max_file_bytes:
            raise SourceIngestError("existing source file size differs from current Drive metadata")
        if receipt_path.stat().st_size > 16_384:
            raise SourceIngestError("existing source receipt is oversized")
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            raise SourceIngestError("existing source receipt is unreadable") from None
        expected_fields = {
            "receipt_version", "content_id", "style_id", "slot_position",
            "drive_file_id", "source_name", "mime_type", "size_bytes", "sha256",
            "md5_checksum", "approval_reference", "source_revision", "schema_digest",
            "source_row_sha256", "verification_reference", "registry_range",
        }
        if not isinstance(receipt, dict) or set(receipt) != expected_fields:
            raise SourceIngestError("existing source receipt does not match the current receipt schema")
        expected_values = {
            "receipt_version": 1,
            "content_id": asset.content_id,
            "style_id": asset.style_id,
            "slot_position": asset.slot_position,
            "drive_file_id": asset.drive_file_id,
            "source_name": name,
            "mime_type": mime_type,
            "size_bytes": size,
            "approval_reference": asset.approval_reference,
            "source_revision": asset.source_revision,
            "schema_digest": asset.schema_digest,
            "source_row_sha256": asset.source_row_sha256,
            "verification_reference": asset.verification_reference,
            "registry_range": asset.registry_range,
        }
        if any(receipt.get(key) != value for key, value in expected_values.items()):
            raise SourceIngestError("existing source receipt differs from the current verified media row")
        digest = receipt.get("sha256")
        stored_md5 = receipt.get("md5_checksum")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise SourceIngestError("existing source receipt contains an invalid SHA-256")
        if not isinstance(stored_md5, str) or not _MD5.fullmatch(stored_md5):
            raise SourceIngestError("existing source receipt contains an invalid MD5")
        if expected_sha and digest.lower() != expected_sha.lower():
            raise SourceIngestError("existing source receipt differs from the approved SHA-256")
        if metadata_md5 is not None:
            if not isinstance(metadata_md5, str) or not _MD5.fullmatch(metadata_md5):
                raise SourceIngestError("current Drive metadata contains an invalid MD5")
            if stored_md5.lower() != metadata_md5.lower():
                raise SourceIngestError("existing source receipt differs from current Drive metadata")
        elif not expected_sha:
            raise SourceIngestError(
                "cannot reconcile an existing slot without a current Drive MD5 or approved SHA-256"
            )
        actual_sha, actual_md5, actual_size = _file_digests(source_path, byte_limit=size)
        if actual_size != size:
            raise SourceIngestError("existing source media changed while it was being verified")
        if actual_sha.lower() != digest.lower() or actual_md5.lower() != stored_md5.lower():
            raise SourceIngestError("existing source media bytes do not match their receipt")
        return IngestedMedia(
            asset.content_id, asset.style_id, asset.slot_position, asset.drive_file_id,
            source_path, size, actual_sha, asset.approval_reference, asset.source_revision,
            asset.schema_digest, asset.source_row_sha256, asset.verification_reference,
        )

    def _prepare_root(self) -> Path:
        for path in (self._root, *self._root.parents):
            if path.exists() and path.is_symlink():
                raise SourceIngestError("asset store path must not contain symlinks")
        self._root.mkdir(parents=True, exist_ok=True)
        root = self._root.resolve(strict=True)
        if not root.is_dir():
            raise SourceIngestError("asset store root is not a directory")
        _require_private_directory(root, "asset store root")
        return root

    def _safe_directory(self, path: Path, root: Path) -> Path:
        if path.exists() and path.is_symlink():
            raise SourceIngestError("asset store contains a symlink directory")
        path.mkdir(mode=0o700, exist_ok=True)
        resolved = path.resolve(strict=True)
        if not resolved.is_relative_to(root) or not resolved.is_dir():
            raise SourceIngestError("asset store path escaped its configured root")
        if path.is_symlink():
            raise SourceIngestError("asset store contains a symlink directory")
        _require_private_directory(resolved, "asset store content/style directory")
        return resolved

    def _stored_bytes(self, root: Path) -> int:
        total = 0
        for path in root.rglob("*"):
            if path.is_symlink():
                raise SourceIngestError("asset store contains a symlink")
            if path.is_file():
                mode = path.stat(follow_symlinks=False).st_mode
                if not stat.S_ISREG(mode):
                    raise SourceIngestError("asset store contains a non-regular file")
                total += path.stat(follow_symlinks=False).st_size
                if total > self._max_total_bytes:
                    raise SourceIngestError("asset store already exceeds its configured cap")
        return total


def _validate_asset(asset: VerifiedMediaAsset) -> None:
    if not isinstance(asset, VerifiedMediaAsset) or not asset.is_registry_verified():
        raise SourceIngestError("source asset must come from a verified live CCE slot map")
    for label, value in (("content_id", asset.content_id), ("style_id", asset.style_id)):
        if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value):
            raise ValueError(f"{label} is malformed")
    if asset.style_id not in {"STYLE_01", "STYLE_02", "STYLE_03", "STYLE_04"}:
        raise ValueError("style_id must identify one of the four approved styles")
    if not isinstance(asset.slot_position, int) or isinstance(asset.slot_position, bool) or asset.slot_position not in range(1, 9):
        raise ValueError("slot_position must be an integer from 1 through 8")
    if not isinstance(asset.drive_file_id, str) or not _RESOURCE_ID.fullmatch(asset.drive_file_id):
        raise ValueError("drive_file_id is malformed")
    for label, value in (("approval_reference", asset.approval_reference),
                         ("source_revision", asset.source_revision)):
        if not isinstance(value, str) or not value.strip() or len(value) > 512:
            raise ValueError(f"{label} is required")


def _require_private_directory(path: Path, label: str) -> None:
    info = path.stat(follow_symlinks=False)
    if (
        not stat.S_ISDIR(info.st_mode)
        or info.st_uid != os.geteuid()
        or stat.S_IMODE(info.st_mode) != 0o700
    ):
        raise SourceIngestError(f"{label} must be owned by this user with mode 0700")


def _metadata_size(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        raise SourceIngestError("Drive metadata does not contain a valid file size")
    text = str(value)
    if not text.isascii() or not text.isdigit() or int(text) <= 0:
        raise SourceIngestError("Drive metadata does not contain a positive file size")
    return int(text)


def _file_digests(path: Path, *, byte_limit: int) -> tuple[str, str, int]:
    sha256 = hashlib.sha256()
    md5 = hashlib.md5(usedforsecurity=False)
    fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
    total = 0
    with os.fdopen(fd, "rb") as stream:
        file_stat = os.fstat(stream.fileno())
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_size > byte_limit:
            raise SourceIngestError("existing source file is not a bounded regular file")
        while True:
            block = stream.read(min(_MAX_CHUNK_BYTES, byte_limit - total + 1))
            if not block:
                break
            total += len(block)
            if total > byte_limit:
                raise SourceIngestError("existing source file changed beyond its verified size")
            sha256.update(block)
            md5.update(block)
    return sha256.hexdigest(), md5.hexdigest(), total


@contextmanager
def _slot_lock(path: Path):
    """Serialize compliant processes on one physical slot; OS releases on exit."""
    flags = os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0)
    try:
        fd = os.open(path, flags, 0o600)
    except OSError:
        raise SourceIngestError("cannot safely open the per-slot ingestion lock") from None
    locked = False
    try:
        file_stat = os.fstat(fd)
        if not stat.S_ISREG(file_stat.st_mode) or file_stat.st_nlink != 1 or file_stat.st_uid != os.geteuid():
            raise SourceIngestError("per-slot ingestion lock is not a regular file")
        os.fchmod(fd, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        locked = True
        yield
    finally:
        try:
            if locked:
                fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


def _remove_orphan_stage_dirs(style_dir: Path, slot_position: int) -> None:
    """Remove only known flat partial-download stages while holding the slot lock."""
    prefix = f".slot_{slot_position:02d}-"
    for staged_dir in tuple(style_dir.iterdir()):
        if not staged_dir.name.startswith(prefix):
            continue
        if staged_dir.is_symlink() or not staged_dir.is_dir():
            raise SourceIngestError("orphan ingestion stage is not a regular directory")
        _require_private_directory(staged_dir, "orphan ingestion stage")
        children = tuple(staged_dir.iterdir())
        for child in children:
            if child.is_symlink() or not child.is_file():
                raise SourceIngestError("orphan ingestion stage contains an unsafe entry")
            if child.name != "source-receipt.json" and not re.fullmatch(
                r"source\.[A-Za-z0-9]{1,10}", child.name
            ):
                raise SourceIngestError("orphan ingestion stage contains an unexpected file")
            if not stat.S_ISREG(child.stat(follow_symlinks=False).st_mode):
                raise SourceIngestError("orphan ingestion stage contains a non-regular file")
            child_stat = child.stat(follow_symlinks=False)
            if child_stat.st_uid != os.geteuid() or child_stat.st_mode & 0o077:
                raise SourceIngestError("orphan ingestion stage files must be private and owned by this user")
        for child in children:
            child.unlink()
        staged_dir.rmdir()
