import hashlib
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from a3_cce_edit_room.render import (
    ManifestError, bind_and_verify_assets, compile_ffmpeg_plan,
    slot_selection_sha256, validate_manifest,
)


def sample_manifest():
    slots = []
    for name in ("S1_S1", "S1_S2", "S2_S1", "S2_S2", "S3_S1", "S3_S2",
                 "S4_S1", "S4_S2"):
        if name in {"S1_S2", "S4_S1"}:
            slots.append({"slot_id": name, "occupied": False})
        else:
            slots.append({
                "slot_id": name,
                "occupied": True,
                "clip": {
                    "path": f"/fixtures/{name}.mp4",
                    "sha256": "a" * 64,
                    "source_duration_s": 2.0,
                    "trim_in_s": 0.0,
                    "trim_out_s": 2.0,
                },
            })
    manifest = {
        "schema_version": "a3-cce-edit-manifest/v2",
        "content_id": "FIXTURE_001",
        "offer_id": "OFFER_FIXTURE_001",
        "style_id": "STYLE_01",
        "slots": slots,
        "junctions": [
            {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
            {"type": "cut"}, {"type": "xfade", "duration_s": 0.3},
            {"type": "cut"},
        ],
        "shared_media": {
            "audio": {"path": "/fixtures/shared.wav", "sha256": "b" * 64,
                      "duration_s": 11.4},
            "subtitle": {"path": "/fixtures/shared.ass", "sha256": "c" * 64},
        },
        "duration_tolerance_s": 0.05,
        "export": {"output_path": "/fixtures/out.mp4", "width": 1080,
                   "height": 1920, "fps": 30},
    }
    refresh_approved_slot_map(manifest)
    return manifest


def refresh_approved_slot_map(manifest):
    occupied = [slot["slot_id"] for slot in manifest["slots"] if slot["occupied"]]
    approval_ref = f"fixture:{manifest['content_id']}:{manifest['style_id']}"
    revision = "fixture-map-rev-1"
    source_record_sha256 = hashlib.sha256(
        f"{manifest['content_id']}:{manifest['offer_id']}:{manifest['style_id']}".encode()
    ).hexdigest()
    selection_sha256 = slot_selection_sha256(
        content_id=manifest["content_id"],
        offer_id=manifest["offer_id"],
        style_id=manifest["style_id"],
        revision=revision,
        approval_ref=approval_ref,
        source_record_sha256=source_record_sha256,
        occupied_slots=occupied,
    )
    manifest["approved_slot_map"] = {
        "approval_ref": approval_ref,
        "revision": revision,
        "source_record_sha256": source_record_sha256,
        "occupied_slots": occupied,
        "selection_sha256": selection_sha256,
    }
    return manifest


class RenderManifestTests(unittest.TestCase):
    def test_accepts_explicit_six_of_eight_and_calculates_duration(self):
        normalized = validate_manifest(sample_manifest())
        self.assertEqual(len(normalized["clips"]), 6)
        self.assertAlmostEqual(normalized["duration_s"], 11.4)

    def test_compiles_serial_argv_plan_with_two_xfades_and_three_cuts(self):
        plan = compile_ffmpeg_plan(sample_manifest())
        commands = [" ".join(argv) for argv in plan]
        self.assertEqual(len(plan), 5)
        self.assertTrue(all(argv[0] == "ffmpeg" and "-n" in argv for argv in plan))
        self.assertEqual(sum("xfade=transition=fade" in command for command in commands), 2)
        self.assertEqual(sum("concat=n=2" in command for command in commands), 3)
        self.assertIn("subtitles=filename='/fixtures/shared.ass'", commands[-1])
        self.assertEqual(plan[-1][-1], "/fixtures/out.mp4")

    def test_rejects_missing_clip_in_occupied_slot(self):
        manifest = sample_manifest()
        manifest["slots"][0]["clip"]["path"] = ""
        with self.assertRaisesRegex(ManifestError, "clip path is required"):
            validate_manifest(manifest)

    def test_rejects_occupancy_that_differs_from_the_approved_content_style_map(self):
        manifest = sample_manifest()
        manifest["slots"][0] = {"slot_id": "S1_S1", "occupied": False}
        manifest["slots"][1] = {
            "slot_id": "S1_S2", "occupied": True,
            "clip": {
                "path": "/fixtures/S1_S2.mp4", "sha256": "e" * 64,
                "source_duration_s": 2.0, "trim_in_s": 0.0, "trim_out_s": 2.0,
            },
        }
        with self.assertRaisesRegex(ManifestError, "occupied slots differ from the content-specific approved slot map"):
            validate_manifest(manifest)

    def test_rejects_tampered_slot_map_selection_digest(self):
        manifest = sample_manifest()
        manifest["approved_slot_map"]["occupied_slots"][0] = "S1_S2"
        with self.assertRaisesRegex(ManifestError, "occupied slots differ from the content-specific"):
            validate_manifest(manifest)

    def test_rejects_missing_physical_position(self):
        manifest = sample_manifest()
        manifest["slots"].pop()
        with self.assertRaisesRegex(ManifestError, "eight physical positions"):
            validate_manifest(manifest)

    def test_rejects_different_audio_duration_without_cutting_audio(self):
        manifest = sample_manifest()
        manifest["shared_media"]["audio"]["duration_s"] = 12.0
        with self.assertRaisesRegex(ManifestError, "differs from shared audio"):
            validate_manifest(manifest)

    def test_rejects_unsafe_filter_syntax_in_subtitle_path(self):
        manifest = sample_manifest()
        manifest["shared_media"]["subtitle"]["path"] = "/tmp/subs,evil.ass"
        with self.assertRaisesRegex(ManifestError, "unsafe for FFmpeg filter syntax"):
            validate_manifest(manifest)

    def test_rejects_unapproved_transition_sequence(self):
        manifest = sample_manifest()
        manifest["junctions"][0] = {"type": "xfade", "duration_s": 0.3}
        with self.assertRaisesRegex(ManifestError, "must be cut"):
            validate_manifest(manifest)

    def test_asset_binding_checks_hashes_and_rejects_path_escape(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import hashlib

        with TemporaryDirectory() as temp:
            root = Path(temp)
            assets = root / "assets"
            outputs = root / "outputs"
            assets.mkdir(); outputs.mkdir()
            files = {}
            for name in ["S1_S1", "S2_S1", "S2_S2", "S3_S1", "S3_S2", "S4_S2",
                         "audio.wav", "subtitle.ass"]:
                file = assets / name
                file.write_bytes(name.encode())
                files[name] = hashlib.sha256(file.read_bytes()).hexdigest()
            manifest = sample_manifest()
            occupied_names = ["S1_S1", "S2_S1", "S2_S2", "S3_S1", "S3_S2", "S4_S2"]
            iterator = iter(occupied_names)
            for slot in manifest["slots"]:
                if slot["occupied"]:
                    slot["clip"]["path"] = next(iterator)
                    slot["clip"]["sha256"] = files[slot["clip"]["path"]]
            manifest["shared_media"]["audio"].update(path="audio.wav", sha256=files["audio.wav"])
            manifest["shared_media"]["subtitle"].update(path="subtitle.ass", sha256=files["subtitle.ass"])
            manifest["export"]["output_path"] = "reel.mp4"
            bound = bind_and_verify_assets(manifest, asset_root=assets, output_root=outputs)
            self.assertEqual(Path(bound["export"]["output_path"]), outputs / "reel.mp4")

            escaped = sample_manifest()
            escaped["slots"][0]["clip"]["path"] = "../outside.mp4"
            with self.assertRaisesRegex(ManifestError, "relative path"):
                bind_and_verify_assets(escaped, asset_root=assets, output_root=outputs)

            wrong_digest = sample_manifest()
            for slot in wrong_digest["slots"]:
                if slot["occupied"]:
                    slot["clip"]["path"] = "S1_S1"
                    slot["clip"]["sha256"] = "0" * 64
                    break
            with self.assertRaisesRegex(ManifestError, "SHA-256 mismatch"):
                bind_and_verify_assets(wrong_digest, asset_root=assets, output_root=outputs)


if __name__ == "__main__":
    unittest.main()
