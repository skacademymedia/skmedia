"""Offline qualification. All Google responses and media are synthetic."""
import copy
import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from delivery_receipt import Journal, atomic_json, canonical_hash, local_writer_lock
from deliver import (CCE, CSE, DEST, FOLDER, ACCOUNT_REGISTRY, authorize, run, validate_config)
from drive_delivery import inspect, ensure_upload, logical_key, verify_file
from google_adapter import GoogleAPI, GoogleError, FOLDER_MIME
from input_identity import STYLES, REQUIRED_CHECKS, sha256_file, validate_set
from registry_records import HEADERS, build_records, mapped_rows, missing_records, source_records
from scheduling import TIMES, allocate, decode_date, decode_time, ist_date, target_date
from seo_metadata import document_id, extract


def config():
    return json.loads((ROOT / "assets/delivery-config.example.json").read_text(encoding="utf-8"))


def fixture(directory):
    root = Path(directory)
    data = {"schema_version": "a3-content-delivery-input/v1", "content_id": "SYNTHETIC_CONTENT",
            "offer_id": "SYNTHETIC_OFFER", "content_type": "IDENTIFICATION", "styles": []}
    for style in STYLES:
        video = root / (style + ".mp4")
        video.write_bytes(("synthetic fixture " + style).encode())
        digest, size = sha256_file(video), video.stat().st_size
        receipt = {"schema_version": "a3-execution-receipt/v1", "content_id": data["content_id"],
                   "style_id": style, "state": "SUCCEEDED", "technical_verification": "PASS",
                   "artifact_sha256": digest, "artifact_size_bytes": size, "worker_job_id": "synthetic"}
        verification = {"status": "PASS", "sha256": digest, "size_bytes": size,
                        "checks": {k: {"status": "PASS"} for k in REQUIRED_CHECKS}}
        verification["checks"]["video_profile"]["detail"] = {"codec": "h264", "width": 1080, "height": 1920, "fps": "30"}
        verification["checks"]["audio_codec"]["detail"] = "aac"
        rp, vp = root / (style + "-receipt.json"), root / (style + "-verification.json")
        atomic_json(rp, receipt)
        atomic_json(vp, verification)
        data["styles"].append({"style_id": style, "offer_id": data["offer_id"],
            "content_type": data["content_type"], "video": video.name, "execution_receipt": rp.name,
            "technical_verification": vp.name, "verified_at": "2027-01-08T12:00:00+05:30",
            "completion_evidence": "synthetic test"})
    atomic_json(root / "input.json", data)
    return data


