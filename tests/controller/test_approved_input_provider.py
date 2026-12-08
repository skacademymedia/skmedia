import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.approved_inputs import (  # noqa: E402
    ApprovedContentRecord,
    ApprovedInputProviderError,
    CceApprovedInputProvider,
    ClipEdit,
    StyleEditRecipe,
)
from a3_cce_edit_room.audio import AudioPreparationReport  # noqa: E402
from a3_cce_edit_room.batch import validate_batch_manifests  # noqa: E402
from a3_cce_edit_room.calendar import STYLES  # noqa: E402
from a3_cce_edit_room.cce_media_schema import (  # noqa: E402
    CceMediaRegistryReader,
    CceMediaSchema,
    CceMediaSchemaError,
)
from a3_cce_edit_room.controller import _verify_narration_inputs  # noqa: E402
from a3_cce_edit_room.ingest import (  # noqa: E402
    CceContentMediaIngestor,
    DriveSourceIngestor,
    SourceIngestError,
)
from a3_cce_edit_room.vad import SpeechInterval  # noqa: E402


BATCH_ID = "erb-0123456789abcdef0123456789abcdef"
CONTENT_ID = "SYNTHETIC_001"
OFFER_ID = "SYNTHETIC_OFFER"
RUN_DATE = "2026-12-05"
TARGET_DATE = "2026-12-15"
EDIT_REVISION = "fixture-edit-3"
HEADERS = (
    "Opaque content", "Opaque style", "Opaque position", "Opaque occupied",
    "Opaque file", "Opaque revision", "Opaque approval",
)
FIELD_MAP = dict(zip(
    ("content_id", "style_id", "slot_position", "occupied", "source_file_id",
     "source_revision", "approval_reference"), HEADERS,
))
DOC_ID = "synthetic-audio-doc"
SCRIPT_DOC_ID = "synthetic-script-doc"
AUDIO_TEXT = "Neck pain."
SCRIPT_TEXT = "Synthetic approved script source."
EXPECTED_CONTENT_TYPE = "SYNTHETIC_REEL"
NARRATION_BYTES = b"immutable approved narration fixture"
TIMINGS = ({"word": "Neck", "start": 0.1, "end": 0.45},
           {"word": "pain", "start": 0.5, "end": 0.9})
PREPARED_BYTES = b"fixture-prepared-wav-bytes"


def media_data(file_id):
    return ("synthetic-video:" + file_id).encode("utf-8")


def registry_rows(content_id=CONTENT_ID):
    rows = []
    for style in STYLES:
        for position in range(1, 9):
            occupied = position <= 6
            file_id = f"media_{style.lower()}_{position}" if occupied else ""
            rows.append([
                content_id, style, str(position), "TRUE" if occupied else "FALSE",
                file_id, "fixture-media-rev-4" if occupied else "",
                f"fixture-approval-{style}" if occupied else "",
            ])
    return rows


class FakeWorkspace:
    def __init__(self):
        self.rows = registry_rows()
        self.requested_media_metadata = []
        self.requested_ranges = []
        self.doc_ids = []

    def spreadsheet_metadata(self, spreadsheet_id):
        return {"spreadsheetId": spreadsheet_id,
                "sheets": [{"properties": {"title": "Synthetic Media Tab"}}]}

    def sheet_values(self, spreadsheet_id, a1_range):
        self.requested_ranges.append(a1_range)
        if a1_range == "'Synthetic Media Tab'!A1:G1":
            return {"values": [list(HEADERS)]}
        if a1_range == "'Synthetic Media Tab'!A2:G33":
            return {"values": self.rows}
        return {"values": []}

    def drive_file_metadata(self, file_id):
        self.requested_media_metadata.append(file_id)
        data = media_data(file_id)
        return {
            "id": file_id,
            "name": file_id + ".mp4",
            "mimeType": "video/mp4",
            "size": str(len(data)),
            "md5Checksum": hashlib.md5(data, usedforsecurity=False).hexdigest(),
            "capabilities": {"canDownload": True},
        }

    def google_doc_text(self, document_id):
        self.doc_ids.append(document_id)
        docs = {DOC_ID: AUDIO_TEXT, SCRIPT_DOC_ID: SCRIPT_TEXT}
        if document_id not in docs:
            raise KeyError(document_id)
        return docs[document_id]


class FakeMedia:
    def __init__(self):
        self.requested = []

    def download(self, file_id, destination, byte_limit):
        data = media_data(file_id)
        self.requested.append(file_id)
        if len(data) > byte_limit:
            raise SourceIngestError("fixture exceeds cap")
        destination.write(data)
        return (len(data), hashlib.sha256(data).hexdigest(),
                hashlib.md5(data, usedforsecurity=False).hexdigest())


