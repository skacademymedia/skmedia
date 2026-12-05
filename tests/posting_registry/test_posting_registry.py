from contextlib import contextmanager
from datetime import date, datetime, time, timedelta, timezone
import json
import re
import time as time_module
import unittest
from urllib.parse import unquote, urlsplit

from src.a3_cce_edit_room.calendar import ACCOUNTS, POSTING_TIMES, STYLES, STYLE_TIME_MAP, build_assignments
from src.a3_cce_edit_room.posting_registry import (
    CellType,
    DuplicateConflict,
    POSTING_REGISTRY_ID,
    PostingRegistryAdapter,
    PostingRegistryClient,
    ReleaseGate,
    PostingRegistryError,
    RegistryContract,
    SchemaMismatch,
    WriteOutcomeUncertain,
)


FIELDS = {
    "content_id": "CONTENT_ID",
    "offer_id": "OFFER_ID",
    "content_date": "CONTENT_DATE",
    "content_name": "CONTENT_NAME",
    "media_link": "MEDIA_LINK",
    "caption": "CAPTION",
    "cta": "CTA",
    "hashtags": "HASHTAGS",
    "account_id": "PE_ACCOUNT_ID",
    "posting_time": "POSTING_TIME",
    "status": "STATUS",
    "style_id": "STYLE_ID",
}
HEADERS = tuple(FIELDS.values()) + ("COMPLETED_AT", "COMPLETION_EVIDENCE")
TYPES = {field: CellType.TEXT for field in FIELDS}
TYPES.update({"content_date": CellType.DATE_ISO, "posting_time": CellType.TIME_IST, "status": CellType.ENUM})


class FakeAuth:
    def access_token(self, scopes):
        self.scopes = scopes
        return "synthetic-token"


class FakeLease:
    def __init__(self, resource_key, owner_id, shared=True):
        self.resource_key = resource_key
        self.owner_id = owner_id
        self.shared = shared
        self.checks = 0
        self.released = False

    def assert_owned(self):
        self.checks += 1

    def release(self):
        self.released = True


class FakeLock:
    def __init__(self, *, shared=True):
        self.shared = shared
        self.calls = []
        self.leases = []

    @contextmanager
    def acquire(self, resource_key, owner_id, timeout_seconds):
        self.calls.append((resource_key, owner_id, timeout_seconds))
        lease = FakeLease(resource_key, owner_id, self.shared)
        self.leases.append(lease)
        try:
            yield lease
        finally:
            lease.release()


class FakeSheetsTransport:
    def __init__(self, headers=HEADERS):
        self.rows = [list(headers)]
        self.calls = []
        self.write_count = 0
        self.corrupt_status_readback = False

    def request_json(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body, timeout))
        self.assert_fixed_target(url)
        if method == "GET":
            return {"range": "synthetic", "majorDimension": "ROWS", "values": [list(r) for r in self.rows]}
        self.write_count += 1
        payload = json.loads(body)
        self.assertEqualRaw(payload["valueInputOption"], "RAW")
        updated = 0
        for entry in payload["data"]:
            sheet_range = unquote(entry["range"])
            match = re.fullmatch(r"'[^']+'!([A-Z]+)([0-9]+)(?::([A-Z]+)([0-9]+))?", sheet_range)
            if not match:
                raise AssertionError(f"unexpected write range: {sheet_range}")
            col_a, row_a, col_b, row_b = match.groups()
            start_col = self.column_number(col_a) - 1
            end_col = self.column_number(col_b or col_a) - 1
            start_row = int(row_a) - 1
            end_row = int(row_b or row_a) - 1
            values = entry["values"]
            self.assertEqualRaw(len(values), end_row - start_row + 1)
            for row_offset, values_row in enumerate(values):
                self.assertEqualRaw(len(values_row), end_col - start_col + 1)
                target_row = start_row + row_offset
                while len(self.rows) <= target_row:
                    self.rows.append([""] * len(HEADERS))
                while len(self.rows[target_row]) < len(HEADERS):
                    self.rows[target_row].append("")
                for col_offset, value in enumerate(values_row):
                    self.rows[target_row][start_col + col_offset] = value
                    updated += 1
        if self.corrupt_status_readback:
            status_col = HEADERS.index("STATUS")
            if len(self.rows) > 1:
                self.rows[-1][status_col] = "BROKEN_TEST_VALUE"
        return {"totalUpdatedCells": updated, "responses": []}

    @staticmethod
    def assertEqualRaw(actual, expected):
        if actual != expected:
            raise AssertionError(f"expected {expected!r}, got {actual!r}")

    @staticmethod
    def column_number(label):
        result = 0
        for character in label:
            result = result * 26 + ord(character) - ord("A") + 1
        return result

    @staticmethod
    def assert_fixed_target(url):
        parsed = urlsplit(url)
        if parsed.scheme != "https" or parsed.netloc != "sheets.googleapis.com":
            raise AssertionError("unexpected non-Google HTTPS target")
        if f"/v4/spreadsheets/{POSTING_REGISTRY_ID}/" not in parsed.path:
            raise AssertionError("unexpected spreadsheet ID")