class FakeGoogle:
    def __init__(self, identity):
        self.identity = identity
        self.files, self.rows, self.uploads, self.appends = {}, [], 0, 0
        self.fail_upload = self.partial_write = False
        self.fail_upload_at = None
        self.doc = "#NeckPain #DeskWork #தமிழ், #NeckPain\nNECK\n"
        self.revision = "revision-1"
        self.accounts = ["ACC_001", "ACC_002", "ACC_003", "ACC_004"]

    def table(self, sid, tab):
        d = self.identity
        if sid == ACCOUNT_REGISTRY:
            h, rows = ["PE_ACCOUNT_ID"], [[a] for a in self.accounts]
        elif sid == CCE:
            h = ["CONTENT_ID", "OFFER_ID", "CONTENT_TYPE", "STYLE_ID", "AUDIO_LINK", "STATUS"]
            rows = [[d["content_id"], d["offer_id"], d["content_type"], s, "audio", "EDIT"] for s in STYLES]
        elif sid == CSE:
            h = ["CONTENT_ID", "OFFER_ID", "CONTENT_TYPE", "CONTENT_SCRIPT", "AUDIO_DOC", "SEO_DOC", "STATUS"]
            rows = [[d["content_id"], d["offer_id"], d["content_type"], "text", "audio",
                     "https://docs.google.com/document/d/synthetic_doc_01/edit", "READY"]]
        else:
            h = list(reversed(HEADERS))
            rows = [[r.get(k, "") for k in h] for r in self.rows]
        return {"timeZone": "Asia/Calcutta"}, {"sheetId": 1130017639 if sid == CCE else 0}, [h] + rows

    def select_table(self, sid, tab, fields):
        props, sheet, raw = self.table(sid, tab)
        indices = [raw[0].index(field) for field in fields]
        return props, sheet, [list(fields)] + [[row[i] for i in indices] for row in raw[1:]]

    def document(self, doc_id):
        return self.doc, self.revision

    def file(self, fid):
        if fid == FOLDER:
            return {"id": FOLDER, "mimeType": FOLDER_MIME, "capabilities": {"canAddChildren": True}}
        return self.files.get(fid)

    def find_files(self, folder, key):
        return [v for v in self.files.values() if v["appProperties"]["a3_key"] == key]

    def allocate_file_id(self):
        return "synthetic_file_" + str(len(self.files) + 1)

    def upload(self, path, fid, folder, key, sha, name):
        self.uploads += 1
        self.files[fid] = {"id": fid, "mimeType": "video/mp4", "parents": [folder],
            "size": str(path.stat().st_size), "sha256Checksum": sha,
            "appProperties": {"a3_key": key, "a3_sha256": sha}}
        if self.fail_upload or self.uploads == self.fail_upload_at:
            self.fail_upload = False
            raise GoogleError("synthetic lost upload response")

    def file_hash(self, fid):
        return {"sha256": self.files[fid]["sha256Checksum"], "size": int(self.files[fid]["size"])}

    def validate_status_rule(self, sid, tab, headers):
        return True

    def verify_display(self, sid, tab, headers, observed, expected):
        assert len(observed) == len(expected)

    def append_records(self, sid, sheet_id, headers, records):
        self.appends += 1
        if self.partial_write:
            self.rows.extend(copy.deepcopy(records[:8]))
            self.partial_write = False
            raise GoogleError("synthetic partial write")
        self.rows.extend(copy.deepcopy(records))


class CalendarTests(unittest.TestCase):
    def test_weekday_mapping(self):
        for d, expected in [(4, 6), (5, 7), (6, 8), (7, 9), (8, 11), (9, 12)]:
            with self.subTest(d=d):
                self.assertEqual(target_date(date(2027, 1, d)), date(2027, 1, expected))

    def test_sunday_rejected(self):
        with self.assertRaises(ValueError):
            target_date(date(2027, 1, 10))

    def test_month_year_leap(self):
        self.assertEqual(target_date(date(2027, 12, 31)), date(2028, 1, 3))
        self.assertEqual(target_date(date(2028, 2, 28)), date(2028, 3, 1))

    def test_timezone_conversion(self):
        self.assertEqual(ist_date("2027-01-08T20:00:00Z"), date(2027, 1, 9))
        with self.assertRaises(ValueError):
            ist_date("2027-01-08T12:00:00")

    def test_six_distinct_targets(self):
        self.assertEqual(len({target_date(date(2027, 1, d)) for d in range(4, 10)}), 6)

    def test_native_values(self):
        self.assertEqual(decode_date(2), date(1900, 1, 1))
        self.assertEqual(decode_time(0.5), "12:00")
        self.assertEqual(decode_time("6:00 PM"), "18:00")
        with self.assertRaises(ValueError):
            decode_time(1)

    def test_capacity_rollover_and_pin(self):
        identity = {"content_id": "new", "offer_id": "new"}
        accounts = ["a", "b", "c", "d"]
        rows = [{"CONTENT_ID": "old", "OFFER_ID": "old", "PE_ACCOUNT_ID": "a",
                 "CONTENT_DATE": "2027-01-11", "POSTING_TIME": "09:00"}]
        self.assertEqual(allocate(date(2027, 1, 11), rows, accounts, identity), date(2027, 1, 12))
        with self.assertRaises(ValueError):
            allocate(date(2027, 1, 11), rows, accounts, identity, pinned=date(2027, 1, 11))

    def test_duplicate_accounts(self):
        with self.assertRaises(ValueError):
            allocate(date(2027, 1, 11), [], ["a"] * 4, {})

    def test_split_existing_dates_rejected(self):
        rows = [{"CONTENT_ID": "x", "OFFER_ID": "y", "CONTENT_DATE": d}
                for d in ("2027-01-11", "2027-01-12")]
        with self.assertRaises(ValueError):
            allocate(date(2027, 1, 11), rows, list("abcd"), {"content_id": "x", "offer_id": "y"})


