import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.ingest import (  # noqa: E402
    CceContentMediaIngestor,
    DRIVE_FILE_SCOPE,
    DRIVE_READONLY_SCOPE,
    DriveSourceIngestor,
    GoogleDriveMediaClient,
    SourceIngestError,
    UrllibDriveMediaTransport,
)
from a3_cce_edit_room.cce_media_schema import (  # noqa: E402
    CceMediaRegistryReader,
    CceMediaSchema,
    VerifiedMediaAsset,
)
from a3_cce_edit_room.calendar import STYLES  # noqa: E402


DATA = b"synthetic-video-fixture"
HEADERS = (
    "Opaque content col", "Opaque style col", "Opaque position col",
    "Opaque occupied col", "Opaque source col", "Opaque revision col",
    "Opaque approval col",
)
FIELD_MAP = dict(zip(
    ("content_id", "style_id", "slot_position", "occupied", "source_file_id",
     "source_revision", "approval_reference"),
    HEADERS,
))


def make_registry_rows():
    rows = []
    for style in STYLES:
        for position in range(1, 9):
            occupied = position <= 6
            file_id = "file_123" if style == "STYLE_01" and position == 1 else f"file_{style}_{position}"
            rows.append([
                "CONTENT_001", style, str(position),
                "TRUE" if occupied else "FALSE",
                file_id if occupied else "",
                "media-registry-rev-9" if occupied else "",
                f"approval-{style}" if occupied else "",
            ])
    return rows


class FakeAuth:
    def __init__(self):
        self.scopes = []

    def access_token(self, scopes):
        self.scopes.append(scopes)
        return "synthetic-only-token"


class FakeWorkspace:
    def __init__(self, metadata=None):
        self.metadata = metadata or {
            "id": "file_123",
            "name": "source clip.mp4",
            "mimeType": "video/mp4",
            "size": str(len(DATA)),
            "md5Checksum": hashlib.md5(DATA, usedforsecurity=False).hexdigest(),
            "capabilities": {"canDownload": True},
        }
        self.requested = []
        self.rows = make_registry_rows()
        self.header_mismatch = False

    def drive_file_metadata(self, file_id):
        self.requested.append(file_id)
        return self.metadata

    def spreadsheet_metadata(self, spreadsheet_id):
        return {"spreadsheetId": spreadsheet_id,
                "sheets": [{"properties": {"title": "Media Registry"}}]}

    def sheet_values(self, spreadsheet_id, a1_range):
        if a1_range == "'Media Registry'!A1:G1":
            headers = list(HEADERS)
            if self.header_mismatch:
                headers[0] = "Unverified replacement"
            return {"values": [headers]}
        if a1_range == "'Media Registry'!A2:G33":
            return {"values": self.rows}
        return {"values": []}


class FakeMedia:
    def __init__(self, data=DATA):
        self.data = data
        self.requested = []
        self.fail_on_ids = set()

    def download(self, file_id, destination, byte_limit):
        self.requested.append((file_id, byte_limit))
        if file_id in self.fail_on_ids:
            raise SourceIngestError("synthetic transfer failure")
        if len(self.data) > byte_limit:
            raise SourceIngestError("source media exceeds the configured file-size cap")
        destination.write(self.data)
        return (
            len(self.data),
            hashlib.sha256(self.data).hexdigest(),
            hashlib.md5(self.data, usedforsecurity=False).hexdigest(),
        )


class IdAwareFakeWorkspace(FakeWorkspace):
    def drive_file_metadata(self, file_id):
        self.requested.append(file_id)
        return {**self.metadata, "id": file_id}


def make_registry_reader(workspace):
    schema = CceMediaSchema(
        spreadsheet_id="spreadsheet-1",
        sheet_title="Media Registry",
        header_range="'Media Registry'!A1:G1",
        headers=HEADERS,
        field_to_header=FIELD_MAP,
        observed_at="2026-12-07T12:00:00Z",
        verification_reference="owner-schema-check-1",
    )
    return CceMediaRegistryReader(workspace, schema, "'Media Registry'!A2:G33")


