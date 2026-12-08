"""Fail-closed integration of admitted worker batches, Drive, and Posting Engine.

This module supplies orchestration only. It contains no HTTP/auth client,
source-registry schema, Drive link construction, or implicit Owner authority.
The ``WorkerAPIClient`` protocol maps the existing durable worker routes
(``GET /v1/batches/{id}``, resume, job status/run, artifact download) into these
narrow values. Production implementations and all effect verifiers are injected.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import time as time_module
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Any, Mapping, Protocol, Sequence

from .audio import AudioPreparationReport
from .batch import validate_batch_manifests
from .calendar import STYLES, STYLE_TIME_MAP, build_assignments
from .drive_delivery import DeliveryReceipt, GoogleDriveDelivery
from .subtitles import align_approved_text, render_ass
from .posting_registry import (
    BatchReceipt,
    PreparedBatch,
    PostingRegistryAdapter,
    ReleaseGate,
    ReleaseVerifier,
)


_BATCH_ID = re.compile(r"^erb-[0-9a-f]{32}$")
_JOB_ID = re.compile(r"^er-[0-9a-f]{32}$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_FINAL_STAGE = "render_05"


class ControllerError(RuntimeError):
    """Fail-closed orchestration error; safe to report without secrets."""


class ControllerBlocked(ControllerError):
    """Required accepted input, effect authority, or capability is unavailable."""


class WorkerAPIClient(Protocol):
    """Narrow mapping over the existing durable worker API routes.

    Map the existing routes as follows: ``GET /v1/batches/{id}`` supplies the
    durable fields ``batch_id``, ``content_id``, ``offer_id``, ``original_run_date``,
    ``target_date``, ``edit_revision``, ``eligible``, ``manifest_sha256``, and a
    style-keyed ``jobs`` map; map ``original_run_date`` to
    ``original_run_date_ist`` here. Resume with ``POST /v1/batches/{id}/resume``
    then reread the same batch. Use ``GET /v1/jobs/{id}``,
    ``POST /v1/jobs/{id}/run``, and ``GET /v1/jobs/{id}/artifact`` for child
    work. ``download_artifact`` must save the exact bytes received from the
    verified artifact endpoint and return its response digest and byte count.
    Implementations must use configured TLS/auth and reconcile uncertain run
    responses by status before any retry.
    """

    def get_batch(self, batch_id: str) -> "AdmittedBatch": ...

    def resume_batch(self, batch_id: str) -> None: ...

    def get_job(self, job_id: str) -> Mapping[str, Any]: ...

    def run_job(self, job_id: str) -> Mapping[str, Any]: ...

    def download_artifact(self, job_id: str) -> "ArtifactDownload": ...


class ApprovedInputProvider(Protocol):
    """Resolve approved records and prepared narration; implementation owns schemas/auth.

    The provider must call the existing ``audio.prepare_audio`` on the approved
    immutable narration and provide its report. It must also provide the exact
    approved Audio Doc plus per-word ASR timings for the prepared audio. This
    controller uses ``subtitles.align_approved_text``; it does not bundle or
    invoke speech recognition, transcribe, or invent a caption/timestamp.
    """

    def load_approved_inputs(self, batch_id: str) -> "ApprovedBatchInputs": ...


class VerifiedDriveLinkResolver(Protocol):
    """Resolve an already uploaded file to a consumer-tested downloadable link."""

    def resolve_verified_link(
        self, *, drive_file_id: str, folder_id: str, expected_sha256: str
    ) -> "VerifiedDriveLink": ...


class ProductionEffectVerifier(Protocol):
    """Check exact Owner authority before reserved production external effects."""

    def verify_drive_upload(
        self, inputs: "ApprovedBatchInputs", artifacts: Mapping[str, "ArtifactDownload"]
    ) -> bool: ...

    def verify_registry_prepare(
        self,
        inputs: "ApprovedBatchInputs",
        receipts: Mapping[str, DeliveryReceipt],
        links: Mapping[str, "VerifiedDriveLink"],
    ) -> bool: ...


@dataclass(frozen=True)
class AdmittedBatch:
    batch_id: str
    content_id: str
    offer_id: str
    original_run_date_ist: str
    target_date: str
    edit_revision: str
    eligible: bool
    manifest_sha256: str
    jobs: Mapping[str, Mapping[str, Any]]
    status: str


@dataclass(frozen=True)
class ApprovedBatchInputs:
    """Narrow approved-input handoff; not a source-registry schema."""

    batch_id: str
    content_id: str
    offer_id: str
    original_run_date_ist: str
    target_date: str
    edit_revision: str
    manifests: Sequence[Mapping[str, Any]]
    approved: bool
    approval_reference: str
    source_revision: str
    drive_folder_id: str
    drive_name_by_style: Mapping[str, str]
    content_name_by_style: Mapping[str, str]
    caption: str
    cta: str
    hashtags: str
    staging_status: str
    music_by_style: Mapping[str, str] | None = None
    audio_preparation: AudioPreparationReport | None = None
    approved_audio_doc_text: str = ""
    approved_script_doc_text: str = ""
    asr_word_timings: Sequence[Mapping[str, Any]] = ()
    asr_timing_basis: str = ""
    subtitle_font_name: str = ""
    subtitle_font_size: int = 0


@dataclass(frozen=True)
class ArtifactDownload:
    path: Path
    sha256: str
    size_bytes: int


@dataclass(frozen=True)
class VerifiedDriveLink:
    drive_file_id: str
    url: str
    sha256: str
    download_verified: bool


@dataclass(frozen=True)
class MediaDelivery:
    style_id: str
    job_id: str
    artifact: ArtifactDownload
    drive_receipt: DeliveryReceipt
    link: VerifiedDriveLink


@dataclass(frozen=True)
class WorkflowResult:
    batch_id: str
    content_id: str
    offer_id: str
    original_run_date_ist: str
    target_date: str
    status: str
    media: tuple[MediaDelivery, ...] = ()
    prepared_batch: PreparedBatch | None = None
    posting_receipt: BatchReceipt | None = None


class EditRoomController:
    """Execute only the supplied, durable batch ID in strict four-style order."""

    def __init__(
        self,
        *,
        worker: WorkerAPIClient | None,
        inputs: ApprovedInputProvider | None,
        drive: GoogleDriveDelivery | None,
        link_resolver: VerifiedDriveLinkResolver | None,
        registry: PostingRegistryAdapter | None,
        effect_verifier: ProductionEffectVerifier | None,
        release_verifier: ReleaseVerifier | None = None,
        max_status_polls: int = 200,
        poll_interval_seconds: float = 5.0,
        sleeper=time_module.sleep,
    ) -> None:
        required = {
            "durable worker API client": worker,
            "approved input provider": inputs,
            "Google Drive delivery client": drive,
            "verified Drive link resolver": link_resolver,
            "Posting Registry adapter": registry,
        }
        missing = [name for name, value in required.items() if value is None]
        if missing:
            raise ControllerBlocked("missing injected capability: " + ", ".join(missing))
        if (type(max_status_polls) is not int or not 1 <= max_status_polls <= 240
                or not 0 < poll_interval_seconds <= 60):
            raise ValueError("poll bounds must be 1-240 polls and an interval from 0 to 60 seconds")
        self._worker = worker
        self._inputs = inputs
        self._drive = drive
        self._link_resolver = link_resolver
        self._registry = registry
        self._effect_verifier = effect_verifier
        self._release_verifier = release_verifier
        self._max_polls = max_status_polls
        self._poll_interval = poll_interval_seconds
        self._sleep = sleeper

    def execute(self, batch_id: str) -> WorkflowResult:
        """Render four serial jobs, upload four accepted outputs and stage 16 rows.

        This requires a previously admitted batch ID and never admits today's
        date or generates a new identity. All four outputs are uploaded before
        registry preparation. No release or direct publication occurs here.
        """
        if not isinstance(batch_id, str) or not _BATCH_ID.fullmatch(batch_id):
            raise ValueError("an existing durable batch_id is required")
        assert self._worker is not None
        assert self._inputs is not None
        assert self._drive is not None
        assert self._link_resolver is not None
        assert self._registry is not None
        if self._effect_verifier is None:
            raise ControllerBlocked("Owner effect verifier is required for Drive and registry mutations")

        admitted = self._worker.get_batch(batch_id)
        _validate_admitted(batch_id, admitted)
        if not admitted.eligible:
            return WorkflowResult(
                batch_id, admitted.content_id, admitted.offer_id,
                admitted.original_run_date_ist, admitted.target_date, "SKIPPED",
            )
        admitted = self._wait_until_batch_ready(admitted)
        if not admitted.eligible:
            return WorkflowResult(
                batch_id, admitted.content_id, admitted.offer_id,
                admitted.original_run_date_ist, admitted.target_date, "SKIPPED",
            )

        approved = self._inputs.load_approved_inputs(batch_id)
        _validate_approved(admitted, approved)
        manifests = validate_batch_manifests(approved.manifests)
        _verify_narration_inputs(approved, manifests)
        expected_manifest_sha = _manifest_digest(manifests)
        if expected_manifest_sha != admitted.manifest_sha256:
            raise ControllerBlocked("approved inputs differ from the durable admitted manifest digest")

        jobs = admitted.jobs

        frozen_revision = f"{admitted.original_run_date_ist}:{approved.edit_revision}"
        artifact_by_style: dict[str, ArtifactDownload] = {}
        job_id_by_style: dict[str, str] = {}
        for style in STYLES:
            record = jobs[style]
            job_id = record.get("job_id") if isinstance(record, Mapping) else None
            if not isinstance(job_id, str) or not _JOB_ID.fullmatch(job_id):
                raise ControllerBlocked(f"durable job identity is invalid for {style}")
            job_id_by_style[style] = job_id
            final_status = self._run_one_serial(job_id, style, admitted.content_id, frozen_revision)
            artifact = self._worker.download_artifact(job_id)
            _verify_artifact(artifact, final_status, job_id, admitted.content_id, style, frozen_revision)
            artifact_by_style[style] = artifact

        receipts: dict[str, DeliveryReceipt] = {}
        links: dict[str, VerifiedDriveLink] = {}
        for style in STYLES:
            artifact = artifact_by_style[style]
            if self._effect_verifier.verify_drive_upload(approved, artifact_by_style) is not True:
                raise ControllerBlocked("Owner authority did not verify the four Drive uploads")
            upload_id = f"{batch_id}-{style.lower()}"
            receipt = self._drive.deliver(
                upload_id=upload_id,
                local_file=artifact.path,
                name=approved.drive_name_by_style[style],
                folder_id=approved.drive_folder_id,
                content_id=approved.content_id,
                style_id=style,
                edit_revision=frozen_revision,
                expected_sha256=artifact.sha256,
            )
            _verify_drive_receipt(
                receipt, upload_id, approved, style, frozen_revision, artifact
            )
            link = self._link_resolver.resolve_verified_link(
                drive_file_id=receipt.drive_file_id,
                folder_id=approved.drive_folder_id,
                expected_sha256=artifact.sha256,
            )
            _verify_link(link, receipt, artifact)
            receipts[style] = receipt
            links[style] = link

        if (
            len({receipt.drive_file_id for receipt in receipts.values()}) != 4
            or len({receipt.sha256 for receipt in receipts.values()}) != 4
        ):
            raise ControllerBlocked("the four style outputs must be distinct Drive files and byte identities")
        if self._effect_verifier.verify_registry_prepare(approved, receipts, links) is not True:
            raise ControllerBlocked("Owner authority did not verify the registry staging write")
        date_target = date.fromisoformat(admitted.target_date)
        assignments = build_assignments(
            content_id=approved.content_id,
            offer_id=approved.offer_id,
            target_date=date_target,
            style_time_map=STYLE_TIME_MAP,
            media_links={style: links[style].url for style in STYLES},
            caption=approved.caption,
            cta=approved.cta,
            hashtags=approved.hashtags,
        )
        prepared = self._registry.prepare_batch(
            assignments,
            content_name_by_style=approved.content_name_by_style,
            staging_status=approved.staging_status,
            music_by_style=approved.music_by_style,
        )
        _verify_prepared(prepared, approved, date_target, assignments)
        media = tuple(
            MediaDelivery(style, job_id_by_style[style], artifact_by_style[style],
                          receipts[style], links[style])
            for style in STYLES
        )
        return WorkflowResult(
            batch_id, approved.content_id, approved.offer_id,
            admitted.original_run_date_ist, admitted.target_date,
            "PREPARED", media, prepared,
        )

    def _wait_until_batch_ready(self, admitted: AdmittedBatch) -> AdmittedBatch:
        """Resume the same durable ID and poll within configured bounds."""
        assert self._worker is not None
        batch_id = admitted.batch_id
        if admitted.status == "READY" and set(admitted.jobs) == set(STYLES):
            return admitted
        if not admitted.eligible:
            return admitted
        if admitted.status not in {"PENDING", "PARTIAL", "READY"}:
            raise ControllerBlocked(f"durable batch has unsupported admission state {admitted.status}")
        for attempt in range(self._max_polls):
            # Admission is serialized by the worker. Reissuing the same-ID
            # resume lets a deferred batch claim the slot after another batch
            # finishes; the endpoint is durable and idempotent.
            try:
                self._worker.resume_batch(batch_id)
            except Exception as exc:
                raise ControllerBlocked(
                    f"durable batch {batch_id} could not be resumed ({type(exc).__name__})"
                ) from None
            try:
                current = self._worker.get_batch(batch_id)
            except Exception as exc:
                raise ControllerBlocked(
                    f"durable batch {batch_id} could not be polled ({type(exc).__name__})"
                ) from None
            _validate_admitted(batch_id, current)
            if not current.eligible:
                return current
            if current.status == "READY" and set(current.jobs) == set(STYLES):
                return current
            if current.status == "PARTIAL":
                raise ControllerBlocked(
                    f"durable batch {batch_id} remains PARTIAL after resume; "
                    "inspect the failed admission before trying again"
                )
            if current.status not in {"PENDING", "READY"}:
                raise ControllerBlocked(
                    f"durable batch {batch_id} returned unsupported state {current.status}"
                )
            if attempt + 1 < self._max_polls:
                self._sleep(self._poll_interval)
        raise ControllerBlocked(
            f"durable batch {batch_id} did not reach READY within the configured poll bound"
        )

    def _run_one_serial(
        self, job_id: str, style: str, content_id: str, frozen_revision: str
    ) -> Mapping[str, Any]:
        assert self._worker is not None
        current = self._worker.get_job(job_id)
        _validate_job(current, job_id, style, content_id, frozen_revision)
        state = current.get("state")
        if state == "PENDING":
            # If the request outcome is uncertain, stop. A resumed call first
            # re-reads status and will not reissue run for a RUNNING/SUCCEEDED job.
            self._worker.run_job(job_id)
        elif state not in {"RUNNING", "SUCCEEDED"}:
            raise ControllerBlocked(f"job {job_id} is {state!r}; automatic rerun is unsafe")

        for attempt in range(self._max_polls):
            current = self._worker.get_job(job_id)
            _validate_job(current, job_id, style, content_id, frozen_revision)
            state = current.get("state")
            if state == "SUCCEEDED":
                return current
            if state != "RUNNING":
                raise ControllerBlocked(f"job {job_id} left RUNNING as {state!r}")
            if attempt + 1 < self._max_polls:
                self._sleep(self._poll_interval)
        raise ControllerBlocked(f"job {job_id} did not finish within the configured poll bound")

    def release(self, result: WorkflowResult, gate: ReleaseGate) -> BatchReceipt:
        """Release only with an explicit batch gate and independently verified Owner authority."""
        if not isinstance(result, WorkflowResult) or result.status != "PREPARED" or result.prepared_batch is None:
            raise ControllerBlocked("a verified prepared batch is required before release")
        if not isinstance(gate, ReleaseGate):
            raise ControllerBlocked("an explicit Owner release gate is required")
        prepared = result.prepared_batch
        if (
            result.content_id != prepared.content_id
            or result.offer_id != prepared.offer_id
            or result.target_date != prepared.target_date.isoformat()
            or len(result.media) != 4
            or tuple(item.style_id for item in result.media) != STYLES
        ):
            raise ControllerBlocked("workflow result is not bound to its complete prepared four-style batch")
        receipt_ids: set[str] = set()
        media_links: dict[str, str] = {}
        for item in result.media:
            receipt = item.drive_receipt
            link = item.link
            if (
                not isinstance(receipt, DeliveryReceipt) or receipt.status != "accepted"
                or receipt.content_id != result.content_id or receipt.style_id != item.style_id
                or receipt.sha256 != item.artifact.sha256 or receipt.size != item.artifact.size_bytes
                or not isinstance(link, VerifiedDriveLink) or link.drive_file_id != receipt.drive_file_id
                or link.sha256 != receipt.sha256 or link.download_verified is not True
                or not link.url.strip()
            ):
                raise ControllerBlocked("workflow result contains an unverified media receipt/link")
            receipt_ids.add(receipt.drive_file_id)
            media_links[item.style_id] = link.url
        if len(receipt_ids) != 4 or len({item.artifact.sha256 for item in result.media}) != 4:
            raise ControllerBlocked("workflow result does not contain four distinct accepted media files")
        if any(
            row.get("media_link") != media_links.get(row.get("style_id"))
            for row in prepared.rows
        ):
            raise ControllerBlocked("prepared registry rows do not reference the accepted four media links")
        if self._release_verifier is None:
            raise ControllerBlocked("Owner release verifier is not configured")
        gate.validate(prepared)
        try:
            verified = self._release_verifier.verify_release(gate, prepared)
        except Exception as exc:
            raise ControllerBlocked(f"Owner release verification failed ({type(exc).__name__})") from None
        if verified is not True:
            raise ControllerBlocked("Owner release verifier rejected the explicit gate")
        assert self._registry is not None
        receipt = self._registry.release_batch(prepared, gate)
        return receipt


def _manifest_digest(manifests: Sequence[Mapping[str, Any]]) -> str:
    canonical = json.dumps(list(manifests), ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _validate_admitted(batch_id: str, admitted: AdmittedBatch) -> None:
    if not isinstance(admitted, AdmittedBatch) or admitted.batch_id != batch_id:
        raise ControllerBlocked("worker did not return the requested durable batch identity")
    if not isinstance(admitted.content_id, str) or not admitted.content_id.strip():
        raise ControllerBlocked("durable batch is missing CONTENT_ID")
    if not isinstance(admitted.offer_id, str) or not admitted.offer_id.strip():
        raise ControllerBlocked("durable batch is missing OFFER_ID")
    try:
        original = date.fromisoformat(admitted.original_run_date_ist)
        target = date.fromisoformat(admitted.target_date)
    except (TypeError, ValueError):
        raise ControllerBlocked("durable batch dates are malformed") from None
    if admitted.original_run_date_ist != original.isoformat() or admitted.target_date != target.isoformat():
        raise ControllerBlocked("durable batch dates must be canonical ISO dates")
    if target.toordinal() != original.toordinal() + 10:
        raise ControllerBlocked("durable target date is not the admitted D+10 date")
    if admitted.eligible and target.weekday() == 6:
        raise ControllerBlocked("durable batch is marked eligible for a Sunday target")
    if not isinstance(admitted.edit_revision, str) or not admitted.edit_revision.strip():
        raise ControllerBlocked("durable batch is missing its immutable edit revision")
    if not isinstance(admitted.manifest_sha256, str) or not _SHA256.fullmatch(admitted.manifest_sha256):
        if admitted.eligible:
            raise ControllerBlocked("durable batch manifest digest is unavailable")
    if not isinstance(admitted.jobs, Mapping):
        raise ControllerBlocked("durable batch child job map is malformed")


def _validate_approved(admitted: AdmittedBatch, inputs: ApprovedBatchInputs) -> None:
    if not isinstance(inputs, ApprovedBatchInputs) or not inputs.approved:
        raise ControllerBlocked("approved source inputs are absent or not approved")
    if (
        not isinstance(inputs.approval_reference, str) or not inputs.approval_reference.strip()
        or not isinstance(inputs.source_revision, str) or not inputs.source_revision.strip()
    ):
        raise ControllerBlocked("approved source evidence reference/revision is missing")
    identity = (
        inputs.batch_id, inputs.content_id, inputs.offer_id,
        inputs.original_run_date_ist, inputs.target_date, inputs.edit_revision,
    )
    expected = (
        admitted.batch_id, admitted.content_id, admitted.offer_id,
        admitted.original_run_date_ist, admitted.target_date, admitted.edit_revision,
    )
    if identity != expected:
        raise ControllerBlocked("approved inputs do not match the frozen batch ID/date/content identity")
    if not isinstance(inputs.drive_folder_id, str) or not inputs.drive_folder_id.strip():
        raise ControllerBlocked("explicit authorized Drive folder ID is required")
    if not isinstance(inputs.drive_name_by_style, Mapping) or set(inputs.drive_name_by_style) != set(STYLES):
        raise ControllerBlocked("explicit Drive filenames for all four styles are required")
    if not isinstance(inputs.content_name_by_style, Mapping) or set(inputs.content_name_by_style) != set(STYLES):
        raise ControllerBlocked("verified style-specific registry names are required")
    if any(not isinstance(name, str) or not name.strip() for name in inputs.drive_name_by_style.values()):
        raise ControllerBlocked("Drive filenames must be explicit non-empty strings")
    if any(not isinstance(name, str) or not name.strip() for name in inputs.content_name_by_style.values()):
        raise ControllerBlocked("registry names must be non-empty strings")
    if len(set(inputs.content_name_by_style.values())) != 4:
        raise ControllerBlocked("registry names must distinguish all four styles")
    if len(set(inputs.drive_name_by_style.values())) != 4:
        raise ControllerBlocked("Drive filenames must distinguish all four styles")
    for value, label in (
        (inputs.caption, "approved caption"), (inputs.cta, "approved SEO CTA"),
        (inputs.hashtags, "approved SEO hashtags"), (inputs.staging_status, "verified staging status"),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ControllerBlocked(f"{label} is missing")


def _verify_narration_inputs(
    inputs: ApprovedBatchInputs, manifests: Sequence[Mapping[str, Any]]
) -> None:
    report = inputs.audio_preparation
    if not isinstance(report, AudioPreparationReport):
        raise ControllerBlocked("audio.prepare_audio report is required")
    if report.source_unchanged is not True or report.mechanical_non_silent_content_preserved is not True:
        raise ControllerBlocked("audio preparation did not preserve its source/mechanical content")
    if report.clipping_check != "PASS_PEAK_BELOW_-0.1_DBFS":
        raise ControllerBlocked("audio preparation did not pass its clipping check")
    if (
        type(report.output_size_bytes) is not int
        or type(report.output_max_bytes) is not int
        or not 1_048_576 <= report.output_max_bytes <= 8_589_934_592
        or not 0 < report.output_size_bytes < report.output_max_bytes
    ):
        raise ControllerBlocked("audio preparation report has invalid output byte-cap evidence")
    if (
        not isinstance(report.output_sha256, str) or not _SHA256.fullmatch(report.output_sha256)
        or not isinstance(report.output_duration_seconds, (int, float))
        or not math.isfinite(float(report.output_duration_seconds))
        or report.output_duration_seconds <= 0
    ):
        raise ControllerBlocked("audio preparation report has invalid output identity/timing")
    if report.speech_completeness != "VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED":
        raise ControllerBlocked("audio report must attest that VAD speech spans were protected")
    if (
        not report.speech_intervals
        or report.vad_model_revision != "446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4"
        or report.vad_model_sha256 != "f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31"
    ):
        raise ControllerBlocked("audio report lacks pinned speech-detection evidence")
    if inputs.asr_timing_basis != "prepared_audio":
        raise ControllerBlocked("ASR word timings must refer to the exact prepared narration timeline")
    if not isinstance(inputs.approved_audio_doc_text, str) or not inputs.approved_audio_doc_text.strip():
        raise ControllerBlocked("approved Audio Doc text is required for subtitle alignment")
    if (
        not isinstance(inputs.subtitle_font_name, str) or not inputs.subtitle_font_name.strip()
        or not isinstance(inputs.subtitle_font_size, int) or isinstance(inputs.subtitle_font_size, bool)
        or inputs.subtitle_font_size < 12
        or any(char in inputs.subtitle_font_name for char in ",\r\n")
    ):
        raise ControllerBlocked("approved subtitle font settings are required")
    try:
        cues = align_approved_text(
            inputs.approved_audio_doc_text, inputs.asr_word_timings,
            audio_duration_s=float(report.output_duration_seconds),
        )
        rendered_ass = render_ass(
            cues, font_name=inputs.subtitle_font_name, font_size=inputs.subtitle_font_size
        )
    except Exception as exc:
        raise ControllerBlocked(f"approved Audio Doc alignment failed ({type(exc).__name__})") from None
    subtitle_digest = hashlib.sha256(rendered_ass.encode("utf-8")).hexdigest()
    for manifest in manifests:
        audio = manifest["shared_media"]["audio"]
        subtitle = manifest["shared_media"]["subtitle"]
        if audio["sha256"] != report.output_sha256:
            raise ControllerBlocked("style manifest audio digest differs from audio.prepare_audio output")
        if abs(float(audio["duration_s"]) - report.output_duration_seconds) > 0.08:
            raise ControllerBlocked("style manifest audio duration differs from audio.prepare_audio report")
        if subtitle["sha256"] != subtitle_digest:
            raise ControllerBlocked("style manifest subtitle digest differs from Audio Doc aligned ASS bytes")


def _validate_job(
    status: Mapping[str, Any], job_id: str, style: str, content_id: str, frozen_revision: str
) -> None:
    if not isinstance(status, Mapping):
        raise ControllerBlocked("worker job status is malformed")
    if (status.get("job_id"), status.get("content_id"), status.get("style_id"), status.get("edit_revision")) != (
        job_id, content_id, style, frozen_revision
    ):
        raise ControllerBlocked(f"worker job {job_id} is bound to different immutable inputs")


def _verify_artifact(
    artifact: ArtifactDownload,
    final_status: Mapping[str, Any],
    job_id: str,
    content_id: str,
    style: str,
    frozen_revision: str,
) -> None:
    _validate_job(final_status, job_id, style, content_id, frozen_revision)
    stages = final_status.get("stages")
    if not isinstance(stages, list):
        raise ControllerBlocked(f"worker job {job_id} has no durable stage receipts")
    final = next((stage for stage in stages if isinstance(stage, Mapping)
                  and stage.get("stage_name") == _FINAL_STAGE), None)
    if not isinstance(final, Mapping) or final.get("status") != "SUCCEEDED":
        raise ControllerBlocked(f"worker job {job_id} has no accepted final render stage")
    expected_sha = final.get("output_sha256")
    expected_size = final.get("output_size_bytes")
    if not isinstance(expected_sha, str) or not _SHA256.fullmatch(expected_sha):
        raise ControllerBlocked("worker final stage has no valid SHA-256 receipt")
    if not isinstance(expected_size, int) or expected_size <= 0:
        raise ControllerBlocked("worker final stage has no positive artifact size")
    if not isinstance(artifact, ArtifactDownload) or artifact.sha256 != expected_sha or artifact.size_bytes != expected_size:
        raise ControllerBlocked("downloaded artifact receipt differs from the accepted worker stage")
    path = Path(artifact.path)
    try:
        before = path.lstat()
        if not stat.S_ISREG(before.st_mode) or before.st_size != expected_size:
            raise ControllerBlocked("downloaded artifact is not the expected regular file")
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or opened.st_size != expected_size:
                raise ControllerBlocked("downloaded artifact changed before it could be opened")
            if (opened.st_dev, opened.st_ino) != (before.st_dev, before.st_ino):
                raise ControllerBlocked("downloaded artifact path changed before it could be opened")
            digest = hashlib.sha256()
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        after = path.lstat()
    except OSError as exc:
        raise ControllerBlocked(f"downloaded artifact could not be verified ({type(exc).__name__})") from None
    if (before.st_dev, before.st_ino, before.st_size, before.st_mtime_ns) != (
        after.st_dev, after.st_ino, after.st_size, after.st_mtime_ns
    ):
        raise ControllerBlocked("downloaded artifact changed during verification")
    if digest.hexdigest() != expected_sha:
        raise ControllerBlocked("downloaded artifact bytes do not match the worker SHA-256")


def _verify_drive_receipt(
    receipt: DeliveryReceipt,
    upload_id: str,
    inputs: ApprovedBatchInputs,
    style: str,
    frozen_revision: str,
    artifact: ArtifactDownload,
) -> None:
    if not isinstance(receipt, DeliveryReceipt) or (
        receipt.status != "accepted"
        or receipt.upload_id != upload_id
        or receipt.content_id != inputs.content_id
        or receipt.style_id != style
        or receipt.edit_revision != frozen_revision
        or receipt.sha256 != artifact.sha256
        or receipt.size != artifact.size_bytes
        or not receipt.drive_file_id
    ):
        raise ControllerBlocked(f"Drive receipt is incomplete or mismatched for {style}")


def _verify_link(link: VerifiedDriveLink, receipt: DeliveryReceipt, artifact: ArtifactDownload) -> None:
    if not isinstance(link, VerifiedDriveLink) or (
        link.drive_file_id != receipt.drive_file_id
        or not isinstance(link.url, str) or not link.url.strip()
        or link.sha256 != artifact.sha256
        or link.download_verified is not True
    ):
        raise ControllerBlocked("Drive link is not verified for the accepted file bytes")


def _verify_prepared(
    batch: PreparedBatch,
    inputs: ApprovedBatchInputs,
    target: date,
    assignments: Sequence[Any],
) -> None:
    if not isinstance(batch, PreparedBatch) or len(batch.rows) != 16:
        raise ControllerBlocked("Posting Registry adapter did not return exactly 16 prepared rows")
    if (
        batch.content_id != inputs.content_id
        or batch.offer_id != inputs.offer_id
        or batch.target_date != target
        or batch.staging_status != inputs.staging_status
        or batch.verified_count != 16
    ):
        raise ControllerBlocked("Posting Registry prepared batch identity/readback is incomplete")

    expected: dict[tuple[Any, ...], dict[str, Any]] = {}
    for assignment in assignments:
        row = {
            "content_id": assignment.content_id,
            "offer_id": assignment.offer_id,
            "content_date": assignment.target_date,
            "content_name": inputs.content_name_by_style[assignment.style_id],
            "media_link": assignment.media_link,
            "caption": assignment.caption,
            "cta": assignment.cta,
            "hashtags": assignment.hashtags,
            "account_id": assignment.account_id,
            "posting_time": assignment.posting_time,
            "status": inputs.staging_status,
            "style_id": assignment.style_id,
        }
        if inputs.music_by_style is not None:
            row["music"] = inputs.music_by_style[assignment.style_id]
        key = (
            row["account_id"], row["content_id"], row["content_date"],
            row["offer_id"], row["posting_time"], row["style_id"],
        )
        expected[key] = row
    actual: dict[tuple[Any, ...], Mapping[str, Any]] = {}
    for row in batch.rows:
        if not isinstance(row, Mapping):
            raise ControllerBlocked("Posting Registry readback contains a malformed row")
        key = (
            row.get("account_id"), row.get("content_id"), row.get("content_date"),
            row.get("offer_id"), row.get("posting_time"), row.get("style_id"),
        )
        if key in actual:
            raise ControllerBlocked("Posting Registry readback duplicates an assignment identity")
        actual[key] = row
    if actual.keys() != expected.keys():
        raise ControllerBlocked("Posting Registry readback does not match the exact 16 assignments")
    for key, expected_row in expected.items():
        if any(actual[key].get(field) != value for field, value in expected_row.items()):
            raise ControllerBlocked("Posting Registry readback differs from approved assignments")