def make_assignments():
    return build_assignments(
        content_id="CONTENT_TEST_01",
        offer_id="OFFER_TEST_01",
        target_date=date(2026, 12, 15),
        style_time_map=STYLE_TIME_MAP,
        media_links={style: f"https://drive.example/{style}.mp4" for style in STYLES},
        caption="approved fixture caption",
        cta="fixture CTA",
        hashtags="#fixture",
    )


def make_adapter(*, headers=HEADERS, shared=True, transport=None, end_row=100, value_types=None):
    values = dict(value_types or TYPES)
    contract = RegistryContract(
        table_range=f"'Sheet1'!A1:N{end_row}",
        verified_headers=tuple(headers),
        field_to_header=dict(FIELDS),
        value_types=values,
        enum_values={"status": frozenset({"DRAFT_TEST"})},
        verified_nontriggering_statuses=frozenset({"DRAFT_TEST"}),
    )
    auth = FakeAuth()
    transport = transport or FakeSheetsTransport(headers)
    lock = FakeLock(shared=shared)
    adapter = PostingRegistryAdapter(
        PostingRegistryClient(auth, transport), contract, lock, owner_id="test-owner"
    )
    return adapter, transport, lock, auth, contract


def existing_row(assignment, *, status="DRAFT_TEST", caption=None):
    row = [""] * len(HEADERS)
    values = {
        "content_id": assignment.content_id,
        "offer_id": assignment.offer_id,
        "content_date": assignment.target_date.isoformat(),
        "content_name": f"Approved {assignment.style_id}",
        "media_link": assignment.media_link,
        "caption": caption if caption is not None else assignment.caption,
        "cta": assignment.cta,
        "hashtags": assignment.hashtags,
        "account_id": assignment.account_id,
        "posting_time": assignment.posting_time.strftime("%H:%M"),
        "status": status,
        "style_id": assignment.style_id,
    }
    for field, header in FIELDS.items():
        row[HEADERS.index(header)] = values[field]
    return row


