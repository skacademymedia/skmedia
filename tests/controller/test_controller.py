import hashlib
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "render"))
from a3_cce_edit_room.audio import AudioPreparationReport
from a3_cce_edit_room.vad import SpeechInterval
from a3_cce_edit_room.batch import validate_batch_manifests
from a3_cce_edit_room.calendar import STYLES
from a3_cce_edit_room.controller import (
    AdmittedBatch,
    ApprovedBatchInputs,
    ArtifactDownload,
    ControllerBlocked,
    EditRoomController,
    VerifiedDriveLink,
)
from a3_cce_edit_room.drive_delivery import DeliveryReceipt
from a3_cce_edit_room.posting_registry import BatchReceipt, PreparedBatch, ReleaseGate
from a3_cce_edit_room.subtitles import align_approved_text, render_ass
from test_render import refresh_approved_slot_map, sample_manifest


BATCH_ID = "erb-0123456789abcdef0123456789abcdef"
CONTENT_ID = "FIXTURE_001"
OFFER_ID = "OFFER_FIXTURE_001"
RUN_DATE = "2026-12-05"
TARGET_DATE = "2026-12-15"
EDIT_REVISION = "edit-r1"
FROZEN_REVISION = f"{RUN_DATE}:{EDIT_REVISION}"
AUDIO_DOC = "Neck pain."
ASR_WORDS = ({"word": "Neck", "start": 0.1, "end": 0.45},
             {"word": "pain", "start": 0.5, "end": 0.9})
AUDIO_DIGEST = hashlib.sha256(b"prepared-wav-fixture").hexdigest()
CUES = align_approved_text(AUDIO_DOC, ASR_WORDS, audio_duration_s=11.4)
ASS_TEXT = render_ass(CUES, font_name="Noto Sans Tamil", font_size=56)
SUBTITLE_DIGEST = hashlib.sha256(ASS_TEXT.encode("utf-8")).hexdigest()


def fake_audio_report():
    return AudioPreparationReport(
        source_path="approved-source.wav",
        output_path="prepared.wav",
        source_sha256="a" * 64,
        output_sha256=AUDIO_DIGEST,
        output_size_bytes=len(b"prepared-wav-fixture"),
        output_max_bytes=536_870_912,
        source_duration_seconds=12.0,
        output_duration_seconds=11.4,
        expected_output_duration_seconds=11.4,
        channels=1,
        sample_rate_hz=48000,
        source_mean_volume_dbfs=-30.0,
        source_peak_dbfs=-4.0,
        output_mean_volume_dbfs=-26.0,
        output_peak_dbfs=-1.5,
        normalization_gain_db=2.5,
        silence_threshold_dbfs=-55.0,
        detected_silence=(),
        speech_intervals=(SpeechInterval(0.0, 11.4, 0.99),),
        speech_detector="Silero VAD ONNX CPU / 16 kHz / threshold 0.5 / 0.2 s pad",
        vad_model_revision="446da2ad95fc90d67a3b12e12ea3f5410b9b3ec4",
        vad_model_sha256="f6f4407b41e05e277e7f5cfd9b9ae957b1dfe763c6076a934734c0b448e09b31",
        removed_silence=(),
        retained_segments=(),
        source_unchanged=True,
        mechanical_non_silent_content_preserved=True,
        speech_completeness="VAD_SPEECH_SPANS_PROTECTED_ASR_NOT_ASSESSED",
        caption_alignment="NOT_ASSESSED",
        clipping_check="PASS_PEAK_BELOW_-0.1_DBFS",
    )


def fixture_manifests():
    result = []
    for style in STYLES:
        manifest = sample_manifest()
        manifest["content_id"] = CONTENT_ID
        manifest["offer_id"] = OFFER_ID
        manifest["style_id"] = style
        refresh_approved_slot_map(manifest)
        manifest["export"]["output_path"] = f"{CONTENT_ID}/{style}.mp4"
        for slot in manifest["slots"]:
            if not slot["occupied"]:
                continue
            clip = slot["clip"]
            clip["path"] = f"{CONTENT_ID}/{style}/{slot['slot_id']}.mp4"
            clip["sha256"] = hashlib.sha256(clip["path"].encode()).hexdigest()
        manifest["shared_media"]["audio"]["sha256"] = AUDIO_DIGEST
        manifest["shared_media"]["audio"]["duration_s"] = 11.4
        manifest["shared_media"]["subtitle"]["sha256"] = SUBTITLE_DIGEST
        result.append(manifest)
    return result


