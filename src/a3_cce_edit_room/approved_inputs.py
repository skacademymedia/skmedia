"""Composition of explicitly approved CCE source data into controller inputs.

This module is an adapter boundary, not a guessed Google schema. The caller
supplies a typed semantic record, the already-configured live media reader and
ingestor, a read-only Docs workspace, an audio preparer, and an ASR timing
source. Synthetic fixtures can implement those same contracts without network
access or credentials.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from contextlib import contextmanager
import fcntl
import hashlib
import json
import math
import os
from pathlib import Path
import re
import stat
from typing import Any, Callable, Mapping, Protocol, Sequence

from .audio import AudioPreparationReport, prepare_audio
from .calendar import STYLES
from .cce_media_schema import CceMediaRegistryReader, VerifiedContentSlotMap
from .controller import ApprovedBatchInputs
from .ingest import CceContentMediaIngestor, CceContentMediaIngestion
from .render import PHYSICAL_SLOTS, slot_selection_sha256, validate_manifest
from .subtitles import align_approved_text, render_ass


_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_IDENTIFIER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")
_MAX_REPORT_BYTES = 1_048_576


class ApprovedInputProviderError(RuntimeError):
    """A supplied approved-input binding is absent, inconsistent, or unsafe."""


@dataclass(frozen=True)
class ClipEdit:
    """Caller-approved timing for one occupied physical media position."""

    source_duration_seconds: float
    trim_in_seconds: float
    trim_out_seconds: float


@dataclass(frozen=True)
class StyleEditRecipe:
    """Explicit render decisions for one style; no defaults are inferred."""

    clip_edits_by_position: Mapping[int, ClipEdit]
    junctions: Sequence[Mapping[str, Any]]
    duration_tolerance_seconds: float
    output_path: str
    width: int
    height: int
    fps: int


@dataclass(frozen=True)
class ApprovedContentRecord:
    """Semantic source bundle returned by an Owner-qualified source adapter.

    Schema-specific spreadsheet columns are intentionally absent. The adapter
    must resolve them using owner-verified contracts before returning this
    value. Approval fields are evidence supplied by that adapter; this class
    does not authenticate a caller-controlled boolean or digest by itself.
    """

    batch_id: str
    content_id: str
    content_type: str
    eligible: bool
    offer_id: str
    verified_offer_id: str
    original_run_date_ist: str
    target_date: str
    edit_revision: str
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
    recipe_by_style: Mapping[str, StyleEditRecipe]
    narration_source_path: Path
    narration_file_id: str
    narration_approval_reference: str
    narration_source_revision: str
    narration_source_sha256: str
    prepared_audio_path: Path
    script_doc_id: str
    audio_doc_id: str
    asr_timing_basis: str
    subtitle_path: Path
    subtitle_font_name: str
    subtitle_font_size: int
    music_by_style: Mapping[str, str] | None = None


class ApprovedContentSource(Protocol):
    def load_approved_content(self, batch_id: str) -> ApprovedContentRecord:
        """Return a batch-bound record resolved from an approved source."""


class GoogleDocsTextSource(Protocol):
    def google_doc_text(self, document_id: str) -> str:
        """Read text from the explicitly bound Google Doc ID."""


class WordTimingSource(Protocol):
    def word_timings(
        self, *, audio_path: Path, audio_duration_seconds: float,
        approved_audio_doc_text: str,
    ) -> Sequence[Mapping[str, Any]]:
        """Return timings for the exact prepared audio timeline."""


AudioPreparer = Callable[[str | os.PathLike[str], str | os.PathLike[str]], AudioPreparationReport]


class CceApprovedInputProvider:
    """Build ``ApprovedBatchInputs`` through explicit injected source contracts.

    The supplied ingestor rereads the current verified 32-position map and
    verifies each Drive file before returning local receipts. The provider
    joins those receipts to explicit edit recipes, prepares approved narration,
    reads the exact bound Audio Doc, renders subtitle bytes, and returns the
    controller's established input value. No registry column, document ID,
    status value, caption, or edit decision is inferred here.
    """

    def __init__(
        self,
        *,
        source: ApprovedContentSource,
        media_registry: CceMediaRegistryReader,
        media_ingestor: CceContentMediaIngestor,
        docs: GoogleDocsTextSource,
        timing_source: WordTimingSource,
        asset_root: str | Path,
        expected_content_type: str,
        audio_preparer: AudioPreparer = prepare_audio,
    ) -> None:
        self._source = source
        self._media_registry = media_registry
        self._media_ingestor = media_ingestor
        self._docs = docs
        self._timings = timing_source
        root_input = Path(os.path.abspath(asset_root))
        _reject_symlink_components(root_input)
        self._asset_root = root_input.resolve(strict=True)
        root_info = self._asset_root.lstat()
        if (not stat.S_ISDIR(root_info.st_mode) or root_info.st_uid != os.getuid()
                or stat.S_IMODE(root_info.st_mode) != 0o700):
            raise ValueError("asset_root must be an existing UID-owned directory with mode 0700")
        self._audio_preparer = audio_preparer
        if not isinstance(expected_content_type, str) or not expected_content_type.strip():
            raise ValueError("expected_content_type must be explicitly Owner-confirmed")
        self._expected_content_type = expected_content_type

    def load_approved_inputs(self, batch_id: str) -> ApprovedBatchInputs:
        if not isinstance(batch_id, str) or not batch_id.strip():
            raise ApprovedInputProviderError("an explicit durable batch_id is required")
        record = self._source.load_approved_content(batch_id)
        self._validate_record(batch_id, record)

        narration = self._resolve_asset_path(record.narration_source_path, must_exist=True)
        narration_info = narration.lstat()
        if not stat.S_ISREG(narration_info.st_mode):
            raise ApprovedInputProviderError("approved narration must be a regular local file")
        self._assert_private_directory(narration.parent)
        if _file_sha256(narration) != record.narration_source_sha256:
            raise ApprovedInputProviderError("approved narration bytes differ from their declared source SHA-256")
        prepared_audio = self._root_relative_path(record.prepared_audio_path, must_exist=False)
        subtitle_path = self._root_relative_path(record.subtitle_path, must_exist=False)

        ingestion = self._media_ingestor.ingest_content(record.content_id)
        if not isinstance(ingestion, CceContentMediaIngestion):
            raise ApprovedInputProviderError("media ingestion returned an unrecognized receipt")
        receipts = self._validate_ingestion(record.content_id, ingestion)
        slot_map = self._media_registry.load_content_slot_map(record.content_id)
        self._validate_map_binding(record, ingestion, slot_map, receipts)

        report = self._prepare_audio(narration, prepared_audio)
        try:
            post_prepare_source_sha256 = _file_sha256(narration)
        except OSError:
            raise ApprovedInputProviderError("approved narration changed or became unreadable during preparation") from None
        if (report.source_sha256 != record.narration_source_sha256
                or post_prepare_source_sha256 != record.narration_source_sha256):
            raise ApprovedInputProviderError("prepared audio is not bound to the declared narration source bytes")
        audio_relative = self._root_relative_path(report.output_path, must_exist=True)
        self._verify_audio_report(narration, Path(report.output_path), report)

        script_doc_text = self._docs.google_doc_text(record.script_doc_id)
        if not isinstance(script_doc_text, str) or not script_doc_text.strip():
            raise ApprovedInputProviderError("the separately bound approved Script Doc is empty")
        audio_doc_text = self._docs.google_doc_text(record.audio_doc_id)
        if not isinstance(audio_doc_text, str) or not audio_doc_text.strip():
            raise ApprovedInputProviderError("the explicitly bound approved Audio Doc is empty")
        timings = self._timings.word_timings(
            audio_path=Path(report.output_path),
            audio_duration_seconds=float(report.output_duration_seconds),
            approved_audio_doc_text=audio_doc_text,
        )
        if record.asr_timing_basis != "prepared_audio":
            raise ApprovedInputProviderError("ASR word timings must bind to the prepared audio timeline")
        try:
            cues = align_approved_text(
                audio_doc_text, timings,
                audio_duration_s=float(report.output_duration_seconds),
            )
            subtitle_bytes = render_ass(
                cues, font_name=record.subtitle_font_name,
                font_size=record.subtitle_font_size,
            ).encode("utf-8")
        except Exception as exc:
            raise ApprovedInputProviderError(
                f"approved Audio Doc alignment failed ({type(exc).__name__})"
            ) from None
        self._assert_private_directory(subtitle_path.parent)
        subtitle_lock = subtitle_path.with_name(f".{subtitle_path.name}.provider.lock")
        with _exclusive_private_file_lock(subtitle_lock):
            self._write_or_verify_private_file(subtitle_path, subtitle_bytes)
        subtitle_relative = self._root_relative_path(subtitle_path, must_exist=True)
        subtitle_digest = hashlib.sha256(subtitle_bytes).hexdigest()

        manifests = self._build_manifests(
            record, slot_map, receipts, audio_relative, subtitle_relative,
            report, subtitle_digest,
        )
        return ApprovedBatchInputs(
            batch_id=record.batch_id,
            content_id=record.content_id,
            approved_script_doc_text=script_doc_text,
            offer_id=record.offer_id,
            original_run_date_ist=record.original_run_date_ist,
            target_date=record.target_date,
            edit_revision=record.edit_revision,
            manifests=manifests,
            approved=record.approved,
            approval_reference=record.approval_reference,
            source_revision=record.source_revision,
            drive_folder_id=record.drive_folder_id,
            drive_name_by_style=dict(record.drive_name_by_style),
            content_name_by_style=dict(record.content_name_by_style),
            caption=record.caption,
            cta=record.cta,
            hashtags=record.hashtags,
            staging_status=record.staging_status,
            music_by_style=(dict(record.music_by_style)
                            if record.music_by_style is not None else None),
            audio_preparation=report,
            approved_audio_doc_text=audio_doc_text,
            asr_word_timings=tuple(dict(item) for item in timings),
            asr_timing_basis=record.asr_timing_basis,
            subtitle_font_name=record.subtitle_font_name,
            subtitle_font_size=record.subtitle_font_size,
        )

    def _validate_record(self, batch_id: str, record: ApprovedContentRecord) -> None:
        if not isinstance(record, ApprovedContentRecord):
            raise ApprovedInputProviderError("approved source did not return a typed content record")
        if record.batch_id != batch_id:
            raise ApprovedInputProviderError("approved source record belongs to a different batch")
        if record.approved is not True:
            raise ApprovedInputProviderError("source record is not explicitly approved")
        if record.eligible is not True:
            raise ApprovedInputProviderError("source content is not semantically eligible")
        if record.content_type != self._expected_content_type:
            raise ApprovedInputProviderError("source CONTENT_TYPE differs from the Owner-confirmed expected type")
        if not isinstance(record.verified_offer_id, str) or not record.verified_offer_id.strip():
            raise ApprovedInputProviderError("a verified OFFER_ID is required")
        if record.offer_id != record.verified_offer_id:
            raise ApprovedInputProviderError("source OFFER_ID differs from the verified OFFER_ID")
        for value, label in (
            (record.batch_id, "batch_id"), (record.content_id, "content_id"),
            (record.content_type, "content_type"),
            (record.offer_id, "offer_id"), (record.edit_revision, "edit_revision"),
            (record.approval_reference, "approval_reference"),
            (record.source_revision, "source_revision"),
            (record.drive_folder_id, "drive_folder_id"),
            (record.caption, "caption"), (record.cta, "cta"),
            (record.hashtags, "hashtags"), (record.staging_status, "staging_status"),
            (record.narration_file_id, "narration_file_id"),
            (record.narration_approval_reference, "narration_approval_reference"),
            (record.narration_source_revision, "narration_source_revision"),
            (record.script_doc_id, "script_doc_id"), (record.audio_doc_id, "audio_doc_id"),
            (record.subtitle_font_name, "subtitle_font_name"),
        ):
            if not isinstance(value, str) or not value.strip():
                raise ApprovedInputProviderError(f"approved source is missing {label}")
        if not _IDENTIFIER.fullmatch(record.content_id):
            raise ApprovedInputProviderError("content_id is malformed")
        if not _IDENTIFIER.fullmatch(record.narration_file_id):
            raise ApprovedInputProviderError("narration Drive file ID is malformed")
        if record.script_doc_id == record.audio_doc_id:
            raise ApprovedInputProviderError("script and Audio Doc must have separate explicit bindings")
        if not _SHA256.fullmatch(record.narration_source_sha256):
            raise ApprovedInputProviderError("narration source SHA-256 must be explicit lowercase hex")
        if not isinstance(record.subtitle_font_size, int) or isinstance(record.subtitle_font_size, bool) or record.subtitle_font_size < 12:
            raise ApprovedInputProviderError("approved subtitle font size is invalid")
        if any(char in record.subtitle_font_name for char in ",\r\n"):
            raise ApprovedInputProviderError("approved subtitle font name is unsafe")
        if record.asr_timing_basis != "prepared_audio":
            raise ApprovedInputProviderError("ASR word timings must bind to the prepared audio timeline")
        for value, label in ((record.original_run_date_ist, "original_run_date_ist"),
                             (record.target_date, "target_date")):
            if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
                raise ApprovedInputProviderError(f"{label} must be a canonical ISO date")
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                raise ApprovedInputProviderError(f"{label} must be a valid ISO date") from None
        if date.fromisoformat(record.target_date).toordinal() != date.fromisoformat(record.original_run_date_ist).toordinal() + 10:
            raise ApprovedInputProviderError("target_date must preserve the admitted D+10 identity")
        if not isinstance(record.drive_name_by_style, Mapping) or set(record.drive_name_by_style) != set(STYLES):
            raise ApprovedInputProviderError("explicit Drive filenames for all four styles are required")
        if not isinstance(record.content_name_by_style, Mapping) or set(record.content_name_by_style) != set(STYLES):
            raise ApprovedInputProviderError("explicit content names for all four styles are required")
        for mapping, label in ((record.drive_name_by_style, "Drive filenames"),
                               (record.content_name_by_style, "content names")):
            values = tuple(mapping.values())
            if any(not isinstance(value, str) or not value.strip() for value in values) or len(set(values)) != 4:
                raise ApprovedInputProviderError(f"{label} must be four distinct non-empty strings")
        if not isinstance(record.recipe_by_style, Mapping) or set(record.recipe_by_style) != set(STYLES):
            raise ApprovedInputProviderError("explicit edit recipes for all four styles are required")
        for value, label in ((record.narration_source_path, "narration_source_path"),
                             (record.prepared_audio_path, "prepared_audio_path"),
                             (record.subtitle_path, "subtitle_path")):
            if not isinstance(value, (str, os.PathLike)) or not str(value).strip():
                raise ApprovedInputProviderError(f"approved source is missing {label}")
        for style, recipe in record.recipe_by_style.items():
            if not isinstance(recipe, StyleEditRecipe):
                raise ApprovedInputProviderError(f"{style} requires an explicit typed edit recipe")
            if not isinstance(recipe.clip_edits_by_position, Mapping):
                raise ApprovedInputProviderError(f"{style} clip recipe must be a position mapping")
            for position, edit in recipe.clip_edits_by_position.items():
                if type(position) is not int or position not in range(1, 9) or not isinstance(edit, ClipEdit):
                    raise ApprovedInputProviderError(f"{style} clip recipe contains an invalid position/edit")
                numeric = (edit.source_duration_seconds, edit.trim_in_seconds, edit.trim_out_seconds)
                if any(not isinstance(value, (int, float)) or isinstance(value, bool)
                       or not math.isfinite(float(value)) for value in numeric):
                    raise ApprovedInputProviderError(f"{style} clip timing values must be finite numbers")
                if not (edit.source_duration_seconds > 0
                        and 0 <= edit.trim_in_seconds < edit.trim_out_seconds <= edit.source_duration_seconds):
                    raise ApprovedInputProviderError(f"{style} clip trim is outside its explicit source duration")
            if (not isinstance(recipe.output_path, str) or not recipe.output_path.strip()
                    or Path(recipe.output_path).is_absolute() or ".." in Path(recipe.output_path).parts):
                raise ApprovedInputProviderError(f"{style} output path must be explicit and relative")
            if (not isinstance(recipe.duration_tolerance_seconds, (int, float))
                    or isinstance(recipe.duration_tolerance_seconds, bool)
                    or not math.isfinite(float(recipe.duration_tolerance_seconds))
                    or not 0 <= recipe.duration_tolerance_seconds <= 0.5):
                raise ApprovedInputProviderError(f"{style} duration tolerance must be finite")
            if (type(recipe.width) is not int or type(recipe.height) is not int
                    or type(recipe.fps) is not int
                    or (recipe.width, recipe.height, recipe.fps) != (1080, 1920, 30)):
                raise ApprovedInputProviderError(f"{style} export dimensions and frame rate must be explicit integers")
            if (not isinstance(recipe.junctions, Sequence)
                    or isinstance(recipe.junctions, (str, bytes))
                    or len(recipe.junctions) != 5
                    or any(not isinstance(item, Mapping) for item in recipe.junctions)):
                raise ApprovedInputProviderError(f"{style} requires five explicit clip junctions")
            if not recipe.output_path.lower().endswith(".mp4"):
                raise ApprovedInputProviderError(f"{style} output path must end in .mp4")
        if record.music_by_style is not None and (
            not isinstance(record.music_by_style, Mapping)
            or set(record.music_by_style) != set(STYLES)
            or any(not isinstance(value, str) or not value.strip()
                   for value in record.music_by_style.values())
        ):
            raise ApprovedInputProviderError("style music values must be explicit for all four styles")

    def _validate_ingestion(
        self, content_id: str, ingestion: CceContentMediaIngestion,
    ) -> dict[tuple[str, int], Any]:
        if ingestion.content_id != content_id or len(ingestion.media) != 24:
            raise ApprovedInputProviderError("ingestion receipt does not match the requested content")
        by_slot: dict[tuple[str, int], Any] = {}
        for receipt in ingestion.media:
            key = (receipt.style_id, receipt.slot_position)
            if key in by_slot or receipt.content_id != content_id:
                raise ApprovedInputProviderError("media ingestion contains duplicate or foreign slot receipts")
            if not _SHA256.fullmatch(receipt.sha256):
                raise ApprovedInputProviderError("media ingestion returned an invalid checksum")
            receipt_path = Path(receipt.path)
            try:
                before = receipt_path.lstat()
                resolved = receipt_path.resolve(strict=True)
                actual_size = resolved.stat().st_size
                actual_digest = _file_sha256(resolved)
            except OSError:
                raise ApprovedInputProviderError("ingested media file is missing or unreadable") from None
            if (not stat.S_ISREG(before.st_mode) or receipt_path.is_symlink()
                    or not resolved.is_relative_to(self._asset_root)):
                raise ApprovedInputProviderError("ingested media is outside the configured asset root")
            if actual_size != receipt.size_bytes or actual_digest != receipt.sha256:
                raise ApprovedInputProviderError("ingested media bytes differ from their verified receipt")
            by_slot[key] = receipt
        if len(by_slot) != 24:
            raise ApprovedInputProviderError("media ingestion must provide 24 unique clip slots")
        return by_slot

    def _validate_map_binding(
        self, record: ApprovedContentRecord,
        ingestion: CceContentMediaIngestion, slot_map: VerifiedContentSlotMap,
        receipts: Mapping[tuple[str, int], Any],
    ) -> None:
        if (
            not slot_map.is_registry_verified()
            or slot_map.content_id != ingestion.content_id
            or slot_map.schema_digest != ingestion.schema_digest
            or slot_map.registry_range != ingestion.registry_range
            or slot_map.verification_reference != ingestion.verification_reference
        ):
            raise ApprovedInputProviderError("current verified media map differs from the ingested map")
        expected_slots = {
            (row["style_id"], row["slot_position"])
            for row in slot_map.rows if row["occupied"]
        }
        if expected_slots != set(receipts):
            raise ApprovedInputProviderError("current verified media map differs from ingested occupied slots")
        for style in STYLES:
            style_rows = [row for row in slot_map.rows if row["style_id"] == style and row["occupied"]]
            if len({row["approval_reference"] for row in style_rows}) != 1 or len(
                {row["source_revision"] for row in style_rows}
            ) != 1:
                raise ApprovedInputProviderError(f"{style} source slots do not share one explicit approval/revision")
            positions = {row["slot_position"] for row in style_rows}
            if set(record.recipe_by_style[style].clip_edits_by_position) != positions:
                raise ApprovedInputProviderError(f"{style} edit recipe must exactly cover occupied media positions")
        for style, position in expected_slots:
            asset = slot_map.asset_for(style, position)
            receipt = receipts[(style, position)]
            if (
                receipt.drive_file_id != asset.drive_file_id
                or receipt.source_row_sha256 != asset.source_row_sha256
                or receipt.approval_reference != asset.approval_reference
                or receipt.source_revision != asset.source_revision
            ):
                raise ApprovedInputProviderError("ingestion receipt does not bind to the current approved row")

    def _prepare_audio(self, narration: Path, output: Path) -> AudioPreparationReport:
        lock_path = output.with_name(f".{output.name}.provider.lock")
        try:
            with _exclusive_private_file_lock(lock_path):
                if output.is_symlink():
                    raise ApprovedInputProviderError("prepared audio path must not be a symlink")
                if output.exists() or output.is_symlink():
                    report = self._load_existing_audio_report(narration, output)
                    if report is not None:
                        return report
                    raise ApprovedInputProviderError("prepared audio path exists without a verified reusable report")
                try:
                    report = self._audio_preparer(narration, output)
                except Exception as exc:
                    raise ApprovedInputProviderError(f"audio preparation failed ({type(exc).__name__})") from None
                if not isinstance(report, AudioPreparationReport):
                    raise ApprovedInputProviderError("audio preparation did not return its typed report")
                return report
        except ApprovedInputProviderError:
            raise
        except OSError as exc:
            raise ApprovedInputProviderError(f"prepared audio lock failed ({type(exc).__name__})") from None

    def _load_existing_audio_report(
        self, narration: Path, output: Path,
    ) -> AudioPreparationReport | None:
        sidecar = output.with_suffix(output.suffix + ".report.json")
        try:
            info = sidecar.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_size > _MAX_REPORT_BYTES:
                return None
            payload = json.loads(sidecar.read_text(encoding="utf-8"))
            if not isinstance(payload, Mapping) or payload.get("schema_version") != "1.2":
                return None
            def intervals(name: str, cls: type) -> tuple[Any, ...]:
                values = payload.get(name)
                if not isinstance(values, list) or any(not isinstance(item, Mapping) for item in values):
                    raise ValueError(name)
                field_names = set(cls.__dataclass_fields__)
                return tuple(cls(**{key: value for key, value in item.items()
                                    if key in field_names}) for item in values)
            from .audio import RetainedSegment, SilenceInterval
            from .vad import SpeechInterval
            report = AudioPreparationReport(
                source_path=payload["source_path"], output_path=payload["output_path"],
                source_sha256=payload["source_sha256"], output_sha256=payload["output_sha256"],
                output_size_bytes=payload["output_size_bytes"], output_max_bytes=payload["output_max_bytes"],
                source_duration_seconds=payload["source_duration_seconds"],
                output_duration_seconds=payload["output_duration_seconds"],
                expected_output_duration_seconds=payload["expected_output_duration_seconds"],
                channels=payload["channels"], sample_rate_hz=payload["sample_rate_hz"],
                source_mean_volume_dbfs=payload["source_mean_volume_dbfs"],
                source_peak_dbfs=payload["source_peak_dbfs"], output_mean_volume_dbfs=payload["output_mean_volume_dbfs"],
                output_peak_dbfs=payload["output_peak_dbfs"], normalization_gain_db=payload["normalization_gain_db"],
                silence_threshold_dbfs=payload["silence_threshold_dbfs"],
                detected_silence=intervals("detected_silence", SilenceInterval),
                speech_intervals=intervals("speech_intervals", SpeechInterval),
                speech_detector=payload["speech_detector"], vad_model_revision=payload["vad_model_revision"],
                vad_model_sha256=payload["vad_model_sha256"], removed_silence=intervals("removed_silence", SilenceInterval),
                retained_segments=intervals("retained_segments", RetainedSegment),
                source_unchanged=payload["source_unchanged"],
                mechanical_non_silent_content_preserved=payload["mechanical_non_silent_content_preserved"],
                speech_completeness=payload["speech_completeness"],
                caption_alignment=payload["caption_alignment"], clipping_check=payload["clipping_check"],
            )
        except (OSError, ValueError, KeyError, TypeError, json.JSONDecodeError):
            return None
        self._verify_audio_report(narration, output, report)
        return report

    def _verify_audio_report(self, narration: Path, output: Path, report: AudioPreparationReport) -> None:
        try:
            if output.is_symlink():
                raise ValueError("symlink output")
            actual_output = output.resolve(strict=True)
            if actual_output.is_symlink() or not actual_output.is_file() or not actual_output.is_relative_to(self._asset_root):
                raise ValueError("output path")
            source_hash = _file_sha256(narration)
            output_hash = _file_sha256(actual_output)
            size = actual_output.stat().st_size
            report_source = Path(report.source_path).resolve(strict=True)
            report_output = Path(report.output_path).resolve(strict=True)
        except OSError:
            raise ApprovedInputProviderError("prepared audio output is missing or unreadable") from None
        if (
            report_source != narration
            or report_output != actual_output
            or report.source_sha256 != source_hash
            or report.output_sha256 != output_hash
            or report.output_size_bytes != size
        ):
            raise ApprovedInputProviderError("prepared audio report does not match the approved source and output bytes")

    def _build_manifests(
        self, record: ApprovedContentRecord, slot_map: VerifiedContentSlotMap,
        receipts: Mapping[tuple[str, int], Any], audio_path: str, subtitle_path: str,
        report: AudioPreparationReport, subtitle_sha256: str,
    ) -> tuple[dict[str, Any], ...]:
        maps = {(row["style_id"], row["slot_position"]): row for row in slot_map.rows}
        manifests = []
        for style in STYLES:
            recipe = record.recipe_by_style[style]
            rows = [maps[(style, position)] for position in range(1, 9)]
            occupied_positions = [position for position, row in enumerate(rows, start=1) if row["occupied"]]
            if set(recipe.clip_edits_by_position) != set(occupied_positions):
                raise ApprovedInputProviderError(f"{style} edit recipe must exactly cover occupied media positions")
            approval_refs = {rows[position - 1]["approval_reference"] for position in occupied_positions}
            revisions = {rows[position - 1]["source_revision"] for position in occupied_positions}
            if len(approval_refs) != 1 or len(revisions) != 1:
                raise ApprovedInputProviderError(f"{style} source slots do not share one explicit approval/revision")
            slot_records = []
            for position, row in enumerate(rows, start=1):
                slot_id = PHYSICAL_SLOTS[position - 1]
                if not row["occupied"]:
                    slot_records.append({"slot_id": slot_id, "occupied": False})
                    continue
                receipt = receipts.get((style, position))
                edit = recipe.clip_edits_by_position[position]
                if receipt is None or receipt.drive_file_id != row["source_file_id"]:
                    raise ApprovedInputProviderError("media receipt does not match the current verified source row")
                clip_path = self._root_relative_path(receipt.path, must_exist=True)
                slot_records.append({
                    "slot_id": slot_id,
                    "occupied": True,
                    "clip": {
                        "path": clip_path,
                        "sha256": receipt.sha256,
                        "source_duration_s": edit.source_duration_seconds,
                        "trim_in_s": edit.trim_in_seconds,
                        "trim_out_s": edit.trim_out_seconds,
                    },
                })
            selected = [PHYSICAL_SLOTS[position - 1] for position in occupied_positions]
            source_record = [dict(row) for row in rows]
            source_record_sha256 = hashlib.sha256(
                json.dumps(source_record, ensure_ascii=False, sort_keys=True,
                           separators=(",", ":"), allow_nan=False).encode("utf-8")
            ).hexdigest()
            approval_ref = next(iter(approval_refs))
            revision = next(iter(revisions))
            manifest = {
                "schema_version": "a3-cce-edit-manifest/v2",
                "content_id": record.content_id,
                "offer_id": record.offer_id,
                "style_id": style,
                "slots": slot_records,
                "approved_slot_map": {
                    "approval_ref": approval_ref,
                    "revision": revision,
                    "source_record_sha256": source_record_sha256,
                    "occupied_slots": selected,
                    "selection_sha256": slot_selection_sha256(
                        content_id=record.content_id, offer_id=record.offer_id,
                        style_id=style, revision=revision, approval_ref=approval_ref,
                        source_record_sha256=source_record_sha256,
                        occupied_slots=selected,
                    ),
                },
                "junctions": [dict(item) for item in recipe.junctions],
                "shared_media": {
                    "audio": {
                        "path": audio_path, "sha256": report.output_sha256,
                        "duration_s": report.output_duration_seconds,
                    },
                    "subtitle": {"path": subtitle_path, "sha256": subtitle_sha256},
                },
                "duration_tolerance_s": recipe.duration_tolerance_seconds,
                "export": {
                    "output_path": recipe.output_path,
                    "width": recipe.width, "height": recipe.height, "fps": recipe.fps,
                },
            }
            try:
                validate_manifest(manifest)
                manifests.append(manifest)
            except Exception as exc:
                raise ApprovedInputProviderError(
                    f"explicit {style} render recipe failed validation ({type(exc).__name__})"
                ) from None
        return tuple(manifests)

    def _root_relative_path(self, value: str | Path, *, must_exist: bool) -> str | Path:
        resolved = self._resolve_asset_path(value, must_exist=must_exist)
        relative = resolved.relative_to(self._asset_root)
        if not relative.parts or ".." in relative.parts:
            raise ApprovedInputProviderError("asset path is invalid")
        parent = resolved if must_exist and resolved.is_dir() else resolved.parent
        self._assert_private_directory(parent)
        return relative.as_posix() if must_exist else resolved

    def _resolve_asset_path(self, value: str | Path, *, must_exist: bool) -> Path:
        path = Path(value)
        if not path.is_absolute():
            path = self._asset_root / path
        path = Path(os.path.abspath(path))
        try:
            relative = path.relative_to(self._asset_root)
        except ValueError:
            raise ApprovedInputProviderError("asset path is outside the configured worker asset root") from None
        if not relative.parts or ".." in relative.parts:
            raise ApprovedInputProviderError("asset path is invalid")
        current = self._asset_root
        for index, component in enumerate(relative.parts):
            current = current / component
            try:
                info = current.lstat()
            except FileNotFoundError:
                if must_exist or index < len(relative.parts) - 1:
                    raise ApprovedInputProviderError("asset path component is missing") from None
                continue
            except OSError:
                raise ApprovedInputProviderError("asset path component is unreadable") from None
            if stat.S_ISLNK(info.st_mode):
                raise ApprovedInputProviderError("asset paths must not contain symlink components")
            if index < len(relative.parts) - 1 and not stat.S_ISDIR(info.st_mode):
                raise ApprovedInputProviderError("asset path parent component is not a directory")
        if must_exist and not current.exists():
            raise ApprovedInputProviderError("asset path does not exist")
        return path

    def _write_or_verify_private_file(self, path: str | Path, data: bytes) -> None:
        target = self._resolve_asset_path(path, must_exist=False)
        resolved_parent = target.parent.resolve(strict=True)
        if not resolved_parent.is_relative_to(self._asset_root):
            raise ApprovedInputProviderError("subtitle directory is outside the configured asset root")
        self._assert_private_directory(resolved_parent)
        target = resolved_parent / target.name
        if target.is_symlink():
            raise ApprovedInputProviderError("subtitle output must not be a symlink")
        if target.exists():
            if not target.is_file() or target.stat().st_mode & 0o077:
                raise ApprovedInputProviderError("existing subtitle output is not a private regular file")
            if target.read_bytes() != data:
                raise ApprovedInputProviderError("existing subtitle bytes conflict with approved Audio Doc output")
            return
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
        try:
            fd = os.open(target, flags, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
        except FileExistsError:
            if target.is_symlink() or not target.is_file() or target.read_bytes() != data:
                raise ApprovedInputProviderError("subtitle output raced with a conflicting file") from None

    def _assert_private_directory(self, directory: Path) -> None:
        try:
            current = directory.resolve(strict=True)
            while current == self._asset_root or current.is_relative_to(self._asset_root):
                info = current.lstat()
                if (not stat.S_ISDIR(info.st_mode) or info.st_uid != os.getuid()
                        or stat.S_IMODE(info.st_mode) != 0o700):
                    raise ApprovedInputProviderError("asset directories must be UID-owned with mode 0700")
                if current == self._asset_root:
                    return
                current = current.parent
        except OSError:
            raise ApprovedInputProviderError("asset directory is missing or unreadable") from None
        raise ApprovedInputProviderError("asset directory is outside the configured asset root")


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


@contextmanager
def _exclusive_private_file_lock(path: Path):
    """Serialize preparation/recovery for one output in its private directory."""
    flags = os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags, 0o600)
    try:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                or stat.S_IMODE(info.st_mode) != 0o600):
            raise OSError("preparation lock must be a UID-owned mode-0600 regular file")
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def _reject_symlink_components(path: Path) -> None:
    """Reject existing symlink components in an absolute runtime root path."""
    current = Path(path.anchor)
    for component in path.parts[1:]:
        current = current / component
        try:
            info = current.lstat()
        except FileNotFoundError:
            break
        except OSError:
            raise ValueError("asset_root path component is unreadable") from None
        if stat.S_ISLNK(info.st_mode):
            raise ValueError("asset_root must not contain symlink components")
