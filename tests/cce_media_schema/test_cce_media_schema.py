import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.cce_media_schema import (  # noqa: E402
    REQUIRED_MEDIA_FIELDS,
    CceMediaSchema,
    CceMediaSchemaError,
    validate_content_slot_map,
)
from a3_cce_edit_room.calendar import STYLES  # noqa: E402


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


def make_schema(**changes):
    values = dict(
        spreadsheet_id="spreadsheet-1",
        sheet_title="Owner-confirmed tab",
        header_range="'Owner-confirmed tab'!A1:G1",
        headers=HEADERS,
        field_to_header=FIELD_MAP,
        observed_at="2026-12-07T12:00:00Z",
        verification_reference="owner-schema-check-1",
    )
    values.update(changes)
    return CceMediaSchema(**values)


def make_rows():
    rows = []
    for style in STYLES:
        for position in range(1, 9):
            occupied = position <= 6
            rows.append({
                "content_id": "CONTENT_001",
                "style_id": style,
                "slot_position": str(position),
                "occupied": "TRUE" if occupied else "FALSE",
                "source_file_id": f"file-{style}-{position}" if occupied else "",
                "source_revision": "source-v7" if occupied else "",
                "approval_reference": f"approval-{style}" if occupied else "",
            })
    return rows


class CceMediaSchemaTests(unittest.TestCase):
    def test_exact_live_header_binding_parses_without_alias_guessing(self):
        schema = make_schema()
        schema.validate()
        row = ["CONTENT_001", "STYLE_01", "1", "TRUE", "file-1", "rev-7", "approval-7"]
        parsed = schema.parse_row(row)
        self.assertEqual(parsed["source_file_id"], "file-1")
        self.assertEqual(len(schema.digest), 64)
        self.assertEqual(set(parsed), REQUIRED_MEDIA_FIELDS)

    def test_schema_requires_a_unique_explicit_mapping_and_utc_evidence(self):
        with self.assertRaises(CceMediaSchemaError):
            make_schema(headers=("Duplicate",) * 7).validate()
        with self.assertRaises(CceMediaSchemaError):
            make_schema(field_to_header={}).validate()
        with self.assertRaises(CceMediaSchemaError):
            make_schema(observed_at="2026-12-07T12:00:00").validate()
        with self.assertRaises(CceMediaSchemaError):
            make_schema(field_to_header={**FIELD_MAP, "content_id": "unknown"}).validate()

    def test_schema_snapshots_and_freezes_the_caller_header_map(self):
        mutable_map = dict(FIELD_MAP)
        schema = make_schema(field_to_header=mutable_map)
        mutable_map["content_id"] = HEADERS[1]
        self.assertEqual(schema.field_to_header["content_id"], HEADERS[0])
        with self.assertRaises(TypeError):
            schema.field_to_header["content_id"] = HEADERS[1]
        schema.validate()

    def test_requires_exact_row_width(self):
        with self.assertRaises(CceMediaSchemaError):
            make_schema().parse_row(["only one cell"])

    def test_validates_all_32_positions_and_24_unique_sources(self):
        rows = make_rows()
        normalized = validate_content_slot_map(rows, content_id="CONTENT_001")
        self.assertEqual(len(normalized), 32)
        self.assertEqual(sum(row["occupied"] for row in normalized), 24)
        self.assertEqual({row["slot_position"] for row in normalized}, set(range(1, 9)))

    def test_missing_required_asset_is_not_treated_as_an_intentional_blank(self):
        rows = make_rows()
        rows[0]["source_file_id"] = ""
        with self.assertRaisesRegex(CceMediaSchemaError, "occupied position"):
            validate_content_slot_map(rows, content_id="CONTENT_001")

    def test_explicit_blank_cannot_hide_a_missing_source_asset(self):
        rows = make_rows()
        rows[6]["source_file_id"] = "file-that-should-not-be-here"
        with self.assertRaisesRegex(CceMediaSchemaError, "intentional blank"):
            validate_content_slot_map(rows, content_id="CONTENT_001")

    def test_requires_24_distinct_files_and_six_occupied_slots_per_style(self):
        rows = make_rows()
        rows[1]["source_file_id"] = rows[0]["source_file_id"]
        with self.assertRaisesRegex(CceMediaSchemaError, "unique source files"):
            validate_content_slot_map(rows, content_id="CONTENT_001")
        rows = make_rows()
        rows[0]["occupied"] = "FALSE"
        rows[0]["source_file_id"] = ""
        with self.assertRaisesRegex(CceMediaSchemaError, "six occupied"):
            validate_content_slot_map(rows, content_id="CONTENT_001")


if __name__ == "__main__":
    unittest.main()
