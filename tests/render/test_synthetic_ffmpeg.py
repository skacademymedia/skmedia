"""Mechanical integration using disposable generated media only."""

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "render"))

from a3_cce_edit_room.jobs import validate_final_output_probe
from a3_cce_edit_room.render import bind_and_verify_assets, compile_ffmpeg_plan
from test_render import sample_manifest


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg tools required")
class SyntheticFfmpegTests(unittest.TestCase):
    def test_six_clip_composition_with_xfades_captions_and_audio(self):
        with tempfile.TemporaryDirectory(prefix="a3-edit-room-test-") as temp:
            root = Path(temp)
            physical_clip_names = ["S1_S1", "S2_S1", "S2_S2", "S3_S1", "S3_S2", "S4_S2"]
            colors = ["red", "green", "blue", "yellow", "purple", "orange"]
            clip_data = []
            for name, color in zip(physical_clip_names, colors):
                path = root / f"{name}.mp4"
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                     f"color=c={color}:s=160x284:r=30:d=2", "-an", "-c:v", "libx264",
                     "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-t", "2", "-y", str(path)],
                    check=True, capture_output=True,
                )
                clip_data.append({
                    "path": path.name,
                    "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                    "source_duration_s": 2.0,
                    "trim_in_s": 0.0,
                    "trim_out_s": 2.0,
                })

            audio = root / "shared.wav"
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-f", "lavfi", "-i",
                 "sine=frequency=440:sample_rate=48000:duration=11.4", "-c:a", "pcm_s16le",
                 "-y", str(audio)], check=True, capture_output=True,
            )
            subtitle = root / "shared.ass"
            subtitle.write_text(
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 1080\nPlayResY: 1920\n"
                "[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, "
                "OutlineColour, BackColour, Bold, Italic, BorderStyle, Outline, Shadow, Alignment, "
                "MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Noto Sans Tamil,56,&H00FFFFFF,&H000000FF,&H00000000,&H80000000,"
                "0,0,1,3,1,2,50,50,120,1\n[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:00.50,0:00:01.50,Default,,0,0,0,,வணக்கம்\n",
                encoding="utf-8",
            )
            manifest = sample_manifest()
            clip_iter = iter(clip_data)
            for slot in manifest["slots"]:
                if slot["occupied"]:
                    slot["clip"] = next(clip_iter)
            manifest["shared_media"]["audio"] = {
                "path": audio.name, "sha256": hashlib.sha256(audio.read_bytes()).hexdigest(),
                "duration_s": 11.4,
            }
            manifest["shared_media"]["subtitle"] = {
                "path": subtitle.name, "sha256": hashlib.sha256(subtitle.read_bytes()).hexdigest(),
            }
            output_root = root / "output"
            output_root.mkdir()
            manifest["export"]["output_path"] = "fixture-output.mp4"
            manifest = bind_and_verify_assets(manifest, asset_root=root, output_root=output_root)
            output = Path(manifest["export"]["output_path"])
            for argv in compile_ffmpeg_plan(manifest):
                result = subprocess.run(argv, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, msg=result.stderr[-4000:])

            probe = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries",
                 "stream=codec_name,codec_type,width,height,r_frame_rate,duration,duration_ts,time_base",
                 "-show_entries", "format=duration", "-of", "json", str(output)],
                check=True, capture_output=True, text=True,
            )
            data = json.loads(probe.stdout)
            video = next(stream for stream in data["streams"] if stream["codec_type"] == "video")
            sound = next(stream for stream in data["streams"] if stream["codec_type"] == "audio")
            self.assertEqual((video["codec_name"], video["width"], video["height"],
                              video["r_frame_rate"]), ("h264", 1080, 1920, "30/1"))
            self.assertEqual(sound["codec_name"], "aac")
            self.assertLessEqual(abs(float(data["format"]["duration"]) - 11.4), 0.12)
            acceptance = validate_final_output_probe(data, manifest)
            self.assertEqual(acceptance["video_width"], 1080)
            self.assertEqual(acceptance["video_height"], 1920)
            self.assertEqual(acceptance["audio_codec"], "aac")
            self.assertLessEqual(abs(acceptance["audio_stream_duration_seconds"] - 11.4), 0.12)


if __name__ == "__main__":
    unittest.main()
