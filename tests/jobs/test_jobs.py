import hashlib
import json
import os
import sys
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from a3_cce_edit_room.jobs import (IdentityConflict, JobError, JobRunner, StageBlocked,
                                   _bounded_probe_call, probe_source_media,
                                   validate_final_output_probe,
                                   validate_source_video_profile)
from a3_cce_edit_room.render import slot_selection_sha256


def write_asset(root: Path, relative: str, content: bytes) -> str:
    path = root / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return hashlib.sha256(content).hexdigest()


def fixture_manifest(asset_root: Path, output_name: str = "batch/style_01.mp4"):
    slots = []
    for index, name in enumerate(("S1_S1", "S1_S2", "S2_S1", "S2_S2",
                                  "S3_S1", "S3_S2", "S4_S1", "S4_S2")):
        if index in (1, 6):
            slots.append({"slot_id": name, "occupied": False})
            continue
        relative = f"clips/{name}.mp4"
        digest = write_asset(asset_root, relative, f"synthetic clip {name}".encode())
        slots.append({"slot_id": name, "occupied": True, "clip": {
            "path": relative, "sha256": digest, "source_duration_s": 2.0,
            "trim_in_s": 0.0, "trim_out_s": 2.0,
        }})
    audio_digest = write_asset(asset_root, "audio/shared.wav", b"synthetic audio")
    subtitle_digest = write_asset(asset_root, "captions/shared.ass", b"synthetic subtitle")
    output_relative = Path(output_name)
    (asset_root.parent / "out" / output_relative.parent).mkdir(parents=True, exist_ok=True)
    content_id = "FIXTURE_001"
    offer_id = "OFFER_FIXTURE_001"
    style_id = "STYLE_01"
    occupied_slots = [slot["slot_id"] for slot in slots if slot["occupied"]]
    approval_ref = "fixture:FIXTURE_001:STYLE_01"
    revision = "fixture-map-rev-1"
    source_record_sha256 = hashlib.sha256(b"approved test slot map").hexdigest()
    selection_sha256 = slot_selection_sha256(
        content_id=content_id,
        offer_id=offer_id,
        style_id=style_id,
        revision=revision,
        approval_ref=approval_ref,
        source_record_sha256=source_record_sha256,
        occupied_slots=occupied_slots,
    )
    return {
        "schema_version": "a3-cce-edit-manifest/v2",
        "content_id": content_id, "offer_id": offer_id,
        "style_id": style_id, "slots": slots,
        "approved_slot_map": {
            "approval_ref": approval_ref,
            "revision": revision,
            "source_record_sha256": source_record_sha256,
            "occupied_slots": occupied_slots,
            "selection_sha256": selection_sha256,
        },
        "junctions": [{"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
                      {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
                      {"type": "cut"}],
        "shared_media": {
            "audio": {"path": "audio/shared.wav", "sha256": audio_digest,
                      "duration_s": 11.4},
            "subtitle": {"path": "captions/shared.ass", "sha256": subtitle_digest},
        },
        "duration_tolerance_s": 0.05,
        "export": {"output_path": output_name, "width": 1080, "height": 1920, "fps": 30},
    }


class FakeProcess:
    def __init__(self, argv, return_code=0, *, create_output=True, wait_interrupt=False):
        self.argv = argv
        self.return_code = return_code
        self.pid = os.getpid()
        self.create_output = create_output
        self.wait_interrupt = wait_interrupt
        self.wait_timeout = False
        self.signals = []
        self.wait_calls = 0
        if create_output:
            Path(argv[-1]).write_bytes(b"synthetic rendered stage")

    def wait(self, timeout=None):
        self.wait_calls += 1
        if self.wait_timeout and self.wait_calls == 1:
            raise subprocess.TimeoutExpired(["ffmpeg"], timeout)
        if self.wait_interrupt and self.wait_calls == 1:
            raise KeyboardInterrupt()
        return self.return_code

    def send_signal(self, sig):
        self.signals.append(sig)

    def kill(self):
        self.signals.append("KILL")

    def terminate(self):
        self.signals.append("TERM")


class JobRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.assets = self.root / "assets"
        self.outputs = self.root / "out"
        self.assets.mkdir(mode=0o700)
        os.chmod(self.assets, 0o700)
        self.outputs.mkdir()
        self.state = self.root / "state" / "jobs.sqlite3"
        self.state.parent.mkdir()
        self.runner = JobRunner(self.state, asset_root=self.assets, output_root=self.outputs)
        self.manifest = fixture_manifest(self.assets)
        self.source_probe_patch = patch.object(
            self.runner, "_measure_source_assets", side_effect=self.synthetic_source_probes)
        self.source_probe_patch.start()
        self.addCleanup(self.source_probe_patch.stop)

    def test_asset_root_must_be_private_and_canonical(self):
        with tempfile.TemporaryDirectory() as root:
            parent = Path(root)
            assets = parent / "assets"
            outputs = parent / "outputs"
            state_dir = parent / "state"
            assets.mkdir(mode=0o700)
            os.chmod(assets, 0o700)
            outputs.mkdir()
            state_dir.mkdir()
            state = state_dir / "jobs.sqlite3"

            os.chmod(assets, 0o755)
            with self.assertRaisesRegex(ValueError, "mode 0700"):
                JobRunner(state, asset_root=assets, output_root=outputs)

            os.chmod(assets, 0o700)
            alias = parent / "asset-alias"
            alias.symlink_to(assets, target_is_directory=True)
            with self.assertRaisesRegex(ValueError, "symlink path components"):
                JobRunner(state, asset_root=alias, output_root=outputs)

    @staticmethod
    def synthetic_source_probes(manifest):
        return {
            "clips": [{"slot_id": slot["slot_id"],
                       "duration_seconds": slot["clip"]["source_duration_s"],
                       "codec_name": "h264", "width": 1080, "height": 1920,
                       "frame_rate": "30/1"}
                      for slot in manifest["slots"] if slot["occupied"]],
            "audio": {"duration_seconds": manifest["shared_media"]["audio"]["duration_s"],
                      "codec_name": "pcm_s16le", "sample_rate": "48000", "channels": 1},
        }

    def tearDown(self):
        self.temp.cleanup()

    def test_create_is_idempotent_for_same_identity_and_inputs(self):
        first = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        second = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        self.assertEqual(first["job_id"], second["job_id"])
        self.assertEqual(first["state"], "PENDING")
        self.assertEqual([s["stage_name"] for s in first["stages"]],
                         ["preflight", "render_01", "render_02", "render_03",
                          "render_04", "render_05"])

    def test_ffmpeg_plan_has_a_bounded_file_size_for_every_render_stage(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="bounded-output")
        with self.runner._connect() as db:
            stages = db.execute("SELECT stage_name, argv_json, output_path FROM stages "
                                "WHERE job_id=? AND ordinal>0 ORDER BY ordinal",
                                (receipt["job_id"],)).fetchall()
        for stage in stages:
            command = json.loads(stage["argv_json"])
            cap_index = command.index("-fs")
            self.assertEqual(int(command[cap_index + 1]), self.runner.max_output_bytes)
            self.assertEqual(command[-1], stage["output_path"])

    def test_output_store_capacity_is_checked_before_a_stage_launch(self):
        self.runner.max_output_store_bytes = 1_048_576
        receipt = self.runner.create_or_get(self.manifest, edit_revision="output-store-full")
        (self.outputs / "prior-stage.bin").write_bytes(bytes(1_048_576))
        with patch("a3_cce_edit_room.jobs.subprocess.Popen") as launch:
            with self.assertRaisesRegex(StageBlocked, "capacity is exhausted"):
                self.runner.run(receipt["job_id"])
        launch.assert_not_called()
        self.assertEqual(self.runner.status(receipt["job_id"])["stages"][1]["status"],
                         "PENDING")

    def test_output_store_scan_fails_closed_on_unreadable_subdirectory(self):
        unreadable = self.outputs / "unreadable"
        unreadable.mkdir()
        os.chmod(unreadable, 0)
        try:
            with self.assertRaisesRegex(JobError, "traversal failed closed"):
                self.runner._measure_output_store()
        finally:
            os.chmod(unreadable, 0o700)

    def test_stage_file_cap_is_reduced_to_remaining_output_store_capacity(self):
        self.runner.max_output_bytes = 4_194_304
        self.runner.max_output_store_bytes = 2_097_152
        receipt = self.runner.create_or_get(self.manifest, edit_revision="output-store-remaining")
        (self.outputs / "prior-stage.bin").write_bytes(bytes(1_572_864))
        launched = []

        def fake_popen(argv, **kwargs):
            launched.append(tuple(argv))
            return FakeProcess(argv)

        with patch("a3_cce_edit_room.jobs.subprocess.Popen", side_effect=fake_popen):
            self.runner._run_stage(receipt["job_id"], "render_01")
        cap_index = launched[0].index("-fs")
        self.assertEqual(int(launched[0][cap_index + 1]), 524_288)
        updated = self.runner.status(receipt["job_id"])["stages"][1]
        with self.runner._connect() as db:
            persisted_command = json.loads(db.execute(
                "SELECT argv_json FROM stages WHERE job_id=? AND stage_name=?",
                (receipt["job_id"], "render_01")).fetchone()[0])
        self.assertEqual(persisted_command[cap_index + 1], "524288")
        self.assertEqual(updated["status"], "SUCCEEDED")

    def test_stage_at_file_size_cap_becomes_uncertain(self):
        self.runner.max_output_bytes = 1_048_576
        receipt = self.runner.create_or_get(self.manifest, edit_revision="at-output-cap")

        def fake_popen(argv, **kwargs):
            Path(argv[-1]).write_bytes(bytes(self.runner.max_output_bytes))
            return FakeProcess(argv, create_output=False)

        with patch("a3_cce_edit_room.jobs.subprocess.Popen", side_effect=fake_popen):
            with self.assertRaisesRegex(StageBlocked, "size/file-store cap"):
                self.runner.run(receipt["job_id"])
        result = self.runner.status(receipt["job_id"])
        self.assertEqual(result["stages"][1]["status"], "UNCERTAIN")

    def test_identity_replay_with_changed_manifest_is_rejected(self):
        self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        changed = dict(self.manifest, harmless_metadata="different bytes")
        with self.assertRaises(IdentityConflict):
            self.runner.create_or_get(changed, edit_revision="edit-r7")

    def test_executes_serial_plan_and_records_each_output_digest(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        launches = []

        def fake_popen(argv, **kwargs):
            launches.append((tuple(argv), kwargs))
            return FakeProcess(argv)

        with patch("a3_cce_edit_room.jobs.subprocess.Popen", side_effect=fake_popen), \
                patch.object(self.runner, "_probe_final_output", return_value={"video_codec": "h264"}):
            completed = self.runner.run(receipt["job_id"])
        self.assertEqual(completed["state"], "SUCCEEDED")
        self.assertEqual(len(launches), 5)
        self.assertTrue(all(kwargs.get("shell") is False for _, kwargs in launches))
        self.assertTrue(all(";" not in " ".join(argv) or "-filter_complex" in argv
                            for argv, _ in launches))
        for stage in completed["stages"][1:]:
            self.assertEqual(stage["status"], "SUCCEEDED")
            self.assertTrue(stage["output_sha256"])

    def test_nonzero_exit_is_failed_and_requires_explicit_safe_retry(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        calls = 0

        def fake_popen(argv, **kwargs):
            nonlocal calls
            calls += 1
            if calls == 1:
                return FakeProcess(argv, return_code=41, create_output=False)
            return FakeProcess(argv)

        with patch("a3_cce_edit_room.jobs.subprocess.Popen", side_effect=fake_popen), \
                patch.object(self.runner, "_probe_final_output", return_value={"video_codec": "h264"}):
            with self.assertRaises(StageBlocked):
                self.runner.run(receipt["job_id"])
            failed = self.runner.status(receipt["job_id"])
            self.assertEqual(failed["stages"][1]["status"], "FAILED")
            with self.assertRaises(StageBlocked):
                self.runner.run(receipt["job_id"])
            self.runner.retry_failed_stage(receipt["job_id"], "render_01")
            complete = self.runner.run(receipt["job_id"])
        self.assertEqual(complete["state"], "SUCCEEDED")
        self.assertEqual(calls, 6)  # one failed launch and five successful stages
        self.assertEqual(complete["stages"][1]["attempt_count"], 2)

    def test_final_output_probe_requires_approved_mp4_profile_and_narration_duration(self):
        compatible = {
            "streams": [
                {"codec_type": "video", "codec_name": "h264", "width": 1080,
                 "height": 1920, "r_frame_rate": "30/1"},
                {"codec_type": "audio", "codec_name": "aac", "duration": "11.4"},
            ],
            "format": {"format_name": "mov,mp4,m4a,3gp,3g2,mj2", "duration": "11.4"},
        }
        accepted = validate_final_output_probe(compatible, self.manifest)
        self.assertEqual(accepted["video_codec"], "h264")
        self.assertEqual(accepted["audio_codec"], "aac")
        self.assertEqual(accepted["video_frame_rate"], "30/1")
        self.assertEqual(accepted["audio_stream_duration_seconds"], 11.4)

        wrong_fps = json.loads(json.dumps(compatible))
        wrong_fps["streams"][0]["r_frame_rate"] = "25/1"
        with self.assertRaisesRegex(JobError, "frame rate"):
            validate_final_output_probe(wrong_fps, self.manifest)

        wrong_duration = json.loads(json.dumps(compatible))
        wrong_duration["format"]["duration"] = "10.0"
        with self.assertRaisesRegex(JobError, "duration"):
            validate_final_output_probe(wrong_duration, self.manifest)

        short_audio = json.loads(json.dumps(compatible))
        short_audio["streams"][1]["duration"] = "9.0"
        with self.assertRaisesRegex(JobError, "audio stream duration"):
            validate_final_output_probe(short_audio, self.manifest)

    def test_source_probe_uses_fixed_bounded_ffprobe_invocation(self):
        payload = {
            "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1080,
                         "height": 1920, "pix_fmt": "yuv420p",
                         "avg_frame_rate": "30/1", "duration": "2.0"}],
            "format": {"format_name": "mov,mp4", "duration": "2.0"},
        }
        with patch("a3_cce_edit_room.jobs._bounded_probe_call") as run:
            run.return_value = (0, json.dumps(payload).encode(), b"")
            source = self.assets / "clips" / "S1_S1.mp4"
            source.write_bytes(b"probe fixture")
            measured = probe_source_media(source)
        args, kwargs = run.call_args
        self.assertEqual(args[0][:3], ["ffprobe", "-v", "error"])
        self.assertEqual(kwargs["timeout_seconds"], 20.0)
        self.assertEqual(kwargs["stdout_limit"], 65_536)
        self.assertEqual(kwargs["stderr_limit"], 4_096)
        self.assertEqual(measured["duration_seconds"], 2.0)
        self.assertEqual(measured["streams"][0]["codec_name"], "h264")
        self.assertEqual(measured["streams"][0]["pix_fmt"], "yuv420p")
        self.assertIn("pix_fmt", args[0][4])

    def test_source_video_profile_is_measured_and_envelope_bounded(self):
        profile = validate_source_video_profile(
            {"codec_name": "h264", "width": 3840, "height": 2160,
             "pix_fmt": "yuv420p", "avg_frame_rate": "30000/1001"},
            slot_id="S1_S1",
        )
        self.assertEqual(profile["width"], 3840)
        self.assertEqual(profile["height"], 2160)
        self.assertEqual(profile["frame_rate"], "30000/1001")
        self.assertAlmostEqual(profile["frame_rate_fps"], 29.97003, places=4)

        for invalid in (
            {"codec_name": "h264", "width": 0, "height": 1920, "avg_frame_rate": "30/1"},
            {"codec_name": "h264", "width": 7680, "height": 4321, "avg_frame_rate": "30/1"},
            {"codec_name": "h264", "width": 1920, "height": 1080, "avg_frame_rate": "240/1"},
            {"codec_name": "", "width": 1920, "height": 1080, "avg_frame_rate": "30/1"},
        ):
            with self.assertRaises(JobError):
                validate_source_video_profile(invalid, slot_id="S1_S1")

    def test_ffprobe_pipe_reader_enforces_streaming_output_bound(self):
        command = [sys.executable, "-c", "import sys; sys.stdout.buffer.write(b'x' * 200000)"]
        with self.assertRaisesRegex(JobError, "stdout exceeded"):
            _bounded_probe_call(command, timeout_seconds=2, stdout_limit=100,
                                stderr_limit=100)

    def test_source_probe_uses_measured_stream_duration_without_container_fallback(self):
        payload = {
            "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1080,
                         "height": 1920, "duration": "N/A", "duration_ts": "2000",
                         "time_base": "1/1000"}],
            "format": {"format_name": "mov,mp4", "duration": "2.0"},
        }
        source = self.assets / "clips" / "S1_S1.mp4"
        source.write_bytes(b"probe fixture")
        with patch("a3_cce_edit_room.jobs._bounded_probe_call",
                   return_value=(0, json.dumps(payload).encode(), b"")):
            measured = probe_source_media(source)
        self.assertEqual(measured["streams"][0]["duration_seconds"], 2.0)

        payload["streams"][0].pop("duration_ts")
        payload["streams"][0].pop("time_base")
        with patch("a3_cce_edit_room.jobs._bounded_probe_call",
                   return_value=(0, json.dumps(payload).encode(), b"")):
            no_stream_duration = probe_source_media(source)
        self.assertNotIn("duration_seconds", no_stream_duration["streams"][0])

    def test_manifest_preflight_binds_audio_duration_to_probe_receipt(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-probe")
        self.assertEqual(receipt["state"], "PENDING")
        preflight = next(stage for stage in receipt["stages"]
                         if stage["stage_name"] == "preflight")
        self.assertEqual(len(preflight["observation"]["source_probes"]["clips"]), 6)
        self.assertEqual(preflight["observation"]["source_probes"]["audio"]["duration_seconds"],
                         self.manifest["shared_media"]["audio"]["duration_s"])

    def test_interrupt_leaves_uncertain_receipt_and_never_relaunches(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        launches = []

        def fake_popen(argv, **kwargs):
            launches.append(argv)
            return FakeProcess(argv, create_output=False, wait_interrupt=True)

        with patch("a3_cce_edit_room.jobs.subprocess.Popen", side_effect=fake_popen):
            with self.assertRaises(KeyboardInterrupt):
                self.runner.run(receipt["job_id"])
            uncertain = self.runner.status(receipt["job_id"])
            self.assertEqual(uncertain["state"], "UNCERTAIN")
            with self.assertRaises(StageBlocked):
                self.runner.run(receipt["job_id"])
        self.assertEqual(len(launches), 1)

    def test_ffmpeg_timeout_is_terminated_and_left_uncertain(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-timeout")
        output_path = receipt["stages"][1]["output_path"]
        process = FakeProcess([output_path], create_output=False)
        process.wait_timeout = True
        with patch("a3_cce_edit_room.jobs.subprocess.Popen", return_value=process):
            with self.assertRaisesRegex(StageBlocked, "timed out"):
                self.runner.run(receipt["job_id"])
        self.assertIn("TERM", process.signals)
        status = self.runner.status(receipt["job_id"])
        self.assertEqual(status["state"], "UNCERTAIN")
        self.assertEqual(status["stages"][1]["status"], "UNCERTAIN")
        with self.assertRaises(StageBlocked):
            self.runner.run(receipt["job_id"])

    def test_existing_output_is_reconciled_and_not_overwritten(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        # The public receipt intentionally omits stored argv; derive the path from output metadata.
        output = Path(receipt["stages"][1]["output_path"])
        output.write_bytes(b"unclaimed artifact")
        observed = self.runner.status(receipt["job_id"])
        self.assertEqual(observed["stages"][1]["status"], "UNCERTAIN")
        with patch("a3_cce_edit_room.jobs.subprocess.Popen") as launch:
            with self.assertRaises(StageBlocked):
                self.runner.run(receipt["job_id"])
            launch.assert_not_called()

    def test_changed_source_digest_blocks_next_stage(self):
        receipt = self.runner.create_or_get(self.manifest, edit_revision="edit-r7")
        first_asset = self.assets / "clips/S1_S1.mp4"
        first_asset.write_bytes(b"changed after admission")
        with patch("a3_cce_edit_room.jobs.subprocess.Popen") as launch:
            with self.assertRaises(StageBlocked):
                self.runner.run(receipt["job_id"])
            launch.assert_not_called()


if __name__ == "__main__":
    unittest.main()
