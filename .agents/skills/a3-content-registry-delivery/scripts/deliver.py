"""Plan, deliver or reconcile one complete four-style content set."""
import argparse
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from delivery_receipt import Journal, atomic_json, canonical_hash, local_writer_lock
from drive_delivery import inspect, ensure_upload
from google_adapter import GoogleAPI, FOLDER_MIME, GoogleError
from input_identity import STYLES, read_json, sha256_file, validate_set
from registry_records import HEADERS, mapped_rows, source_records, build_records, missing_records
from scheduling import IST, TIMES, allocate, ist_date, target_date
from seo_metadata import document_id, extract

CCE = "122Iasn_klk_qn5M3QIzJY1-7imhZN2Pf0V87KYt_UqU"
CSE = "1jyuijvzCjzseY_mlReAPTyJ0oWWCAZYQzq1LBezyeE4"
DEST = "1f4YIMHnlboUDEr35NrwHAE8J8gElnQhHwjq7LZ3tS4k"
FOLDER = "1GKkO6QONxntYihKKRH9YrF_p2jRAkUx9"
ACCOUNT_REGISTRY = "12aziDVV08bFZ9L_YtP47j8vL8Sl13kSviQbrN1IMczc"


def validate_config(config):
    fixed = {"cce_id": CCE, "cce_tab": "CCE_MEDIA_REGISTRY", "cse_id": CSE,
             "cse_tab": "Sheet1", "destination_id": DEST, "destination_tab": "Sheet1",
             "folder_id": FOLDER, "timezone": "Asia/Kolkata", "style_times": TIMES,
             "account_registry_id": ACCOUNT_REGISTRY, "account_registry_tab": "Sheet1",
             "max_per_account_per_day": 4, "policy_version": "two-working-days/v1"}
    if config.get("schema_version") != "a3-content-delivery-config/v1":
        raise ValueError("Unsupported delivery configuration")
    for k, v in fixed.items():
        if config.get(k) != v:
            raise ValueError(f"Configuration differs from approved {k}")
    accounts = config.get("accounts")
    if (not isinstance(accounts, list) or len(accounts) != 4 or len(set(accounts)) != 4
            or any(not isinstance(a, str) or not a.strip() or a != a.strip() for a in accounts)):
        raise ValueError("Four distinct canonical accounts are required")
    return accounts


def authorize(approval, config, input_path, config_path, identity, clock):
    if (approval.get("schema_version") != "a3-content-delivery-authorization/v1"
            or approval.get("authorized") is not True or approval.get("single_writer_confirmed") is not True
            or not approval.get("owner_reference") or config.get("accounts_verified") is not True
            or not config.get("account_source_reference") or not config.get("downstream_access_reference")):
        raise ValueError("Live delivery requires owner scope, single writer and verified account/access references")
    expected = {"content_id": identity["content_id"], "offer_id": identity["offer_id"],
                "destination_id": DEST, "folder_id": FOLDER, "input_sha256": sha256_file(input_path),
                "config_sha256": sha256_file(config_path)}
    if any(approval.get(k) != v for k, v in expected.items()):
        raise ValueError("Owner authorization does not match this exact input and destination")
    expires = datetime.fromisoformat(approval.get("expires_at", "").replace("Z", "+00:00"))
    if expires.tzinfo is None or clock >= expires:
        raise ValueError("Owner authorization has expired or lacks a timezone")
    return canonical_hash(approval)


def read_sources(api, config, identity):
    _, media_sheet, media = api.select_table(CCE, config["cce_tab"],
        ("CONTENT_ID", "OFFER_ID", "CONTENT_TYPE", "STYLE_ID", "AUDIO_LINK", "STATUS"))
    _, script_sheet, scripts = api.select_table(CSE, config["cse_tab"],
        ("CONTENT_ID", "OFFER_ID", "CONTENT_TYPE", "CONTENT_SCRIPT", "AUDIO_DOC", "SEO_DOC", "STATUS"))
    if media_sheet["sheetId"] != 1130017639:
        raise ValueError("CCE media tab identity differs from the approved tab")
    _, media = mapped_rows(media, ("CONTENT_ID", "OFFER_ID", "CONTENT_TYPE", "STYLE_ID", "AUDIO_LINK", "STATUS"))
    _, scripts = mapped_rows(scripts, ("CONTENT_ID", "OFFER_ID", "CONTENT_TYPE", "CONTENT_SCRIPT",
                                       "AUDIO_DOC", "SEO_DOC", "STATUS"))
    script = source_records(media, scripts, identity)
    doc_id = document_id(str(script.get("SEO_DOC") or ""))
    text, revision = api.document(doc_id)
    seo = extract(text)
    seo.update(document_id=doc_id, revision=revision, text_sha256=hashlib.sha256(text.encode("utf-8")).hexdigest())
    return seo, {"cce": {"spreadsheet_id": CCE, "tab": config["cce_tab"], "sheet_id": media_sheet["sheetId"]},
                 "cse": {"spreadsheet_id": CSE, "tab": config["cse_tab"], "sheet_id": script_sheet["sheetId"]}}


