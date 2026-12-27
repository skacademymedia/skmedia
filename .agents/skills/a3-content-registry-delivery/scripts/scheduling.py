"""IST calendar and complete-set capacity planning."""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
from input_identity import STYLES

try:
    IST = ZoneInfo("Asia/Kolkata")
except ZoneInfoNotFoundError:
    # Modern India has a fixed UTC+05:30 offset.
    IST = timezone(timedelta(hours=5, minutes=30), "Asia/Kolkata")

TIMES = dict(zip(STYLES, ("09:00", "12:00", "15:00", "18:00")))
EPOCH = date(1899, 12, 30)


def ist_date(timestamp):
    value = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Completion timestamp must include a timezone")
    return value.astimezone(IST).date()


def target_date(completed):
    if completed.weekday() == 6:
        raise ValueError("Sunday completion requires owner review")
    day, count = completed, 0
    while count < 2:
        day += timedelta(days=1)
        if day.weekday() != 6:
            count += 1
    return day


def decode_date(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == int(value):
        return EPOCH + timedelta(days=int(value))
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip())
        except ValueError:
            pass
    raise ValueError("Destination date is not a native date or ISO date")


def decode_time(value):
    if isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value < 1:
        minutes = round(value * 1440)
        if abs(value * 1440 - minutes) < 0.00001 and minutes < 1440:
            return f"{minutes // 60:02d}:{minutes % 60:02d}"
    if isinstance(value, str):
        for fmt in ("%H:%M", "%H:%M:%S", "%I:%M %p"):
            try:
                return datetime.strptime(value.strip(), fmt).strftime("%H:%M")
            except ValueError:
                pass
    raise ValueError("Destination time is not a native time or supported time string")


def allocate(target, rows, accounts, identity, pinned=None, horizon=60):
    """Rows have header names and unformatted cell values. Count all statuses."""
    if len(accounts) != 4 or len(set(accounts)) != 4:
        raise ValueError("Four distinct posting accounts are required")
    own = [r for r in rows if r.get("CONTENT_ID") == identity["content_id"]
           and r.get("OFFER_ID") == identity["offer_id"]]
    existing_dates = {decode_date(r["CONTENT_DATE"]) for r in own}
    if len(existing_dates) > 1:
        raise ValueError("Existing content set is split across dates")
    if existing_dates:
        existing = next(iter(existing_dates))
        if pinned and pinned != existing:
            raise ValueError("Existing date conflicts with saved allocation")
        pinned = existing
    if pinned and (pinned.weekday() == 6 or pinned < target):
        raise ValueError("Saved allocation violates the scheduling contract")
    for offset in range(1 if pinned else horizon + 1):
        day = pinned or target + timedelta(days=offset)
        if day.weekday() == 6:
            continue
        occupied = {a: [] for a in accounts}
        for row in rows:
            account = row.get("PE_ACCOUNT_ID")
            if account not in occupied:
                continue
            if decode_date(row.get("CONTENT_DATE")) == day:
                occupied[account].append(row)
        available = True
        for account in accounts:
            unrelated = [r for r in occupied[account] if
                         (r.get("CONTENT_ID"), r.get("OFFER_ID")) !=
                         (identity["content_id"], identity["offer_id"])]
            own_rows = [r for r in occupied[account] if r not in unrelated]
            if len(unrelated) + 4 > 4 or len(own_rows) > 4:
                available = False
            if any(decode_time(r.get("POSTING_TIME")) in TIMES.values() for r in unrelated):
                available = False
        if available:
            return day
    raise ValueError("No common capacity for all four accounts on the pinned date or within search horizon")
