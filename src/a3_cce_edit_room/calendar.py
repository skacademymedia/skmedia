"""Deterministic calendar and posting fan-out rules for A3 CCE Edit Room.

This module encodes the style-to-time mapping explicitly listed in the supplied
V1.2 master prompt. It intentionally does not encode registry column names or
status values; those require the current verified Posting Engine consumer
contract before any registry adapter can use these records.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Mapping, Sequence
from zoneinfo import ZoneInfo


IST = ZoneInfo("Asia/Kolkata")
UTC = timezone.utc
LEAD_DAYS = 10
ACCOUNTS: tuple[str, ...] = (
    "CC_ACC_01",
    "CC_ACC_02",
    "CC_ACC_03",
    "CC_ACC_04",
)
STYLES: tuple[str, ...] = ("STYLE_01", "STYLE_02", "STYLE_03", "STYLE_04")
POSTING_TIMES: tuple[time, ...] = (
    time(9, 0),
    time(12, 0),
    time(18, 0),
    time(21, 0),
)
STYLE_TIME_MAP: Mapping[str, time] = dict(zip(STYLES, POSTING_TIMES))


class CalendarContractError(ValueError):
    """Raised when a date or fan-out violates the frozen business contract."""


@dataclass(frozen=True)
class TargetDecision:
    original_run_date_ist: date
    target_date: date
    eligible: bool
    reason: str


@dataclass(frozen=True)
class PostingAssignment:
    """Internal intended assignment; it is not a registry row schema."""

    content_id: str
    offer_id: str
    target_date: date
    account_id: str
    posting_time: time
    style_id: str
    media_link: str
    caption: str
    cta: str
    hashtags: str

    @property
    def posting_datetime_ist(self) -> datetime:
        return datetime.combine(self.target_date, self.posting_time, tzinfo=IST)

    @property
    def posting_datetime_utc(self) -> datetime:
        return self.posting_datetime_ist.astimezone(UTC)

    @property
    def identity(self) -> tuple[date, time, str, str, str, str]:
        """Stable logical identity; no consumer-specific ID is invented."""

        return (
            self.target_date,
            self.posting_time,
            self.account_id,
            self.content_id,
            self.offer_id,
            self.style_id,
        )


def _require_aware(value: datetime, label: str) -> None:
    if value.tzinfo is None or value.utcoffset() is None:
        raise CalendarContractError(f"{label} must be timezone-aware")


def decide_target(run_at: datetime, *, lead_days: int = LEAD_DAYS) -> TargetDecision:
    """Freeze the D+10 IST date and suppress new work for Sunday targets.

    Call this once when admitting a batch. Retries must persist and reuse the
    returned target_date instead of calling this with the retry date.
    """

    _require_aware(run_at, "run_at")
    if lead_days != LEAD_DAYS:
        raise CalendarContractError(f"lead_days is fixed at {LEAD_DAYS}")
    local_run = run_at.astimezone(IST)
    if (local_run.hour, local_run.minute) != (10, 0):
        raise CalendarContractError("the admitted daily trigger must be 10:00 Asia/Kolkata")
    local_date = local_run.date()
    target = local_date + timedelta(days=LEAD_DAYS)
    if target.weekday() == 6:
        return TargetDecision(local_date, target, False, "target_date_is_sunday")
    return TargetDecision(local_date, target, True, "eligible")


def calendar_for(start: date, end_inclusive: date) -> tuple[date, ...]:
    """Return all Monday-Saturday dates in a two-ended date interval."""

    if end_inclusive < start:
        raise CalendarContractError("end_inclusive must be on or after start")
    count = (end_inclusive - start).days + 1
    return tuple(
        day
        for offset in range(count)
        if (day := start + timedelta(days=offset)).weekday() != 6
    )


def build_assignments(
    *,
    content_id: str,
    offer_id: str,
    target_date: date,
    style_time_map: Mapping[str, time],
    media_links: Mapping[str, str],
    caption: str,
    cta: str,
    hashtags: str,
) -> tuple[PostingAssignment, ...]:
    """Build exactly 16 internal assignments from verified inputs.

    The mapping is explicitly stated in the supplied V1.2 master prompt and is
    therefore frozen here. A caller cannot substitute a different permutation.
    """

    if not isinstance(content_id, str) or not content_id.strip():
        raise CalendarContractError("content_id is required")
    if not isinstance(offer_id, str) or not offer_id.strip():
        raise CalendarContractError("offer_id is required")
    if target_date.weekday() == 6:
        raise CalendarContractError("Sunday target dates produce no new assignments")
    if dict(style_time_map) != dict(STYLE_TIME_MAP):
        raise CalendarContractError("style_time_map must match the frozen V1.2 style/time contract")
    if set(media_links) != set(STYLES):
        raise CalendarContractError("media_links must contain one accepted link for each style")
    if any(not isinstance(value, time) or value.tzinfo is not None for value in style_time_map.values()):
        raise CalendarContractError("posting times must be naive wall-clock values in IST")
    if any(not value or not value.strip() for value in media_links.values()):
        raise CalendarContractError("every style requires a verified non-empty media link")
    if not isinstance(caption, str) or not caption.strip():
        raise CalendarContractError("approved caption is required")
    if not isinstance(cta, str) or not cta.strip():
        raise CalendarContractError("approved SEO CTA is required")
    if not isinstance(hashtags, str) or not hashtags.strip():
        raise CalendarContractError("approved SEO hashtags are required")

    style_for_time = {posting_time: style for style, posting_time in style_time_map.items()}
    rows = tuple(
        PostingAssignment(
            content_id=content_id,
            offer_id=offer_id,
            target_date=target_date,
            account_id=account_id,
            posting_time=posting_time,
            style_id=style_for_time[posting_time],
            media_link=media_links[style_for_time[posting_time]],
            caption=caption,
            cta=cta,
            hashtags=hashtags,
        )
        for account_id in ACCOUNTS
        for posting_time in POSTING_TIMES
    )
    validate_assignments(rows, expected_content_id=content_id, expected_offer_id=offer_id,
                         expected_target_date=target_date)
    return rows


def validate_assignments(
    rows: Sequence[PostingAssignment],
    *,
    expected_content_id: str | None = None,
    expected_offer_id: str | None = None,
    expected_target_date: date | None = None,
) -> None:
    """Raise on any deviation from the 4-account × 4-time Cartesian product."""

    if len(rows) != 16:
        raise CalendarContractError(f"expected exactly 16 assignments, found {len(rows)}")
    identities = [row.identity for row in rows]
    if len(set(identities)) != 16:
        raise CalendarContractError("assignment identities must be unique")
    if {row.account_id for row in rows} != set(ACCOUNTS):
        raise CalendarContractError("assignments must cover the four approved accounts")
    if {row.posting_time for row in rows} != set(POSTING_TIMES):
        raise CalendarContractError("assignments must cover the four approved times")
    if {row.style_id for row in rows} != set(STYLES):
        raise CalendarContractError("assignments must cover the four approved styles")
    if any(STYLE_TIME_MAP.get(row.style_id) != row.posting_time for row in rows):
        raise CalendarContractError("style/time pairs must match the approved posting schedule")
    if any(row.target_date.weekday() == 6 for row in rows):
        raise CalendarContractError("Sunday target dates produce no assignments")
    if expected_content_id is not None and {row.content_id for row in rows} != {expected_content_id}:
        raise CalendarContractError("all assignments must use the admitted content_id")
    if len({row.offer_id for row in rows}) != 1 or any(not row.offer_id.strip() for row in rows):
        raise CalendarContractError("all assignments must use one non-empty offer_id")
    if expected_offer_id is not None and {row.offer_id for row in rows} != {expected_offer_id}:
        raise CalendarContractError("all assignments must use the admitted offer_id")
    if expected_target_date is not None and {row.target_date for row in rows} != {expected_target_date}:
        raise CalendarContractError("all assignments must use the frozen target_date")

    for account in ACCOUNTS:
        account_rows = [row for row in rows if row.account_id == account]
        if len(account_rows) != 4 or {row.posting_time for row in account_rows} != set(POSTING_TIMES):
            raise CalendarContractError(f"{account} must have one assignment at each approved time")
        if {row.style_id for row in account_rows} != set(STYLES):
            raise CalendarContractError(f"{account} must receive each approved style exactly once")

    for posting_time in POSTING_TIMES:
        time_rows = [row for row in rows if row.posting_time == posting_time]
        if len(time_rows) != 4 or {row.account_id for row in time_rows} != set(ACCOUNTS):
            raise CalendarContractError("each approved time must have one assignment per account")
        if len({row.style_id for row in time_rows}) != 1:
            raise CalendarContractError("the frozen style-to-time mapping must match across accounts")

    for row in rows:
        if row.posting_datetime_ist.utcoffset() != timedelta(hours=5, minutes=30):
            raise CalendarContractError("posting datetime must use Asia/Kolkata")
        if row.posting_datetime_utc.utcoffset() != timedelta(0):
            raise CalendarContractError("UTC equivalent must be timezone-aware UTC")
