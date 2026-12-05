"""Focused ER03/ER06 regression checks for the date and style/time contract."""

from dataclasses import replace
from datetime import datetime
import unittest

from src.a3_cce_edit_room.calendar import IST, STYLES, decide_target
from src.a3_cce_edit_room.posting_registry import PostingRegistryError
from tests.posting_registry.test_posting_registry import make_adapter, make_assignments


class CalendarPostingAuditTests(unittest.TestCase):
    def test_server_admission_within_10_00_minute_is_not_rejected_for_seconds(self):
        # The worker server captures a real datetime with nonzero seconds and
        # microseconds. A daily 10:00 IST invocation must not require its clock
        # sample to land on the exact second boundary.
        admitted = datetime(2026, 12, 5, 10, 0, 37, 812345, tzinfo=IST)
        decision = decide_target(admitted)
        self.assertTrue(decision.eligible)
        self.assertEqual(decision.target_date.isoformat(), "2026-12-15")

    def test_registry_boundary_rejects_unapproved_style_time_permutation(self):
        adapter, transport, _, _, _ = make_adapter()
        assignments = make_assignments()
        alternate_style = {
            "STYLE_01": "STYLE_02",
            "STYLE_02": "STYLE_01",
            "STYLE_03": "STYLE_03",
            "STYLE_04": "STYLE_04",
        }
        link_by_style = {style: f"https://drive.example/{style}.mp4" for style in STYLES}
        remapped = tuple(
            replace(
                row,
                style_id=alternate_style[row.style_id],
                media_link=link_by_style[alternate_style[row.style_id]],
            )
            for row in assignments
        )
        with self.assertRaises(PostingRegistryError):
            adapter.prepare_batch(
                remapped,
                content_name_by_style={style: f"Approved {style}" for style in STYLES},
                staging_status="DRAFT_TEST",
            )
        self.assertEqual(transport.write_count, 0)
        self.assertEqual(len(transport.rows), 1)


if __name__ == "__main__":
    unittest.main()
