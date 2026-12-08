import hashlib
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "render"))

import a3_cce_edit_room.batch as batch_module
from a3_cce_edit_room.batch import (BatchContractError, BatchInterrupted, admit_batch,
                                    resume_batch, validate_batch_manifests)
from a3_cce_edit_room.calendar import IST, STYLES
from test_render import refresh_approved_slot_map, sample_manifest


def fixture_batch():
    manifests = []
    for style_index, style in enumerate(STYLES):
        manifest = sample_manifest()
        manifest["style_id"] = style
        refresh_approved_slot_map(manifest)
        manifest["export"]["output_path"] = f"FIXTURE_001/{style}.mp4"
        for slot in manifest["slots"]:
            if not slot["occupied"]:
                continue
            clip = slot["clip"]
            clip["path"] = f"FIXTURE_001/{style}/{slot['slot_id']}.mp4"
            clip["sha256"] = hashlib.sha256(clip["path"].encode()).hexdigest()
        manifests.append(manifest)
    return manifests


class BatchTests(unittest.TestCase):
    def test_requires_four_styles_24_distinct_clips_and_shared_audio(self):
        ordered = validate_batch_manifests(fixture_batch())
        self.assertEqual([item["style_id"] for item in ordered], list(STYLES))
        self.assertEqual(len({slot["clip"]["path"] for item in ordered
                              for slot in item["slots"] if slot["occupied"]}), 24)

        bad = fixture_batch()
        bad[1]["slots"][0]["clip"]["path"] = bad[0]["slots"][0]["clip"]["path"]
        with self.assertRaisesRegex(BatchContractError, "24 distinct source clip"):
            validate_batch_manifests(bad)

        bad = fixture_batch()
        bad[2]["shared_media"]["audio"]["sha256"] = "d" * 64
        with self.assertRaisesRegex(BatchContractError, "same shared narration"):
            validate_batch_manifests(bad)

    def test_admission_freezes_run_date_and_skips_sunday_without_receipts(self):
        class Runner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.calls = []

            def create_or_get(self, manifest, *, edit_revision):
                self.calls.append((manifest["style_id"], edit_revision))
                return {"job_id": f"{manifest['style_id']}:{edit_revision}", "state": "PENDING"}

        with tempfile.TemporaryDirectory() as root:
            runner = Runner(Path(root) / "jobs.sqlite3")
            admitted = admit_batch(
                runner, fixture_batch(),
                run_at=datetime(2026, 12, 5, 10, 0, tzinfo=IST), edit_revision="edit-r1",
            )
            self.assertTrue(admitted.eligible)
            self.assertEqual(admitted.original_run_date_ist, "2026-12-05")
            self.assertEqual(admitted.target_date, "2026-12-15")
            self.assertEqual(len(admitted.jobs), 4)
            self.assertTrue(all(call[1] == "2026-12-05:edit-r1" for call in runner.calls))

            before = len(runner.calls)
            skipped = admit_batch(
                runner, fixture_batch(),
                run_at=datetime(2026, 12, 10, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30))),
                edit_revision="edit-r1",
            )
            self.assertFalse(skipped.eligible)
            self.assertEqual(skipped.reason, "target_date_is_sunday")
            self.assertEqual(skipped.jobs, ())
            self.assertEqual(len(runner.calls), before)

    def test_worker_batch_checks_aggregate_clip_bytes_before_creating_receipts(self):
        class Runner:
            def __init__(self, state_path, asset_root):
                self.state_path = state_path
                self.asset_root = asset_root
                self.calls = []

            def create_or_get(self, manifest, *, edit_revision):
                self.calls.append(manifest["style_id"])
                return {"job_id": manifest["style_id"], "state": "PENDING"}

        with tempfile.TemporaryDirectory() as temporary:
            base = Path(temporary)
            asset_root = base / "assets"
            asset_root.mkdir()
            manifests = fixture_batch()
            for manifest in manifests:
                manifest["shared_media"]["audio"]["path"] = "FIXTURE_001/audio/shared.wav"
            for manifest in manifests:
                for slot in manifest["slots"]:
                    if slot["occupied"]:
                        asset = asset_root / slot["clip"]["path"]
                        asset.parent.mkdir(parents=True, exist_ok=True)
                        asset.write_bytes(b"x")
            narration = asset_root / manifests[0]["shared_media"]["audio"]["path"]
            narration.parent.mkdir(parents=True, exist_ok=True)
            narration.write_bytes(b"audio")
            runner = Runner(base / "jobs.sqlite3", asset_root)
            with patch.object(batch_module, "MAX_AGGREGATE_CLIP_BYTES", 23):
                with self.assertRaisesRegex(BatchContractError, "600 MiB"):
                    admit_batch(runner, manifests,
                                run_at=datetime(2026, 12, 5, 10, 0, tzinfo=IST),
                                edit_revision="edit-r1")
            self.assertEqual(runner.calls, [])

    def test_interrupted_admission_resumes_with_frozen_original_date(self):
        class Runner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.calls = []
                self.fail_once = True

            def create_or_get(self, manifest, *, edit_revision):
                self.calls.append((manifest["style_id"], edit_revision))
                if self.fail_once and manifest["style_id"] == "STYLE_02":
                    self.fail_once = False
                    raise OSError("synthetic interruption")
                return {"job_id": f"{manifest['style_id']}:{edit_revision}", "state": "PENDING"}

            def status(self, job_id):
                return {"job_id": job_id, "state": "PENDING"}

        with tempfile.TemporaryDirectory() as root:
            runner = Runner(Path(root) / "jobs.sqlite3")
            with self.assertRaises(BatchInterrupted) as interrupted:
                admit_batch(runner, fixture_batch(),
                            run_at=datetime(2026, 12, 5, 10, 0, tzinfo=IST),
                            edit_revision="edit-r1")
            resumed = resume_batch(runner, interrupted.exception.batch_id)
            self.assertEqual(resumed.original_run_date_ist, "2026-12-05")
            self.assertEqual(resumed.target_date, "2026-12-15")
            self.assertEqual(resumed.status, "READY")
            self.assertEqual(len(resumed.jobs), 4)
            self.assertTrue(all(revision == "2026-12-05:edit-r1"
                                for _, revision in runner.calls))

    def test_only_one_eligible_content_batch_can_be_admitted_per_ist_date(self):
        class Runner:
            def __init__(self, state_path):
                self.state_path = state_path

            def create_or_get(self, manifest, *, edit_revision):
                return {"job_id": f"{manifest['style_id']}:{edit_revision}", "state": "PENDING"}

        with tempfile.TemporaryDirectory() as root:
            runner = Runner(Path(root) / "jobs.sqlite3")
            run_at = datetime(2026, 12, 5, 10, 0, tzinfo=IST)
            admit_batch(runner, fixture_batch(), run_at=run_at, edit_revision="edit-r1")
            second = fixture_batch()
            second[0]["content_id"] = "CONTENT_FIXTURE_002"
            second[0]["offer_id"] = "OFFER_FIXTURE_002"
            for manifest in second[1:]:
                manifest["content_id"] = "CONTENT_FIXTURE_002"
                manifest["offer_id"] = "OFFER_FIXTURE_002"
            for manifest in second:
                refresh_approved_slot_map(manifest)
            with self.assertRaisesRegex(BatchContractError, "already admitted"):
                admit_batch(runner, second, run_at=run_at, edit_revision="edit-r1")

    def test_rejects_late_trigger_and_duplicate_style(self):
        with self.assertRaisesRegex(BatchContractError, "10:00"):
            admit_batch(None, fixture_batch(),
                        run_at=datetime(2026, 12, 5, 9, 59, tzinfo=IST), edit_revision="r1")
        bad = fixture_batch()
        bad[3]["style_id"] = "STYLE_03"
        refresh_approved_slot_map(bad[3])
        with self.assertRaisesRegex(BatchContractError, "STYLE_01 through STYLE_04"):
            validate_batch_manifests(bad)


if __name__ == "__main__":
    unittest.main()
