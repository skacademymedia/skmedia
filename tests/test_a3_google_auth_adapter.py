"""Secure environment credential and Google Docs export adapter tests."""
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from a3_delivery_cli import EnvironmentGoogleAPI  # noqa: E402


class FakeCredential:
    def __init__(self, token):
        self.valid = False
        self.token = None
        self.result_token = token
        self.refreshes = 0

    def refresh(self, _request):
        self.refreshes += 1
        self.valid = True
        self.token = self.result_token


class GoogleAuthAdapterTests(unittest.TestCase):
    def test_sheets_and_drive_use_separate_in_memory_authorized_user_bindings(self):
        sheets = FakeCredential("synthetic-sheets-token")
        drive = FakeCredential("synthetic-drive-token")
        env = {
            "GOOGLE_SHEETS_OAUTH": '{"type":"authorized_user","scopes":[]}',
            "GOOGLE_DRIVE_OAUTH": '{"type":"authorized_user","scopes":[]}',
        }
        with patch.dict(os.environ, env, clear=False), patch(
            "google.oauth2.credentials.Credentials.from_authorized_user_info",
            side_effect=[sheets, drive],
        ) as load:
            api = EnvironmentGoogleAPI()
            self.assertEqual(api._token_for_host("sheets.googleapis.com"), "synthetic-sheets-token")
            self.assertEqual(api._token_for_host("www.googleapis.com"), "synthetic-drive-token")
        self.assertEqual(load.call_count, 2)
        self.assertEqual(sheets.refreshes, 1)
        self.assertEqual(drive.refreshes, 1)

    def test_docs_export_uses_drive_read_scope_and_returns_version(self):
        api = EnvironmentGoogleAPI()
        api.request = Mock(side_effect=[
            ({"id": "synthetic_document_01", "mimeType": "application/vnd.google-apps.document",
              "version": "42", "trashed": False}, {}),
            ("#NeckPain\nNECK\n".encode(), {}),
        ])
        text, revision = api.document("synthetic_document_01")
        self.assertEqual(text, "#NeckPain\nNECK\n")
        self.assertEqual(revision, "42")
        urls = [call.args[1] for call in api.request.call_args_list]
        self.assertTrue(all("www.googleapis.com/drive/v3/files/" in url for url in urls))
        self.assertTrue(urls[-1].endswith("mimeType=text%2Fplain"))

    def test_non_document_is_rejected_before_export(self):
        api = EnvironmentGoogleAPI()
        api.request = Mock(return_value=({"id": "synthetic_document_01", "mimeType": "audio/mpeg",
                                         "version": "1", "trashed": False}, {}))
        with self.assertRaisesRegex(ValueError, "not an available Google document"):
            api.document("synthetic_document_01")
        api.request.assert_called_once()


if __name__ == "__main__":
    unittest.main()
