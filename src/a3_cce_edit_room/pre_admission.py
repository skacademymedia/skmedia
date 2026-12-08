"""Source-independent pre-upload and worker admission for prepared candidates.

This boundary accepts already verified manifests and local assets. It does not
resolve Google registries, authenticate approvals, or decide source eligibility.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import hmac
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
from typing import Any, Callable, Mapping, Protocol, Sequence

from .batch import BatchContractError, validate_batch_manifests
from .v3_media_limits import (
    MAX_AGGREGATE_CLIP_BYTES,
    MAX_CLIP_BYTES,
    MAX_NARRATION_BYTES,
    MAX_NARRATION_DURATION_SECONDS,
)
from .worker_client import AssetUploadReceipt, BatchSubmissionReceipt


_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_SAFE_SUFFIX = re.compile(r"^\.[A-Za-z0-9]{1,16}$")


class PreAdmissionError(RuntimeError):
    """Candidate inputs or worker receipts failed pre-admission verification."""


@dataclass(frozen=True)
class PreparedContentCandidate:
    """Already approved, immutable source result prepared for worker upload."""

    content_id: str
    offer_id: str
    edit_revision: str
    manifests: Sequence[Mapping[str, Any]]
    asset_root: str | Path


class WorkerUploadAndAdmission(Protocol):
    def upload_asset(
        self, content_id: str, filename: str, local_file: str | Path, *,
        expected_sha256: str, asset_root: str | Path,
    ) -> AssetUploadReceipt: ...

    def submit_batch(
        self, manifests: list[Mapping[str, Any]] | tuple[Mapping[str, Any], ...], *,
        edit_revision: str,
    ) -> BatchSubmissionReceipt: ...


@dataclass(frozen=True)
class PreAdmissionResult:
    admission: BatchSubmissionReceipt
    uploaded_assets: tuple[AssetUploadReceipt, ...]
    remote_manifests_json: str

    @property
    def manifests(self) -> tuple[Mapping[str, Any], ...]:
        """Return a fresh copy of the exact flat-path manifests submitted."""
        values = json.loads(self.remote_manifests_json)
        return tuple(values)


@dataclass(frozen=True)
class _AssetPlan:
    local_path: Path
    filename: str
    sha256: str
    size_bytes: int
    role: str


def preupload_and_submit(
    candidate: PreparedContentCandidate,
    worker_client: WorkerUploadAndAdmission,
    *,
    media_verifier: Callable[[Path, str], None] | None = None,
) -> PreAdmissionResult:
    """Verify all 26 local assets, upload them sequentially, then submit batch.

    All candidate and on-disk validation completes before the first worker call.
    The worker route accepts one flat filename below CONTENT_ID, so nested local
    paths are deterministically rewritten in a copied manifest. Export paths
    remain exactly as supplied. Unknown admission outcomes are propagated by
    the client; this function makes no persistence or reconciliation claim.
    """
    root = _private_asset_root(candidate.asset_root)
    if not isinstance(candidate.content_id, str) or not _IDENTIFIER.fullmatch(candidate.content_id):
        raise PreAdmissionError("candidate content_id is malformed")
    if not isinstance(candidate.offer_id, str) or not candidate.offer_id.strip():
        raise PreAdmissionError("candidate offer_id is required")
    if not isinstance(candidate.edit_revision, str) or not candidate.edit_revision.strip():
        raise PreAdmissionError("candidate edit_revision is required")

    try:
        local_manifests = validate_batch_manifests(deepcopy(candidate.manifests))
    except (BatchContractError, TypeError, ValueError) as exc:
        raise PreAdmissionError(f"candidate manifests are invalid ({type(exc).__name__})") from None
    if any(item["content_id"] != candidate.content_id or item["offer_id"] != candidate.offer_id
           for item in local_manifests):
        raise PreAdmissionError("candidate identity differs from the four style manifests")

    expected_by_path: dict[str, str] = {}
    role_by_path: dict[str, str] = {}

    def add_reference(raw_path: Any, digest: Any, role: str) -> None:
        if not isinstance(raw_path, str) or not raw_path.strip():
            raise PreAdmissionError(f"candidate {role} path is missing")
        if not isinstance(digest, str) or not _SHA256.fullmatch(digest):
            raise PreAdmissionError(f"candidate {role} digest is invalid")
        rel = PurePosixPath(raw_path)
        if (rel.is_absolute() or "\\" in raw_path or ":" in raw_path
                or not rel.parts or any(part in {"", ".", ".."} for part in rel.parts)):
            raise PreAdmissionError(f"candidate {role} path is unsafe")
        normalized = rel.as_posix()
        prior_digest = expected_by_path.get(normalized)
        prior_role = role_by_path.get(normalized)
        if prior_digest is not None and (prior_digest != digest or prior_role != role):
            raise PreAdmissionError("one local asset path has conflicting digest or media role")
        expected_by_path[normalized] = digest
        role_by_path[normalized] = role

    clip_paths: set[str] = set()
    for manifest in local_manifests:
        for slot in manifest["slots"]:
            if slot["occupied"]:
                clip = slot["clip"]
                add_reference(clip["path"], clip["sha256"], "clip")
                clip_paths.add(PurePosixPath(clip["path"]).as_posix())
        audio = manifest["shared_media"]["audio"]
        subtitle = manifest["shared_media"]["subtitle"]
        add_reference(audio["path"], audio["sha256"], "narration")
        add_reference(subtitle["path"], subtitle["sha256"], "subtitle")
    if len(clip_paths) != 24 or len(expected_by_path) != 26:
        raise PreAdmissionError("candidate must resolve to 24 clips, one shared audio file, and one subtitle")

    plans: list[_AssetPlan] = []
    remote_by_local_path: dict[str, str] = {}
    filename_to_local: dict[str, str] = {}
    aggregate_clip_bytes = 0
    for relative, digest in sorted(expected_by_path.items()):
        local = _verified_local_asset(root, relative, digest)
        size_bytes = local.stat().st_size
        role = role_by_path[relative]
        if role == "clip":
            if size_bytes > MAX_CLIP_BYTES:
                raise PreAdmissionError("candidate clip exceeds the 25 MiB per-clip limit")
            aggregate_clip_bytes += size_bytes
        elif role == "narration" and size_bytes > MAX_NARRATION_BYTES:
            raise PreAdmissionError("candidate narration exceeds the 20 MiB narration limit")
        suffix = PurePosixPath(relative).suffix.lower()
        if suffix and not _SAFE_SUFFIX.fullmatch(suffix):
            suffix = ""
        filename = "a" + hashlib.sha256(relative.encode("utf-8")).hexdigest() + suffix
        prior = filename_to_local.get(filename)
        if prior is not None and prior != relative:
            raise PreAdmissionError("deterministic worker filename collision")
        filename_to_local[filename] = relative
        remote_by_local_path[relative] = f"{candidate.content_id}/{filename}"
        plans.append(_AssetPlan(local, filename, digest, size_bytes, role))
    if len(plans) != 26:
        raise PreAdmissionError("candidate asset plan must contain exactly 26 unique files")
    if aggregate_clip_bytes > MAX_AGGREGATE_CLIP_BYTES:
        raise PreAdmissionError("candidate aggregate 24-clip size exceeds 600 MiB")

    verifier = media_verifier or _verify_v3_media_asset
    if not callable(verifier):
        raise PreAdmissionError("media verifier must be callable")
    for plan in plans:
        try:
            verifier(plan.local_path, plan.role)
        except PreAdmissionError:
            raise
        except Exception as exc:
            raise PreAdmissionError(f"candidate {plan.role} media preflight failed ({type(exc).__name__})") from None

    remote_manifests = deepcopy(list(local_manifests))
    for manifest in remote_manifests:
        for slot in manifest["slots"]:
            if slot["occupied"]:
                clip = slot["clip"]
                clip["path"] = remote_by_local_path[PurePosixPath(clip["path"]).as_posix()]
        manifest["shared_media"]["audio"]["path"] = remote_by_local_path[
            PurePosixPath(manifest["shared_media"]["audio"]["path"]).as_posix()
        ]
        manifest["shared_media"]["subtitle"]["path"] = remote_by_local_path[
            PurePosixPath(manifest["shared_media"]["subtitle"]["path"]).as_posix()
        ]
    try:
        remote_manifests = list(validate_batch_manifests(remote_manifests))
    except (BatchContractError, TypeError, ValueError) as exc:
        raise PreAdmissionError(f"remapped worker manifests are invalid ({type(exc).__name__})") from None

    receipts: list[AssetUploadReceipt] = []
    for plan in plans:
        receipt = worker_client.upload_asset(
            candidate.content_id, plan.filename, plan.local_path,
            expected_sha256=plan.sha256, asset_root=root,
        )
        if (not isinstance(receipt, AssetUploadReceipt)
                or receipt.content_id != candidate.content_id
                or receipt.filename != plan.filename
                or receipt.sha256 != plan.sha256
                or type(receipt.size_bytes) is not int
                or receipt.size_bytes != plan.size_bytes
                or type(receipt.reused) is not bool):
            raise PreAdmissionError("worker asset receipt does not match its verified local asset")
        receipts.append(receipt)

    admission = worker_client.submit_batch(remote_manifests, edit_revision=candidate.edit_revision)
    if (not isinstance(admission, BatchSubmissionReceipt)
            or admission.content_id != candidate.content_id
            or admission.offer_id != candidate.offer_id):
        raise PreAdmissionError("worker batch receipt differs from the prepared candidate identity")
    return PreAdmissionResult(
        admission=admission,
        uploaded_assets=tuple(receipts),
        remote_manifests_json=json.dumps(
            remote_manifests, ensure_ascii=False, sort_keys=True,
            separators=(",", ":"), allow_nan=False,
        ),
    )


def _private_asset_root(value: str | Path) -> Path:
    root_input = Path(value)
    if root_input.is_symlink() or not root_input.is_dir():
        raise PreAdmissionError("asset_root must be an existing non-symlink directory")
    try:
        absolute = Path(os.path.abspath(root_input))
        root = root_input.resolve(strict=True)
        info = root.lstat()
    except OSError:
        raise PreAdmissionError("asset_root is unavailable") from None
    if (absolute != root or not stat.S_ISDIR(info.st_mode)
            or info.st_uid != os.getuid() or stat.S_IMODE(info.st_mode) != 0o700):
        raise PreAdmissionError("asset_root must be UID-owned with mode 0700 and no symlink components")
    return root


def _verified_local_asset(root: Path, relative: str, expected_sha256: str) -> Path:
    path = root
    parts = PurePosixPath(relative).parts
    try:
        for index, part in enumerate(parts):
            path = path / part
            info = path.lstat()
            if stat.S_ISLNK(info.st_mode):
                raise PreAdmissionError("candidate asset path contains a symlink")
            if index < len(parts) - 1 and not stat.S_ISDIR(info.st_mode):
                raise PreAdmissionError("candidate asset parent is not a directory")
        resolved = path.resolve(strict=True)
    except PreAdmissionError:
        raise
    except OSError:
        raise PreAdmissionError("candidate asset is missing or unreadable") from None
    if not resolved.is_relative_to(root) or resolved != path or not stat.S_ISREG(path.lstat().st_mode):
        raise PreAdmissionError("candidate asset is not a regular file inside asset_root")
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError:
        raise PreAdmissionError("candidate asset is unreadable") from None
    if not hmac.compare_digest(digest.hexdigest(), expected_sha256):
        raise PreAdmissionError("candidate asset bytes differ from the manifest SHA-256")
    if path.stat().st_size <= 0:
        raise PreAdmissionError("candidate asset is empty")
    return path


def _verify_v3_media_asset(path: Path, role: str) -> None:
    """Probe candidate bytes before upload using the bounded worker helpers."""
    if role == "subtitle":
        return
    from .jobs import (
        JobError,
        probe_decoded_video_frames,
        probe_source_media,
        validate_decoded_source_frames,
        validate_source_video_profile,
        verify_source_video_decode,
    )

    probe = probe_source_media(path)
    streams = probe.get("streams")
    if not isinstance(streams, list):
        raise PreAdmissionError("media probe did not return source streams")
    if role == "narration":
        audio = [stream for stream in streams
                 if isinstance(stream, Mapping) and stream.get("codec_type") == "audio"]
        if len(audio) != 1:
            raise PreAdmissionError("prepared narration must contain exactly one audio stream")
        duration = audio[0].get("duration_seconds")
        if (not isinstance(duration, (int, float)) or isinstance(duration, bool)
                or not 0 < float(duration) <= MAX_NARRATION_DURATION_SECONDS):
            raise PreAdmissionError("measured narration exceeds the V3 30 second duration limit")
        return
    if role != "clip":
        raise PreAdmissionError("candidate asset role is unknown")

    videos = [stream for stream in streams
              if isinstance(stream, Mapping) and stream.get("codec_type") == "video"]
    if len(videos) != 1:
        raise PreAdmissionError("each candidate clip must contain exactly one video stream")
    video = videos[0]
    profile = validate_source_video_profile(video, slot_id=path.name)
    frames = probe_decoded_video_frames(path, frame_output_limit_bytes=1_048_576)
    try:
        validate_decoded_source_frames(video, frames, slot_id=path.name)
    except JobError as exc:
        raise PreAdmissionError(str(exc)) from None
    try:
        verify_source_video_decode(path, timeout_seconds=300.0)
    except JobError as exc:
        raise PreAdmissionError(f"full source video decode failed ({type(exc).__name__})") from None
