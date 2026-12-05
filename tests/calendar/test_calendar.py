from datetime import date, datetime, time, timedelta, timezone
import unittest

from src.a3_cce_edit_room.calendar import (
    ACCOUNTS,
    POSTING_TIMES,
    STYLES,
    CalendarContractError,
    build_assignments,
    calendar_for,
    decide_target,
    validate_assignments,
)


class CalendarContractTests(unittest.TestCase):
    def test_freezes_d_plus_ten_from_ist_trigger_date(self):
        run = datetime(2026, 12, 5, 4, 30, tzinfo=timezone.utc)
        decision = decide_target(run)
        self.assertEqual(decision.original_run_date_ist, date(2026, 12, 5))
        self.assertEqual(decision.target_date, date(2026, 12, 15))
        self.assertTrue(decision.eligible)

    def test_sunday_target_skips_new_batch(self):
        run = datetime(2026, 12, 10, 10, 0, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        decision = decide_target(run)
        self.assertEqual(decision.target_date, date(2026, 12, 20))
        self.assertFalse(decision.eligible)
        self.assertEqual(decision.reason, "target_date_is_sunday")

    def test_requires_ten_am_ist_and_aware_time(self):
        within_trigger_minute = datetime(
            2026, 12, 5, 10, 0, 37, 812345,
            tzinfo=timezone(timedelta(hours=5, minutes=30)),
        )
        self.assertEqual(decide_target(within_trigger_minute).target_date, date(2026, 12, 15))
        with self.assertRaisesRegex(CalendarContractError, "10:00"):
            decide_target(datetime(2026, 12, 5, 9, 59, tzinfo=timezone(timedelta(hours=5, minutes=30))))
        with self.assertRaisesRegex(CalendarContractError, "10:00"):
            decide_target(datetime(2026, 12, 5, 10, 1, tzinfo=timezone(timedelta(hours=5, minutes=30))))
        with self.assertRaisesRegex(CalendarContractError, "timezone-aware"):
            decide_target(datetime(2026, 12, 5, 10, 0))

    def test_two_year_horizon_count(self):
        dates = calendar_for(date(2026, 12, 14), date(2028, 12, 13))
        self.assertEqual(len(dates), 627)
        self.assertTrue(all(day.weekday() != 6 for day in dates))
        self.assertIn(date(2028, 2, 29), dates)

    def test_builds_exact_sixteen_unique_cartesian_assignments(self):
        style_time_map = dict(zip(STYLES, POSTING_TIMES))
        links = {style: f"https://drive.example/{style}.mp4" for style in STYLES}
        rows = build_assignments(
            content_id="CONTENT_001",
            offer_id="OFFER_001",
            target_date=date(2026, 12, 15),
            style_time_map=style_time_map,
            media_links=links,
            caption="approved caption",
            cta="approved CTA",
            hashtags="#approved",
        )
        self.assertEqual(len(rows), 16)
        self.assertEqual(len({row.identity for row in rows}), 16)
        self.assertEqual({row.account_id for row in rows}, set(ACCOUNTS))
        self.assertEqual({row.offer_id for row in rows}, {"OFFER_001"})
        for account in ACCOUNTS:
            per_account = [row for row in rows if row.account_id == account]
            self.assertEqual({row.style_id for row in per_account}, set(STYLES))
            self.assertEqual({row.posting_time for row in per_account}, set(POSTING_TIMES))
        expected_utc = {
            time(9, 0): (3, 30),
            time(12, 0): (6, 30),
            time(18, 0): (12, 30),
            time(21, 0): (15, 30),
        }
        for row in rows:
            utc = row.posting_datetime_utc
            self.assertEqual((utc.hour, utc.minute), expected_utc[row.posting_time])
            self.assertEqual(utc.date(), row.target_date)
        validate_assignments(rows, expected_content_id="CONTENT_001", expected_offer_id="OFFER_001",
                             expected_target_date=date(2026, 12, 15))

    def test_rejects_incomplete_media_mapping_and_sunday_fanout(self):
        with self.assertRaisesRegex(CalendarContractError, "media_links"):
            build_assignments(
                content_id="CONTENT_001",
                offer_id="OFFER_001",
                target_date=date(2026, 12, 15),
                style_time_map=dict(zip(STYLES, POSTING_TIMES)),
                media_links={"STYLE_01": "https://drive.example/one.mp4"},
                caption="approved caption",
                cta="approved CTA",
                hashtags="#approved",
            )
        with self.assertRaisesRegex(CalendarContractError, "Sunday"):
            build_assignments(
                content_id="CONTENT_001",
                offer_id="OFFER_001",
                target_date=date(2026, 12, 20),
                style_time_map=dict(zip(STYLES, POSTING_TIMES)),
                media_links={style: f"https://drive.example/{style}.mp4" for style in STYLES},
                caption="approved caption",
                cta="approved CTA",
                hashtags="#approved",
            )

    def test_requires_explicit_offer_id(self):
        with self.assertRaisesRegex(CalendarContractError, "offer_id"):
            build_assignments(
                content_id="CONTENT_001",
                offer_id=" ",
                target_date=date(2026, 12, 15),
                style_time_map=dict(zip(STYLES, POSTING_TIMES)),
                media_links={style: f"https://drive.example/{style}.mp4" for style in STYLES},
                caption="approved caption",
                cta="approved CTA",
                hashtags="#approved",
            )


if __name__ == "__main__":
    unittest.main()
