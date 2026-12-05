"""Narrow Posting Engine Google Sheets adapter.

The live registry schema and lock implementation are deliberately injected.
This module is pinned to the V1.3 destination spreadsheet, writes only mapped
business columns within a caller-verified table range, and never publishes to
social platforms. Production callers must supply the existing shared
Redis/HTTPS Broker row-ownership protocol; this module has no local-lock
fallback.
"""

from __future__ import annotations

import json
import math
import re
import urllib.error
import urllib.parse
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from enum import Enum
from typing import Any, ContextManager, Mapping, Protocol, Sequence

from .calendar import (ACCOUNTS, POSTING_TIMES, STYLES, STYLE_TIME_MAP,
                       CalendarContractError, PostingAssignment, validate_assignments)


POSTING_REGISTRY_ID = "1f4YIMHnlboUDEr35NrwHAE8J8gElnQhHwjq7LZ3tS4k"
SHEETS_WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
GOOGLE_API_HOST = "sheets.googleapis.com"
_ACTIVATION_STATUS = "REEL"
_MAX_REQUEST_BYTES = 512 * 1024
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_RANGE_CELLS = 200_000
_REQUIRED_FIELDS = frozenset(
    {
        "content_id",
        "offer_id",
        "content_date",
        "content_name",
        "media_link",
        "caption",
        "cta",
        "hashtags",
        "account_id",
        "posting_time",
        "status",
        "style_id",
    }
)
_OPTIONAL_FIELDS = frozenset({"music"})
_LOCK_RESOURCE_PREFIX = f"posting-registry:{POSTING_REGISTRY_ID}"


class PostingRegistryError(RuntimeError):
    """Safe failure without Google response bodies or credential values."""


class SchemaMismatch(PostingRegistryError):
    """The live destination differs from the caller-verified contract."""


class DuplicateConflict(PostingRegistryError):
    """An existing identity is duplicated or has conflicting row values."""


class WriteOutcomeUncertain(PostingRegistryError):
    """A write failed or readback did not prove its exact persisted result."""


class CellType(str, Enum):
    TEXT = "text"
    ENUM = "enum"
    DATE_ISO = "date_iso"
    DATE_SERIAL = "date_serial"
    TIME_IST = "time_ist"
    TIME_SERIAL = "time_serial"


class AuthProvider(Protocol):
    def access_token(self, scopes: tuple[str, ...]) -> str:
        """Return a token for the requested Google API scope."""