class MetadataTests(unittest.TestCase):
    def test_observed_example(self):
        self.assertEqual(extract("#NeckPain #DeskWork #AcupunctureTamil #SKAcademy\nNECK"),
                         {"cta": "NECK", "caption": "Comment NECK",
                          "hashtags": "#NeckPain #DeskWork #AcupunctureTamil #SKAcademy"})

    def test_unicode_punctuation_and_duplicates(self):
        self.assertEqual(extract("#தமிழ், #Pain! #தமிழ்\nமுழு பெயர்")["hashtags"], "#தமிழ் #Pain")
        self.assertEqual(extract("#தமிழ்\nCTA: முழு பெயர்")["cta"], "முழு பெயர்")

    def test_missing_or_ambiguous_cta(self):
        for text in ("#tag", "#tag\nONE\nTWO", "NECK", "#tag\nCTA:"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                extract(text)

    def test_document_link_validation(self):
        self.assertEqual(document_id("https://docs.google.com/document/d/synthetic_doc_01/edit"), "synthetic_doc_01")
        for value in ("https://example.com/document/d/synthetic_doc_01", "https://docs.google.com.evil/document/d/test", ""):
            with self.subTest(value=value), self.assertRaises(ValueError):
                document_id(value)

    def test_header_mapping(self):
        h, rows = mapped_rows([["B", "A"], [2, 1]], ["A", "B"])
        self.assertEqual(rows[0]["A"], 1)
        with self.assertRaises(ValueError):
            mapped_rows([["A", "A"]], ["A"])
        with self.assertRaises(ValueError):
            mapped_rows([["A"]], ["B"])


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.raw = fixture(self.root)
        self.data = validate_set(self.raw, self.root)
        self.cfg = config()
        self.cfg.update(accounts=["A1", "A2", "A3", "A4"], accounts_verified=True,
                        account_source_reference="synthetic", downstream_access_reference="synthetic")
        self.api = FakeGoogle(self.data)
        self.api.accounts = self.cfg["accounts"]
        self.state = self.root / "state.json"
        self.clock = datetime(2027, 1, 8, 8, tzinfo=timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def execute(self, mode="deliver"):
        return run(mode, self.data, self.cfg, self.state, self.api, self.clock,
                   "synthetic-approval" if mode == "deliver" else None,
                   (lambda: None) if mode == "deliver" else None)

    def test_real_receipt_shape_and_hash(self):
        self.assertEqual(len(self.data["styles"]), 4)
        self.assertEqual(self.data["styles"][0]["sha256"], sha256_file(self.root / "STYLE_01.mp4"))

    def test_missing_style(self):
        self.raw["styles"].pop()
        with self.assertRaises(ValueError):
            validate_set(self.raw, self.root)

    def test_identity_mismatch(self):
        self.raw["styles"][0]["offer_id"] = "wrong"
        with self.assertRaises(ValueError):
            validate_set(self.raw, self.root)

    def test_hash_mismatch(self):
        (self.root / "STYLE_01.mp4").write_bytes(b"changed")
        with self.assertRaises(ValueError):
            validate_set(self.raw, self.root)

    def test_incomplete_technical_checks(self):
        path = self.root / "STYLE_01-verification.json"
        value = json.loads(path.read_text())
        value["checks"].pop("full_decode")
        atomic_json(path, value)
        with self.assertRaises(ValueError):
            validate_set(self.raw, self.root)

    def test_failed_receipt(self):
        path = self.root / "STYLE_01-receipt.json"
        value = json.loads(path.read_text())
        value["state"] = "FAILED"
        atomic_json(path, value)
        with self.assertRaises(ValueError):
            validate_set(self.raw, self.root)

    def test_source_mismatch(self):
        media = [{"CONTENT_ID": self.data["content_id"], "OFFER_ID": "wrong",
                  "CONTENT_TYPE": self.data["content_type"], "STYLE_ID": s} for s in STYLES]
        script = [{"CONTENT_ID": self.data["content_id"], "OFFER_ID": self.data["offer_id"],
                   "CONTENT_TYPE": self.data["content_type"]}]
        with self.assertRaises(ValueError):
            source_records(media, script, self.data)

    def test_plan_has_no_external_writes(self):
        result = self.execute("plan")
        self.assertEqual(result["allocated_date"], "2027-01-11")
        self.assertEqual(len(result["records"]), 16)
        self.assertTrue(result["provisional_links"])
        self.assertEqual((self.api.uploads, self.api.appends), (0, 0))
        self.assertFalse(self.state.exists())

    def test_friday_delivery(self):
        result = self.execute()
        self.assertEqual(result["state"], "RECORDS_VERIFIED")
        self.assertEqual((self.api.uploads, self.api.appends, len(self.api.rows)), (4, 1, 16))
        self.assertEqual({r["CONTENT_DATE"] for r in self.api.rows}, {"2027-01-11"})
        self.assertEqual({r["STATUS"] for r in self.api.rows}, {"REEL"})
        self.assertEqual({r["POSTING_TIME"] for r in self.api.rows}, set(TIMES.values()))
        self.assertEqual({r["CAPTION"] for r in self.api.rows}, {"Comment NECK"})
        self.assertEqual(len({r["MEDIA_LINK"] for r in self.api.rows}), 4)

    def test_repeat_is_idempotent(self):
        self.execute()
        self.execute()
        self.assertEqual((self.api.uploads, self.api.appends, len(self.api.rows)), (4, 1, 16))

    def test_lost_upload_response_reconciles(self):
        self.api.fail_upload_at = 2
        with self.assertRaises(GoogleError):
            self.execute()
        self.execute()
        self.assertEqual((self.api.uploads, len(self.api.rows)), (4, 16))

    def test_partial_write_reconciles(self):
        self.api.partial_write = True
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(len(self.api.rows), 8)
        result = self.execute()
        self.assertEqual(result["state"], "RECORDS_VERIFIED")
        self.assertEqual((self.api.uploads, len(self.api.rows)), (4, 16))

    def test_consumed_status_preserved(self):
        self.execute()
        self.cfg["consumed_statuses"] = ["POSTED"]
        # A configuration change requires a new journal and fresh reconciliation.
        self.state.unlink()
        self.api.rows[0].update(STATUS="POSTED", COMPLETED_AT="done", COMPLETION_EVIDENCE="reference")
        self.execute()
        self.assertEqual(self.api.rows[0]["STATUS"], "POSTED")
        self.assertEqual(self.api.rows[0]["COMPLETED_AT"], "done")
        self.assertEqual(self.api.appends, 1)

    def test_conflicting_record_stops(self):
        self.execute()
        self.api.rows[0]["MEDIA_LINK"] = "wrong"
        with self.assertRaises(ValueError):
            self.execute()
        self.assertEqual(self.api.appends, 1)

    def test_duplicate_record_stops(self):
        self.execute()
        self.api.rows.append(copy.deepcopy(self.api.rows[0]))
        with self.assertRaises(ValueError):
            self.execute()

    def test_revision_change_stops(self):
        self.execute()
        self.api.revision = "changed"
        with self.assertRaises(ValueError):
            self.execute()

    def test_reconcile_is_read_only(self):
        self.api.partial_write = True
        with self.assertRaises(ValueError):
            self.execute()
        result = self.execute("reconcile")
        self.assertEqual(result["missing_count"], 8)
        self.assertEqual((self.api.uploads, self.api.appends), (4, 1))

    def test_drive_hash_mismatch_stops(self):
        self.execute()
        next(iter(self.api.files.values()))["sha256Checksum"] = "0" * 64
        with self.assertRaises(ValueError):
            self.execute()

    def test_missing_server_hash_downloads(self):
        self.execute()
        for f in self.api.files.values():
            del f["sha256Checksum"]
        self.api.file_hash = lambda fid: {"sha256": self.api.files[fid]["appProperties"]["a3_sha256"],
                                         "size": int(self.api.files[fid]["size"])}
        result = self.execute("reconcile")
        self.assertEqual({v["verification_method"] for v in result["verified_uploads"].values()}, {"download_sha256"})

    def test_wrong_parent_stops(self):
        self.execute()
        next(iter(self.api.files.values()))["parents"] = ["other"]
        with self.assertRaises(ValueError):
            self.execute()

    def test_missing_approval_stops(self):
        with self.assertRaises(ValueError):
            run("deliver", self.data, self.cfg, self.state, self.api, self.clock)
        self.assertEqual(self.api.uploads, 0)

    def test_authorization_exact_scope(self):
        cp = self.root / "config.json"
        atomic_json(cp, self.cfg)
        ip = self.root / "input.json"
        approval = {"schema_version": "a3-content-delivery-authorization/v1", "authorized": True,
            "single_writer_confirmed": True, "owner_reference": "synthetic", "content_id": self.data["content_id"],
            "offer_id": self.data["offer_id"], "destination_id": DEST, "folder_id": FOLDER,
            "input_sha256": sha256_file(ip), "config_sha256": sha256_file(cp), "expires_at": "2027-01-09T00:00:00Z"}
        self.assertEqual(len(authorize(approval, self.cfg, ip, cp, self.data, self.clock)), 64)
        approval["content_id"] = "wrong"
        with self.assertRaises(ValueError):
            authorize(approval, self.cfg, ip, cp, self.data, self.clock)

    def test_expired_authorization(self):
        cp, ip = self.root / "config.json", self.root / "input.json"
        atomic_json(cp, self.cfg)
        approval = {"schema_version": "a3-content-delivery-authorization/v1", "authorized": True,
            "single_writer_confirmed": True, "owner_reference": "test", "content_id": self.data["content_id"],
            "offer_id": self.data["offer_id"], "destination_id": DEST, "folder_id": FOLDER,
            "input_sha256": sha256_file(ip), "config_sha256": sha256_file(cp), "expires_at": "2027-01-01T00:00:00Z"}
        with self.assertRaises(ValueError):
            authorize(approval, self.cfg, ip, cp, self.data, self.clock)

    def test_unverified_accounts_block_authorization(self):
        self.cfg["accounts_verified"] = False
        with self.assertRaises(ValueError):
            authorize({}, self.cfg, self.root / "input.json", self.root / "config.json", self.data, self.clock)

    def test_lock_exclusion(self):
        with local_writer_lock(self.state):
            with self.assertRaises(ValueError):
                with local_writer_lock(self.state):
                    pass

    def test_sunday_completion_requires_review(self):
        for s in self.data["styles"]:
            s["verified_at"] = "2027-01-10T12:00:00+05:30"
        self.clock = datetime(2027, 1, 10, 9, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            self.execute()

    def test_future_completion_rejected(self):
        self.clock = datetime(2027, 1, 7, 8, tzinfo=timezone.utc)
        with self.assertRaises(ValueError):
            self.execute()

    def test_no_secret_in_journal(self):
        self.execute()
        text = self.state.read_text(encoding="utf-8")
        for forbidden in ("Authorization", "Bearer ", "upload_id=", "refresh_token", "client_secret"):
            self.assertNotIn(forbidden, text)


class PackageTests(unittest.TestCase):
    def test_skill_frontmatter(self):
        text = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("---\nname: a3-content-registry-delivery\n"))

    def test_config_and_schema(self):
        self.assertEqual(len(validate_config(config())), 4)
        schema = json.loads((ROOT / "assets/delivery-receipt.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(schema["properties"]["schema_version"]["const"], "a3-content-delivery-receipt/v1")

    def test_google_transport_rejects_unapproved_hosts(self):
        with self.assertRaises(ValueError):
            GoogleAPI().request("GET", "https://example.com/file")

    def test_readonly_transport_rejects_writes(self):
        with self.assertRaises(ValueError):
            GoogleAPI().request("POST", "https://sheets.googleapis.com/v4/test")


if __name__ == "__main__":
    unittest.main()
