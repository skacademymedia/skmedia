import copy
import hashlib
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from a3_cce_edit_room.calendar import STYLES
from a3_cce_edit_room.pre_admission import (
    PreparedContentCandidate,
    PreAdmissionError,
    preupload_and_submit,
)
from a3_cce_edit_room.render import PHYSICAL_SLOTS, slot_selection_sha256
from a3_cce_edit_room.worker_client import (
    AssetUploadReceipt,
    BatchAdmissionInterrupted,
    BatchSubmissionReceipt,
)


CONTENT_ID = "SYNTHETIC_001"
OFFER_ID = "SYNTHETIC_OFFER"
BATCH_ID = "erb-0123456789abcdef0123456789abcdef"


def _write(root: Path, relative: str, payload: bytes) -> tuple[str, str]:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)
    return relative, hashlib.sha256(payload).hexdigest()


def make_candidate(root: Path) -> PreparedContentCandidate:
    os.chmod(root, 0o700)
    clips: dict[tuple[str, int], tuple[str, str]] = {}
    for style in STYLES:
        for position in range(1, 7):
            relative = f"{CONTENT_ID}/{style}/slot_{position:02d}/source.mp4"
            clips[(style, position)] = _write(
                root, relative, f"synthetic clip {style} {position}".encode(),
            )
    audio_path, audio_sha = _write(root, f"{CONTENT_ID}/shared/prepared.wav", b"prepared audio")
    subtitle_path, subtitle_sha = _write(root, f"{CONTENT_ID}/shared/subtitle.ass", b"subtitle")

    manifests = []
    for style in STYLES:
        selected = list(PHYSICAL_SLOTS[:6])
        source_digest = hashlib.sha256(f"source-{style}".encode()).hexdigest()
        approval = {
            "approval_ref": f"fixture-{style}",
            "revision": "fixture-r1",
            "source_record_sha256": source_digest,
            "occupied_slots": selected,
        }
        approval["selection_sha256"] = slot_selection_sha256(
            content_id=CONTENT_ID, offer_id=OFFER_ID, style_id=style,
            revision=approval["revision"], approval_ref=approval["approval_ref"],
            source_record_sha256=source_digest, occupied_slots=selected,
        )
        slots = []
        for position, slot_id in enumerate(PHYSICAL_SLOTS, start=1):
            if position > 6:
                slots.append({"slot_id": slot_id, "occupied": False})
                continue
            relative, digest = clips[(style, position)]
            slots.append({
                "slot_id": slot_id, "occupied": True,
                "clip": {
                    "path": relative, "sha256": digest,
                    "source_duration_s": 1.0, "trim_in_s": 0.0, "trim_out_s": 1.0,
                },
            })
        manifests.append({
            "schema_version": "a3-cce-edit-manifest/v2",
            "content_id": CONTENT_ID, "offer_id": OFFER_ID, "style_id": style,
            "slots": slots, "approved_slot_map": approval,
            "junctions": [
                {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
                {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
                {"type": "cut"},
            ],
            "shared_media": {
                "audio": {"path": audio_path, "sha256": audio_sha, "duration_s": 5.4},
                "subtitle": {"path": subtitle_path, "sha256": subtitle_sha},
            },
            "duration_tolerance_s": 0.1,
            "export": {
                "output_path": f"{style}/final.mp4", "width": 1080, "height": 1920, "fps": 30,
            },
        })
    return PreparedContentCandidate(
        content_id=CONTENT_ID, offer_id=OFFER_ID, edit_revision="fixture-edit-r1",
        manifests=manifests, asset_root=root,
    )


class FakeWorker:
    def __init__(self, *, fail_receipt_at=None, interrupted=False):
        self.events = []
        self.fail_receipt_at = fail_receipt_at
        self.interrupted = interrupted

    def upload_asset(self, content_id, filename, local_file, *, expected_sha256, asset_root):
        local_path = Path(local_file)
        self.events.append(("upload", content_id, filename, local_path))
        self.assert_root = Path(asset_root)
        data = local_path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        index = sum(event[0] == "upload" for event in self.events)
        if self.fail_receipt_at == index:
            digest = "0" * 64
        return AssetUploadReceipt(content_id, filename, digest, len(data), False)

    def submit_batch(self, manifests, *, edit_revision):
        self.events.append(("submit", edit_revision, copy.deepcopy(manifests)))
        if self.interrupted:
            raise BatchAdmissionInterrupted(BATCH_ID)
        return BatchSubmissionReceipt(
            batch_id=BATCH_ID, content_id=CONTENT_ID, offer_id=OFFER_ID,
            original_run_date_ist="2026-12-08", target_date="2026-12-18",
            eligible=True, reason="eligible",
            jobs=tuple({"job_id": f"er-{index:032x}", "state": "PENDING"}
                       for index in range(1, 5)),
        )


class PreAdmissionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "assets"
        self.root.mkdir(mode=0o700)
        self.candidate = make_candidate(self.root)

    def tearDown(self):
        self.temp.cleanup()

    @staticmethod
    def _synthetic_media_verifier(path, role):
        return None

    def submit(self, candidate, worker):
        return preupload_and_submit(
            candidate, worker, media_verifier=self._synthetic_media_verifier,
        )

    def test_uploads_26_flat_assets_before_submitting_remapped_manifests(self):
        worker = FakeWorker()
        original_outputs = [item["export"]["output_path"] for item in self.candidate.manifests]
        result = self.submit(self.candidate, worker)

        self.assertEqual(len(result.uploaded_assets), 26)
        self.assertEqual(len(worker.events), 27)
        self.assertTrue(all(event[0] == "upload" for event in worker.events[:26]))
        self.assertEqual(worker.events[-1][0], "submit")
        submitted = worker.events[-1][2]
        remote_paths = []
        for manifest in submitted:
            self.assertEqual(manifest["export"]["output_path"], original_outputs[STYLES.index(manifest["style_id"])])
            for slot in manifest["slots"]:
                if slot["occupied"]:
                    remote_paths.append(slot["clip"]["path"])
            remote_paths.extend([
                manifest["shared_media"]["audio"]["path"],
                manifest["shared_media"]["subtitle"]["path"],
            ])
        unique_remote = set(remote_paths)
        self.assertEqual(len(unique_remote), 26)
        self.assertTrue(all(path.startswith(f"{CONTENT_ID}/") for path in unique_remote))
        self.assertTrue(all(len(path.split("/")) == 2 for path in unique_remote))
        self.assertEqual(result.admission.batch_id, BATCH_ID)
        self.assertEqual(len(result.manifests), 4)

    def test_traversal_and_digest_mismatch_fail_before_any_upload(self):
        traversal = copy.deepcopy(self.candidate)
        manifests = copy.deepcopy(traversal.manifests)
        manifests[0]["slots"][0]["clip"]["path"] = "../outside.mp4"
        traversal = PreparedContentCandidate(
            traversal.content_id, traversal.offer_id, traversal.edit_revision,
            manifests, traversal.asset_root,
        )
        worker = FakeWorker()
        with self.assertRaisesRegex(PreAdmissionError, "unsafe"):
            self.submit(traversal, worker)
        self.assertEqual(worker.events, [])

        digest_mismatch = copy.deepcopy(self.candidate)
        manifests = copy.deepcopy(digest_mismatch.manifests)
        for manifest in manifests:
            manifest["shared_media"]["audio"]["sha256"] = "0" * 64
        digest_mismatch = PreparedContentCandidate(
            digest_mismatch.content_id, digest_mismatch.offer_id,
            digest_mismatch.edit_revision, manifests, digest_mismatch.asset_root,
        )
        worker = FakeWorker()
        with self.assertRaisesRegex(PreAdmissionError, "differ from the manifest"):
            self.submit(digest_mismatch, worker)
        self.assertEqual(worker.events, [])

    def test_v3_clip_and_narration_byte_limits_fail_before_any_upload(self):
        candidate = self.candidate
        manifests = copy.deepcopy(candidate.manifests)
        clip_ref = manifests[0]["slots"][0]["clip"]
        clip_path = self.root / clip_ref["path"]
        clip_bytes = b"x" * (25 * 1024 * 1024 + 1)
        clip_path.write_bytes(clip_bytes)
        clip_ref["sha256"] = hashlib.sha256(clip_bytes).hexdigest()
        oversized_clip = PreparedContentCandidate(
            candidate.content_id, candidate.offer_id, candidate.edit_revision,
            manifests, candidate.asset_root,
        )
        worker = FakeWorker()
        with self.assertRaisesRegex(PreAdmissionError, "25 MiB"):
            self.submit(oversized_clip, worker)
        self.assertEqual(worker.events, [])
        clip_path.write_bytes(b"synthetic clip STYLE_01 1")

        candidate = self.candidate
        manifests = copy.deepcopy(candidate.manifests)
        audio_path = self.root / manifests[0]["shared_media"]["audio"]["path"]
        audio_bytes = b"n" * (20 * 1024 * 1024 + 1)
        audio_path.write_bytes(audio_bytes)
        audio_digest = hashlib.sha256(audio_bytes).hexdigest()
        for manifest in manifests:
            manifest["shared_media"]["audio"]["sha256"] = audio_digest
        oversized_narration = PreparedContentCandidate(
            candidate.content_id, candidate.offer_id, candidate.edit_revision,
            manifests, candidate.asset_root,
        )
        worker = FakeWorker()
        with self.assertRaisesRegex(PreAdmissionError, "20 MiB"):
            self.submit(oversized_narration, worker)
        self.assertEqual(worker.events, [])

    def test_v3_aggregate_clip_limit_is_checked_before_any_upload(self):
        worker = FakeWorker()
        with patch("a3_cce_edit_room.pre_admission.MAX_AGGREGATE_CLIP_BYTES", 100):
            with self.assertRaisesRegex(PreAdmissionError, "600 MiB"):
                self.submit(self.candidate, worker)
        self.assertEqual(worker.events, [])

    def test_bad_upload_receipt_stops_before_batch_submission(self):
        worker = FakeWorker(fail_receipt_at=1)
        with self.assertRaisesRegex(PreAdmissionError, "receipt"):
            self.submit(self.candidate, worker)
        self.assertEqual(len(worker.events), 1)
        self.assertEqual(worker.events[0][0], "upload")

    def test_interrupted_batch_admission_id_propagates_after_all_uploads(self):
        worker = FakeWorker(interrupted=True)
        with self.assertRaises(BatchAdmissionInterrupted) as caught:
            self.submit(self.candidate, worker)
        self.assertEqual(caught.exception.batch_id, BATCH_ID)
        self.assertEqual(len(worker.events), 27)
        self.assertEqual(worker.events[-1][0], "submit")

    def test_media_probe_failure_stops_before_any_upload(self):
        worker = FakeWorker()

        def reject(path, role):
            raise ValueError("synthetic probe rejected")

        with self.assertRaisesRegex(PreAdmissionError, "media preflight failed"):
            preupload_and_submit(self.candidate, worker, media_verifier=reject)
        self.assertEqual(worker.events, [])

    def test_default_preflight_measures_clip_and_narration_bytes_before_upload(self):
        worker = FakeWorker()
        probed = []

        def fake_probe(path):
            probed.append(Path(path))
            if str(path).endswith("prepared.wav"):
                return {"streams": [{
                    "codec_type": "audio", "codec_name": "pcm_s16le",
                    "duration_seconds": 5.4,
                }]}
            return {"streams": [{
                "codec_type": "video", "codec_name": "h264", "width": 720,
                "height": 1280, "avg_frame_rate": "30/1", "duration_seconds": 5.4,
            }]}

        frames = ({"width": 720, "height": 1280, "timestamp_seconds": 0.0},
                  {"width": 720, "height": 1280, "timestamp_seconds": 5.4})
        with patch("a3_cce_edit_room.jobs.probe_source_media", side_effect=fake_probe), \
             patch("a3_cce_edit_room.jobs.probe_decoded_video_frames", return_value=frames) as frame_probe, \
             patch("a3_cce_edit_room.jobs.verify_source_video_decode",
                   return_value={"decoded": True}) as full_decode:
            preupload_and_submit(self.candidate, worker)
        self.assertEqual(len(probed), 25)  # 24 measured clips and one shared narration
        self.assertEqual(frame_probe.call_count, 24)
        self.assertEqual(full_decode.call_count, 24)
        self.assertEqual(len(worker.events), 27)

    def test_default_preflight_rejects_fast_or_changing_decoded_frames_before_upload(self):
        measured_video = {"streams": [{
            "codec_type": "video", "codec_name": "h264", "width": 720,
            "height": 1280, "avg_frame_rate": "30/1", "duration_seconds": 5.4,
        }]}
        invalid_frames = (
            (({"width": 720, "height": 1280, "timestamp_seconds": 0.0},),
             "at least two decoded"),
            (({"width": 720, "height": 1280, "timestamp_seconds": 0.0},
              {"width": 720, "height": 1280, "timestamp_seconds": 0.03}),
             "frame rate exceeds"),
            (({"width": 720, "height": 1280, "timestamp_seconds": 0.0},
              {"width": 640, "height": 1280, "timestamp_seconds": 5.4}),
             "geometry changes"),
        )
        for frames, error in invalid_frames:
            worker = FakeWorker()
            with patch("a3_cce_edit_room.jobs.probe_source_media", return_value=measured_video), \
                 patch("a3_cce_edit_room.jobs.probe_decoded_video_frames", return_value=frames), \
                 patch("a3_cce_edit_room.jobs.verify_source_video_decode"):
                with self.assertRaisesRegex(PreAdmissionError, error):
                    preupload_and_submit(self.candidate, worker)
            self.assertEqual(worker.events, [])


if __name__ == "__main__":
    unittest.main()