class PostingRegistryTests(unittest.TestCase):
    def stage(self, adapter):
        return adapter.prepare_batch(
            make_assignments(),
            content_name_by_style={style: f"Approved {style}" for style in STYLES},
            staging_status="DRAFT_TEST",
        )

    def test_partial_batch_is_completed_and_read_back(self):
        adapter, transport, lock, auth, _ = make_adapter()
        transport.rows.append(existing_row(make_assignments()[0]))

        receipt = self.stage(adapter)

        self.assertEqual(receipt.inserted_count, 15)
        self.assertEqual(receipt.reconciled_count, 1)
        self.assertEqual(receipt.verified_count, 16)
        self.assertEqual(len(transport.rows) - 1, 16)
        self.assertEqual(transport.write_count, 1)
        self.assertTrue(all(row[HEADERS.index("STATUS")] == "DRAFT_TEST" for row in transport.rows[1:]))
        post_call = next(call for call in transport.calls if call[0] == "POST")
        written_ranges = [entry["range"] for entry in json.loads(post_call[3])["data"]]
        self.assertTrue(all(unquote("M") not in item and unquote("N") not in item for item in written_ranges))
        self.assertIn("https://www.googleapis.com/auth/spreadsheets", auth.scopes)
        self.assertEqual(len(lock.calls), 1)
        self.assertTrue(lock.leases[0].released)
        self.assertTrue(all(call[1].startswith("https://sheets.googleapis.com/v4/spreadsheets/") for call in transport.calls))

    def test_repeated_prepare_reconciles_without_duplicate_writes(self):
        adapter, transport, _, _, _ = make_adapter()
        first = self.stage(adapter)
        second = self.stage(adapter)
        self.assertEqual(first.inserted_count, 16)
        self.assertEqual(second.inserted_count, 0)
        self.assertEqual(second.reconciled_count, 16)
        self.assertEqual(transport.write_count, 1)
        self.assertEqual(len(transport.rows) - 1, 16)

    def test_conflicting_duplicate_is_rejected_before_any_write(self):
        adapter, transport, _, _, _ = make_adapter()
        transport.rows.append(existing_row(make_assignments()[0], caption="conflicting fixture"))
        with self.assertRaises(DuplicateConflict):
            self.stage(adapter)
        self.assertEqual(transport.write_count, 0)

    def test_duplicate_identity_in_existing_table_is_rejected(self):
        adapter, transport, _, _, _ = make_adapter()
        transport.rows.extend([existing_row(make_assignments()[0]), existing_row(make_assignments()[0])])
        with self.assertRaisesRegex(DuplicateConflict, "duplicate"):
            self.stage(adapter)
        self.assertEqual(transport.write_count, 0)

    def test_live_header_mismatch_stops_before_write(self):
        adapter, transport, _, _, _ = make_adapter()
        transport.rows[0][0] = "RENAMED_CONTENT_ID"
        with self.assertRaises(SchemaMismatch):
            self.stage(adapter)
        self.assertEqual(transport.write_count, 0)

    def test_local_only_lock_is_rejected_before_registry_access(self):
        adapter, transport, _, _, _ = make_adapter(shared=False)
        with self.assertRaisesRegex(PostingRegistryError, "local-only"):
            self.stage(adapter)
        self.assertEqual(transport.calls, [])

    def test_table_range_must_be_exact_quoted_and_bounded(self):
        auth = FakeAuth()
        transport = FakeSheetsTransport()
        lock = FakeLock()
        contract = RegistryContract(
            table_range="Sheet1!A1:N100",
            verified_headers=HEADERS,
            field_to_header=FIELDS,
            value_types=TYPES,
            enum_values={"status": frozenset({"DRAFT_TEST"})},
            verified_nontriggering_statuses=frozenset({"DRAFT_TEST"}),
        )
        with self.assertRaises(SchemaMismatch):
            PostingRegistryAdapter(PostingRegistryClient(auth, transport), contract, lock, owner_id="test")

    def test_readback_mismatch_is_uncertain_and_not_retried(self):
        transport = FakeSheetsTransport()
        transport.corrupt_status_readback = True
        adapter, transport, _, _, _ = make_adapter(transport=transport)
        with self.assertRaises(WriteOutcomeUncertain):
            self.stage(adapter)
        self.assertEqual(transport.write_count, 1)

    def test_release_is_denied_without_a_batch_bound_grant(self):
        adapter, transport, _, _, _ = make_adapter()
        batch = self.stage(adapter)
        gate = ReleaseGate(
            authorization_id="",
            content_id=batch.content_id,
            offer_id=batch.offer_id,
            target_date=batch.target_date,
            authorized=False,
            four_media_verified=True,
            registry_contract_verified=True,
            consumer_account_date_time_gate_verified=True,
            safe_batch_activation_verified=True,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        with self.assertRaisesRegex(PostingRegistryError, "release authorization"):
            adapter.release_batch(batch, gate)
        self.assertEqual(transport.write_count, 1)

    def test_boolean_release_claims_cannot_activate_without_owner_verifier(self):
        adapter, transport, _, _, _ = make_adapter()
        batch = self.stage(adapter)
        gate = ReleaseGate(
            authorization_id="owner-approval-fixture",
            content_id=batch.content_id,
            offer_id=batch.offer_id,
            target_date=batch.target_date,
            authorized=True,
            four_media_verified=True,
            registry_contract_verified=True,
            consumer_account_date_time_gate_verified=True,
            safe_batch_activation_verified=True,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        )
        with self.assertRaisesRegex(PostingRegistryError, "Owner-authority release verifier"):
            adapter.release_batch(batch, gate)
        self.assertEqual(transport.write_count, 1)

    def test_release_expiry_is_rechecked_after_waiting_for_shared_lock(self):
        transport = FakeSheetsTransport()

        class DelayedLock:
            @contextmanager
            def acquire(self, resource_key, owner_id, timeout_seconds):
                time_module.sleep(0.25)
                lease = FakeLease(resource_key, owner_id)
                yield lease

        class ReleaseVerifierFixture:
            def __init__(self):
                self.calls = 0

            def verify_release(self, gate, batch):
                self.calls += 1
                return True

        contract = RegistryContract(
            table_range="'Sheet1'!A1:N100",
            verified_headers=HEADERS,
            field_to_header=dict(FIELDS),
            value_types=dict(TYPES),
            enum_values={"status": frozenset({"DRAFT_TEST", "REEL"})},
            verified_nontriggering_statuses=frozenset({"DRAFT_TEST"}),
        )
        verifier = ReleaseVerifierFixture()
        adapter = PostingRegistryAdapter(
            PostingRegistryClient(FakeAuth(), transport), contract, DelayedLock(),
            owner_id="test-owner", release_verifier=verifier,
        )
        batch = self.stage(adapter)
        gate = ReleaseGate(
            authorization_id="owner-approval-fixture",
            content_id=batch.content_id,
            offer_id=batch.offer_id,
            target_date=batch.target_date,
            authorized=True,
            four_media_verified=True,
            registry_contract_verified=True,
            consumer_account_date_time_gate_verified=True,
            safe_batch_activation_verified=True,
            expires_at=datetime.now(timezone.utc) + timedelta(milliseconds=100),
        )
        with self.assertRaisesRegex(PostingRegistryError, "expired"):
            adapter.release_batch(batch, gate)
        self.assertEqual(verifier.calls, 1)
        self.assertEqual(transport.write_count, 1)

    def test_explicit_google_date_and_time_serials_round_trip(self):
        serial_types = dict(TYPES)
        serial_types.update({"content_date": CellType.DATE_SERIAL, "posting_time": CellType.TIME_SERIAL})
        adapter, transport, _, _, _ = make_adapter(value_types=serial_types)

        batch = self.stage(adapter)

        self.assertEqual(batch.verified_count, 16)
        self.assertEqual(transport.write_count, 1)
        self.assertEqual(transport.rows[1][HEADERS.index("CONTENT_DATE")], 46371)
        self.assertAlmostEqual(transport.rows[1][HEADERS.index("POSTING_TIME")], 9 / 24)


if __name__ == "__main__":
    unittest.main()
