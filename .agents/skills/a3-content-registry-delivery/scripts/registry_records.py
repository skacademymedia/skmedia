"""Header-based source matching and append-only record comparison."""
from scheduling import TIMES, decode_date, decode_time
from input_identity import STYLES

HEADERS = ("CONTENT_ID", "PE_ACCOUNT_ID", "OFFER_ID", "STYLE_ID", "CONTENT_DATE",
           "POSTING_TIME", "CONTENT_NAME", "MEDIA_LINK", "CAPTION", "CTA", "HASHTAGS",
           "MUSIC", "STATUS", "COMPLETED_AT", "COMPLETION_EVIDENCE")
KEY = ("CONTENT_ID", "OFFER_ID", "STYLE_ID", "PE_ACCOUNT_ID")


def mapped_rows(raw, required):
    if not raw:
        raise ValueError("Sheet has no header row")
    headers = list(raw[0])
    for field in required:
        if headers.count(field) != 1:
            raise ValueError(f"Missing or duplicate header {field}")
    rows = []
    for number, values in enumerate(raw[1:], 2):
        if any(v not in ("", None) for v in values):
            row = {h: values[i] if i < len(values) else "" for i, h in enumerate(headers) if h}
            row["_row"] = number
            rows.append(row)
    return headers, rows


def source_records(media, scripts, identity):
    cid, oid, kind = (identity[k] for k in ("content_id", "offer_id", "content_type"))
    media = [r for r in media if r.get("CONTENT_ID") == cid]
    scripts = [r for r in scripts if r.get("CONTENT_ID") == cid]
    if len(media) != 4 or len(scripts) != 1:
        raise ValueError("Source requires four media rows and exactly one script row for CONTENT_ID")
    if {r.get("STYLE_ID") for r in media} != set(STYLES):
        raise ValueError("Source media styles are missing or duplicated")
    if any(r.get("OFFER_ID") != oid or r.get("CONTENT_TYPE") != kind for r in media + scripts):
        raise ValueError("Source offer or content type does not match the verified set")
    return scripts[0]


def record_key(row):
    return tuple(row.get(k, "") for k in KEY)


def build_records(identity, accounts, day, links, seo):
    records = []
    for style in STYLES:
        for account in accounts:
            records.append(dict(zip(HEADERS, (
                identity["content_id"], account, identity["offer_id"], style, day.isoformat(),
                TIMES[style], identity["content_type"], links[style], seo["caption"], seo["cta"],
                seo["hashtags"], "", "REEL", "", ""))))
    if len({record_key(r) for r in records}) != 16:
        raise ValueError("Destination keys are not unique")
    return records


def missing_records(existing, expected, consumed_statuses=()):
    index = {}
    for row in existing:
        key = record_key(row)
        if key in index and key in {record_key(r) for r in expected}:
            raise ValueError("Duplicate destination logical key")
        index[key] = row
    missing, preserved = [], []
    for wanted in expected:
        key = record_key(wanted)
        actual = index.get(key)
        if actual is None:
            missing.append(wanted)
            continue
        for field in HEADERS:
            if field in ("COMPLETED_AT", "COMPLETION_EVIDENCE"):
                continue
            value = actual.get(field, "")
            if field == "CONTENT_DATE":
                value = decode_date(value).isoformat()
            if field == "POSTING_TIME":
                value = decode_time(value)
            if field == "STATUS":
                if value not in ("REEL", *consumed_statuses):
                    raise ValueError("Existing destination status is not recognized")
            elif ("" if value is None else value) != wanted[field]:
                raise ValueError(f"Existing destination record conflicts in {field}")
        preserved.append({"key": key, "row": actual.get("_row"), "status": actual.get("STATUS")})
    return missing, preserved
