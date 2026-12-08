"""Exact, caller-verified bindings for the CCE source media registry.

This module deliberately contains no guessed Google column names. A live
provider must supply the exact header row, semantic-to-header map, sheet
identity, source revision, and approval reference before parsing any rows.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from types import MappingProxyType
from typing import Any, Mapping, Sequence
import re

from .calendar import STYLES


REQUIRED_MEDIA_FIELDS = frozenset({
    "content_id",
    "style_id",
    "slot_position",
    "occupied",
    "source_file_id",
    "source_revision",
    "approval_reference",
})


class CceMediaSchemaError(ValueError):
    """A live CCE media schema or slot map does not match its verified contract."""


_REGISTRY_VERIFICATION_SEAL = object()
_A1_RANGE = re.compile(r"'(?P<sheet>(?:[^']|'')+)'!(?P<start_col>[A-Z]+)(?P<start_row>[1-9][0-9]*):(?P<end_col>[A-Z]+)(?P<end_row>[1-9][0-9]*)\Z")


@dataclass(frozen=True)
class VerifiedMediaAsset:
    """Media row minted only after a current read-only registry/header check."""

    content_id: str
    style_id: str
    slot_position: int
    drive_file_id: str
    approval_reference: str
    source_revision: str
    schema_digest: str
    source_row_sha256: str
    verification_reference: str
    registry_range: str
    expected_sha256: str | None = None
    _seal: object = field(default=None, repr=False, compare=False)

    def is_registry_verified(self) -> bool:
        return self._seal is _REGISTRY_VERIFICATION_SEAL


@dataclass(frozen=True)
class VerifiedContentSlotMap:
    content_id: str
    schema_digest: str
    registry_range: str
    verification_reference: str
    rows: tuple[Mapping[str, Any], ...]
    _seal: object = field(default=None, repr=False, compare=False)

    def is_registry_verified(self) -> bool:
        return self._seal is _REGISTRY_VERIFICATION_SEAL

    def asset_for(self, style_id: str, slot_position: int,
                  *, expected_sha256: str | None = None) -> VerifiedMediaAsset:
        if not self.is_registry_verified():
            raise CceMediaSchemaError("slot map was not produced by a verified registry read")
        for row in self.rows:
            if (row["style_id"], row["slot_position"]) == (style_id, slot_position):
                if not row["occupied"]:
                    raise CceMediaSchemaError("intentional blank slots cannot be downloaded")
                canonical = json.dumps(dict(row), ensure_ascii=False, sort_keys=True,
                                       separators=(",", ":")).encode("utf-8")
                return VerifiedMediaAsset(
                    content_id=self.content_id,
                    style_id=style_id,
                    slot_position=slot_position,
                    drive_file_id=row["source_file_id"],
                    approval_reference=row["approval_reference"],
                    source_revision=row["source_revision"],
                    schema_digest=self.schema_digest,
                    source_row_sha256=hashlib.sha256(canonical).hexdigest(),
                    verification_reference=self.verification_reference,
                    registry_range=self.registry_range,
                    expected_sha256=expected_sha256,
                    _seal=_REGISTRY_VERIFICATION_SEAL,
                )
        raise CceMediaSchemaError("slot position is absent from the verified content map")


class CceMediaRegistryReader:
    """Read and bind a single content's live 32-position slot map."""

    def __init__(self, workspace: Any, schema: "CceMediaSchema", data_range: str) -> None:
        schema.validate()
        _validate_data_range(data_range, schema)
        self._workspace = workspace
        self._schema = schema
        self._data_range = data_range

    def load_content_slot_map(self, content_id: str) -> VerifiedContentSlotMap:
        metadata = self._workspace.spreadsheet_metadata(self._schema.spreadsheet_id)
        if metadata.get("spreadsheetId") != self._schema.spreadsheet_id:
            raise CceMediaSchemaError("Google Sheets returned a different spreadsheet identity")
        sheets = metadata.get("sheets")
        if not isinstance(sheets, list) or not any(
            isinstance(sheet, Mapping)
            and isinstance(sheet.get("properties"), Mapping)
            and sheet["properties"].get("title") == self._schema.sheet_title
            for sheet in sheets
        ):
            raise CceMediaSchemaError("the owner-confirmed media tab is absent from the live spreadsheet")
        header_response = self._workspace.sheet_values(
            self._schema.spreadsheet_id, self._schema.header_range
        )
        header_rows = header_response.get("values")
        if (not isinstance(header_rows, list) or len(header_rows) != 1
                or tuple(header_rows[0]) != self._schema.headers):
            raise CceMediaSchemaError("the live media header row differs from the verified schema")
        data_response = self._workspace.sheet_values(self._schema.spreadsheet_id, self._data_range)
        raw_rows = data_response.get("values")
        if not isinstance(raw_rows, list) or len(raw_rows) != 32:
            raise CceMediaSchemaError("the current content range must contain exactly 32 media positions")
        parsed_rows = []
        for raw in raw_rows:
            if not isinstance(raw, list) or len(raw) > len(self._schema.headers):
                raise CceMediaSchemaError("live media row has an invalid width")
            parsed_rows.append(self._schema.parse_row(raw + [""] * (len(self._schema.headers) - len(raw))))
        normalized = validate_content_slot_map(parsed_rows, content_id=content_id)
        return VerifiedContentSlotMap(
            content_id=content_id,
            schema_digest=self._schema.digest,
            registry_range=self._data_range,
            verification_reference=self._schema.verification_reference,
            rows=tuple(MappingProxyType(dict(row)) for row in normalized),
            _seal=_REGISTRY_VERIFICATION_SEAL,
        )


