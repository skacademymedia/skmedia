import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.google_workspace import (  # noqa: E402
    DOCS_SCOPE,
    DRIVE_SCOPE,
    DRIVE_FILE_SCOPE,
    DRIVE_READONLY_SCOPE,
    GOOGLE_AUTHORIZED_USER_ENV,
    GOOGLE_OAUTH_CLIENT_ENV,
    GoogleAuthorizedUserAuth,
    GoogleWorkspaceError,
    SHEETS_SCOPE,
    SHEETS_WRITE_SCOPE,
)


def authorized_user_info():
    return {
        "type": "authorized_user",
        "client_id": "test-client.apps.googleusercontent.com",
        "client_secret": "test-only-client-secret",
        "refresh_token": "test-only-refresh-token",
        "token_uri": "https://oauth2.googleapis.com/token",
        "scopes": [SHEETS_WRITE_SCOPE, DOCS_SCOPE, DRIVE_READONLY_SCOPE, DRIVE_FILE_SCOPE],
    }


def oauth_client_config(info=None):
    info = info or authorized_user_info()
    return {
        "web": {
            "client_id": info["client_id"],
            "client_secret": info["client_secret"],
            "token_uri": "https://oauth2.googleapis.com/token",
        }
    }


def auth_environment(info=None, client=None):
    info = info or authorized_user_info()
    return {
        GOOGLE_AUTHORIZED_USER_ENV: json.dumps(info),
        GOOGLE_OAUTH_CLIENT_ENV: json.dumps(client or oauth_client_config(info)),
    }


def make_auth(info=None, client=None, token_info_verifier=None):
    info = info or authorized_user_info()
    if token_info_verifier is None:
        token_info_verifier = lambda _token: {
            "issued_to": info["client_id"],
            "scope": " ".join(info["scopes"]),
        }
    return GoogleAuthorizedUserAuth(
        auth_environment(info, client), token_info_verifier=token_info_verifier,
    )


def fake_google_auth_modules(*, rotated_refresh_token=None, granted_scopes=None):
    google = types.ModuleType("google")
    google.__path__ = []
    auth = types.ModuleType("google.auth")
    auth.__path__ = []
    transport = types.ModuleType("google.auth.transport")
    transport.__path__ = []
    requests = types.ModuleType("google.auth.transport.requests")
    requests.Request = type("Request", (), {})
    oauth2 = types.ModuleType("google.oauth2")
    oauth2.__path__ = []
    credentials_module = types.ModuleType("google.oauth2.credentials")

    class Credentials:
        def __init__(self, info):
            self.refresh_token = info["refresh_token"]
            self.valid = False
            self.token = None

        @classmethod
        def from_authorized_user_info(cls, info):
            return cls(info)

        def refresh(self, request):
            self.token = "synthetic-access-token"
            self.valid = True
            self.granted_scopes = granted_scopes
            if rotated_refresh_token is not None:
                self.refresh_token = rotated_refresh_token

    credentials_module.Credentials = Credentials
    google.auth = auth
    auth.transport = transport
    transport.requests = requests
    oauth2.credentials = credentials_module
    return {
        "google": google,
        "google.auth": auth,
        "google.auth.transport": transport,
        "google.auth.transport.requests": requests,
        "google.oauth2": oauth2,
        "google.oauth2.credentials": credentials_module,
    }


