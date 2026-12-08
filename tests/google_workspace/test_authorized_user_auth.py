import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.google_workspace import (  # noqa: E402
    DRIVE_SCOPE,
    DRIVE_FILE_SCOPE,
    GOOGLE_AUTHORIZED_USER_ENV,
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
        "scopes": [SHEETS_WRITE_SCOPE, DRIVE_SCOPE, DRIVE_FILE_SCOPE],
    }


def fake_google_auth_modules(*, rotated_refresh_token=None):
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
        auth = GoogleAuthorizedUserAuth({GOOGLE_AUTHORIZED_USER_ENV: json.dumps({"web": {"client_id": "x"}})})
        with self.assertRaisesRegex(GoogleWorkspaceError, "authorized-user JSON"):
            auth.access_token((SHEETS_SCOPE,))

    def test_authorized_user_refreshes_access_token_for_granted_scopes(self):
        info = authorized_user_info()
        auth = GoogleAuthorizedUserAuth({GOOGLE_AUTHORIZED_USER_ENV: json.dumps(info)})
        with patch.dict(sys.modules, fake_google_auth_modules()):
            self.assertEqual(auth.access_token((SHEETS_SCOPE,)), "synthetic-access-token")
            self.assertEqual(auth.access_token((DRIVE_SCOPE,)), "synthetic-access-token")

    def test_missing_drive_file_scope_is_rejected_before_refresh(self):
        info = authorized_user_info()
        info["scopes"].remove(DRIVE_FILE_SCOPE)
        auth = GoogleAuthorizedUserAuth({GOOGLE_AUTHORIZED_USER_ENV: json.dumps(info)})
        with self.assertRaisesRegex(GoogleWorkspaceError, "does not include"):
            auth.access_token((DRIVE_FILE_SCOPE,))

    def test_rotated_refresh_token_fails_closed_for_secure_vault_update(self):
        auth = GoogleAuthorizedUserAuth({GOOGLE_AUTHORIZED_USER_ENV: json.dumps(authorized_user_info())})
        with patch.dict(sys.modules, fake_google_auth_modules(rotated_refresh_token="new-token")):
            with self.assertRaisesRegex(GoogleWorkspaceError, "update its secure CCE binding"):
                auth.access_token((SHEETS_SCOPE,))

    def test_broad_spreadsheets_grant_covers_read_only_scope(self):
        info = authorized_user_info()
        info["scopes"] = [SHEETS_WRITE_SCOPE, DRIVE_SCOPE, DRIVE_FILE_SCOPE]
        auth = GoogleAuthorizedUserAuth({GOOGLE_AUTHORIZED_USER_ENV: json.dumps(info)})
        with patch.dict(sys.modules, fake_google_auth_modules()):
            self.assertEqual(auth.access_token((SHEETS_SCOPE,)), "synthetic-access-token")


if __name__ == "__main__":
    unittest.main()