def _validate_data_range(value: str, schema: "CceMediaSchema") -> None:
    if not isinstance(value, str) or len(value) > 512:
        raise CceMediaSchemaError("data_range must be an explicit bounded A1 range")
    parsed = _A1_RANGE.fullmatch(value)
    if parsed is None or parsed.group("sheet").replace("''", "'") != schema.sheet_title:
        raise CceMediaSchemaError("data_range must name the exact verified media tab")
    start_row, end_row = int(parsed.group("start_row")), int(parsed.group("end_row"))
    if start_row < 2 or end_row - start_row + 1 != 32:
        raise CceMediaSchemaError("data_range must contain 32 data rows below the header")
    if _column_number(parsed.group("start_col")) != 1:
        raise CceMediaSchemaError("data_range must begin at column A")
    if _column_number(parsed.group("end_col")) != len(schema.headers):
        raise CceMediaSchemaError("data_range width must match the verified header row")
    header = _A1_RANGE.fullmatch(schema.header_range)
    if (header is None or header.group("sheet").replace("''", "'") != schema.sheet_title
            or int(header.group("start_row")) != 1 or int(header.group("end_row")) != 1
            or _column_number(header.group("start_col")) != 1
            or _column_number(header.group("end_col")) != len(schema.headers)):
        raise CceMediaSchemaError("header_range must be the exact A1 header row for the verified tab")


def _column_number(label: str) -> int:
    number = 0
    for char in label:
        number = number * 26 + ord(char) - ord("A") + 1
    return number


