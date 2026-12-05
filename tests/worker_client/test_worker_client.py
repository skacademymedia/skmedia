import hashlib
import json
import os
import sys
import tempfile
import unittest
from io import BytesIO
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from a3_cce_edit_room.controller import AdmittedBatch, ArtifactDownload
from a3_cce_edit_room.worker_client import HttpWorkerAPIClient, WorkerClientError


BATCH_ID = "erb-0123456789abcdef0123456789abcdef"
JOB_ID = "er-0123456789abcdef0123456789abcdef"
TOKEN = "fixture-worker-token-123456789012345678901234"


class FakeResponse:
    def __init__(self, status=200, payload=None, headers=None):
        self.status = status
        self.headers = headers or {"Content-Type": "application/json"}
        if isinstance(payload, dict):
            payload = json.dumps(payload).encode()
        self.body = BytesIO(payload or b"")
        self.closed = False

    def read(self, amount=-1):
        return self.body.read(amount)

    def close(self):
        self.closed = True


class FakeTransport:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def open(self, method, url, headers, body, timeout):
        self.calls.append((method, url, dict(headers), body, timeout))
        return self.responses.pop(0)


class WorkerClientTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.chmod(self.root, 0o700)

    def tearDown(self):
        self.temp.cleanup()

    def client(self, transport, **kwargs):
        return HttpWorkerAPIClient(
            "https://edit-room.example", TOKEN, self.root,
            expected_hostname="edit-room.example",
            transport=transport, timeout_seconds=5, **kwargs,
        )

    def test_batch_resume_job_status_and_run_map_to_fixed_https_routes(self):
        payload = {
            "batch_id": BATCH_ID, "content_id": "CONTENT_001", "offer_id": "OFFER_001",
            "original_run_date": "2026-12-05", "target_date": "2026-12-15",
            "edit_revision": "edit-r1", "eligible": True, "manifest_sha256": "a" * 64,
            "jobs": {"STYLE_01": {"job_id": JOB_ID, "state": "PENDING"}}, "status": "READY",
        }
        transport = FakeTransport(
            FakeResponse(payload=payload),
            FakeResponse(status=202, payload={"status": "READY"}),
            FakeResponse(payload={"job_id": JOB_ID, "state": "PENDING"}),
            FakeResponse(status=202, payload={"job_id": JOB_ID, "state": "RUNNING"}),
        )
        client = self.client(transport)
        batch = client.get_batch(BATCH_ID)
        self.assertIsInstance(batch, AdmittedBatch)
        self.assertEqual(batch.original_run_date_ist, "2026-12-05")
        self.assertEqual(batch.jobs["STYLE_01"]["job_id"], JOB_ID)
        client.resume_batch(BATCH_ID)
        self.assertEqual(client.get_job(JOB_ID)["state"], "PENDING")
        self.assertEqual(client.run_job(JOB_ID)["state"], "RUNNING")
        self.assertEqual([call[1] for call in transport.calls], [
            f"https://edit-room.example/v1/batches/{BATCH_ID}",
            f"https://edit-room.example/v1/batches/{BATCH_ID}/resume",
            f"https://edit-room.example/v1/jobs/{JOB_ID}",
            f"https://edit-room.example/v1/jobs/{JOB_ID}/run",
        ])
        self.assertTrue(all(call[2]["Authorization"] == f"Bearer {TOKEN}" for call in transport.calls))
        self.assertEqual(transport.calls[1][3], b"{}")

    def test_artifact_stream_is_digest_and_length_verified_before_acceptance(self):
        content = b"worker-verified-final-mp4"
        digest = hashlib.sha256(content).hexdigest()
        headers = {"Content-Type": "video/mp4", "Content-Length": str(len(content)),
                   "X-Content-SHA256": digest}
        response = FakeResponse(status=200, payload=content, headers=headers)
        client = self.client(FakeTransport(response))
        artifact = client.download_artifact(JOB_ID)
        self.assertIsInstance(artifact, ArtifactDownload)
        self.assertEqual(artifact.sha256, digest)
        self.assertEqual(artifact.size_bytes, len(content))
        self.assertEqual(artifact.path.read_bytes(), content)
        self.assertTrue(response.closed)
        self.assertEqual(os.stat(artifact.path).st_mode & 0o777, 0o600)

    def test_bad_artifact_bytes_or_http_status_are_rejected(self):
        expected = hashlib.sha256(b"expected bytes").hexdigest()
        headers = {"Content-Type": "video/mp4", "Content-Length": str(len(b"wrong bytes here")),
                   "X-Content-SHA256": expected}
        with self.assertRaisesRegex(WorkerClientError, "byte verification"):
            self.client(FakeTransport(FakeResponse(status=200, payload=b"wrong bytes here",
                                                     headers=headers))).download_artifact(JOB_ID)
        self.assertFalse(list(self.root.glob(f"{JOB_ID}.mp4")))
        with self.assertRaisesRegex(WorkerClientError, "HTTP 401"):
            self.client(FakeTransport(FakeResponse(status=401, payload={"error": "unauthorized"}))) \
                .get_job(JOB_ID)

    def test_worker_origin_token_and_identity_are_validated(self):
        with self.assertRaises(ValueError):
            HttpWorkerAPIClient("http://edit-room.example", TOKEN, self.root,
                                expected_hostname="edit-room.example")
        with self.assertRaises(ValueError):
            HttpWorkerAPIClient("https://edit-room.example/other", TOKEN, self.root,
                                expected_hostname="edit-room.example")
        with self.assertRaises(ValueError):
            HttpWorkerAPIClient("https://edit-room.example", "short", self.root,
                                expected_hostname="edit-room.example")
        with self.assertRaises(ValueError):
            HttpWorkerAPIClient("https://edit-room.example", TOKEN, self.root,
                                expected_hostname="unapproved.example")
        client = self.client(FakeTransport())
        with self.assertRaises(ValueError):
            client.get_batch("../other")
        with self.assertRaises(ValueError):
            client.run_job("not-a-job")


if __name__ == "__main__":
    unittest.main()
