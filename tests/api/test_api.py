import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "render"))

from a3_cce_edit_room.api import Handler
from test_render import sample_manifest


class WorkerApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_token = os.environ.get("EDIT_ROOM_API_TOKEN")
        os.environ["EDIT_ROOM_API_TOKEN"] = "fixture-token-" + "x" * 40
        cls.token = os.environ["EDIT_ROOM_API_TOKEN"]
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.server.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join(timeout=2)
        if cls.previous_token is None:
            os.environ.pop("EDIT_ROOM_API_TOKEN", None)
        else:
            os.environ["EDIT_ROOM_API_TOKEN"] = cls.previous_token

    def request(self, path, payload=None, token=None):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.base + path, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_health_is_non_sensitive(self):
        status, payload = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["mode"], "qualification-scaffold")

    def test_status_requires_bearer_token(self):
        self.assertEqual(self.request("/v1/status")[0], 401)
        status, payload = self.request("/v1/status", token=self.token)
        self.assertEqual(status, 200)
        self.assertNotIn("render_submission", payload["capabilities"])
        self.assertIn("posting_registry_write", payload["disabled_until_qualified"])

    def test_manifest_validation_is_auth_gated_and_deterministic(self):
        self.assertEqual(self.request("/v1/manifests/validate", sample_manifest())[0], 401)
        status, payload = self.request(
            "/v1/manifests/validate", sample_manifest(), token=self.token
        )
        self.assertEqual(status, 200)
        self.assertTrue(payload["valid"])
        self.assertAlmostEqual(payload["duration_s"], 11.4)

    def test_invalid_manifest_and_unlisted_operations_are_rejected(self):
        invalid = sample_manifest()
        invalid["slots"].pop()
        status, payload = self.request(
            "/v1/manifests/validate", invalid, token=self.token
        )
        self.assertEqual(status, 422)
        self.assertFalse(payload["valid"])
        self.assertEqual(self.request("/v1/shell", {}, token=self.token)[0], 404)


if __name__ == "__main__":
    unittest.main()
