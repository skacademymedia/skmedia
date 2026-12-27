#!/usr/bin/env python3
"""Run the packaged Skill 03 CLI with secure Cloud credential bindings.

All positional and option arguments are forwarded unchanged to the packaged
`deliver` CLI. Sheets and Drive credentials are loaded from protected runtime
environment variables in memory. Drive export reads linked Docs as plain text,
using the already granted Drive read scope.
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SKILL03 = ROOT / ".agents/skills/a3-content-registry-delivery/scripts"
sys.path.insert(0, str(SKILL03))

import google_adapter as package_adapter  # noqa: E402


class EnvironmentGoogleAPI(package_adapter.GoogleAPI):
    """Repository overlay for separate in-memory Google OAuth bindings."""

    def __init__(self, writable=False):
        super().__init__(writable=writable)
        self.environment_credentials = {}

    def _token_for_host(self, host):
        binding = {
            "sheets.googleapis.com": "GOOGLE_SHEETS_OAUTH",
            "www.googleapis.com": "GOOGLE_DRIVE_OAUTH",
            "upload.googleapis.com": "GOOGLE_DRIVE_OAUTH",
        }.get(host)
        if not binding or binding not in os.environ:
            return super()._token()
        if binding not in self.environment_credentials:
            try:
                info = json.loads(os.environ[binding])
                if info.get("type") != "authorized_user":
                    raise ValueError("unsupported credential type")
                from google.oauth2.credentials import Credentials
                self.environment_credentials[binding] = Credentials.from_authorized_user_info(
                    info, scopes=info.get("scopes") or None)
            except Exception:
                raise package_adapter.GoogleError("Google credential binding") from None
        credential = self.environment_credentials[binding]
        try:
            if not credential.valid:
                from google.auth.transport.requests import Request
                credential.refresh(Request())
            if not credential.token:
                raise ValueError()
            return credential.token
        except Exception:
            raise package_adapter.GoogleError("Google authentication") from None

    def request(self, method, url, body=None, headers=None, operation="Google request",
                stream_hash=False, raw_response=False):
        parsed = urllib.parse.urlsplit(url)
        if (parsed.scheme != "https" or parsed.hostname not in package_adapter.HOSTS
                or parsed.port not in (None, 443) or parsed.username or parsed.password or parsed.fragment):
            raise ValueError("URL outside the Google API allowlist")
        if method != "GET" and not self.writable:
            raise ValueError("Google adapter is read-only")
        request_headers = {"Authorization": "Bearer " + self._token_for_host(parsed.hostname)}
        if headers:
            request_headers.update(headers)
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
            request_headers["Content-Type"] = "application/json; charset=utf-8"
        request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
        for attempt in range(4 if method == "GET" else 1):
            try:
                with self.opener.open(request, timeout=120) as response:
                    if stream_hash:
                        digest, size = hashlib.sha256(), 0
                        for block in iter(lambda: response.read(1024 * 1024), b""):
                            digest.update(block)
                            size += len(block)
                        return {"sha256": digest.hexdigest(), "size": size}
                    raw = response.read(32 * 1024 * 1024 + 1)
                    if len(raw) > 32 * 1024 * 1024:
                        raise package_adapter.GoogleError(operation)
                    value = raw if raw_response else (json.loads(raw) if raw else {})
                    return value, dict(response.headers.items(), __http_status__=response.status)
            except urllib.error.HTTPError as exc:
                if method == "PUT" and exc.code == 308:
                    return {}, dict(exc.headers.items(), __http_status__=308)
                if method == "GET" and exc.code in (429, 500, 502, 503, 504) and attempt < 3:
                    try:
                        delay = min(30, max(1, int(exc.headers.get("Retry-After", 2 ** attempt))))
                    except (TypeError, ValueError):
                        delay = 2 ** attempt
                    time.sleep(delay)
                    continue
                raise package_adapter.GoogleError(operation, exc.code) from None
            except (urllib.error.URLError, TimeoutError, OSError, ValueError):
                if method == "GET" and attempt < 3:
                    time.sleep(2 ** attempt)
                    continue
                raise package_adapter.GoogleError(operation) from None

    def document(self, doc_id):
        doc_id = package_adapter.resource_id(doc_id)
        metadata, _ = self.request(
            "GET", f"https://www.googleapis.com/drive/v3/files/{doc_id}"
            + package_adapter.query({"fields": "id,mimeType,version,trashed"}),
            operation="SEO document metadata read")
        if (metadata.get("id") != doc_id or
                metadata.get("mimeType") != "application/vnd.google-apps.document" or
                metadata.get("trashed") is True):
            raise ValueError("Linked source is not an available Google document")
        body, _ = self.request(
            "GET", f"https://www.googleapis.com/drive/v3/files/{doc_id}/export"
            + package_adapter.query({"mimeType": "text/plain"}),
            operation="SEO document content read", raw_response=True)
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            raise package_adapter.GoogleError("SEO document content read") from None
        version = metadata.get("version")
        if version is None:
            raise ValueError("Linked Google document has no version metadata")
        return text, str(version)


def main():
    # Patch only the class binding before importing the package CLI. Skill files
    # remain byte-for-byte intact and every package CLI flag remains authoritative.
    package_adapter.GoogleAPI = EnvironmentGoogleAPI
    import deliver
    return deliver.main()


if __name__ == "__main__":
    raise SystemExit(main())