class JsonTransport(Protocol):
    def request_json(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Mapping[str, Any]:
        """Perform a bounded HTTPS request and return one JSON object."""


class SharedLockLease(Protocol):
    @property
    def resource_key(self) -> str: ...

    @property
    def owner_id(self) -> str: ...

    @property
    def shared(self) -> bool: ...

    def assert_owned(self) -> None:
        """Fail if shared ownership was lost or expired."""

    def release(self) -> None: ...


class SharedBatchLock(Protocol):
    """Injected adapter for the existing shared business-resource lock."""

    def acquire(
        self, resource_key: str, owner_id: str, timeout_seconds: float
    ) -> ContextManager[SharedLockLease]: ...


class ReleaseVerifier(Protocol):
    """Trusted adapter that verifies current Owner authorization evidence.

    Implementations must check the authorization against its issuing source,
    including scope, expiry, acceptance evidence, and revocation state. Values
    supplied in ``ReleaseGate`` alone are not an authorization source.
    """

    def verify_release(self, gate: "ReleaseGate", batch: "PreparedBatch") -> bool: ...


class UrllibJsonTransport:
    """TLS-verifying Google HTTPS transport with redirects disabled."""

    def request_json(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        body: bytes | None,
        timeout: float,
    ) -> Mapping[str, Any]:
        parsed = urllib.parse.urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.hostname != GOOGLE_API_HOST
            or parsed.port not in (None, 443)
            or parsed.username
            or parsed.password
            or parsed.fragment
        ):
            raise PostingRegistryError("Google API URL is outside the fixed HTTPS allowlist")
        if method not in {"GET", "POST"}:
            raise PostingRegistryError("unsupported HTTP method")
        if body is not None and len(body) > _MAX_REQUEST_BYTES:
            raise PostingRegistryError("Google API request exceeded the configured size limit")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req: Any, fp: Any, code: int, msg: str, hdrs: Any, newurl: str) -> None:
                return None

        request = urllib.request.Request(url, data=body, headers=dict(headers), method=method)
        opener = urllib.request.build_opener(NoRedirect())
        try:
            with opener.open(request, timeout=timeout) as response:
                payload = response.read(_MAX_RESPONSE_BYTES + 1)
                if len(payload) > _MAX_RESPONSE_BYTES:
                    raise PostingRegistryError("Google API response exceeded the configured size limit")
        except urllib.error.HTTPError as exc:
            raise PostingRegistryError(f"Google API returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise PostingRegistryError(f"Google API transport failed ({type(exc).__name__})") from None
        try:
            value = json.loads(payload)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise PostingRegistryError("Google API returned invalid JSON") from None
        if not isinstance(value, dict):
            raise PostingRegistryError("Google API returned a non-object JSON response")
        return value


@dataclass(frozen=True)
class _ParsedRange:
    sheet_name: str
    start_column: int
    end_column: int
    start_row: int
    end_row: int

    @property
    def width(self) -> int:
        return self.end_column - self.start_column + 1

    @property
    def capacity_rows(self) -> int:
        return self.end_row - self.start_row + 1


@dataclass(frozen=True)
class RegistryContract:
    """Caller-verified current header mapping, type contract, and exact A1 range."""

    table_range: str
    verified_headers: tuple[str, ...]
    field_to_header: Mapping[str, str]
    value_types: Mapping[str, CellType]
    enum_values: Mapping[str, frozenset[str]]
    verified_nontriggering_statuses: frozenset[str]

    def validate(self) -> _ParsedRange:
        parsed = _parse_range(self.table_range)
        if parsed.start_column != 1 or parsed.start_row != 1:
            raise SchemaMismatch("table_range must begin at A1 so its first row is the header")
        if parsed.capacity_rows < 2 or parsed.width < 1:
            raise SchemaMismatch("table_range must include a header and data capacity")
        if parsed.width * parsed.capacity_rows > _MAX_RANGE_CELLS:
            raise SchemaMismatch("table_range exceeds the bounded table size")
        if len(self.verified_headers) != parsed.width:
            raise SchemaMismatch("verified_headers width must exactly match table_range")
        if any(not isinstance(header, str) or not header.strip() for header in self.verified_headers):
            raise SchemaMismatch("all headers in the verified range must be populated")
        if len(set(self.verified_headers)) != len(self.verified_headers):
            raise SchemaMismatch("duplicate live headers are not supported")
        fields = set(self.field_to_header)
        if not _REQUIRED_FIELDS.issubset(fields) or fields - (_REQUIRED_FIELDS | _OPTIONAL_FIELDS):
            raise SchemaMismatch("field mapping must include all required fields and no unapproved fields")
        if set(self.value_types) != fields:
            raise SchemaMismatch("every mapped field must have exactly one caller-verified value type")
        if set(self.field_to_header.values()) - set(self.verified_headers):
            raise SchemaMismatch("field mapping references a header absent from the verified range")
        if len(set(self.field_to_header.values())) != len(self.field_to_header):
            raise SchemaMismatch("canonical fields cannot alias the same destination column")
        reserved = {"completed_at", "completion_evidence"}
        for field, header in self.field_to_header.items():
            if field.casefold() in reserved or header.casefold() in {"completed_at", "completion_evidence"}:
                raise SchemaMismatch("Posting Engine-owned completion fields must not be mapped")
        for field in fields:
            value_type = self.value_types[field]
            if not isinstance(value_type, CellType):
                raise SchemaMismatch(f"unsupported caller-verified type for {field}")
            if field == "content_date" and value_type not in {CellType.DATE_ISO, CellType.DATE_SERIAL}:
                raise SchemaMismatch("content_date must use an explicitly verified date type")
            if field == "posting_time" and value_type not in {CellType.TIME_IST, CellType.TIME_SERIAL}:
                raise SchemaMismatch("posting_time must use an explicitly verified time type")
            if field not in {"content_date", "posting_time"} and value_type not in {CellType.TEXT, CellType.ENUM}:
                raise SchemaMismatch(f"{field} must use a verified text or enum type")
        if self.value_types["status"] != CellType.ENUM:
            raise SchemaMismatch("status must be an explicitly verified enum")
        if not self.enum_values.get("status"):
            raise SchemaMismatch("allowed status values must come from the verified consumer contract")
        if (
            not self.verified_nontriggering_statuses
            or not self.verified_nontriggering_statuses.issubset(self.enum_values["status"])
            or _ACTIVATION_STATUS in self.verified_nontriggering_statuses
        ):
            raise SchemaMismatch("verified non-triggering statuses must be explicitly supplied")
        for field, allowed in self.enum_values.items():
            if field not in fields or self.value_types[field] != CellType.ENUM or not allowed:
                raise SchemaMismatch(f"invalid enum contract for {field}")
        return parsed


@dataclass(frozen=True)
class ReleaseGate:
    """Explicit, batch-bound owner release evidence required for activation."""

    authorization_id: str
    content_id: str
    offer_id: str
    target_date: date
    authorized: bool
    four_media_verified: bool
    registry_contract_verified: bool
    consumer_account_date_time_gate_verified: bool
    safe_batch_activation_verified: bool
    expires_at: datetime

    def validate(self, batch: "PreparedBatch") -> None:
        if not isinstance(self.authorization_id, str) or not self.authorization_id.strip() or not self.authorized:
            raise PostingRegistryError("a recorded release authorization is required")
        if (self.content_id, self.offer_id, self.target_date) != (
            batch.content_id,
            batch.offer_id,
            batch.target_date,
        ):
            raise PostingRegistryError("release authorization scope does not match this batch")
        if not (
            self.four_media_verified
            and self.registry_contract_verified
            and self.consumer_account_date_time_gate_verified
            and self.safe_batch_activation_verified
        ):
            raise PostingRegistryError("release prerequisites are not fully verified")
        if self.expires_at.tzinfo is None or self.expires_at.utcoffset() is None:
            raise PostingRegistryError("release authorization expiry must be timezone-aware")
        if datetime.now(timezone.utc) >= self.expires_at.astimezone(timezone.utc):
            raise PostingRegistryError("release authorization has expired")


@dataclass(frozen=True)
class PreparedBatch:
    batch_key: str
    content_id: str
    offer_id: str
    target_date: date
    staging_status: str
    rows: tuple[Mapping[str, Any], ...]
    inserted_count: int
    reconciled_count: int
    verified_count: int


@dataclass(frozen=True)
class BatchReceipt:
    batch_key: str
    inserted_count: int
    reconciled_count: int
    verified_count: int
    rows: tuple[Mapping[str, Any], ...]


def _column_index(label: str) -> int:
    value = 0
    for character in label:
        value = value * 26 + ord(character) - ord("A") + 1
    return value


def _column_label(index: int) -> str:
    letters = ""
    while index:
        index, remainder = divmod(index - 1, 26)
        letters = chr(ord("A") + remainder) + letters
    return letters


def _parse_range(value: str) -> _ParsedRange:
    if not isinstance(value, str):
        raise SchemaMismatch("an exact A1 table_range is required")
    match = re.fullmatch(r"'((?:[^']|'')+)'!([A-Z]+)([1-9][0-9]*):([A-Z]+)([1-9][0-9]*)", value)
    if not match:
        raise SchemaMismatch("table_range must be a fully quoted sheet A1:Z999 range")
    sheet_name, start_col, start_row, end_col, end_row = match.groups()
    start_column = _column_index(start_col)
    end_column = _column_index(end_col)
    start_row_number = int(start_row)
    end_row_number = int(end_row)
    if start_column > end_column or start_row_number > end_row_number:
        raise SchemaMismatch("table_range boundaries are reversed")
    if not sheet_name.replace("''", "'").strip():
        raise SchemaMismatch("table_range sheet name is empty")
    return _ParsedRange(sheet_name, start_column, end_column, start_row_number, end_row_number)


def _date_serial(value: date) -> int:
    return (value - date(1899, 12, 30)).days


def _time_serial(value: time) -> float:
    return (value.hour * 3600 + value.minute * 60 + value.second + value.microsecond / 1_000_000) / 86400


def _serialize(field: str, value: Any, value_type: CellType) -> Any:
    if field == "content_date":
        if not isinstance(value, date) or isinstance(value, datetime):
            raise PostingRegistryError("content_date is not a calendar date")
        return value.isoformat() if value_type == CellType.DATE_ISO else _date_serial(value)
    if field == "posting_time":
        if not isinstance(value, time) or value.tzinfo is not None:
            raise PostingRegistryError("posting_time must be an IST wall-clock time")
        return value.strftime("%H:%M") if value_type == CellType.TIME_IST else _time_serial(value)
    if not isinstance(value, str) or not value.strip():
        raise PostingRegistryError(f"{field} must be a non-empty string")
    return value


def _decode(field: str, value: Any, value_type: CellType) -> Any:
    if value is None or value == "":
        return None
    if field == "content_date":
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if value_type == CellType.DATE_ISO:
            try:
                return date.fromisoformat(str(value))
            except ValueError:
                return None
        if isinstance(value, (float, int)) and math.isfinite(float(value)) and float(value).is_integer():
            return date(1899, 12, 30) + timedelta(days=int(value))
        return None
    if field == "posting_time":
        if isinstance(value, time) and value.tzinfo is None:
            return value
        if value_type == CellType.TIME_IST:
            if not isinstance(value, str):
                return None
            try:
                parsed = time.fromisoformat(value)
                if parsed.tzinfo is None:
                    return parsed
            except ValueError:
                return None
            return None
        if isinstance(value, (float, int)) and math.isfinite(float(value)) and 0 <= float(value) < 1:
            micros = round(float(value) * 86_400_000_000)
            if micros < 86_400_000_000:
                seconds, microseconds = divmod(micros, 1_000_000)
                hours, remainder = divmod(seconds, 3600)
                minutes, seconds = divmod(remainder, 60)
                return time(hours, minutes, seconds, microseconds)
        return None
    if isinstance(value, str):
        return value
    return None


def _batch_key(content_id: str, offer_id: str, target_date: date) -> str:
    return f"{_LOCK_RESOURCE_PREFIX}:{target_date.isoformat()}:{content_id}:{offer_id}"


def _row_identity(row: Mapping[str, Any]) -> tuple[str, str, date, str, time, str]:
    return (
        str(row["account_id"]),
        str(row["content_id"]),
        row["content_date"],
        str(row["offer_id"]),
        row["posting_time"],
        str(row["style_id"]),
    )


class PostingRegistryClient:
    """Google Sheets writer pinned to the one V1.3 Posting Engine spreadsheet."""

    def __init__(
        self,
        auth: AuthProvider,
        transport: JsonTransport | None = None,
        *,
        timeout_seconds: float = 20.0,
    ) -> None:
        if not 0 < timeout_seconds <= 60:
            raise ValueError("timeout_seconds must be between 0 and 60")
        self._auth = auth
        self._transport = transport or UrllibJsonTransport()
        self._timeout = timeout_seconds

    def read_table(self, table_range: str) -> Mapping[str, Any]:
        _parse_range(table_range)
        encoded_range = urllib.parse.quote(table_range, safe="")
        query = urllib.parse.urlencode(
            {"majorDimension": "ROWS", "valueRenderOption": "UNFORMATTED_VALUE"}
        )
        url = f"https://{GOOGLE_API_HOST}/v4/spreadsheets/{POSTING_REGISTRY_ID}/values/{encoded_range}?{query}"
        return self._request("GET", url, None)

    def _write_mapped_columns(self, data: Sequence[Mapping[str, Any]]) -> Mapping[str, Any]:
        if not data:
            raise PostingRegistryError("empty write batches are not allowed")
        body = json.dumps(
            {"valueInputOption": "RAW", "data": list(data)},
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        url = f"https://{GOOGLE_API_HOST}/v4/spreadsheets/{POSTING_REGISTRY_ID}/values:batchUpdate"
        try:
            return self._request("POST", url, body)
        except PostingRegistryError as exc:
            raise WriteOutcomeUncertain("Google write result is uncertain; reconcile the exact batch before retry") from exc

    def _request(self, method: str, url: str, body: bytes | None) -> Mapping[str, Any]:
        token = self._auth.access_token((SHEETS_WRITE_SCOPE,))
        if not isinstance(token, str) or not token:
            raise PostingRegistryError("auth provider returned no access token")
        headers = {
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        # The token is supplied only as an HTTPS Authorization header.
        return self._transport.request_json(method, url, headers, body, self._timeout)


class PostingRegistryAdapter:
    """Prepare/reconcile posting rows under an injected shared batch lock."""

    def __init__(
        self,
        client: PostingRegistryClient,
        contract: RegistryContract,
        shared_lock: SharedBatchLock,
        *,
        owner_id: str,
        release_verifier: ReleaseVerifier | None = None,
        lock_timeout_seconds: float = 20.0,
    ) -> None:
        self._client = client
        self._contract = contract
        self._range = contract.validate()
        self._lock = shared_lock
        self._release_verifier = release_verifier
        if not isinstance(owner_id, str) or not owner_id.strip():
            raise ValueError("owner_id is required for shared ownership")
        if not 0 < lock_timeout_seconds <= 60:
            raise ValueError("lock_timeout_seconds must be between 0 and 60")
        self._owner_id = owner_id
        self._lock_timeout = lock_timeout_seconds
        self._header_index = {header: index for index, header in enumerate(contract.verified_headers)}
        self._field_index = {
            field: self._header_index[header]
            for field, header in contract.field_to_header.items()
        }

    @contextmanager
    def _owned(self, batch_key: str):
        with self._lock.acquire(batch_key, self._owner_id, self._lock_timeout) as lease:
            if lease.shared is not True:
                raise PostingRegistryError("a local-only lock cannot own the Posting Engine batch")
            if lease.resource_key != batch_key or lease.owner_id != self._owner_id:
                raise PostingRegistryError("shared lock ownership does not match the requested batch")
            lease.assert_owned()
            yield lease

    def _verify_release_authority(self, gate: ReleaseGate, batch: PreparedBatch) -> None:
        gate.validate(batch)
        verifier = self._release_verifier
        if verifier is None:
            raise PostingRegistryError("an Owner-authority release verifier is not configured")
        try:
            verified_authority = verifier.verify_release(gate, batch)
        except Exception as exc:
            raise PostingRegistryError(
                f"Owner release authorization could not be verified ({type(exc).__name__})"
            ) from None
        if verified_authority is not True:
            raise PostingRegistryError("Owner release authorization was not verified")

    def prepare_batch(
        self,
        assignments: Sequence[PostingAssignment],
        *,
        content_name_by_style: Mapping[str, str],
        staging_status: str,
        music_by_style: Mapping[str, str] | None = None,
    ) -> PreparedBatch:
        rows = self._prepare_rows(
            assignments,
            content_name_by_style=content_name_by_style,
            staging_status=staging_status,
            music_by_style=music_by_style,
        )
        first = rows[0]
        content_id, offer_id, target_date = first["content_id"], first["offer_id"], first["content_date"]
        batch_key = _batch_key(content_id, offer_id, target_date)
        with self._owned(batch_key) as lease:
            initial = self._read_snapshot(lease)
            existing, occupied_rows = self._index_batch(initial, rows, staging_status)
            missing = [row for row in rows if _row_identity(row) not in existing]
            inserted = 0
            if missing:
                start_row = max(2, occupied_rows + 1)
                end_row = start_row + len(missing) - 1
                if end_row > self._range.end_row:
                    raise PostingRegistryError("verified table_range has insufficient capacity")
                write_data = self._column_writes(missing, start_row, end_row)
                lease.assert_owned()
                self._client._write_mapped_columns(write_data)
                inserted = len(missing)

            lease.assert_owned()
            readback = self._read_snapshot(lease)
            try:
                verified, _ = self._index_batch(readback, rows, staging_status)
            except DuplicateConflict as exc:
                if inserted:
                    raise WriteOutcomeUncertain("post-write readback conflicts; reconcile before retry") from exc
                raise
            if len(verified) != 16:
                raise WriteOutcomeUncertain("readback did not verify all 16 target assignments")
            return PreparedBatch(
                batch_key=batch_key,
                content_id=content_id,
                offer_id=offer_id,
                target_date=target_date,
                staging_status=staging_status,
                rows=tuple(dict(row) for row in rows),
                inserted_count=inserted,
                reconciled_count=16 - inserted,
                verified_count=16,
            )

    def release_batch(self, batch: PreparedBatch, gate: ReleaseGate) -> BatchReceipt:
        """Set the approved activation token only after all independent gates pass."""

        self._validate_prepared_batch(batch)
        self._verify_release_authority(gate, batch)
        allowed_statuses = self._contract.enum_values.get("status", frozenset())
        if _ACTIVATION_STATUS not in allowed_statuses:
            raise SchemaMismatch("the verified consumer contract does not allow the activation token")
        status_index = self._field_index["status"]
        status_column = _column_label(self._range.start_column + status_index)
        with self._owned(batch.batch_key) as lease:
            snapshot = self._read_snapshot(lease)
            existing, _ = self._index_batch(snapshot, batch.rows, batch.staging_status)
            if len(existing) != 16:
                raise PostingRegistryError("all 16 complete staged records must exist before release")
            update_ranges = []
            current_values: dict[tuple[str, str, date, str, time, str], str] = {}
            for row in batch.rows:
                key = _row_identity(row)
                current_status = existing[key].get("status")
                if current_status == _ACTIVATION_STATUS:
                    current_values[key] = current_status
                    continue
                if current_status != batch.staging_status:
                    raise DuplicateConflict("record status is not the expected staged value")
                row_number = existing[key]["_sheet_row"]
                update_ranges.append(
                    {
                        "range": f"'{self._range.sheet_name}'!{status_column}{row_number}",
                        "majorDimension": "ROWS",
                        "values": [[_ACTIVATION_STATUS]],
                    }
                )
            if update_ranges:
                # Recheck after lock acquisition and immediately before the write;
                # a valid grant may expire while waiting for shared ownership.
                self._verify_release_authority(gate, batch)
                lease.assert_owned()
                self._client._write_mapped_columns(update_ranges)
            lease.assert_owned()
            final = self._read_snapshot(lease)
            verified, _ = self._index_batch(final, batch.rows, batch.staging_status)
            if len(verified) != 16 or any(row.get("status") != _ACTIVATION_STATUS for row in verified.values()):
                raise WriteOutcomeUncertain("activation readback did not verify all 16 records")
            return BatchReceipt(
                batch_key=batch.batch_key,
                inserted_count=batch.inserted_count,
                reconciled_count=batch.reconciled_count,
                verified_count=16,
                rows=tuple(dict(row) for row in batch.rows),
            )

    def _validate_prepared_batch(self, batch: PreparedBatch) -> None:
        if not isinstance(batch, PreparedBatch) or len(batch.rows) != 16:
            raise PostingRegistryError("a complete prepared 16-row batch is required")
        if batch.staging_status == _ACTIVATION_STATUS:
            raise PostingRegistryError("prepared batch contains the reserved activation status")
        if batch.batch_key != _batch_key(batch.content_id, batch.offer_id, batch.target_date):
            raise PostingRegistryError("prepared batch ownership identity is invalid")
        if any(
            row.get("content_id") != batch.content_id
            or row.get("offer_id") != batch.offer_id
            or row.get("content_date") != batch.target_date
            or row.get("status") != batch.staging_status
            for row in batch.rows
        ):
            raise PostingRegistryError("prepared batch rows do not match their immutable scope")
        identities = {_row_identity(row) for row in batch.rows}
        if len(identities) != 16:
            raise PostingRegistryError("prepared batch assignment identities are not unique")
        if {row.get("account_id") for row in batch.rows} != set(ACCOUNTS):
            raise PostingRegistryError("prepared batch does not cover all approved accounts")
        if {row.get("posting_time") for row in batch.rows} != set(POSTING_TIMES):
            raise PostingRegistryError("prepared batch does not cover all approved times")
        if {row.get("style_id") for row in batch.rows} != set(STYLES):
            raise PostingRegistryError("prepared batch does not cover all approved styles")
        for row in batch.rows:
            if STYLE_TIME_MAP.get(row.get("style_id")) != row.get("posting_time"):
                raise PostingRegistryError("prepared batch violates the approved style/time mapping")
            for field in self._contract.field_to_header:
                value = row.get(field)
                if field == "content_date":
                    valid = isinstance(value, date) and not isinstance(value, datetime)
                elif field == "posting_time":
                    valid = isinstance(value, time) and value.tzinfo is None
                else:
                    valid = isinstance(value, str) and bool(value.strip())
                if not valid:
                    raise PostingRegistryError(f"prepared batch has an incomplete {field} value")
        for account in ACCOUNTS:
            account_rows = [row for row in batch.rows if row["account_id"] == account]
            if len(account_rows) != 4 or {row["style_id"] for row in account_rows} != set(STYLES):
                raise PostingRegistryError(f"{account} must receive each approved style exactly once")
        for posting_time in POSTING_TIMES:
            time_rows = [row for row in batch.rows if row["posting_time"] == posting_time]
            if len(time_rows) != 4 or {row["account_id"] for row in time_rows} != set(ACCOUNTS):
                raise PostingRegistryError("each posting time must cover all four accounts")

    def _prepare_rows(
        self,
        assignments: Sequence[PostingAssignment],
        *,
        content_name_by_style: Mapping[str, str],
        staging_status: str,
        music_by_style: Mapping[str, str] | None,
    ) -> tuple[dict[str, Any], ...]:
        if not isinstance(assignments, Sequence) or len(assignments) != 16:
            raise PostingRegistryError("exactly 16 assignments are required")
        first = assignments[0]
        try:
            validate_assignments(
                assignments,
                expected_content_id=first.content_id,
                expected_offer_id=first.offer_id,
                expected_target_date=first.target_date,
            )
        except CalendarContractError as exc:
            raise PostingRegistryError(f"assignment contract rejected: {exc}") from None
        if len({row.offer_id for row in assignments}) != 1:
            raise PostingRegistryError("all rows must use the one admitted OFFER_ID")
        if any(row.caption != first.caption or row.cta != first.cta or row.hashtags != first.hashtags for row in assignments):
            raise PostingRegistryError("caption, CTA, and hashtags must match across the batch")
        if any(
            len({row.media_link for row in assignments if row.style_id == style}) != 1
            for style in STYLES
        ):
            raise PostingRegistryError("each style must reuse one verified media link across accounts")
        if len({row.media_link for row in assignments}) != 4:
            raise PostingRegistryError("the four styles must use four distinct accepted videos")
        if set(content_name_by_style) != set(STYLES) or any(
            not isinstance(name, str) or not name.strip() for name in content_name_by_style.values()
        ):
            raise PostingRegistryError("verified style-specific CONTENT_NAME values are required")
        if len(set(content_name_by_style.values())) != 4:
            raise PostingRegistryError("CONTENT_NAME values must distinguish the four styles")
        if staging_status == _ACTIVATION_STATUS:
            raise PostingRegistryError("the activation token is reserved for release_batch")
        if staging_status not in self._contract.enum_values["status"]:
            raise PostingRegistryError("staging_status is not in the verified consumer enum")
        if staging_status not in self._contract.verified_nontriggering_statuses:
            raise PostingRegistryError("staging_status is not verified as non-triggering")
        if "music" in self._contract.field_to_header:
            if set(music_by_style or {}) != set(STYLES) or any(
                not isinstance(value, str) or not value.strip() for value in (music_by_style or {}).values()
            ):
                raise PostingRegistryError("verified MUSIC values are required by the supplied schema")
        elif music_by_style is not None:
            raise PostingRegistryError("MUSIC values were supplied but no verified MUSIC field exists")

        rows = []
        for assignment in assignments:
            canonical: dict[str, Any] = {
                "content_id": assignment.content_id,
                "offer_id": assignment.offer_id,
                "content_date": assignment.target_date,
                "content_name": content_name_by_style[assignment.style_id],
                "media_link": assignment.media_link,
                "caption": assignment.caption,
                "cta": assignment.cta,
                "hashtags": assignment.hashtags,
                "account_id": assignment.account_id,
                "posting_time": assignment.posting_time,
                "status": staging_status,
                "style_id": assignment.style_id,
            }
            if "music" in self._contract.field_to_header:
                canonical["music"] = (music_by_style or {})[assignment.style_id]
            rows.append(canonical)
        return tuple(rows)

    def _read_snapshot(self, lease: SharedLockLease) -> tuple[tuple[Any, ...], ...]:
        lease.assert_owned()
        response = self._client.read_table(self._contract.table_range)
        values = response.get("values")
        if not isinstance(values, list) or not values:
            raise SchemaMismatch("table readback did not include its verified header row")
        rows: list[tuple[Any, ...]] = []
        for value_row in values[: self._range.capacity_rows]:
            if not isinstance(value_row, list) or len(value_row) > self._range.width:
                raise SchemaMismatch("table readback has an invalid row shape")
            rows.append(tuple(value_row) + (None,) * (self._range.width - len(value_row)))
        if tuple(rows[0]) != self._contract.verified_headers:
            raise SchemaMismatch("current headers changed from the caller-verified contract")
        if len(values) > self._range.capacity_rows:
            raise SchemaMismatch("table readback exceeded the exact verified range")
        return tuple(rows)

    def _index_batch(
        self,
        table: tuple[tuple[Any, ...], ...],
        expected_rows: Sequence[Mapping[str, Any]],
        staging_status: str,
        *,
        allow_staging: bool = True,
    ) -> tuple[dict[tuple[str, str, date, str, time, str], dict[str, Any]], int]:
        expected_by_key = {_row_identity(row): row for row in expected_rows}
        if len(expected_by_key) != len(expected_rows):
            raise PostingRegistryError("candidate assignment identities must be unique")
        expected_first = expected_rows[0]
        target_content = expected_first["content_id"]
        target_offer = expected_first["offer_id"]
        target_date = _decode(
            "content_date", expected_first["content_date"], self._contract.value_types["content_date"]
        )
        found: dict[tuple[str, str, date, str, time, str], dict[str, Any]] = {}
        occupied_row = 1
        for offset, raw_row in enumerate(table[1:], start=2):
            if any(value not in (None, "") for value in raw_row):
                occupied_row = offset
            raw_content = raw_row[self._field_index["content_id"]]
            raw_offer = raw_row[self._field_index["offer_id"]]
            content = _decode("content_id", raw_content, self._contract.value_types["content_id"])
            offer = _decode("offer_id", raw_offer, self._contract.value_types["offer_id"])
            if content != target_content or offer != target_offer:
                continue
            row_date = _decode(
                "content_date",
                raw_row[self._field_index["content_date"]],
                self._contract.value_types["content_date"],
            )
            if row_date is None:
                raise DuplicateConflict("existing target CONTENT_ID/OFFER_ID row has an invalid date")
            if row_date != target_date:
                continue
            candidate: dict[str, Any] = {}
            for field, index in self._field_index.items():
                candidate[field] = _decode(field, raw_row[index], self._contract.value_types[field])
            if any(candidate.get(field) is None for field in ("account_id", "posting_time", "style_id")):
                raise DuplicateConflict("existing target batch row has an incomplete assignment identity")
            key = _row_identity(candidate)
            if key not in expected_by_key:
                raise DuplicateConflict("existing target batch contains an unexpected assignment")
            if key in found:
                raise DuplicateConflict("duplicate account/date/time/content/offer/style identity exists")
            expected = expected_by_key[key]
            for field, expected_value in expected.items():
                actual = candidate.get(field)
                if field == "status":
                    allowed = {staging_status}
                    if _ACTIVATION_STATUS in self._contract.enum_values.get("status", frozenset()):
                        allowed.add(_ACTIVATION_STATUS)
                    if actual not in allowed:
                        raise DuplicateConflict("existing target row has an unsupported status")
                elif actual != _decode(field, expected_value, self._contract.value_types[field]):
                    raise DuplicateConflict(f"existing target row conflicts in {field}")
            candidate["_sheet_row"] = offset
            found[key] = candidate
        return found, occupied_row

    def _column_writes(
        self, rows: Sequence[Mapping[str, Any]], start_row: int, end_row: int
    ) -> list[dict[str, Any]]:
        data = []
        sheet = self._range.sheet_name.replace("'", "''")
        for field, header in self._contract.field_to_header.items():
            index = self._field_index[field]
            column = _column_label(self._range.start_column + index)
            values = [[_serialize(field, row[field], self._contract.value_types[field])] for row in rows]
            data.append(
                {
                    "range": f"'{sheet}'!{column}{start_row}:{column}{end_row}",
                    "majorDimension": "ROWS",
                    "values": values,
                }
            )
        return data
