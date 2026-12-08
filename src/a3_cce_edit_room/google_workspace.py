"""Narrow, read-only Google Sheets, Docs and Drive discovery boundary.

This module intentionally supports GET requests only. It does not implement
registry mutation, sharing changes, or Google authentication itself. Callers
inject a token provider and (for tests) a transport; production auth must be
qualified separately against the actual authorized identity.
"""
from __future__ import annotations

import json
import hashlib
import hmac
import os
import urllib.error
import urllib.parse
import urllib.request
import unicodedata
from typing import Any, Callable, Mapping, Protocol


SHEETS_SCOPE = "https://www.googleapis.com/auth/spreadsheets.readonly"
DOCS_SCOPE = "https://www.googleapis.com/auth/documents.readonly"
DRIVE_SCOPE = "https://www.googleapis.com/auth/drive.metadata.readonly"
DRIVE_READONLY_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"
SHEETS_WRITE_SCOPE = "https://www.googleapis.com/auth/spreadsheets"
GOOGLE_AUTHORIZED_USER_ENV = "EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON"
GOOGLE_OAUTH_CLIENT_ENV = "EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON"
_AUTHORIZED_USER_ENV_ALIASES = ("EDIT_ROOM_GOOGLE_DRIVE_AUTHORIZED_USER_JSON",)
_OAUTH_CLIENT_ENV_ALIASES = ("EDIT_ROOM_GOOGLE_SHEETS_OAUTH_CLIENT_JSON",)
_TOKEN_URI = "https://oauth2.googleapis.com/token"
_TOKEN_INFO_URI = "https://oauth2.googleapis.com/tokeninfo"
_CCE_ALLOWED_SCOPES = frozenset({
    SHEETS_WRITE_SCOPE, SHEETS_SCOPE, DOCS_SCOPE, DRIVE_READONLY_SCOPE,
    DRIVE_SCOPE, DRIVE_FILE_SCOPE,
})
_ALLOWED_HOSTS = frozenset({"sheets.googleapis.com", "docs.googleapis.com", "www.googleapis.com"})
_MAX_RESPONSE_BYTES = 1_048_576


class GoogleWorkspaceError(RuntimeError):
    """Safe, non-secret-bearing error from this read-only adapter."""


class AuthProvider(Protocol):
    def access_token(self, scopes: tuple[str, ...]) -> str:
        """Return an access token without logging or exposing it to callers."""


class GoogleApplicationDefaultAuth:
    """Resolve injected Google ADC lazily and refresh only for requested scopes.

    Credentials remain in the environment-provided ADC source; this class never
    serializes or prints them. Callers must still qualify the actual identity,
    scopes, proxy and resource permissions before using a live adapter.
    """

    def __init__(self) -> None:
        self._credentials: Any | None = None
        self._scopes: tuple[str, ...] | None = None

    def access_token(self, scopes: tuple[str, ...]) -> str:
        if not scopes or any(not isinstance(scope, str) or not scope.startswith("https://")
                             for scope in scopes):
            raise GoogleWorkspaceError("Google OAuth scopes must be explicit HTTPS scope URIs")
        try:
            import google.auth
            from google.auth.transport.requests import Request

            if self._credentials is None or self._scopes != scopes:
                self._credentials, _ = google.auth.default(scopes=list(scopes))
                self._scopes = scopes
            if not self._credentials.valid:
                self._credentials.refresh(Request())
            token = self._credentials.token
        except Exception as exc:
            raise GoogleWorkspaceError(
                f"Google authentication unavailable ({type(exc).__name__})"
            ) from None
        if not isinstance(token, str) or not token:
            raise GoogleWorkspaceError("Google authentication returned no access token")
        return token