class FixtureSource:
    def __init__(self, record):
        self.record = record
        self.calls = []

    def load_approved_content(self, batch_id):
        self.calls.append(batch_id)
        return self.record


class FixtureTimings:
    def __init__(self):
        self.calls = []

    def word_timings(self, *, audio_path, audio_duration_seconds, approved_audio_doc_text):
        self.calls.append((audio_path, audio_duration_seconds, approved_audio_doc_text))
        return TIMINGS


class FixtureAudioPreparer:
    def __init__(self):
        self.calls = []

    def __call__(self, source_path, output_path):
        source_path, output_path = Path(source_path), Path(output_path)
        self.calls.append((source_path, output_path))
        output_path.write_bytes(PREPARED_BYTES)
        source_data = source_path.read_bytes()
        report = AudioPreparationReport(
            source_path=str(source_path), output_path=str(output_path),
            source_sha256=hashlib.sha256(source_data).hexdigest(),
            output_sha256=hashlib.sha256(PREPARED_BYTES).hexdigest(),
            output_size_bytes=len(PREPARED_BYTES), output_max_bytes=536_870_912,
            source_duration_seconds=11.4, output_duration_seconds=11.4,
            expected_output_duration_seconds=11.4, channels=1, sample_rate_hz=48000,
            source_mean_volume_dbfs=-30.0, source_peak_dbfs=-4.0,
            output_mean_volume_dbfs=-26.0, output_peak_dbfs=-1.5,
            normalization_gain_db=2.5, silence_threshold_dbfs=-55.0,
            detected_silence=(), speech_intervals=(SpeechInterval(0.0, 11.4, 0.99),),
            speech_detector="fixture Silero VAD result",
            vad_model_revision="446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4",
            vad_model_sha256="f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
            removed_silence=(), retained_segments=(), source_unchanged=True,
            mechanical_non_silent_content_preserved=True,
            speech_completeness="VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED",
            caption_alignment="NOT_ASSESSED", clipping_check="PASS_PEAK_BELOW_-0.1_DBFS",
        )
        output_path.with_suffix(output_path.suffix + ".report.json").write_text(
            json.dumps(report.to_dict(), ensure_ascii=False), encoding="utf-8"
        )
        return report


class BlockingFixtureAudioPreparer(FixtureAudioPreparer):
    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def __call__(self, source_path, output_path):
        self.started.set()
        if not self.release.wait(timeout=5):
            raise TimeoutError("fixture audio preparation was not released")
        return super().__call__(source_path, output_path)


class MutatingFixtureAudioPreparer(FixtureAudioPreparer):
    def __call__(self, source_path, output_path):
        report = super().__call__(source_path, output_path)
        Path(source_path).write_bytes(b"changed after prepared-audio source digest")
        return report