def make_verified_slot_map(workspace):
    return make_registry_reader(workspace).load_content_slot_map("CONTENT_001")


class IngestTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name) / "assets"
        self.workspace = FakeWorkspace()
        self.media = FakeMedia()
        self.slot_map = make_verified_slot_map(self.workspace)
        self.ingestor = DriveSourceIngestor(
            self.workspace, self.media, self.root,
            max_file_bytes=1024, max_total_bytes=4096,
        )

    def tearDown(self):
        self.temp.cleanup()

    def asset(self, **changes):
        return self.slot_map.asset_for("STYLE_01", 1, **changes)

    def test_downloads_only_registry_verified_media_to_content_bound_path(self):
        result = self.ingestor.ingest(self.asset())
        self.assertEqual(result.sha256, hashlib.sha256(DATA).hexdigest())
        self.assertEqual(result.path.read_bytes(), DATA)
        self.assertEqual(result.path.parent, self.root / "CONTENT_001" / "STYLE_01" / "slot_01")
        self.assertEqual(self.workspace.requested, ["file_123"])
        self.assertEqual(self.media.requested, [("file_123", 1024)])
        receipt = json.loads((result.path.parent / "source-receipt.json").read_text())
        self.assertEqual(receipt["approval_reference"], "approval-STYLE_01")
        self.assertEqual(receipt["source_revision"], "media-registry-rev-9")
        self.assertEqual(receipt["schema_digest"], self.slot_map.schema_digest)
        self.assertEqual(receipt["source_row_sha256"], result.source_row_sha256)
        self.assertEqual(result.path.stat().st_mode & 0o777, 0o600)

    def test_composed_content_intake_downloads_only_the_24_verified_slots_in_style_order(self):
        workspace = IdAwareFakeWorkspace()
        media = FakeMedia()
        ingestor = DriveSourceIngestor(
            workspace, media, self.root,
            max_file_bytes=1024, max_total_bytes=100_000,
        )
        registry = make_registry_reader(workspace)
        intake = CceContentMediaIngestor(registry, ingestor)

        result = intake.ingest_content("CONTENT_001")

        self.assertEqual(len(result.media), 24)
        self.assertEqual(len({item.drive_file_id for item in result.media}), 24)
        self.assertEqual(
            [(item.style_id, item.slot_position) for item in result.media],
            [(style, position) for style in STYLES for position in range(1, 7)],
        )
        self.assertEqual(len(media.requested), 24)
        self.assertEqual(len(workspace.requested), 24)
        self.assertEqual(result.registry_range, "'Media Registry'!A2:G33")
        self.assertEqual(result.verification_reference, "owner-schema-check-1")

    def test_composed_content_intake_rejects_checksum_for_unmapped_media_before_download(self):
        intake = CceContentMediaIngestor(make_registry_reader(self.workspace), self.ingestor)

        with self.assertRaisesRegex(ValueError, "outside the verified CCE map"):
            intake.ingest_content("CONTENT_001", expected_sha256_by_drive_id={"unmapped": "0" * 64})
        with self.assertRaisesRegex(ValueError, "must be a Drive-ID-to-SHA-256 mapping"):
            intake.ingest_content("CONTENT_001", expected_sha256_by_drive_id=[])

        self.assertEqual(self.media.requested, [])

    def test_composed_intake_reconciles_verified_slots_and_resumes_missing_slots(self):
        workspace = IdAwareFakeWorkspace()
        media = FakeMedia()
        ingestor = DriveSourceIngestor(
            workspace, media, self.root,
            max_file_bytes=1024, max_total_bytes=100_000,
        )
        intake = CceContentMediaIngestor(make_registry_reader(workspace), ingestor)
        media.fail_on_ids.add("file_STYLE_01_6")

        with self.assertRaisesRegex(SourceIngestError, "synthetic transfer failure"):
            intake.ingest_content("CONTENT_001")

        self.assertEqual(
            sorted(
                path.name for path in (self.root / "CONTENT_001" / "STYLE_01").iterdir()
                if path.is_dir()
            ),
            ["slot_01", "slot_02", "slot_03", "slot_04", "slot_05"],
        )
        media.fail_on_ids.clear()
        resumed = intake.ingest_content("CONTENT_001")

        self.assertEqual(len(resumed.media), 24)
        self.assertEqual(len({item.drive_file_id for item in resumed.media}), 24)
        self.assertEqual(len(media.requested), 25)  # five reused, one failed, nineteen new
        self.assertEqual(len(workspace.requested), 30)  # six first pass plus 24 revalidated

    def test_composed_intake_cleans_a_stale_partial_stage_after_process_interruption(self):
        workspace = IdAwareFakeWorkspace()
        media = FakeMedia()
        ingestor = DriveSourceIngestor(
            workspace, media, self.root,
            max_file_bytes=1024, max_total_bytes=100_000,
        )
        self.root.mkdir(mode=0o700)
        content_dir = self.root / "CONTENT_001"
        content_dir.mkdir(mode=0o700)
        style_dir = content_dir / "STYLE_01"
        style_dir.mkdir(mode=0o700)
        orphan = style_dir / ".slot_01-interrupted"
        orphan.mkdir(mode=0o700)
        partial = orphan / "source.mp4"
        partial.write_bytes(b"partial download")
        partial.chmod(0o600)
        intake = CceContentMediaIngestor(make_registry_reader(workspace), ingestor)

        result = intake.ingest_content("CONTENT_001")

        self.assertEqual(len(result.media), 24)
        self.assertFalse(orphan.exists())
        self.assertEqual(
            (self.root / "CONTENT_001" / "STYLE_01" / "slot_01" / "source.mp4").read_bytes(),
            DATA,
        )
        self.assertTrue((style_dir / ".slot_01.lock").is_file())

    def test_existing_receipt_conflict_fails_closed_instead_of_overwriting(self):
        asset = self.asset()
        original = self.ingestor.ingest(asset)
        receipt_path = original.path.parent / "source-receipt.json"
        receipt = json.loads(receipt_path.read_text())
        receipt["approval_reference"] = "different-approval"
        receipt_path.write_text(json.dumps(receipt))

        with self.assertRaisesRegex(SourceIngestError, "differs from the current verified media row"):
            self.ingestor.ingest(asset)

        self.assertEqual(len(self.media.requested), 1)

    def test_ingestor_rejects_constructed_assets_without_registry_verification(self):
        unverified = VerifiedMediaAsset(
            content_id="CONTENT_001", style_id="STYLE_01", slot_position=1,
            drive_file_id="file_123", approval_reference="made-up",
            source_revision="made-up", schema_digest="0" * 64,
            source_row_sha256="0" * 64, verification_reference="made-up",
            registry_range="'Media Registry'!A2:G33",
        )
        with self.assertRaisesRegex(SourceIngestError, "verified live CCE slot map"):
            self.ingestor.ingest(unverified)

    def test_registry_reader_binds_current_header(self):
        self.workspace.header_mismatch = True
        with self.assertRaisesRegex(ValueError, "header row differs"):
            make_verified_slot_map(self.workspace)

    def test_verified_slot_rows_cannot_be_mutated_before_asset_creation(self):
        with self.assertRaises(TypeError):
            self.slot_map.rows[0]["source_file_id"] = "attacker-file"
        asset = self.slot_map.asset_for("STYLE_01", 1)
        self.assertEqual(asset.drive_file_id, "file_123")

    def test_requires_current_download_permission_and_media_mime_type(self):
        self.workspace.metadata["capabilities"]["canDownload"] = False
        with self.assertRaisesRegex(SourceIngestError, "not currently downloadable"):
            self.ingestor.ingest(self.asset())
        self.workspace.metadata["capabilities"]["canDownload"] = True
        self.workspace.metadata["mimeType"] = "application/pdf"
        with self.assertRaisesRegex(SourceIngestError, "audio or video"):
            self.ingestor.ingest(self.asset())
        self.assertEqual(self.media.requested, [])

    def test_rejects_identity_mismatch_bad_size_and_oversize(self):
        self.workspace.metadata["id"] = "another-file"
        with self.assertRaisesRegex(SourceIngestError, "identity differs"):
            self.ingestor.ingest(self.asset())
        self.workspace.metadata["id"] = "file_123"
        self.workspace.metadata["size"] = "not-a-number"
        with self.assertRaisesRegex(SourceIngestError, "positive file size"):
            self.ingestor.ingest(self.asset())
        self.workspace.metadata["size"] = "2048"
        with self.assertRaisesRegex(SourceIngestError, "file-size cap"):
            self.ingestor.ingest(self.asset())
        self.assertEqual(self.media.requested, [])

    def test_verifies_hash_and_removes_failed_staging_directory(self):
        with self.assertRaisesRegex(SourceIngestError, "approved SHA-256"):
            self.ingestor.ingest(self.asset(expected_sha256="0" * 64))
        self.assertFalse((self.root / "CONTENT_001" / "STYLE_01" / "slot_01").exists())
        style_dir = self.root / "CONTENT_001" / "STYLE_01"
        self.assertEqual([path.name for path in style_dir.iterdir()], [".slot_01.lock"])

    def test_reconciles_existing_slot_without_overwriting_it(self):
        original = self.ingestor.ingest(self.asset())
        reconciled = self.ingestor.ingest(self.asset())
        self.assertEqual(reconciled.path, original.path)
        self.assertEqual(reconciled.sha256, original.sha256)
        self.assertEqual(self.media.requested, [("file_123", 1024)])

    def test_applies_total_store_cap(self):
        self.root.mkdir(mode=0o700)
        (self.root / "previous.bin").write_bytes(b"x" * 4090)
        small = DriveSourceIngestor(
            self.workspace, self.media, self.root,
            max_file_bytes=1024, max_total_bytes=4096,
        )
        with self.assertRaisesRegex(SourceIngestError, "asset-store cap"):
            small.ingest(self.asset())
        self.assertEqual(self.media.requested, [])

    def test_rejects_shared_writable_existing_style_directory(self):
        self.root.mkdir(mode=0o700)
        content_dir = self.root / "CONTENT_001"
        content_dir.mkdir(mode=0o700)
        style_dir = content_dir / "STYLE_01"
        style_dir.mkdir(mode=0o700)
        style_dir.chmod(0o777)

        with self.assertRaisesRegex(SourceIngestError, "mode 0700"):
            self.ingestor.ingest(self.asset())

        self.assertEqual(list(style_dir.iterdir()), [])
        self.assertEqual(self.media.requested, [])

    def test_rejects_symlinked_asset_store(self):
        actual = Path(self.temp.name) / "actual"
        actual.mkdir()
        link = Path(self.temp.name) / "link"
        link.symlink_to(actual, target_is_directory=True)
        ingestor = DriveSourceIngestor(
            self.workspace, self.media, link,
            max_file_bytes=1024, max_total_bytes=4096,
        )
        with self.assertRaisesRegex(SourceIngestError, "symlinks"):
            ingestor.ingest(self.asset())

    def test_media_client_requires_explicit_approved_scope_and_fixed_host(self):
        auth = FakeAuth()
        client = GoogleDriveMediaClient(auth, scope=DRIVE_READONLY_SCOPE)
        GoogleDriveMediaClient(auth, scope=DRIVE_FILE_SCOPE)
        with self.assertRaises(ValueError):
            GoogleDriveMediaClient(auth, scope="https://www.googleapis.com/auth/drive")
        with self.assertRaises(ValueError):
            client.download("../other", bytearray(), 100)
        self.assertEqual(auth.scopes, [])
        with self.assertRaises(SourceIngestError):
            UrllibDriveMediaTransport().copy_to(
                "https://attacker.example/file", {}, 1, bytearray(), 100
            )


if __name__ == "__main__":
    unittest.main()