class GoogleAuthorizedUserAuth:
    """Refresh a CCE-only authorized-user credential from a secure runtime binding.

    The credential value is parsed in memory, never written to disk, and never
    included in errors. News Engine's A3_NE_* bindings are deliberately not read.
    Short-lived access tokens are cached only in process memory.
    """

    def __init__(self, environment: Mapping[str, str] | None = None, *,
                 token_info_verifier: Callable[[str], Mapping[str, Any]] | None = None) -> None:
        self._environment = environment if environment is not None else os.environ
        self._credentials: Any | None = None
        self._token_info_verifier = token_info_verifier or _google_token_info
        self._verified_token_fingerprint: bytes | None = None
        self._verified_token_client_id: str | None = None
        self._verified_granted_scopes: set[str] | None = None

    def access_token(self, scopes: tuple[str, ...]) -> str:
        requested = tuple(scopes)
        if not requested or any(not isinstance(scope, str) or not scope.startswith("https://www.googleapis.com/auth/")
                                for scope in requested):
            raise GoogleWorkspaceError("Google OAuth scopes must be explicit HTTPS scope URIs")
        raw = _first_configured(self._environment, GOOGLE_AUTHORIZED_USER_ENV,
                                _AUTHORIZED_USER_ENV_ALIASES)
        if not isinstance(raw, str) or not raw or len(raw) > 64 * 1024:
            raise GoogleWorkspaceError(f"Required CCE credential binding {GOOGLE_AUTHORIZED_USER_ENV} is unavailable")
        try:
            info = json.loads(raw)
        except (TypeError, json.JSONDecodeError):
            raise GoogleWorkspaceError(f"CCE credential binding {GOOGLE_AUTHORIZED_USER_ENV} is invalid JSON") from None
        if not isinstance(info, dict) or info.get("type") != "authorized_user":
            raise GoogleWorkspaceError(f"CCE credential binding {GOOGLE_AUTHORIZED_USER_ENV} must be authorized-user JSON")
        if (not isinstance(info.get("client_id"), str) or not info["client_id"] or
                not isinstance(info.get("client_secret"), str) or not info["client_secret"] or
                not isinstance(info.get("refresh_token"), str) or not info["refresh_token"] or
                info.get("token_uri") != _TOKEN_URI):
            raise GoogleWorkspaceError(f"CCE credential binding {GOOGLE_AUTHORIZED_USER_ENV} is incomplete")
        client_raw = _first_configured(self._environment, GOOGLE_OAUTH_CLIENT_ENV,
                                       _OAUTH_CLIENT_ENV_ALIASES)
        client_id, client_secret = _validated_client_credentials(client_raw)
        if (not hmac.compare_digest(info["client_id"], client_id) or
                not hmac.compare_digest(info["client_secret"], client_secret)):
            raise GoogleWorkspaceError("CCE authorized-user credential does not match the configured OAuth client")
        granted = info.get("scopes")
        if not isinstance(granted, list) or any(not isinstance(scope, str) for scope in granted):
            raise GoogleWorkspaceError(f"CCE credential binding {GOOGLE_AUTHORIZED_USER_ENV} has no valid scope list")
        if set(granted) - _CCE_ALLOWED_SCOPES:
            raise GoogleWorkspaceError("Google credential includes scopes not approved for CCE")
        if not _authorized_scopes_cover(set(granted), set(requested)):
            raise GoogleWorkspaceError("Google credential does not include all requested scopes")

        refresh_token = info["refresh_token"]
        try:
            from google.auth.transport.requests import Request
            from google.oauth2.credentials import Credentials

            if self._credentials is None:
                self._credentials = Credentials.from_authorized_user_info(info)
            credentials = self._credentials
            if not credentials.refresh_token:
                raise GoogleWorkspaceError("Google credential has no refresh token")
            if not credentials.valid:
                credentials.refresh(Request())
            if credentials.refresh_token != refresh_token:
                raise GoogleWorkspaceError("Google rotated the refresh token; update its secure CCE binding")
            token = credentials.token
            actual_granted = getattr(credentials, "granted_scopes", None)
            if actual_granted is not None:
                if isinstance(actual_granted, str):
                    actual_granted = set(actual_granted.split())
                elif isinstance(actual_granted, (list, tuple, set, frozenset)):
                    actual_granted = set(actual_granted)
                else:
                    raise GoogleWorkspaceError("Google token response has an invalid granted-scope format")
            else:
                fingerprint = hashlib.sha256(token.encode("utf-8")).digest() if isinstance(token, str) else None
                if fingerprint is None:
                    raise GoogleWorkspaceError("Google authentication returned no access token")
                if (fingerprint != self._verified_token_fingerprint
                        or client_id != self._verified_token_client_id):
                    token_info = self._token_info_verifier(token)
                    issued_to = token_info.get("issued_to") or token_info.get("aud")
                    raw_scope = token_info.get("scope")
                    if (not isinstance(issued_to, str) or
                            not hmac.compare_digest(issued_to, client_id)):
                        raise GoogleWorkspaceError("Google access token does not match the configured OAuth client")
                    if not isinstance(raw_scope, str) or not raw_scope:
                        raise GoogleWorkspaceError("Google token verification returned no granted scopes")
                    actual_granted = set(raw_scope.split())
                    self._verified_token_fingerprint = fingerprint
                    self._verified_token_client_id = client_id
                    self._verified_granted_scopes = actual_granted
                else:
                    actual_granted = self._verified_granted_scopes
            if actual_granted is None:
                raise GoogleWorkspaceError("Google token verification returned no granted scopes")
            if actual_granted - _CCE_ALLOWED_SCOPES:
                raise GoogleWorkspaceError("Google token includes scopes not approved for CCE")
            if not _authorized_scopes_cover(actual_granted, set(requested)):
                raise GoogleWorkspaceError("Google token response does not grant all requested scopes")
        except GoogleWorkspaceError:
            raise
        except Exception as exc:
            raise GoogleWorkspaceError(f"Google authentication unavailable ({type(exc).__name__})") from None
        if not isinstance(token, str) or not token:
            raise GoogleWorkspaceError("Google authentication returned no access token")
        return token


