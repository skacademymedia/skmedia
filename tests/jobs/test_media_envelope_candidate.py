"""Synthetic checks for the unapproved candidate CCE media envelope."""

import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

from a3_cce_edit_room.jobs import (
    JobError,
    probe_decoded_video_frames,
    probe_source_media,
    verify_source_video_decode,
)
from a3_cce_edit_room.media_envelope import (
    CCE_CANDIDATE_ENVELOPE,
    MIB,
    MediaEnvelopeError,
    validate_candidate_batch_video_sizes,
    validate_candidate_narration,
    validate_candidate_output_sizes,
    validate_candidate_request_body,
    validate_candidate_source_video,
    validate_candidate_text_artifacts,
    validate_candidate_working_storage,
)


class CandidateMediaEnvelopeTests(unittest.TestCase):
    def measured_video(self, **changes):
        video = {
            "codec_name": "h264", "width": 720, "height": 1280,
            "avg_frame_rate": "30/1", "r_frame_rate": "30/1",
        }
        video.update(changes)
        return video

    def decoded_frames(self, *, width=720, height=1280, duration=5, fps=30):
        return tuple({"width": width, "height": height, "timestamp_seconds": index / fps}
                     for index in range(round(duration * fps)))

    def test_candidate_accepts_portrait_profile_and_five_second_expected_fixture(self):
        accepted = validate_candidate_source_video(
            self.measured_video(), duration_s=5, file_size_bytes=25 * MIB,
            decoded_frames=self.decoded_frames(), slot_id="STYLE_01:S1_S1",
        )
        self.assertTrue(accepted["matches_expected_resolution"])
        self.assertEqual(accepted["frame_rate_fps"], 30.0)
        self.assertEqual(accepted["duration_seconds"], 5.0)

    def test_candidate_rejects_dimensions_orientation_fps_duration_and_size(self):
        rejected = (
            (self.measured_video(width=1281, height=1280), 5, 1),
            (self.measured_video(width=1280, height=720), 5, 1),
            (self.measured_video(avg_frame_rate="30001/1000"), 5, 1),
            (self.measured_video(avg_frame_rate="25/1", r_frame_rate="60/1"), 5, 1),
            (self.measured_video(), 6.001, 1),
            (self.measured_video(), 5, 25 * MIB + 1),
        )
        for video, duration, size in rejected:
            with self.subTest(video=video, duration=duration, size=size):
                with self.assertRaises(MediaEnvelopeError):
                    validate_candidate_source_video(
                        video, duration_s=duration, file_size_bytes=size,
                        decoded_frames=self.decoded_frames(duration=min(duration, 6)),
                        slot_id="fixture",
                    )

    def test_candidate_rejects_decoded_geometry_changes_and_frame_bursts(self):
        frames = list(self.decoded_frames())
        frames[20] = {"width": 640, "height": 1280, "timestamp_seconds": 20 / 30}
        with self.assertRaisesRegex(MediaEnvelopeError, "geometry changes"):
            validate_candidate_source_video(
                self.measured_video(), duration_s=5, file_size_bytes=1,
                decoded_frames=frames, slot_id="geometry-change",
            )
        frames = self.decoded_frames()[:2]
        frames = (frames[0], {**frames[1], "timestamp_seconds": 0.01})
        with self.assertRaisesRegex(MediaEnvelopeError, "decoded frame rate"):
            validate_candidate_source_video(
                self.measured_video(), duration_s=5, file_size_bytes=1,
                decoded_frames=frames, slot_id="frame-burst",
            )

    def test_candidate_batch_aggregate_count_and_file_caps(self):
        result = validate_candidate_batch_video_sizes([25 * MIB] * 24)
        self.assertEqual(result, {
            "clip_count": 24, "aggregate_source_video_bytes": 600 * MIB,
        })
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_batch_video_sizes([25 * MIB] * 23)
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_batch_video_sizes([25 * MIB + 1] + [1] * 23)

    def test_candidate_narration_duration_and_size_caps(self):
        validate_candidate_narration(duration_s=30, file_size_bytes=20 * MIB)
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_narration(duration_s=30.01, file_size_bytes=1)
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_narration(duration_s=1, file_size_bytes=20 * MIB + 1)

    def test_candidate_storage_budget_is_split_by_workload_type(self):
        envelope = CCE_CANDIDATE_ENVELOPE
        self.assertEqual(envelope.source_asset_store_bytes, 620 * MIB)
        self.assertEqual(envelope.output_stage_store_bytes, 2_000 * MIB)
        self.assertGreater(
            envelope.maximum_planned_working_bytes,
            envelope.source_asset_store_bytes + envelope.output_stage_store_bytes,
        )
        validate_candidate_working_storage(envelope.maximum_planned_working_bytes)
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_working_storage(envelope.maximum_planned_working_bytes - 1)

    def test_request_metadata_subtitle_and_output_limits_are_independent(self):
        envelope = CCE_CANDIDATE_ENVELOPE
        validate_candidate_request_body(envelope.max_request_body_bytes)
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_request_body(envelope.max_request_body_bytes + 1)
        validate_candidate_text_artifacts(
            metadata_bytes=envelope.max_metadata_bytes,
            subtitle_bytes=envelope.max_subtitle_bytes,
        )
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_text_artifacts(
                metadata_bytes=envelope.max_metadata_bytes + 1,
                subtitle_bytes=1,
            )
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_text_artifacts(
                metadata_bytes=1,
                subtitle_bytes=envelope.max_subtitle_bytes + 1,
            )
        result = validate_candidate_output_sizes(
            [100 * MIB] * 4, retained_stage_sizes=[100 * MIB] * 20,
        )
        self.assertEqual(result["final_output_bytes"], 400 * MIB)
        self.assertEqual(result["retained_stage_bytes"], 2_000 * MIB)
        with self.assertRaises(MediaEnvelopeError):
            validate_candidate_output_sizes([100 * MIB + 1] * 4)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools required")
    def test_five_second_720p_high_motion_clip_is_measured_from_bytes(self):
        # The filename is deliberately not a video extension: acceptance uses
        # ffprobe stream facts from encoded bytes, never an extension claim.
        with tempfile.TemporaryDirectory(prefix="a3-high-motion-", dir="/dev/shm") as temp:
            clip = Path(temp) / "source.asset"
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi",
                 "-i", "testsrc2=size=720x1280:rate=30:duration=5", "-an",
                 "-c:v", "libx264", "-preset", "ultrafast", "-crf", "25",
                 "-pix_fmt", "yuv420p", "-f", "mp4", "-y", str(clip)],
                check=True, capture_output=True, timeout=120,
            )
            decoded = verify_source_video_decode(clip)
            self.assertTrue(decoded["decoded"])
            decoded_frames = probe_decoded_video_frames(clip)
            probe = probe_source_media(clip)
            videos = [stream for stream in probe["streams"] if stream["codec_type"] == "video"]
            self.assertEqual(len(videos), 1)
            profile = validate_candidate_source_video(
                videos[0], duration_s=videos[0]["duration_seconds"],
                file_size_bytes=clip.stat().st_size, decoded_frames=decoded_frames,
                slot_id="benchmark:S1_S1",
            )
            self.assertTrue(profile["matches_expected_resolution"])
            self.assertEqual((profile["width"], profile["height"]), (720, 1280))
            self.assertEqual(profile["duration_seconds"], 5.0)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg tools required")
    def test_full_decode_rejects_corrupt_video_bytes(self):
        with tempfile.TemporaryDirectory(prefix="a3-corrupt-video-", dir="/dev/shm") as temp:
            corrupt = Path(temp) / "not-a-video.bin"
            corrupt.write_bytes(b"truncated fixture bytes")
            with self.assertRaisesRegex(JobError, "full decode"):
                verify_source_video_decode(corrupt)


if __name__ == "__main__":
    unittest.main()
