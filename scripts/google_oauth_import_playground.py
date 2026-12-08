#!/usr/bin/env python3
"""Safely convert a Google OAuth Playground token response to CCE user JSON.

The access token is sent only to Google's OAuth tokeninfo endpoint over HTTPS.
Actual audience and granted scopes are checked before and after refresh. Tokens
and client secrets are never printed; the output is a new mode-0600 file.
"""
from __future__ import annotations

import argparse
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

try:  # Running as `python -m scripts.google_oauth_import_playground`
    from . import google_oauth_authorize as oauth
except ImportError:  # Running as `python scripts/google_oauth_import_playground.py`
    import google_oauth_authorize as oauth


CLIENT_ENV = "EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON"
TOKEN_RESPONSE_ENV = "EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON"
TOKENINFO_ENDPOINT = "https://oauth2.googleapis.com/tokeninfo"


class ImportErrorSafe(RuntimeError):
    """Safe failure that never contains a credential value."""


def _client_credentials(raw: str) -> tuple[str, str]:
    if not isinstance(raw, str) or not raw or len(raw) > 64 * 1024:
        raise ImportErrorSafe(f"{CLIENT_ENV} is missing or exceeds its size limit")
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise ImportErrorSafe(f"{CLIENT_ENV} is not valid JSON") from None
    client = payload.get("web") if isinstance(payload, dict) else None
    if not isinstance(client, dict):
        raise ImportErrorSafe(f"{CLIENT_ENV} must be a Web application OAuth client JSON")
    client_id = client.get("client_id")
    client_secret = client.get("client_secret")
    if (not isinstance(client_id, str) or not client_id or
            not isinstance(client_secret, str) or not client_secret or
            client.get("token_uri", oauth.TOKEN_ENDPOINT) != oauth.TOKEN_ENDPOINT):
        raise ImportErrorSafe(f"{CLIENT_ENV} is incomplete or has an unapproved token endpoint")
    return client_id, client_secret


def _post_json(url: str, fields: dict[str, str]) -> dict[str, Any]:
    body = urllib.parse.urlencode(fields).encode("ascii")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(64 * 1024 + 1)
            if response.status != 200:
                raise ImportErrorSafe("Google OAuth verification failed")
    except urllib.error.HTTPError as exc:
        raise ImportErrorSafe(f"Google OAuth request failed with HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ImportErrorSafe(f"Google OAuth transport failed ({type(exc).__name__})") from None
    if len(raw) > 64 * 1024:
        raise ImportErrorSafe("Google OAuth response exceeded its size limit")
    try:
        result = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ImportErrorSafe("Google OAuth returned invalid JSON") from None
    if not isinstance(result, dict):
        raise ImportErrorSafe("Google OAuth returned an invalid response")
    return result


def _verify_token(access_token: str, client_id: str) -> None:
    info = _post_json(TOKENINFO_ENDPOINT, {"access_token": access_token})
    audience = info.get("issued_to") or info.get("aud")
    if not isinstance(audience, str) or audience != client_id:
        raise ImportErrorSafe("Google token audience does not match the configured CCE client")
    raw_scope = info.get("scope")
    if not isinstance(raw_scope, str) or not raw_scope:
        raise ImportErrorSafe("Google did not report granted scopes for this token")
    if set(raw_scope.split()) != set(oauth.SCOPES):
        raise ImportErrorSafe("Google-granted scopes differ from the exact approved CCE scope set")


def convert(token_response_raw: str, client_raw: str, output_path: str) -> str:
    client_id, client_secret = _client_credentials(client_raw)
    if not isinstance(token_response_raw, str) or not token_response_raw or len(token_response_raw) > 64 * 1024:
        raise ImportErrorSafe(f"{TOKEN_RESPONSE_ENV} is missing or exceeds its size limit")
    try:
        payload = json.loads(token_response_raw)
    except (TypeError, json.JSONDecodeError):
        raise ImportErrorSafe(f"{TOKEN_RESPONSE_ENV} is not valid JSON") from None
    if not isinstance(payload, dict):
        raise ImportErrorSafe(f"{TOKEN_RESPONSE_ENV} must be a Google OAuth token response")
    access_token = payload.get("access_token")
    refresh_token = payload.get("refresh_token")
    if not isinstance(access_token, str) or not access_token:
        raise ImportErrorSafe("Google token response has no access token")
    if not isinstance(refresh_token, str) or not refresh_token:
        raise ImportErrorSafe("Google token response has no refresh token")

    # Verify the current grant through Google's tokeninfo endpoint; the response
    # JSON's scope field alone is not treated as proof of actual authorization.
    _verify_token(access_token, client_id)
    refreshed = _post_json(oauth.TOKEN_ENDPOINT, {
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "grant_type": "refresh_token",
    })
    refreshed_access = refreshed.get("access_token")
    if not isinstance(refreshed_access, str) or not refreshed_access:
        raise ImportErrorSafe("Google did not renew an access token from the refresh credential")
    _verify_token(refreshed_access, client_id)
    rotated_refresh = refreshed.get("refresh_token")
    if rotated_refresh is not None:
        if not isinstance(rotated_refresh, str) or not rotated_refresh:
            raise ImportErrorSafe("Google returned an invalid rotated refresh credential")
        refresh_token = rotated_refresh

    result = oauth._write_credentials(output_path, client_id, client_secret, refresh_token)
    return str(result)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True,
                        help="new authorized-user JSON path in a private mode-0700 directory")
    args = parser.parse_args()
    result = convert(
        os.environ.get(TOKEN_RESPONSE_ENV, ""),
        os.environ.get(CLIENT_ENV, ""),
        args.output,
    )
    print(f"Authorized-user credential created with mode 0600 at {result}.")
    print(f"Store the file contents securely as {TOKEN_RESPONSE_ENV}; never send them in chat.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except ImportErrorSafe as exc:
        raise SystemExit(str(exc)) from None