def _first_configured(environment: Mapping[str, str], primary: str,
                      aliases: tuple[str, ...]) -> str | None:
    """Use the current CCE binding name before any legacy compatibility alias."""
    for name in (primary, *aliases):
        value = environment.get(name)
        if value is not None:
            return value
    return None


def _validated_client_credentials(raw: str | None) -> tuple[str, str]:
    if not isinstance(raw, str) or not raw or len(raw) > 64 * 1024:
        raise GoogleWorkspaceError(f"Required CCE OAuth client binding {GOOGLE_OAUTH_CLIENT_ENV} is unavailable")
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise GoogleWorkspaceError(f"CCE OAuth client binding {GOOGLE_OAUTH_CLIENT_ENV} is invalid JSON") from None
    client = payload.get("web") if isinstance(payload, dict) else None
    if not isinstance(client, dict):
        raise GoogleWorkspaceError(f"CCE OAuth client binding {GOOGLE_OAUTH_CLIENT_ENV} must be a Web client JSON")
    client_id = client.get("client_id")
    client_secret = client.get("client_secret")
    if (not isinstance(client_id, str) or not client_id or
            not isinstance(client_secret, str) or not client_secret or
            client.get("token_uri", _TOKEN_URI) != _TOKEN_URI):
        raise GoogleWorkspaceError(f"CCE OAuth client binding {GOOGLE_OAUTH_CLIENT_ENV} is incomplete")
    return client_id, client_secret