@dataclass(frozen=True)
class CceMediaSchema:
    spreadsheet_id: str
    sheet_title: str
    header_range: str
    headers: tuple[str, ...]
    field_to_header: Mapping[str, str]
    observed_at: str
    verification_reference: str

    def __post_init__(self) -> None:
        try:
            object.__setattr__(self, "headers", tuple(self.headers))
        except TypeError:
            pass
        if isinstance(self.field_to_header, Mapping):
            object.__setattr__(
                self, "field_to_header", MappingProxyType(dict(self.field_to_header))
            )

    def validate(self) -> None:
        for label, value in (
            ("spreadsheet_id", self.spreadsheet_id),
            ("sheet_title", self.sheet_title),
            ("header_range", self.header_range),
            ("verification_reference", self.verification_reference),
        ):
            if not isinstance(value, str) or not value.strip():
                raise CceMediaSchemaError(f"{label} must be explicitly supplied")
        if not isinstance(self.headers, tuple) or not self.headers:
            raise CceMediaSchemaError("the exact verified header row is required")
        if any(not isinstance(header, str) or not header.strip() for header in self.headers):
            raise CceMediaSchemaError("verified headers must be non-empty strings")
        if len(set(self.headers)) != len(self.headers):
            raise CceMediaSchemaError("duplicate live headers are ambiguous")
        if not isinstance(self.field_to_header, Mapping):
            raise CceMediaSchemaError("an explicit semantic-to-header map is required")
        if set(self.field_to_header) != REQUIRED_MEDIA_FIELDS:
            raise CceMediaSchemaError("the map must contain exactly the required media fields")
        mapped = tuple(self.field_to_header.values())
        if any(not isinstance(header, str) or not header for header in mapped):
            raise CceMediaSchemaError("mapped headers must be exact non-empty strings")
        if len(set(mapped)) != len(mapped):
            raise CceMediaSchemaError("two media fields cannot map to the same header")
        if set(mapped) - set(self.headers):
            raise CceMediaSchemaError("the semantic map references a header absent from the live row")
        try:
            observed = datetime.fromisoformat(self.observed_at.replace("Z", "+00:00"))
        except (AttributeError, TypeError, ValueError):
            raise CceMediaSchemaError("observed_at must be an ISO-8601 timestamp") from None
        if observed.tzinfo is None or observed.utcoffset() != timezone.utc.utcoffset(observed):
            raise CceMediaSchemaError("observed_at must include a UTC offset")

    @property
    def digest(self) -> str:
        self.validate()
        canonical = {
            "spreadsheet_id": self.spreadsheet_id,
            "sheet_title": self.sheet_title,
            "header_range": self.header_range,
            "headers": list(self.headers),
            "field_to_header": dict(sorted(self.field_to_header.items())),
            "observed_at": self.observed_at,
            "verification_reference": self.verification_reference,
        }
        encoded = json.dumps(canonical, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(encoded).hexdigest()

    def parse_row(self, values: Sequence[Any]) -> dict[str, Any]:
        self.validate()
        if not isinstance(values, Sequence) or isinstance(values, (str, bytes)):
            raise CceMediaSchemaError("a registry row must be a sequence of cell values")
        if len(values) != len(self.headers):
            raise CceMediaSchemaError("row width differs from the verified header row")
        header_index = {header: index for index, header in enumerate(self.headers)}
        return {
            field: values[header_index[header]]
            for field, header in self.field_to_header.items()
        }


def validate_content_slot_map(
    rows: Sequence[Mapping[str, Any]], *, content_id: str
) -> tuple[dict[str, Any], ...]:
    """Validate 4 x 8 source positions with exactly 6 occupied per style.

    Rows must already have been parsed through a ``CceMediaSchema`` built from
    live, caller-verified headers. Empty cells never imply an intentional blank:
    the explicit ``occupied`` field must say FALSE.
    """
    if not isinstance(content_id, str) or not content_id.strip():
        raise CceMediaSchemaError("content_id must be explicit")
    if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
        raise CceMediaSchemaError("slot rows must be a sequence")
    if len(rows) != len(STYLES) * 8:
        raise CceMediaSchemaError("a content slot map must contain exactly 32 positions")

    normalized: list[dict[str, Any]] = []
    seen: set[tuple[str, int]] = set()
    source_ids: set[str] = set()
    by_style: dict[str, list[dict[str, Any]]] = {style: [] for style in STYLES}
    for row in rows:
        if not isinstance(row, Mapping) or set(row) != REQUIRED_MEDIA_FIELDS:
            raise CceMediaSchemaError("each parsed row must contain the exact required fields")
        if row["content_id"] != content_id:
            raise CceMediaSchemaError("slot map contains a different content_id")
        style = row["style_id"]
        if style not in STYLES:
            raise CceMediaSchemaError("slot map contains an unapproved style_id")
        position = _position(row["slot_position"])
        key = (style, position)
        if key in seen:
            raise CceMediaSchemaError("slot map contains a duplicate physical position")
        seen.add(key)
        occupied = _occupied(row["occupied"])
        source_file_id = row["source_file_id"]
        if occupied:
            if not isinstance(source_file_id, str) or not source_file_id.strip():
                raise CceMediaSchemaError("an occupied position must name an approved source file")
            if source_file_id in source_ids:
                raise CceMediaSchemaError("occupied positions must use 24 unique source files")
            source_ids.add(source_file_id)
            for field in ("source_revision", "approval_reference"):
                if not isinstance(row[field], str) or not row[field].strip():
                    raise CceMediaSchemaError(f"occupied position is missing {field}")
        elif source_file_id not in (None, ""):
            raise CceMediaSchemaError("an intentional blank position must not contain a source file")
        record = dict(row)
        record["slot_position"] = position
        record["occupied"] = occupied
        normalized.append(record)
        by_style[style].append(record)

    if len(seen) != len(STYLES) * 8:
        raise CceMediaSchemaError("slot map must bind each style's eight positions")
    for style, style_rows in by_style.items():
        positions = {row["slot_position"] for row in style_rows}
        if positions != set(range(1, 9)):
            raise CceMediaSchemaError(f"{style} must map each physical position from 1 through 8")
        if sum(row["occupied"] for row in style_rows) != 6:
            raise CceMediaSchemaError(f"{style} must have six occupied positions and two blanks")
    if len(source_ids) != 24:
        raise CceMediaSchemaError("occupied positions must use 24 unique source files")
    return tuple(normalized)


def _position(value: Any) -> int:
    if isinstance(value, bool):
        raise CceMediaSchemaError("slot_position must be an integer from 1 through 8")
    if isinstance(value, int):
        result = value
    elif isinstance(value, str) and value.isascii() and value.isdigit():
        result = int(value)
    else:
        raise CceMediaSchemaError("slot_position must be an integer from 1 through 8")
    if result not in range(1, 9):
        raise CceMediaSchemaError("slot_position must be an integer from 1 through 8")
    return result


def _occupied(value: Any) -> bool:
    if isinstance(value, bool):
        return value
    if value == "TRUE":
        return True
    if value == "FALSE":
        return False
    raise CceMediaSchemaError("occupied must be a verified boolean or exact TRUE/FALSE value")
