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
from a3_cce_edit_room.worker_client import (
    BatchAdmissionInterrupted,
    HttpWorkerAPIClient,
    WorkerClientError,
)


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

    def test_protected_status_method_uses_bearer_route_and_surfaces_auth_rejection(self):
        status = {"service": "a3-cce-edit-room", "mode": "worker", "capabilities": {}}
        transport = FakeTransport(FakeResponse(payload=status))
        client = self.client(transport)
        self.assertEqual(client.get_status(), status)
        method, url, headers, _, _ = transport.calls[0]
        self.assertEqual((method, url), ("GET", "https://edit-room.example/v1/status"))
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")

        with self.assertRaisesRegex(WorkerClientError, "HTTP 401"):
            self.client(FakeTransport(FakeResponse(status=401, payload={"error": "unauthorized"}))) \
                .get_status()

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

    def test_upload_asset_sends_bounded_binary_with_digest_and_accepts_exact_receipt(self):
        content = b"small synthetic asset"
        digest = hashlib.sha256(content).hexdigest()
        receipt = {"stored": True, "reused": False, "path": "CONTENT_01/clip-01.mp4",
                   "sha256": digest, "size_bytes": len(content)}
        transport = FakeTransport(FakeResponse(status=201, payload=receipt))
        client = self.client(transport)
        with tempfile.NamedTemporaryFile() as source:
            source.write(content)
            source.flush()
            result = client.upload_asset("CONTENT_01", "clip-01.mp4", source.name)
        self.assertEqual(result, receipt)
        method, url, headers, body, timeout = transport.calls[0]
        self.assertEqual(method, "POST")
        self.assertEqual(url, "https://edit-room.example/v1/assets/CONTENT_01/clip-01.mp4")
        self.assertEqual(headers["Content-Type"], "application/octet-stream")
        self.assertEqual(headers["Content-Length"], str(len(content)))
        self.assertEqual(headers["X-Content-SHA256"], digest)
        self.assertEqual(headers["Authorization"], f"Bearer {TOKEN}")
        self.assertEqual(body, content)
        self.assertEqual(timeout, 5)

    def test_upload_asset_rejects_unsafe_names_oversize_and_bad_receipts(self):
        client = self.client(FakeTransport(), max_upload_bytes=4)
        with tempfile.NamedTemporaryFile() as source:
            source.write(b"12345")
            source.flush()
            with self.assertRaisesRegex(WorkerClientError, "upload limit"):
                client.upload_asset("CONTENT_01", "clip.mp4", source.name)
        self.assertEqual(client._transport.calls, [])
        with self.assertRaisesRegex(ValueError, "safe worker asset"):
            client.upload_asset("../bad", "clip.mp4", "/does-not-exist")

        content = b"valid"
        digest = hashlib.sha256(content).hexdigest()
        wrong = {"stored": True, "reused": False, "path": "CONTENT_01/clip.mp4",
                 "sha256": "0" * 64, "size_bytes": len(content)}
        with tempfile.NamedTemporaryFile() as source:
            source.write(content)
            source.flush()
            with self.assertRaisesRegex(WorkerClientError, "receipt does not match"):
                self.client(FakeTransport(FakeResponse(status=201, payload=wrong))) \
                    .upload_asset("CONTENT_01", "clip.mp4", source.name)

    def test_submit_batch_validates_request_and_accepts_pending_response(self):
        payload = {"batch_id": BATCH_ID, "content_id": "CONTENT_01", "offer_id": "OFFER_01",
                   "original_run_date_ist": "2026-12-08", "target_date": "2026-12-18",
                   "eligible": True, "reason": "eligible", "jobs": []}
        transport = FakeTransport(FakeResponse(status=202, payload=payload))
        result = self.client(transport).submit_batch([{"style_id": f"STYLE_0{i}"} for i in range(1, 5)], "edit-r1")
        self.assertEqual(result, payload)
        method, url, headers, body, _ = transport.calls[0]
        self.assertEqual((method, url), ("POST", "https://edit-room.example/v1/batches"))
        self.assertEqual(headers["Content-Type"], "application/json")
        self.assertEqual(json.loads(body), {"manifests": [{"style_id": f"STYLE_0{i}"} for i in range(1, 5)],
                                            "edit_revision": "edit-r1"})

    def test_submit_batch_preserves_durable_id_from_incomplete_response(self):
        transport = FakeTransport(FakeResponse(status=503, payload={
            "error": "batch_admission_incomplete", "batch_id": BATCH_ID,
        }))
        with self.assertRaises(BatchAdmissionInterrupted) as raised:
            self.client(transport).submit_batch([{}] * 4, "edit-r1")
        self.assertEqual(raised.exception.batch_id, BATCH_ID)

    def test_submit_batch_rejects_invalid_manifest_count_and_oversized_json(self):
        client = self.client(FakeTransport())
        with self.assertRaisesRegex(ValueError, "exactly four"):
            client.submit_batch([{}] * 3, "edit-r1")
        with self.assertRaisesRegex(ValueError, "JSON request limit"):
            client.submit_batch([{"x": "a" * 300_000}] * 4, "edit-r1")
        self.assertEqual(client._transport.calls, [])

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
