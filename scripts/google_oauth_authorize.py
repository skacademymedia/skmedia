#!/usr/bin/env python3
"""One-time loopback OAuth helper for the A3 CCE Edit Room.

Reads a CCE-only Web OAuth client JSON binding, requests explicit scopes using
state + PKCE + offline access, and writes authorized-user JSON to a new 0600
file outside the repository. It never prints authorization codes or tokens.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import http.server
import json
import os
from pathlib import Path
import secrets
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from typing import Any


CLIENT_ENV = "EDIT_ROOM_GOOGLE_OAUTH_CLIENT_JSON"
AUTHORIZED_USER_ENV = "EDIT_ROOM_GOOGLE_AUTHORIZED_USER_JSON"
CALLBACK_URI = "http://localhost:8765/oauth2/callback"
CALLBACK_HOST = "127.0.0.1"
CALLBACK_PORT = 8765
CALLBACK_PATH = "/oauth2/callback"
AUTHORIZATION_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
TOKENINFO_ENDPOINT = "https://oauth2.googleapis.com/tokeninfo"

SCOPES = (
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/documents.readonly",
    "https://www.googleapis.com/auth/drive.readonly",
    "https://www.googleapis.com/auth/drive.file",
)


class OAuthSetupError(RuntimeError):
    """Safe helper failure; never carries a code, token, or secret value."""


def _client_credentials(raw: str) -> tuple[str, str, tuple[str, ...] | None]:
    if not isinstance(raw, str) or not raw or len(raw) > 64 * 1024:
        raise OAuthSetupError(f"{CLIENT_ENV} is missing or exceeds its size limit")
    try:
        payload = json.loads(raw)
    except (TypeError, json.JSONDecodeError):
        raise OAuthSetupError(f"{CLIENT_ENV} is not valid JSON") from None
    if not isinstance(payload, dict):
        raise OAuthSetupError(f"{CLIENT_ENV} must be a JSON object")

    client = payload.get("web")
    if not isinstance(client, dict):
        raise OAuthSetupError("Use a Web application OAuth client configuration")

    client_id = client.get("client_id")
    client_secret = client.get("client_secret")
    if not isinstance(client_id, str) or not client_id or not isinstance(client_secret, str) or not client_secret:
        raise OAuthSetupError("OAuth client configuration is incomplete")
    uri_list = client.get("redirect_uris")
    if uri_list is not None and not isinstance(uri_list, list):
        raise OAuthSetupError("OAuth redirect URI configuration is malformed")
    redirects = tuple(uri for uri in uri_list if isinstance(uri, str)) if uri_list else None
    if not redirects or CALLBACK_URI not in redirects:
        raise OAuthSetupError("The fixed loopback redirect URI is not registered for this OAuth client")
    if client.get("token_uri", TOKEN_ENDPOINT) != TOKEN_ENDPOINT:
        raise OAuthSetupError("OAuth client uses an unapproved token endpoint")
    return client_id, client_secret, redirects


def _authorization_url(client_id: str, state: str, verifier: str) -> str:
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode("ascii")).digest()).rstrip(b"=").decode("ascii")
    query = urllib.parse.urlencode({
        "client_id": client_id,
        "redirect_uri": CALLBACK_URI,
        "response_type": "code",
        "scope": " ".join(SCOPES),
        "access_type": "offline",
        "prompt": "consent",
        "include_granted_scopes": "false",
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    })
    return f"{AUTHORIZATION_ENDPOINT}?{query}"


class _CallbackServer(http.server.HTTPServer):
    def __init__(self, address: tuple[str, int], handler: type[http.server.BaseHTTPRequestHandler], state: str):
        super().__init__(address, handler)
        self.expected_state = state
        self.auth_code: str | None = None
        self.oauth_error = False


class _CallbackHandler(http.server.BaseHTTPRequestHandler):
    server: _CallbackServer

    def log_message(self, format: str, *args: Any) -> None:
        # BaseHTTPRequestHandler logs the full callback URL, which contains the
        # short-lived authorization code. Suppress access logs entirely.
        return

    def do_GET(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        values = urllib.parse.parse_qs(parsed.query, keep_blank_values=True)
        state = values.get("state", [""])[0]
        code = values.get("code", [""])[0]
        error = values.get("error", [""])[0]
        if parsed.path != CALLBACK_PATH or not secrets.compare_digest(state, self.server.expected_state):
            self._reply(400, "Authorization could not be verified. Close this tab and restart the helper.")
            return
        if error or not code:
            self.server.oauth_error = True
            self._reply(400, "Google authorization was not completed. Close this tab.")
            return
        self.server.auth_code = code
        self._reply(200, "Authorization received. Return to the helper terminal; this tab can be closed.")

    def _reply(self, status: int, message: str) -> None:
        body = ("<!doctype html><meta charset=utf-8><title>CCE OAuth</title><p>" + message + "</p>").encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def _exchange_code(code: str, verifier: str, client_id: str, client_secret: str) -> dict[str, Any]:
    form = urllib.parse.urlencode({
        "code": code,
        "code_verifier": verifier,
        "client_id": client_id,
        "client_secret": client_secret,
        "redirect_uri": CALLBACK_URI,
        "grant_type": "authorization_code",
    }).encode("ascii")
    request = urllib.request.Request(
        TOKEN_ENDPOINT,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(64 * 1024 + 1)
    except urllib.error.HTTPError as exc:
        raise OAuthSetupError(f"Google token exchange failed with HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise OAuthSetupError(f"Google token exchange transport failed ({type(exc).__name__})") from None
    if len(raw) > 64 * 1024:
        raise OAuthSetupError("Google token response exceeded the size limit")
    try:
        result = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise OAuthSetupError("Google returned an invalid token response") from None
    if not isinstance(result, dict):
        raise OAuthSetupError("Google returned an invalid token response")
    if not isinstance(result.get("refresh_token"), str) or not result["refresh_token"]:
        raise OAuthSetupError("No refresh token was issued; confirm consent and offline access, then retry")
    if not isinstance(result.get("access_token"), str) or not result["access_token"]:
        raise OAuthSetupError("Google did not issue an access token")
    granted = set(result.get("scope", " ".join(SCOPES)).split())
    if granted != set(SCOPES):
        raise OAuthSetupError("The consent response did not grant every required scope")
    return result


def _write_credentials(path_value: str, client_id: str, client_secret: str, refresh_token: str) -> Path:
    path = Path(path_value).expanduser()
    if not path.is_absolute() or path.exists() or path.is_symlink():
        raise OAuthSetupError("Output must be a new absolute path outside the repository")
    try:
        parent_path = path.parent.resolve(strict=True)
        path = parent_path / path.name
    except OSError as exc:
        raise OAuthSetupError(f"Private output directory unavailable ({type(exc).__name__})") from None
    repository = Path(__file__).resolve().parents[1]
    if path.is_relative_to(repository):
        raise OAuthSetupError("Credential output must not be written inside the repository")
    try:
        parent = path.parent.stat()
    except OSError as exc:
        raise OAuthSetupError(f"Private output directory unavailable ({type(exc).__name__})") from None
    if parent.st_uid != os.getuid() or parent.st_mode & 0o077:
        raise OAuthSetupError("Output directory must be owned by this user and mode 0700")
    payload = {
        "type": "authorized_user",
        "client_id": client_id,
        "client_secret": client_secret,
        "refresh_token": refresh_token,
        "token_uri": TOKEN_ENDPOINT,
        "scopes": list(SCOPES),
    }
    encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open(path, flags, 0o600)
        try:
            os.fchmod(descriptor, 0o600)
            with os.fdopen(descriptor, "wb", closefd=False) as output:
                output.write(encoded)
                output.flush()
                os.fsync(descriptor)
        finally:
            os.close(descriptor)
    except OSError as exc:
        raise OAuthSetupError(f"Secure credential file creation failed ({type(exc).__name__})") from None
    return path


def _verify_access_token(access_token: str, client_id: str) -> None:
    """Check Google's actual token audience and scopes without URL token leakage."""
    form = urllib.parse.urlencode({"access_token": access_token}).encode("ascii")
    request = urllib.request.Request(
        TOKENINFO_ENDPOINT,
        data=form,
        headers={"Content-Type": "application/x-www-form-urlencoded", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read(64 * 1024 + 1)
            if response.status != 200:
                raise OAuthSetupError("Google token verification failed")
    except urllib.error.HTTPError as exc:
        raise OAuthSetupError(f"Google token verification failed with HTTP {exc.code}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise OAuthSetupError(f"Google token verification transport failed ({type(exc).__name__})") from None
    if len(raw) > 64 * 1024:
        raise OAuthSetupError("Google token verification response exceeded the size limit")
    try:
        info = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise OAuthSetupError("Google token verification returned invalid JSON") from None
    if not isinstance(info, dict):
        raise OAuthSetupError("Google token verification returned an invalid response")
    audience = info.get("issued_to") or info.get("aud")
    if not isinstance(audience, str) or not secrets.compare_digest(audience, client_id):
        raise OAuthSetupError("Google token audience does not match the CCE OAuth client")
    actual_scopes = info.get("scope")
    if not isinstance(actual_scopes, str) or set(actual_scopes.split()) != set(SCOPES):
        raise OAuthSetupError("Google did not grant the exact required CCE scopes")


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, help="new credential file path inside a private mode-0700 directory")
    parser.add_argument("--confirm-redirect-registered", action="store_true",
                        help="confirm the exact fixed callback is registered in the Google OAuth client")
    return parser.parse_args()


def main() -> int:
    args = _arguments()
    if not args.confirm_redirect_registered:
        raise OAuthSetupError("Register and verify the exact loopback redirect URI before consent")
    raw = os.environ.get(CLIENT_ENV, "")
    client_id, client_secret, _ = _client_credentials(raw)
    state = secrets.token_urlsafe(32)
    verifier = secrets.token_urlsafe(48)
    authorization_url = _authorization_url(client_id, state, verifier)
    try:
        server = _CallbackServer((CALLBACK_HOST, CALLBACK_PORT), _CallbackHandler, state)
    except OSError as exc:
        raise OAuthSetupError(f"Loopback callback listener unavailable ({type(exc).__name__})") from None

    server.timeout = 1.0
    deadline = time.monotonic() + 600
    try:
        if not webbrowser.open(authorization_url, new=1, autoraise=True):
            print("Open this authorization URL in a browser on the same machine as the helper:")
            print(authorization_url)
        while server.auth_code is None and not server.oauth_error and time.monotonic() < deadline:
            server.handle_request()
    finally:
        server.server_close()
    if server.oauth_error:
        raise OAuthSetupError("Google authorization was declined or failed")
    if server.auth_code is None:
        raise OAuthSetupError("Google authorization timed out")

    token_response = _exchange_code(server.auth_code, verifier, client_id, client_secret)
    _verify_access_token(token_response["access_token"], client_id)
    result = _write_credentials(args.output, client_id, client_secret, token_response["refresh_token"])
    print(f"Authorized-user credential created with mode 0600 at {result}.")
    print(f"Store the file contents securely as {AUTHORIZED_USER_ENV}; never send them in chat.")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except OAuthSetupError as exc:
        raise SystemExit(str(exc)) from None