def destination(api, config):
    props, sheet, raw = api.table(DEST, config["destination_tab"])
    if props.get("timeZone") not in ("Asia/Kolkata", "Asia/Calcutta"):
        raise ValueError("Destination timezone differs from IST; review the sheet contract")
    headers, rows = mapped_rows(raw, HEADERS)
    return sheet["sheetId"], headers, rows


def check_folder(api, live=False):
    folder = api.file(FOLDER)
    if not folder or folder.get("mimeType") != FOLDER_MIME or folder.get("trashed"):
        raise ValueError("Approved Drive folder is inaccessible or is not a folder")
    if live and not folder.get("capabilities", {}).get("canAddChildren"):
        raise ValueError("Google identity cannot add files to the approved folder")
    return folder


def check_accounts(api, accounts):
    _, sheet, raw = api.select_table(ACCOUNT_REGISTRY, "Sheet1", ("PE_ACCOUNT_ID",))
    _, rows = mapped_rows(raw, ("PE_ACCOUNT_ID",))
    for account in accounts:
        if sum(r.get("PE_ACCOUNT_ID") == account for r in rows) != 1:
            raise ValueError(f"Posting Engine account {account} is missing or duplicated")
    return {"spreadsheet_id": ACCOUNT_REGISTRY, "tab": "Sheet1", "sheet_id": sheet["sheetId"]}