class AuthorizedUserAuthTests(unittest.TestCase):
    def test_news_engine_bindings_are_not_used_as_cce_credentials(self):
        auth = GoogleAuthorizedUserAuth({"A3_NE_CODEX_SHEETS_OAUTH_JSON": json.dumps({"web": {}})})
        with self.assertRaisesRegex(GoogleWorkspaceError, GOOGLE_AUTHORIZED_USER_ENV):
            auth.access_token((SHEETS_SCOPE,))

    def test_web_client_json_is_not_accepted_as_authorized_user_credentials(self):
        auth = GoogleAuthorizedUserAuth({
            GOOGLE_AUTHORIZED_USER_ENV: json.dumps({"web": {"client_id": "x"}}),
            GOOGLE_OAUTH_CLIENT_ENV: json.dumps(oauth_client_config()),
        })
        with self.assertRaisesRegex(GoogleWorkspaceError, "authorized-user JSON"):
            auth.access_token((SHEETS_SCOPE,))

    def test_playground_token_response_is_not_accepted_as_authorized_user_json(self):
        token_response = {
            "access_token": "short-lived-token",
            "expires_in": 3600,
            "refresh_token": "refresh-token",
            "scope": SHEETS_WRITE_SCOPE,
            "token_type": "Bearer",
        }
        auth = GoogleAuthorizedUserAuth({
            GOOGLE_AUTHORIZED_USER_ENV: json.dumps(token_response),
            GOOGLE_OAUTH_CLIENT_ENV: json.dumps(oauth_client_config()),
        })
        with self.assertRaisesRegex(GoogleWorkspaceError, "authorized-user JSON"):
            auth.access_token((SHEETS_SCOPE,))

    def test_authorized_user_must_match_configured_web_client(self):
        info = authorized_user_info()
        config = oauth_client_config(info)
        config["web"]["client_id"] = "different-client.apps.googleusercontent.com"
        auth = make_auth(info, config)
        with self.assertRaisesRegex(GoogleWorkspaceError, "does not match"):
            auth.access_token((SHEETS_SCOPE,))

    def test_authorized_user_client_secret_must_match_configured_web_client(self):
        info = authorized_user_info()
        config = oauth_client_config(info)
        config["web"]["client_secret"] = "different-secret"
        auth = make_auth(info, config)
        with self.assertRaisesRegex(GoogleWorkspaceError, "does not match"):
            auth.access_token((SHEETS_SCOPE,))

    def test_unapproved_apps_script_scopes_are_rejected(self):
        info = authorized_user_info()
        info["scopes"].append("https://www.googleapis.com/auth/script.projects")
        auth = make_auth(info)
        with self.assertRaisesRegex(GoogleWorkspaceError, "not approved for CCE"):
            auth.access_token((SHEETS_SCOPE,))

    def test_actual_scopes_returned_during_refresh_must_cover_request(self):
        auth = make_auth()
        with patch.dict(sys.modules, fake_google_auth_modules(granted_scopes=[SHEETS_SCOPE])):
            with self.assertRaisesRegex(GoogleWorkspaceError, "token response does not grant"):
                auth.access_token((DOCS_SCOPE,))

    def test_tokeninfo_fallback_verifies_actual_audience_and_scopes(self):
        info = authorized_user_info()
        verified = {"issued_to": info["client_id"], "scope": " ".join(info["scopes"])}
        auth = make_auth(info, token_info_verifier=lambda _token: verified)
        with patch.dict(sys.modules, fake_google_auth_modules()):
            self.assertEqual(auth.access_token((DOCS_SCOPE,)), "synthetic-access-token")

        wrong_audience = make_auth(
            info, token_info_verifier=lambda _token: {"issued_to": "other-client", "scope": " ".join(info["scopes"])},
        )
        with patch.dict(sys.modules, fake_google_auth_modules()):
            with self.assertRaisesRegex(GoogleWorkspaceError, "does not match the configured OAuth client"):
                wrong_audience.access_token((DOCS_SCOPE,))

        missing_scope = make_auth(
            info, token_info_verifier=lambda _token: {"issued_to": info["client_id"], "scope": SHEETS_SCOPE},
        )
        with patch.dict(sys.modules, fake_google_auth_modules()):
            with self.assertRaisesRegex(GoogleWorkspaceError, "does not grant all requested scopes"):
                missing_scope.access_token((DOCS_SCOPE,))

    def test_authorized_user_refreshes_access_token_for_granted_scopes(self):
        info = authorized_user_info()
        auth = make_auth(info)
        with patch.dict(sys.modules, fake_google_auth_modules()):
            self.assertEqual(auth.access_token((SHEETS_SCOPE,)), "synthetic-access-token")
            self.assertEqual(auth.access_token((DRIVE_SCOPE,)), "synthetic-access-token")
            self.assertEqual(auth.access_token((DOCS_SCOPE,)), "synthetic-access-token")
            self.assertEqual(auth.access_token((DRIVE_READONLY_SCOPE,)), "synthetic-access-token")

    def test_missing_drive_file_scope_is_rejected_before_refresh(self):
        info = authorized_user_info()
        info["scopes"].remove(DRIVE_FILE_SCOPE)
        auth = make_auth(info)
        with self.assertRaisesRegex(GoogleWorkspaceError, "does not include"):
            auth.access_token((DRIVE_FILE_SCOPE,))

    def test_rotated_refresh_token_fails_closed_for_secure_vault_update(self):
        info = authorized_user_info()
        auth = make_auth(info)
        with patch.dict(sys.modules, fake_google_auth_modules(rotated_refresh_token="new-token")):
            with self.assertRaisesRegex(GoogleWorkspaceError, "update its secure CCE binding"):
                auth.access_token((SHEETS_SCOPE,))

    def test_broad_spreadsheets_grant_covers_read_only_scope(self):
        info = authorized_user_info()
        info["scopes"] = [SHEETS_WRITE_SCOPE, DOCS_SCOPE, DRIVE_READONLY_SCOPE, DRIVE_FILE_SCOPE]
        auth = make_auth(info)
        with patch.dict(sys.modules, fake_google_auth_modules()):
            self.assertEqual(auth.access_token((SHEETS_SCOPE,)), "synthetic-access-token")


if __name__ == "__main__":
    unittest.main()
