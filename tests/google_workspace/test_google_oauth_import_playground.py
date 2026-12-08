import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from scripts import google_oauth_authorize as oauth  # noqa: E402
from scripts import google_oauth_import_playground as importer  # noqa: E402


class Response:
    def __init__(self, payload):
        self.status = 200
        self._payload = payload

    def __enter__(self): return self
    def __exit__(self, *_args): return False
    def read(self, _limit=-1): return json.dumps(self._payload).encode()


def client_config():
    return json.dumps({"web": {
        "client_id": "cce-client.apps.googleusercontent.com",
        "client_secret": "synthetic-client-secret",
        "token_uri": oauth.TOKEN_ENDPOINT,
        "redirect_uris": ["https://developers.google.com/oauthplayground"],
    }})


def token_response():
    return json.dumps({
        "access_token": "synthetic-playground-access",
        "refresh_token": "synthetic-playground-refresh",
        "expires_in": 3600,
        "token_type": "Bearer",
        "scope": " ".join(oauth.SCOPES),
    })


class GoogleOAuthPlaygroundImportTests(unittest.TestCase):
    def test_import_verifies_audience_scopes_and_refresh_then_writes_private_json(self):
        tokeninfo = {"issued_to": "cce-client.apps.googleusercontent.com", "scope": " ".join(oauth.SCOPES)}
        responses = [
            Response(tokeninfo),
            Response({"access_token": "synthetic-refreshed-access", "expires_in": 3600,
                      "token_type": "Bearer"}),
            Response(tokeninfo),
        ]
        requests = []

        def fake_urlopen(request, timeout):
            requests.append(request)
            self.assertEqual(request.full_url, importer.TOKENINFO_ENDPOINT if len(requests) in (1, 3)
                             else oauth.TOKEN_ENDPOINT)
            self.assertLessEqual(timeout, 30)
            return responses.pop(0)

        with tempfile.TemporaryDirectory() as directory:
            os.chmod(directory, 0o700)
            output = str(Path(directory) / "authorized-user.json")
            with patch.object(importer.urllib.request, "urlopen", side_effect=fake_urlopen):
                result = importer.convert(token_response(), client_config(), output)
            payload = json.loads(Path(result).read_text())
            self.assertEqual(payload["type"], "authorized_user")
            self.assertEqual(payload["client_id"], "cce-client.apps.googleusercontent.com")
            self.assertEqual(payload["refresh_token"], "synthetic-playground-refresh")
            self.assertEqual(payload["scopes"], list(oauth.SCOPES))
            self.assertEqual(stat.S_IMODE(Path(result).stat().st_mode), 0o600)
            self.assertEqual(len(requests), 3)
            self.assertNotIn("synthetic-playground-access", requests[0].full_url)
            self.assertNotIn("synthetic-refreshed-access", requests[2].full_url)

    def test_import_rejects_mismatched_client_or_scopes(self):
        wrong_audience = Response({"issued_to": "other-client", "scope": " ".join(oauth.SCOPES)})
        with patch.object(importer.urllib.request, "urlopen", return_value=wrong_audience):
            with self.assertRaisesRegex(importer.ImportErrorSafe, "audience does not match"):
                importer.convert(token_response(), client_config(), "/tmp/not-written.json")

        missing_scope = Response({"issued_to": "cce-client.apps.googleusercontent.com",
                                  "scope": "https://www.googleapis.com/auth/spreadsheets"})
        with patch.object(importer.urllib.request, "urlopen", return_value=missing_scope):
            with self.assertRaisesRegex(importer.ImportErrorSafe, "differ from the exact approved"):
                importer.convert(token_response(), client_config(), "/tmp/not-written.json")


if __name__ == "__main__":
    unittest.main()