def canonical_manifest_digest(manifests):
    ordered = validate_batch_manifests(manifests)
    data = json.dumps(list(ordered), ensure_ascii=False, sort_keys=True,
                      separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(data.encode()).hexdigest()


class FakeInputs:
    def __init__(self, value):
        self.value = value
        self.calls = []

    def load_approved_inputs(self, batch_id):
        self.calls.append(batch_id)
        return self.value


class FakeWorker:
    def __init__(self, manifests, root):
        self.batch_id = BATCH_ID
        self.manifests = manifests
        self.root = Path(root)
        self.digest = canonical_manifest_digest(manifests)
        self.job_ids = {style: "er-" + hashlib.sha256(style.encode()).hexdigest()[:32]
                        for style in STYLES}
        self.states = {style: "PENDING" for style in STYLES}
        self.payloads = {}
        self.events = []
        self.resume_calls = []
        self.batch = AdmittedBatch(
            batch_id=BATCH_ID, content_id=CONTENT_ID, offer_id=OFFER_ID,
            original_run_date_ist=RUN_DATE, target_date=TARGET_DATE,
            edit_revision=EDIT_REVISION, eligible=True, manifest_sha256=self.digest,
            jobs={style: {"job_id": self.job_ids[style], "state": "PENDING"} for style in STYLES},
            status="READY",
        )
        for style in STYLES:
            data = f"approved-render:{style}".encode()
            path = self.root / f"{style}.mp4"
            path.write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()
            self.payloads[style] = (path, data, sha)

    def get_batch(self, batch_id):
        self.events.append(("get_batch", batch_id))
        if batch_id != self.batch_id:
            raise KeyError(batch_id)
        return self.batch

    def resume_batch(self, batch_id):
        self.events.append(("resume_batch", batch_id))
        self.resume_calls.append(batch_id)
        self.batch = replace(
            self.batch,
            jobs={style: {"job_id": self.job_ids[style], "state": self.states[style]}
                  for style in STYLES},
            status="READY",
        )

    def get_job(self, job_id):
        style = next(style for style in STYLES if self.job_ids[style] == job_id)
        self.events.append(("get_job", style))
        state = self.states[style]
        path, data, sha = self.payloads[style]
        stages = []
        if state == "SUCCEEDED":
            stages = [{
                "stage_name": "render_05", "status": "SUCCEEDED",
                "output_sha256": sha, "output_size_bytes": len(data),
            }]
        return {
            "job_id": job_id, "content_id": CONTENT_ID, "style_id": style,
            "edit_revision": FROZEN_REVISION, "state": state, "stages": stages,
        }

    def run_job(self, job_id):
        style = next(style for style in STYLES if self.job_ids[style] == job_id)
        self.events.append(("run_job", style))
        if self.states[style] != "PENDING":
            raise AssertionError("controller reran non-pending job")
        self.states[style] = "SUCCEEDED"
        return {"job_id": job_id, "state": "RUNNING"}

    def download_artifact(self, job_id):
        style = next(style for style in STYLES if self.job_ids[style] == job_id)
        self.events.append(("download_artifact", style))
        path, data, sha = self.payloads[style]
        return ArtifactDownload(path, sha, len(data))


class FakeDrive:
    def __init__(self):
        self.calls = []
        self.receipts = {}

    def deliver(self, **kwargs):
        style = kwargs["style_id"]
        self.calls.append(("deliver", style, dict(kwargs)))
        receipt = DeliveryReceipt(
            upload_id=kwargs["upload_id"], drive_file_id=f"drive-{style}",
            name=kwargs["name"], content_id=kwargs["content_id"],
            style_id=style, edit_revision=kwargs["edit_revision"],
            sha256=kwargs["expected_sha256"],
            size=Path(kwargs["local_file"]).stat().st_size, status="accepted",
        )
        self.receipts[style] = receipt
        return receipt


class FakeLinks:
    def __init__(self):
        self.calls = []

    def resolve_verified_link(self, *, drive_file_id, folder_id, expected_sha256):
        self.calls.append((drive_file_id, folder_id, expected_sha256))
        return VerifiedDriveLink(drive_file_id, f"https://drive.example/download/{drive_file_id}",
                                 expected_sha256, True)


class FakeEffects:
    def __init__(self, *, allow_drive=True, allow_registry=True):
        self.allow_drive = allow_drive
        self.allow_registry = allow_registry
        self.calls = []

    def verify_drive_upload(self, inputs, artifacts):
        self.calls.append(("drive", inputs.batch_id, tuple(artifacts)))
        return self.allow_drive

    def verify_registry_prepare(self, inputs, receipts, links):
        self.calls.append(("registry", inputs.batch_id, tuple(receipts)))
        return self.allow_registry


class FakeRegistry:
    def __init__(self):
        self.prepare_calls = []
        self.release_calls = []
        self.result = None

    def prepare_batch(self, assignments, *, content_name_by_style, staging_status, music_by_style=None):
        self.prepare_calls.append((tuple(assignments), dict(content_name_by_style), staging_status, music_by_style))
        rows = []
        for assignment in assignments:
            row = {
                "content_id": assignment.content_id,
                "offer_id": assignment.offer_id,
                "content_date": assignment.target_date,
                "content_name": content_name_by_style[assignment.style_id],
                "media_link": assignment.media_link,
                "caption": assignment.caption,
                "cta": assignment.cta,
                "hashtags": assignment.hashtags,
                "account_id": assignment.account_id,
                "posting_time": assignment.posting_time,
                "status": staging_status,
                "style_id": assignment.style_id,
            }
            if music_by_style is not None:
                row["music"] = music_by_style[assignment.style_id]
            rows.append(row)
        self.result = PreparedBatch(
            batch_key="posting-registry:test", content_id=CONTENT_ID, offer_id=OFFER_ID,
            target_date=date.fromisoformat(TARGET_DATE), staging_status=staging_status,
            rows=tuple(rows), inserted_count=16, reconciled_count=0, verified_count=16,
        )
        return self.result

    def release_batch(self, batch, gate):
        self.release_calls.append((batch, gate))
        return BatchReceipt(batch.batch_key, 0, 16, 16, batch.rows)


class FakeReleaseVerifier:
    def __init__(self, result=True):
        self.result = result
        self.calls = []

    def verify_release(self, gate, batch):
        self.calls.append((gate, batch))
        return self.result


class ControllerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.chmod(self.root, 0o700)
        manifests = fixture_manifests()
        self.worker = FakeWorker(manifests, self.root)
        self.inputs_value = ApprovedBatchInputs(
            batch_id=BATCH_ID, content_id=CONTENT_ID, offer_id=OFFER_ID,
            original_run_date_ist=RUN_DATE, target_date=TARGET_DATE,
            edit_revision=EDIT_REVISION, manifests=manifests, approved=True,
            approval_reference="approved-source-row-v1", source_revision="source-rev-a",
            drive_folder_id="explicit-authorized-folder",
            drive_name_by_style={style: f"approved-{style}.mp4" for style in STYLES},
            content_name_by_style={style: f"Approved {style}" for style in STYLES},
            caption="Exact approved caption.", cta="APPROVED_CTA",
            hashtags="#ApprovedFixture", staging_status="DRAFT_TEST",
            audio_preparation=fake_audio_report(),
            approved_audio_doc_text=AUDIO_DOC,
            asr_word_timings=ASR_WORDS,
            asr_timing_basis="prepared_audio",
            subtitle_font_name="Noto Sans Tamil", subtitle_font_size=56,
        )
        self.provider = FakeInputs(self.inputs_value)
        self.drive = FakeDrive()
        self.links = FakeLinks()
        self.registry = FakeRegistry()
        self.effects = FakeEffects()

    def tearDown(self):
        self.temp.cleanup()

    def controller(self, **overrides):
        values = {
            "worker": self.worker, "inputs": self.provider, "drive": self.drive,
            "link_resolver": self.links, "registry": self.registry,
            "effect_verifier": self.effects, "release_verifier": None,
            "max_status_polls": 2, "poll_interval_seconds": 0.001, "sleeper": lambda _: None,
        }
        values.update(overrides)
        return EditRoomController(**values)

    def test_integrates_four_serial_jobs_four_uploads_and_exact_16_row_prepare(self):
        controller = self.controller()
        result = controller.execute(BATCH_ID)

        self.assertEqual(result.status, "PREPARED")
        self.assertEqual(result.batch_id, BATCH_ID)
        self.assertEqual(result.original_run_date_ist, RUN_DATE)
        self.assertEqual(result.target_date, TARGET_DATE)
        self.assertEqual([event[1] for event in self.worker.events if event[0] == "run_job"], list(STYLES))
        self.assertEqual([call[1] for call in self.drive.calls], list(STYLES))
        self.assertEqual(len(result.media), 4)
        assignments, names, staging_status, music = self.registry.prepare_calls[0]
        self.assertEqual(len(assignments), 16)
        self.assertEqual(names, self.inputs_value.content_name_by_style)
        self.assertEqual(staging_status, "DRAFT_TEST")
        self.assertIsNone(music)
        self.assertFalse(self.registry.release_calls)
        self.assertEqual([call[0] for call in self.effects.calls],
                         ["drive", "drive", "drive", "drive", "registry"])
        self.assertTrue(all(result.media[i].style_id == STYLES[i] for i in range(4)))

    def test_resumes_incomplete_receipts_using_same_batch_id_and_frozen_date(self):
        partial_jobs = {style: {"job_id": self.worker.job_ids[style], "state": "PENDING"}
                        for style in STYLES[:2]}
        self.worker.batch = replace(self.worker.batch, jobs=partial_jobs)
        result = self.controller().execute(BATCH_ID)
        self.assertEqual(self.worker.resume_calls, [BATCH_ID])
        self.assertEqual(result.batch_id, BATCH_ID)
        self.assertEqual(result.original_run_date_ist, RUN_DATE)
        self.assertEqual(result.target_date, TARGET_DATE)

    def test_resumes_complete_child_map_when_batch_status_is_partial(self):
        self.worker.batch = replace(self.worker.batch, status="PARTIAL")
        result = self.controller().execute(BATCH_ID)
        self.assertEqual(self.worker.resume_calls, [BATCH_ID])
        self.assertEqual(result.status, "PREPARED")

    def test_retries_deferred_pending_admission_until_ready_using_same_batch_id(self):
        ready = self.worker.batch
        pending = replace(ready, jobs={}, status="PENDING")
        responses = [pending, pending, ready]

        def get_batch(batch_id):
            self.worker.events.append(("get_batch", batch_id))
            self.assertEqual(batch_id, BATCH_ID)
            return responses.pop(0) if responses else ready

        def resume_batch(batch_id):
            self.worker.events.append(("resume_batch", batch_id))
            self.worker.resume_calls.append(batch_id)

        self.worker.get_batch = get_batch
        self.worker.resume_batch = resume_batch
        result = self.controller(max_status_polls=2, poll_interval_seconds=0.001,
                                 sleeper=lambda _: None).execute(BATCH_ID)
        self.assertEqual(result.status, "PREPARED")
        self.assertEqual(self.worker.resume_calls, [BATCH_ID] * 2)
        self.assertEqual(
            [event[1] for event in self.worker.events if event[0] == "get_batch"],
            [BATCH_ID, BATCH_ID, BATCH_ID],
        )

    def test_partial_admission_failure_stops_without_repeated_preflight(self):
        partial = replace(self.worker.batch, status="PARTIAL")
        self.worker.get_batch = lambda batch_id: partial
        with self.assertRaisesRegex(ControllerBlocked, "remains PARTIAL after resume"):
            self.controller(max_status_polls=5, poll_interval_seconds=0.001,
                            sleeper=lambda _: None).execute(BATCH_ID)
        self.assertEqual(self.worker.resume_calls, [BATCH_ID])

    def test_sunday_admission_skips_without_loading_inputs_or_rendering(self):
        sunday_run, sunday_target = "2026-12-10", "2026-12-20"
        self.worker.batch = AdmittedBatch(
            BATCH_ID, CONTENT_ID, OFFER_ID, sunday_run, sunday_target,
            EDIT_REVISION, False, "", {}, "SKIPPED",
        )
        result = self.controller().execute(BATCH_ID)
        self.assertEqual(result.status, "SKIPPED")
        self.assertEqual(self.provider.calls, [])
        self.assertFalse(any(event[0] == "run_job" for event in self.worker.events))

    def test_missing_worker_client_or_effect_authority_fails_closed(self):
        with self.assertRaises(ControllerBlocked):
            EditRoomController(worker=None, inputs=self.provider, drive=self.drive,
                               link_resolver=self.links, registry=self.registry,
                               effect_verifier=self.effects)
        controller = self.controller(effect_verifier=None)
        with self.assertRaises(ControllerBlocked):
            controller.execute(BATCH_ID)
        self.assertFalse(self.worker.events)

    def test_unapproved_input_and_changed_batch_identity_stop_before_render(self):
        self.provider.value = replace(self.inputs_value, approved=False)
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)
        self.assertFalse(any(event[0] == "run_job" for event in self.worker.events))

        self.provider.value = replace(self.inputs_value, batch_id="erb-ffffffffffffffffffffffffffffffff")
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)
        self.assertFalse(any(event[0] == "run_job" for event in self.worker.events))

    def test_missing_asr_or_audio_alignment_blocks_render_without_inventing_text(self):
        bad_words = ({"word": "Neck", "start": 0.1, "end": 0.45},
                     {"word": "painful", "start": 0.5, "end": 0.9})
        self.provider.value = replace(self.inputs_value, asr_word_timings=bad_words)
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)
        self.assertFalse(any(event[0] == "run_job" for event in self.worker.events))

        self.provider.value = replace(self.inputs_value, asr_word_timings=(), asr_timing_basis="")
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)

    def test_invalid_audio_output_byte_cap_attestation_blocks_render(self):
        valid_report = self.inputs_value.audio_preparation
        invalid_values = (
            {"output_size_bytes": 1_048_577, "output_max_bytes": 1_048_576},
            {"output_size_bytes": True, "output_max_bytes": 536_870_912},
            {"output_size_bytes": 0, "output_max_bytes": 536_870_912},
            {"output_size_bytes": 1, "output_max_bytes": 8_589_934_593},
        )
        for values in invalid_values:
            with self.subTest(values=values):
                self.provider.value = replace(
                    self.inputs_value,
                    audio_preparation=replace(valid_report, **values),
                )
                with self.assertRaisesRegex(ControllerBlocked, "output byte-cap evidence"):
                    self.controller().execute(BATCH_ID)
                self.assertFalse(any(event[0] == "run_job" for event in self.worker.events))
                self.assertFalse(self.drive.calls)
                self.assertFalse(self.registry.prepare_calls)

    def test_bad_worker_artifact_blocks_drive_and_registry(self):
        style = STYLES[0]
        path, data, sha = self.worker.payloads[style]
        self.worker.payloads[style] = (path, b"altered", sha)
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)
        self.assertFalse(self.drive.calls)
        self.assertFalse(self.registry.prepare_calls)

    def test_missing_or_denied_drive_and_registry_authority_blocks_mutation(self):
        self.effects.allow_drive = False
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)
        self.assertFalse(self.drive.calls)
        self.assertFalse(self.registry.prepare_calls)
        self.assertEqual([call[0] for call in self.effects.calls], ["drive"])

        self.effects = FakeEffects(allow_registry=False)
        with self.assertRaises(ControllerBlocked):
            self.controller().execute(BATCH_ID)
        self.assertEqual(len(self.drive.calls), 4)
        self.assertFalse(self.registry.prepare_calls)

    def test_release_requires_explicit_gate_and_independent_owner_verifier(self):
        result = self.controller().execute(BATCH_ID)
        with self.assertRaises(ControllerBlocked):
            self.controller(release_verifier=None).release(result, None)
        self.assertFalse(self.registry.release_calls)

        gate = ReleaseGate(
            authorization_id="owner-auth-123", content_id=CONTENT_ID, offer_id=OFFER_ID,
            target_date=date.fromisoformat(TARGET_DATE), authorized=True,
            four_media_verified=True, registry_contract_verified=True,
            consumer_account_date_time_gate_verified=True,
            safe_batch_activation_verified=True,
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=10),
        )
        verifier = FakeReleaseVerifier(False)
        controller = self.controller(release_verifier=verifier)
        with self.assertRaises(ControllerBlocked):
            controller.release(result, gate)
        self.assertFalse(self.registry.release_calls)

        verifier = FakeReleaseVerifier(True)
        tampered_media = replace(result.media[0], drive_receipt=replace(result.media[0].drive_receipt, status="pending"))
        tampered_result = replace(result, media=(tampered_media,) + result.media[1:])
        with self.assertRaises(ControllerBlocked):
            self.controller(release_verifier=verifier).release(tampered_result, gate)
        self.assertFalse(self.registry.release_calls)

        receipt = self.controller(release_verifier=verifier).release(result, gate)
        self.assertEqual(receipt.verified_count, 16)
        self.assertEqual(len(self.registry.release_calls), 1)


if __name__ == "__main__":
    unittest.main()
