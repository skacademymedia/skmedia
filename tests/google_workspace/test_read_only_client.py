import sys
import types
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.parse import urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.google_workspace import (  # noqa: E402
    DRIVE_SCOPE,
    DOCS_SCOPE,
    GoogleApplicationDefaultAuth,
    SHEETS_SCOPE,
    GoogleWorkspaceError,
    ReadOnlyGoogleWorkspace,
    UrllibJsonTransport,
)


class FakeAuth:
    def __init__(self):
        self.scopes = []

    def access_token(self, scopes):
        self.scopes.append(scopes)
        return "test-only-token"


class FakeTransport:
    def __init__(self):
        self.requests = []
        self.response = {"ok": True}

    def get_json(self, url, headers, timeout):
        self.requests.append((url, dict(headers), timeout))
        return self.response


class ReadOnlyClientTests(unittest.TestCase):
    def setUp(self):
        self.auth = FakeAuth()
        self.transport = FakeTransport()
        self.client = ReadOnlyGoogleWorkspace(self.auth, self.transport)

    def test_spreadsheet_metadata_requests_current_schema_without_assuming_headers(self):
        result = self.client.spreadsheet_metadata("sheet-id")
        url, headers, timeout = self.transport.requests[-1]
        self.assertEqual(result, {"ok": True})
        self.assertEqual(urlsplit(url).hostname, "sheets.googleapis.com")
        self.assertIn("/v4/spreadsheets/sheet-id?", url)
        self.assertEqual(self.auth.scopes[-1], (SHEETS_SCOPE,))
        self.assertEqual(headers["Accept"], "application/json")
        self.assertEqual(timeout, 20.0)

    def test_values_uses_exact_caller_range(self):
        self.client.sheet_values("id", "'Tab Name'!1:1")
        url = self.transport.requests[-1][0]
        self.assertIn("%27Tab%20Name%27%211%3A1", url)

    def test_drive_metadata_is_read_only_scope(self):
        self.client.drive_file_metadata("file-123")
        self.assertEqual(self.auth.scopes[-1], (DRIVE_SCOPE,))
        self.assertIn("/drive/v3/files/file-123?", self.transport.requests[-1][0])

    def test_google_doc_retrieval_uses_read_only_documents_scope(self):
        self.transport.response = {
            "documentId": "doc-123",
            "body": {"content": [
                {"paragraph": {"elements": [{"textRun": {"content": "Script line.\n"}}]}},
                {"table": {"tableRows": [{"tableCells": [
                    {"content": [{"paragraph": {"elements": [
                        {"textRun": {"content": "SEO cell\n"}}
                    ]}}]}
                ]}]}}
            ]},
        }
        self.assertEqual(self.client.google_doc_text("doc-123"), "Script line.\nSEO cell\n")
        url, headers, _ = self.transport.requests[-1]
        self.assertEqual(urlsplit(url).hostname, "docs.googleapis.com")
        self.assertIn("/v1/documents/doc-123", url)
        self.assertEqual(self.auth.scopes[-1], (DOCS_SCOPE,))
        self.assertEqual(headers["Accept"], "application/json")

    def test_google_doc_identity_mismatch_fails_closed(self):
        self.transport.response = {"documentId": "different", "body": {}}
        with self.assertRaisesRegex(GoogleWorkspaceError, "different document identity"):
            self.client.google_doc_text("doc-123")

    def test_path_separators_traversal_segments_and_controls_are_rejected(self):
        before = len(self.auth.scopes)
        for resource_id in ("../other", "a\\b", ".", "..", "a/../b", "file\nname"):
            with self.subTest(resource_id=resource_id), self.assertRaises(ValueError):
                self.client.drive_file_metadata(resource_id)
        self.assertEqual(len(self.auth.scopes), before)
        self.assertEqual(self.transport.requests, [])

    def test_empty_id_and_range_are_rejected_before_auth(self):
        before = len(self.auth.scopes)
        with self.assertRaises(ValueError):
            self.client.spreadsheet_metadata(" ")
        with self.assertRaises(ValueError):
            self.client.sheet_values("id", "")
        self.assertEqual(len(self.auth.scopes), before)

    def test_production_transport_refuses_non_google_or_non_https_urls(self):
        transport = UrllibJsonTransport()
        for url in (
            "http://sheets.googleapis.com/v4/spreadsheets/x",
            "https://attacker.example/v4/spreadsheets/x",
            "https://sheets.googleapis.com:444/v4/spreadsheets/x",
        ):
            with self.subTest(url=url), self.assertRaises(GoogleWorkspaceError):
                transport.get_json(url, {}, 1)

    def test_production_transport_will_not_accept_non_get_method_surface(self):
        self.assertFalse(hasattr(UrllibJsonTransport, "post_json"))
        self.assertFalse(hasattr(ReadOnlyGoogleWorkspace, "append_rows"))
        self.assertFalse(hasattr(ReadOnlyGoogleWorkspace, "upload_file"))

    def test_application_default_auth_uses_explicit_scopes_without_logging(self):
        calls = []

        class Credentials:
            valid = False
            token = None

            def refresh(self, request):
                self.token = "synthetic-access-token"

        credential = Credentials()

        def default(*, scopes):
            calls.append(tuple(scopes))
            return credential, "test-project"

        google = types.ModuleType("google")
        google.__path__ = []
        auth_module = types.ModuleType("google.auth")
        auth_module.default = default
        transport_module = types.ModuleType("google.auth.transport")
        transport_module.__path__ = []
        requests_module = types.ModuleType("google.auth.transport.requests")
        requests_module.Request = type("Request", (), {})
        google.auth = auth_module
        auth_module.transport = transport_module
        transport_module.requests = requests_module
        with patch.dict(sys.modules, {
            "google": google,
            "google.auth": auth_module,
            "google.auth.transport": transport_module,
            "google.auth.transport.requests": requests_module,
        }):
            auth = GoogleApplicationDefaultAuth()
            self.assertEqual(auth.access_token((SHEETS_SCOPE,)), "synthetic-access-token")
            with self.assertRaisesRegex(GoogleWorkspaceError, "scope URI"):
                auth.access_token(("file:///tmp/credentials",))
        self.assertEqual(calls, [(SHEETS_SCOPE,)])


if __name__ == "__main__":
    unittest.main()