def run(mode, data, config, state_path, api, clock, approval_hash=None, write_guard=None):
    accounts = validate_config(config)
    account_binding = check_accounts(api, accounts)
    seo, source_bindings = read_sources(api, config, data)
    check_folder(api, live=mode == "deliver")
    sheet_id, headers, rows = destination(api, config)
    original_sheet_id = sheet_id
    if mode == "deliver":
        api.validate_status_rule(DEST, config["destination_tab"], headers)
    binding = {"identity": data, "config_sha256": canonical_hash(config), "seo": seo,
               "registries": dict(source_bindings, accounts=account_binding,
                   destination={"spreadsheet_id": DEST, "tab": config["destination_tab"], "sheet_id": sheet_id}),
               "folder_id": FOLDER}
    journal = Journal(state_path, binding)
    completed = max(ist_date(s["verified_at"]) for s in data["styles"])
    if any(datetime.fromisoformat(s["verified_at"]) > clock for s in data["styles"]):
        raise ValueError("Verification timestamp is in the future")
    target = target_date(completed)
    pinned = journal.data.get("allocated_date")
    from datetime import date
    pinned = date.fromisoformat(pinned) if pinned else None
    allocated = allocate(target, rows, accounts, data, pinned=pinned)
    today = clock.astimezone(IST).date()
    existing = [r for r in rows if r.get("CONTENT_ID") == data["content_id"]
                and r.get("OFFER_ID") == data["offer_id"]]
    if any(r.get("STYLE_ID") not in STYLES or r.get("PE_ACCOUNT_ID") not in accounts for r in existing):
        raise ValueError("Existing content set contains an unrecognized style or account")
    if allocated < today and not existing and not pinned:
        raise ValueError("Target posting date is in the past; backlog decision required")
    if allocated < today and mode == "deliver":
        raise ValueError("Allocated posting date is in the past; live delivery requires review")
    found = {}
    for style in data["styles"]:
        sid = style["style_id"]
        found[sid] = inspect(api, FOLDER, data, style, journal.data["uploads"].get(sid))
        if not found[sid] and any(r.get("STYLE_ID") == sid for r in existing):
            raise ValueError("Existing registry records lack a verified matching Drive file")
    provisional = {sid: (item["link"] if item else f"UNVERIFIED:{sid}") for sid, item in found.items()}
    records = build_records(data, accounts, allocated, provisional, seo)
    missing, preserved = missing_records(rows, records, config.get("consumed_statuses", []))
    preview = {"mode": mode, "content_id": data["content_id"], "offer_id": data["offer_id"],
               "target_date": target.isoformat(), "allocated_date": allocated.isoformat(),
               "delay_reason": "existing capacity" if allocated != target else None,
               "completion_dates_ist": {s["style_id"]: ist_date(s["verified_at"]).isoformat() for s in data["styles"]},
               "seo": seo, "records": records, "missing_count": len(missing),
               "preserved": preserved, "verified_uploads": {k: v for k, v in found.items() if v},
               "provisional_links": any(v is None for v in found.values())}
    if mode == "plan":
        return preview
    if mode == "reconcile":
        preview["next_action"] = "Review missing operations before authorized delivery"
        return preview
    if mode != "deliver" or not approval_hash or write_guard is None:
        raise ValueError("Delivery requires explicit scoped authorization")
    journal.data.update(allocated_date=allocated.isoformat(), target_date=target.isoformat(),
                        approval_sha256=approval_hash, seo=seo)
    journal.save("plan_pinned")
    links = {}
    for style in data["styles"]:
        write_guard()
        result = ensure_upload(api, FOLDER, data, style, journal)
        links[style["style_id"]] = result["link"]
    records = build_records(data, accounts, allocated, links, seo)
    # Re-read immediately before the append, including all capacity reservations.
    sheet_id, headers, rows = destination(api, config)
    if sheet_id != original_sheet_id:
        raise ValueError("Destination tab identity changed during delivery")
    current_seo, current_sources = read_sources(api, config, data)
    if current_seo != seo or current_sources != source_bindings or check_accounts(api, accounts) != account_binding:
        raise ValueError("Source or account binding changed during delivery")
    api.validate_status_rule(DEST, config["destination_tab"], headers)
    allocate(target, rows, accounts, data, pinned=allocated)
    missing, preserved = missing_records(rows, records, config.get("consumed_statuses", []))
    if missing:
        write_guard()
        journal.data["write_intent_keys"] = [[r[k] for k in ("CONTENT_ID", "OFFER_ID", "STYLE_ID", "PE_ACCOUNT_ID")] for r in missing]
        journal.save("registry_append_intent")
        try:
            api.append_records(DEST, sheet_id, headers, missing)
        except GoogleError:
            # Never retry a write on an uncertain response.
            _, _, observed = destination(api, config)
            remaining, verified = missing_records(observed, records, config.get("consumed_statuses", []))
            journal.data["observed_records"] = verified
            journal.save("registry_write_uncertain")
            raise ValueError(f"Registry write response uncertain; {len(remaining)} records remain. Reconcile before retry") from None
    _, _, observed = destination(api, config)
    remaining, verified = missing_records(observed, records, config.get("consumed_statuses", []))
    journal.data["observed_records"] = verified
    if remaining:
        journal.save("registry_readback_incomplete")
        raise ValueError(f"Registry readback has {len(remaining)} missing records; reconcile before retry")
    journal.save("registry_values_verified")
    api.verify_display(DEST, config["destination_tab"], headers, verified, records)
    journal.data["state"] = "RECORDS_VERIFIED"
    journal.save("registry_readback_verified")
    return {"mode": mode, "state": "RECORDS_VERIFIED", "allocated_date": allocated.isoformat(),
            "verified_uploads": journal.data["uploads"], "records": verified}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("plan", "deliver", "reconcile"))
    for name in ("input", "config", "state"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--approval", type=Path)
    parser.add_argument("--authorize-live", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    try:
        config = read_json(args.config)
        data = validate_set(read_json(args.input), args.input.parent)
        clock = datetime.now(timezone.utc)
        approval_hash = None
        if args.mode == "deliver":
            if not args.authorize_live or not args.approval:
                raise ValueError("Deliver requires --authorize-live and a scoped owner approval file")
            approval_hash = authorize(read_json(args.approval), config, args.input, args.config, data, clock)
        api = GoogleAPI(writable=args.mode == "deliver")
        if args.mode == "deliver":
            def write_guard():
                current = authorize(read_json(args.approval), config, args.input, args.config, data, datetime.now(timezone.utc))
                if current != approval_hash:
                    raise ValueError("Owner authorization changed during delivery")
            with local_writer_lock(args.state):
                result = run(args.mode, data, config, args.state, api, clock, approval_hash, write_guard)
        else:
            result = run(args.mode, data, config, args.state, api, clock)
        if args.output:
            atomic_json(args.output, result)
        print(json.dumps(result, ensure_ascii=False, indent=2))
    except (ValueError, OSError, GoogleError, KeyError, TypeError) as exc:
        print(json.dumps({"state": "NEEDS_REVIEW", "reason": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