def _google_token_info(access_token: str) -> Mapping[str, Any]:
    """Verify actual Google-granted scopes/audience without putting the token in a URL."""
    if not isinstance(access_token, str) or not access_token:
        raise GoogleWorkspaceError("Google token verification requires an access token")
    body = urllib.parse.urlencode({"access_token": access_token}).encode("ascii")
    request = urllib.request.Request(
        _TOKEN_INFO_URI,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            raw = response.read(64 * 1024 + 1)
            if response.status != 200:
                raise GoogleWorkspaceError("Google token verification failed")
    except urllib.error.HTTPError as exc:
        raise GoogleWorkspaceError(f"Google token verification failed with HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise GoogleWorkspaceError(f"Google token verification transport failed ({type(exc).__name__})") from None
    if len(raw) > 64 * 1024:
        raise GoogleWorkspaceError("Google token verification response exceeded its size limit")
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise GoogleWorkspaceError("Google token verification returned invalid JSON") from None
    if not isinstance(payload, dict):
        raise GoogleWorkspaceError("Google token verification returned an invalid response")
    return payload




class JsonTransport(Protocol):
    def get_json(self, url: str, headers: Mapping[str, str], timeout: float) -> Mapping[str, Any]:
        """Perform one HTTPS GET and return a JSON object."""


class UrllibJsonTransport:
    """Small TLS-verifying GET transport with host and response-size limits."""

    def get_json(self, url: str, headers: Mapping[str, str], timeout: float) -> Mapping[str, Any]:
        parsed = urllib.parse.urlsplit(url)
        if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS or parsed.port not in (None, 443):
            raise GoogleWorkspaceError("Google API URL is outside the fixed HTTPS host allowlist")
        if parsed.username or parsed.password or parsed.fragment:
            raise GoogleWorkspaceError("Malformed Google API URL")

        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req: Any, fp: Any, code: int, msg: str, hdrs: Any, newurl: str) -> None:
                return None

        opener = urllib.request.build_opener(NoRedirect())
        request = urllib.request.Request(url, headers=dict(headers), method="GET")
        try:
            with opener.open(request, timeout=timeout) as response:
                body = response.read(_MAX_RESPONSE_BYTES + 1)
                if len(body) > _MAX_RESPONSE_BYTES:
                    raise GoogleWorkspaceError("Google API response exceeded the configured size limit")
        except urllib.error.HTTPError as exc:
            # Do not include provider response bodies or request headers in errors.
            raise GoogleWorkspaceError(f"Google API returned HTTP {exc.code}") from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            raise GoogleWorkspaceError(f"Google API transport failed ({type(exc).__name__})") from None

        try:
            value = json.loads(body)
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise GoogleWorkspaceError("Google API returned invalid JSON") from None
        if not isinstance(value, dict):
            raise GoogleWorkspaceError("Google API returned a non-object JSON response")
        return value


class ReadOnlyGoogleWorkspace:
    """Reads spreadsheet metadata/ranges, Google Docs text and Drive metadata."""

    def __init__(
        self,
        auth: AuthProvider,
        transport: JsonTransport | None = None,
        *,
        timeout: float = 20.0,
    ) -> None:
        if timeout <= 0 or timeout > 60:
            raise ValueError("timeout must be between 0 and 60 seconds")
        self._auth = auth
        self._transport = transport or UrllibJsonTransport()
        self._timeout = timeout

    def spreadsheet_metadata(self, spreadsheet_id: str) -> Mapping[str, Any]:
        """Return current spreadsheet and tab metadata; does not guess headers."""
        encoded_id = _path_id(spreadsheet_id)
        fields = "spreadsheetId,properties(title),sheets(properties(sheetId,title,index,gridProperties(rowCount,columnCount)))"
        query = urllib.parse.urlencode({"fields": fields})
        return self._get(
            f"https://sheets.googleapis.com/v4/spreadsheets/{encoded_id}?{query}",
            (SHEETS_SCOPE,),
        )

    def sheet_values(self, spreadsheet_id: str, a1_range: str) -> Mapping[str, Any]:
        """Return the exact values response for a caller-specified A1 range."""
        if not isinstance(a1_range, str) or not a1_range.strip() or len(a1_range) > 512:
            raise ValueError("a1_range must be a non-empty range of at most 512 characters")
        encoded_id = _path_id(spreadsheet_id)
        encoded_range = urllib.parse.quote(a1_range, safe="")
        query = urllib.parse.urlencode({"majorDimension": "ROWS", "valueRenderOption": "FORMATTED_VALUE"})
        return self._get(
            f"https://sheets.googleapis.com/v4/spreadsheets/{encoded_id}/values/{encoded_range}?{query}",
            (SHEETS_SCOPE,),
        )

    def drive_file_metadata(self, file_id: str) -> Mapping[str, Any]:
        """Read metadata for an existing Drive file; no download/sharing action."""
        encoded_id = _path_id(file_id)
        query = urllib.parse.urlencode(
            {"fields": "id,name,mimeType,size,md5Checksum,webViewLink,webContentLink,capabilities(canDownload)"}
        )
        return self._get(
            f"https://www.googleapis.com/drive/v3/files/{encoded_id}?{query}",
            (DRIVE_SCOPE,),
        )

    def google_doc(self, document_id: str) -> Mapping[str, Any]:
        """Fetch one Google Doc by an explicitly supplied ID using read-only scope."""
        encoded_id = _path_id(document_id)
        return self._get(
            f"https://docs.googleapis.com/v1/documents/{encoded_id}",
            (DOCS_SCOPE,),
        )

    def google_doc_text(self, document_id: str) -> str:
        """Return text runs in document order; no caption or SEO text is inferred."""
        payload = self.google_doc(document_id)
        returned_id = payload.get("documentId")
        if returned_id != document_id:
            raise GoogleWorkspaceError("Google Docs returned a different document identity")
        return _extract_text_runs(payload.get("body", {}))

    def _get(self, url: str, scopes: tuple[str, ...]) -> Mapping[str, Any]:
        token = self._auth.access_token(scopes)
        if not isinstance(token, str) or not token:
            raise GoogleWorkspaceError("Auth provider returned no access token")
        # Token stays in the Authorization header and is never included in errors/results.
        return self._transport.get_json(
            url,
            {"Authorization": f"Bearer {token}", "Accept": "application/json"},
            self._timeout,
        )


def _path_id(value: str) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 256:
        raise ValueError("Google resource ID must be a non-empty string of at most 256 characters")
    if "/" in value or "\\" in value:
        raise ValueError("Google resource ID must not contain path separators")
    if value in (".", ".."):
        raise ValueError("Google resource ID must not be a traversal segment")
    if any(unicodedata.category(char) == "Cc" for char in value):
        raise ValueError("Google resource ID must not contain control characters")
    return urllib.parse.quote(value, safe="")


def _extract_text_runs(value: Any) -> str:
    parts: list[str] = []

    def visit(item: Any) -> None:
        if isinstance(item, Mapping):
            text_run = item.get("textRun")
            if isinstance(text_run, Mapping) and isinstance(text_run.get("content"), str):
                parts.append(text_run["content"])
                return
            for child in item.values():
                visit(child)
        elif isinstance(item, (list, tuple)):
            for child in item:
                visit(child)

    visit(value)
    return "".join(parts)


def _authorized_scopes_cover(granted: set[str], requested: set[str]) -> bool:
    """Recognize only known scope widening; otherwise require exact grants."""
    implications = {
        SHEETS_WRITE_SCOPE: {SHEETS_SCOPE},
        DRIVE_READONLY_SCOPE: {DRIVE_SCOPE},
    }
    covered = set(granted)
    for grant in granted:
        covered.update(implications.get(grant, set()))
    return requested <= covered
