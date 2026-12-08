import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import google_oauth_authorize as oauth  # noqa: E402


class OAuthAuthorizationHelperTests(unittest.TestCase):
    def test_web_client_must_register_the_exact_loopback_callback(self):
        config = {"web": {
            "client_id": "sample.apps.googleusercontent.com",
            "client_secret": "test-only-client-secret",
            "redirect_uris": [oauth.CALLBACK_URI],
            "token_uri": oauth.TOKEN_ENDPOINT,
        }}
        self.assertEqual(
            oauth._client_credentials(json.dumps(config)),
            ("sample.apps.googleusercontent.com", "test-only-client-secret", (oauth.CALLBACK_URI,)),
        )
        config["web"]["redirect_uris"] = ["http://localhost:8765/"]
        with self.assertRaisesRegex(oauth.OAuthSetupError, "redirect URI"):
            oauth._client_credentials(json.dumps(config))

    def test_authorization_url_uses_state_pkce_offline_and_only_required_scopes(self):
        url = oauth._authorization_url("test-client", "test-state", "test-verifier")
        query = parse_qs(urlsplit(url).query)
        self.assertEqual(query["redirect_uri"], [oauth.CALLBACK_URI])
        self.assertEqual(query["response_type"], ["code"])
        self.assertEqual(query["state"], ["test-state"])
        self.assertEqual(query["code_challenge_method"], ["S256"])
        self.assertEqual(query["access_type"], ["offline"])
        self.assertEqual(query["prompt"], ["consent"])
        self.assertEqual(query["scope"][0].split(), list(oauth.SCOPES))
        self.assertNotIn("client_secret", query)

    def test_credential_file_is_new_private_authorized_user_json(self):
        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory, 0o700)
            output = Path(directory) / "authorized-user.json"
            result = oauth._write_credentials(
                str(output), "sample-client", "test-client-secret", "test-refresh-token"
            )
            self.assertEqual(result, output)
            self.assertEqual(stat.S_IMODE(output.stat().st_mode), 0o600)
            data = json.loads(output.read_text())
            self.assertEqual(data["type"], "authorized_user")
            self.assertEqual(data["client_id"], "sample-client")
            self.assertEqual(data["client_secret"], "test-client-secret")
            self.assertEqual(data["refresh_token"], "test-refresh-token")
            self.assertEqual(data["token_uri"], oauth.TOKEN_ENDPOINT)
            self.assertEqual(data["scopes"], list(oauth.SCOPES))
            with self.assertRaisesRegex(oauth.OAuthSetupError, "new absolute path"):
                oauth._write_credentials(str(output), "another", "secret", "refresh")

    def test_credential_output_rejects_repository_paths_and_non_private_directories(self):
        repository_output = Path(oauth.__file__).resolve().parents[1] / "should-not-exist.json"
        with self.assertRaisesRegex(oauth.OAuthSetupError, "inside the repository"):
            oauth._write_credentials(str(repository_output), "client", "secret", "refresh")
        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory, 0o755)
            with self.assertRaisesRegex(oauth.OAuthSetupError, "mode 0700"):
                oauth._write_credentials(
                    str(Path(directory) / "authorized-user.json"), "client", "secret", "refresh"
                )


if __name__ == "__main__":
    unittest.main()