def record_for(root, **changes):
    recipes = {}
    for style in STYLES:
        recipes[style] = StyleEditRecipe(
            clip_edits_by_position={
                position: ClipEdit(2.0, 0.0, 2.0) for position in range(1, 7)
            },
            junctions=(
                {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
                {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
                {"type": "cut"},
            ),
            duration_tolerance_seconds=0.05,
            output_path=f"{CONTENT_ID}/{style}/final.mp4",
            width=1080, height=1920, fps=30,
        )
    values = dict(
        batch_id=BATCH_ID, content_id=CONTENT_ID,
        content_type=EXPECTED_CONTENT_TYPE, eligible=True,
        offer_id=OFFER_ID, verified_offer_id=OFFER_ID,
        original_run_date_ist=RUN_DATE, target_date=TARGET_DATE,
        edit_revision=EDIT_REVISION, approved=True,
        approval_reference="fixture-content-approval-7",
        source_revision="fixture-content-rev-7",
        drive_folder_id="fixture-output-folder",
        drive_name_by_style={style: f"fixture-{style}.mp4" for style in STYLES},
        content_name_by_style={style: f"Fixture {style}" for style in STYLES},
        caption="Synthetic approved caption.", cta="SYNTHETIC_CTA",
        hashtags="#SyntheticFixture", staging_status="FIXTURE_DRAFT",
        recipe_by_style=recipes,
        narration_source_path=root / "approved-narration.wav",
        narration_file_id="narration_fixture_1",
        narration_approval_reference="fixture-narration-approval",
        narration_source_revision="fixture-narration-revision",
        narration_source_sha256=hashlib.sha256(NARRATION_BYTES).hexdigest(),
        prepared_audio_path=Path(CONTENT_ID) / "shared" / "prepared.wav",
        script_doc_id=SCRIPT_DOC_ID, audio_doc_id=DOC_ID,
        asr_timing_basis="prepared_audio",
        subtitle_path=Path(CONTENT_ID) / "shared" / "approved.ass",
        subtitle_font_name="Noto Sans Tamil", subtitle_font_size=56,
    )
    values.update(changes)
    return ApprovedContentRecord(**values)


class ApprovedInputProviderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "assets"
        self.root.mkdir(mode=0o700)
        os.chmod(self.root, 0o700)
        self.shared = self.root / CONTENT_ID / "shared"
        self.shared.mkdir(parents=True, mode=0o700)
        self.source_audio = self.root / "approved-narration.wav"
        self.source_audio.write_bytes(NARRATION_BYTES)
        self.workspace = FakeWorkspace()
        self.media = FakeMedia()
        self.registry = CceMediaRegistryReader(
            self.workspace,
            CceMediaSchema(
                spreadsheet_id="synthetic-spreadsheet-id",
                sheet_title="Synthetic Media Tab",
                header_range="'Synthetic Media Tab'!A1:G1",
                headers=HEADERS, field_to_header=FIELD_MAP,
                observed_at="2026-12-07T12:00:00Z",
                verification_reference="synthetic-schema-review",
            ),
            "'Synthetic Media Tab'!A2:G33",
        )
        self.ingestor = DriveSourceIngestor(
            self.workspace, self.media, self.root,
            max_file_bytes=1024, max_total_bytes=100_000,
        )
        self.content_ingestor = CceContentMediaIngestor(self.registry, self.ingestor)
        self.source = FixtureSource(record_for(self.root))
        self.timings = FixtureTimings()
        self.audio = FixtureAudioPreparer()
        self.provider = self.make_provider()

    def tearDown(self):
        self.temp.cleanup()

    def make_provider(self, **changes):
        values = dict(
            source=self.source, media_registry=self.registry,
            media_ingestor=self.content_ingestor, docs=self.workspace,
            timing_source=self.timings, asset_root=self.root,
            expected_content_type=EXPECTED_CONTENT_TYPE,
            audio_preparer=self.audio,
        )
        values.update(changes)
        return CceApprovedInputProvider(**values)

    def test_composes_approved_inputs_from_verified_media_and_explicit_recipes(self):
        inputs = self.provider.load_approved_inputs(BATCH_ID)

        manifests = validate_batch_manifests(inputs.manifests)
        self.assertEqual(inputs.batch_id, BATCH_ID)
        self.assertEqual(inputs.approval_reference, "fixture-content-approval-7")
        self.assertEqual(inputs.source_revision, "fixture-content-rev-7")
        self.assertEqual(len(manifests), 4)
        self.assertEqual([sum(slot["occupied"] for slot in item["slots"])
                          for item in manifests], [6] * 4)
        self.assertEqual(len(self.media.requested), 24)
        self.assertEqual(len(set(self.media.requested)), 24)
        self.assertEqual(len(self.workspace.requested_media_metadata), 24)
        self.assertEqual(self.workspace.doc_ids, [SCRIPT_DOC_ID, DOC_ID])
        self.assertEqual(len(self.audio.calls), 1)
        self.assertEqual(len(self.timings.calls), 1)
        self.assertEqual(self.timings.calls[0][2], AUDIO_TEXT)
        self.assertEqual(inputs.approved_audio_doc_text, AUDIO_TEXT)
        self.assertEqual(inputs.approved_script_doc_text, SCRIPT_TEXT)
        self.assertEqual(inputs.asr_timing_basis, "prepared_audio")
        self.assertEqual(len(inputs.asr_word_timings), 2)
        self.assertTrue((self.shared / "approved.ass").is_file())
        self.assertEqual((self.shared / "approved.ass").stat().st_mode & 0o777, 0o600)
        _verify_narration_inputs(inputs, manifests)

    def test_concurrent_provider_calls_prepare_one_shared_audio_output(self):
        blocking_audio = BlockingFixtureAudioPreparer()
        provider = self.make_provider(audio_preparer=blocking_audio)
        results = []
        errors = []

        def run_provider():
            try:
                results.append(provider.load_approved_inputs(BATCH_ID))
            except Exception as exc:  # surfaced below as a test failure
                errors.append(exc)

        first = threading.Thread(target=run_provider)
        second = threading.Thread(target=run_provider)
        first.start()
        self.assertTrue(blocking_audio.started.wait(timeout=5))
        second.start()
        time.sleep(0.05)
        blocking_audio.release.set()
        first.join(timeout=10)
        second.join(timeout=10)
        self.assertFalse(first.is_alive())
        self.assertFalse(second.is_alive())
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(len(blocking_audio.calls), 1)

    def test_refuses_a_different_batch_before_any_media_or_audio_work(self):
        self.source.record = record_for(self.root, batch_id="erb-aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa")
        with self.assertRaisesRegex(ApprovedInputProviderError, "different batch"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])
        self.assertEqual(self.workspace.doc_ids, [])

    def test_refuses_unapproved_record_before_any_media_or_audio_work(self):
        self.source.record = record_for(self.root, approved=False)
        with self.assertRaisesRegex(ApprovedInputProviderError, "not explicitly approved"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_refuses_ineligible_content_before_any_media_or_audio_work(self):
        self.source.record = record_for(self.root, eligible=False)
        with self.assertRaisesRegex(ApprovedInputProviderError, "not semantically eligible"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_refuses_content_type_outside_owner_confirmed_binding(self):
        self.source.record = record_for(self.root, content_type="OTHER_TYPE")
        with self.assertRaisesRegex(ApprovedInputProviderError, "Owner-confirmed expected type"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_refuses_unverified_offer_identity(self):
        self.source.record = record_for(self.root, verified_offer_id="OTHER_OFFER")
        with self.assertRaisesRegex(ApprovedInputProviderError, "verified OFFER_ID"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_refuses_narration_bytes_that_do_not_match_declared_provenance(self):
        self.source.record = record_for(self.root, narration_source_sha256="0" * 64)
        with self.assertRaisesRegex(ApprovedInputProviderError, "declared source SHA-256"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_detects_narration_change_during_audio_preparation(self):
        provider = self.make_provider(audio_preparer=MutatingFixtureAudioPreparer())
        with self.assertRaisesRegex(ApprovedInputProviderError, "not bound to the declared narration source bytes"):
            provider.load_approved_inputs(BATCH_ID)

    def test_refuses_narration_outside_private_asset_root(self):
        external_audio = Path(self.temp.name) / "external-narration.wav"
        external_audio.write_bytes(NARRATION_BYTES)
        self.source.record = record_for(self.root, narration_source_path=external_audio)
        with self.assertRaisesRegex(ApprovedInputProviderError, "outside the configured worker asset root"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_rejects_symlinked_narration_and_output_path_components(self):
        linked_narration = self.root / "linked-narration.wav"
        linked_narration.symlink_to(self.source_audio)
        self.source.record = record_for(self.root, narration_source_path=linked_narration)
        with self.assertRaisesRegex(ApprovedInputProviderError, "symlink"):
            self.provider.load_approved_inputs(BATCH_ID)

        link_dir = self.root / "shared-link"
        link_dir.symlink_to(self.shared, target_is_directory=True)
        self.source.record = record_for(
            self.root, prepared_audio_path=Path("shared-link") / "prepared.wav"
        )
        with self.assertRaisesRegex(ApprovedInputProviderError, "symlink"):
            self.provider.load_approved_inputs(BATCH_ID)

        self.source.record = record_for(
            self.root, subtitle_path=Path("shared-link") / "approved.ass"
        )
        with self.assertRaisesRegex(ApprovedInputProviderError, "symlink"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_refuses_media_map_with_a_foreign_content_identity_before_download(self):
        self.workspace.rows[0][0] = "FOREIGN_CONTENT"
        with self.assertRaises(CceMediaSchemaError):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.media.requested, [])
        self.assertEqual(self.audio.calls, [])

    def test_refuses_edit_recipe_that_does_not_cover_all_occupied_slots(self):
        recipe = self.source.record.recipe_by_style[STYLES[0]]
        recipes = dict(self.source.record.recipe_by_style)
        recipes[STYLES[0]] = StyleEditRecipe(
            clip_edits_by_position={1: recipe.clip_edits_by_position[1]},
            junctions=recipe.junctions,
            duration_tolerance_seconds=recipe.duration_tolerance_seconds,
            output_path=recipe.output_path, width=recipe.width,
            height=recipe.height, fps=recipe.fps,
        )
        self.source.record = record_for(self.root, recipe_by_style=recipes)
        with self.assertRaisesRegex(ApprovedInputProviderError, "exactly cover occupied"):
            self.provider.load_approved_inputs(BATCH_ID)
        self.assertEqual(self.audio.calls, [])
        self.assertEqual(self.workspace.doc_ids, [])


if __name__ == "__main__":
    unittest.main()
