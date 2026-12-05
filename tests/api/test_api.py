import hashlib
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime
import urllib.error
import urllib.request
from pathlib import Path
import socket

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tests" / "render"))
sys.path.insert(0, str(ROOT / "tests" / "batch"))

from a3_cce_edit_room import api as api_module
from a3_cce_edit_room.api import BoundedThreadingHTTPServer, Handler
from a3_cce_edit_room.batch import admit_batch
from a3_cce_edit_room.calendar import IST
from test_render import sample_manifest
from test_batch import fixture_batch
from unittest.mock import patch


class WorkerApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.previous_token = os.environ.get("EDIT_ROOM_API_TOKEN")
        os.environ["EDIT_ROOM_API_TOKEN"] = "fixture-token-" + "x" * 40
        cls.token = os.environ["EDIT_ROOM_API_TOKEN"]
        cls.server = BoundedThreadingHTTPServer(("127.0.0.1", 0), Handler)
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

    def request(self, path, payload=None, token=None, method=None):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.base + path, data=data, headers=headers,
                                         method=method or ("POST" if data is not None else "GET"))
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def binary_request(self, path, body, *, token, digest):
        request = urllib.request.Request(
            self.base + path,
            data=body,
            headers={"Authorization": f"Bearer {token}",
                     "Content-Type": "application/octet-stream",
                     "X-Content-SHA256": digest},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def artifact_request(self, path, *, token):
        request = urllib.request.Request(self.base + path,
                                         headers={"Authorization": f"Bearer {token}"})
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def test_health_is_non_sensitive(self):
        status, payload = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["mode"], "worker")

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

    def test_job_routes_are_authenticated_and_absent_when_not_configured(self):
        self.assertEqual(self.request("/v1/jobs", {"manifest": sample_manifest(),
                                                     "edit_revision": "r1"},
                                      token=self.token)[0], 404)
        self.assertEqual(self.request("/v1/jobs/er-" + "a" * 32, token=self.token)[0], 503)
        self.assertEqual(self.binary_request("/v1/assets/CONTENT_001/clip.mp4", b"x",
                                             token=self.token,
                                             digest=hashlib.sha256(b"x").hexdigest())[0], 503)

    def test_asset_ingestion_is_bounded_digest_checked_and_idempotent(self):
        class StubRunner:
            def __init__(self, root):
                self.asset_root = Path(root)

        with tempfile.TemporaryDirectory() as root:
            self.server.job_runner = StubRunner(root)
            prior_file_limit = os.environ.get("EDIT_ROOM_MAX_UPLOAD_BYTES")
            prior_store_limit = os.environ.get("EDIT_ROOM_MAX_ASSET_STORE_BYTES")
            payload = b"synthetic asset bytes"
            digest = hashlib.sha256(payload).hexdigest()
            os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = str(len(payload))
            os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = str(len(payload) * 2)
            try:
                status, stored = self.binary_request("/v1/assets/CONTENT_001/clip.mp4", payload,
                                                     token=self.token, digest=digest)
                self.assertEqual(status, 201, stored)
                self.assertEqual(stored["path"], "CONTENT_001/clip.mp4")
                self.assertEqual((Path(root) / stored["path"]).read_bytes(), payload)

                status, reused = self.binary_request("/v1/assets/CONTENT_001/clip.mp4", payload,
                                                     token=self.token, digest=digest)
                self.assertEqual(status, 200)
                self.assertTrue(reused["reused"])

                status, rejected = self.binary_request("/v1/assets/CONTENT_001/other.mp4", payload,
                                                       token=self.token, digest="0" * 64)
                self.assertEqual(status, 422)
                self.assertFalse((Path(root) / "CONTENT_001/other.mp4").exists())

                os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = str(len(payload))
                status, full = self.binary_request("/v1/assets/CONTENT_001/other.mp4", payload,
                                                    token=self.token, digest=digest)
                self.assertEqual(status, 413)
                self.assertEqual(full["error"], "asset_store_capacity_exceeded")
            finally:
                if prior_file_limit is None:
                    os.environ.pop("EDIT_ROOM_MAX_UPLOAD_BYTES", None)
                else:
                    os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = prior_file_limit
                if prior_store_limit is None:
                    os.environ.pop("EDIT_ROOM_MAX_ASSET_STORE_BYTES", None)
                else:
                    os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = prior_store_limit
                self.server.job_runner = None

    def test_durable_job_submission_status_and_run_routes(self):
        class StubRunner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.job_ids = {}
                self.job_id = None
                self.state = "PENDING"
                self.create_calls = 0
                self.run_calls = 0
                self.ran = threading.Event()

            def create_or_get(self, manifest, *, edit_revision):
                self.create_calls += 1
                job_id = "er-" + hashlib.sha256(manifest["style_id"].encode()).hexdigest()[:32]
                self.job_ids[manifest["style_id"]] = job_id
                return {"job_id": job_id, "state": self.state}

            def status(self, job_id):
                if job_id not in self.job_ids.values():
                    raise KeyError(job_id)
                return {"job_id": self.job_id, "state": self.state, "stages": []}

            def run(self, job_id):
                self.run_calls += 1
                self.state = "SUCCEEDED"
                self.ran.set()

            def retry_failed_stage(self, job_id, stage_name):
                raise AssertionError("retry route is not exercised in this test")

        with tempfile.TemporaryDirectory() as root:
            runner = StubRunner(Path(root) / "jobs.sqlite3")
            admitted = admit_batch(
                runner, fixture_batch(),
                run_at=datetime(2026, 12, 5, 10, 0, tzinfo=IST), edit_revision="edit-r1",
            )
            runner.job_id = admitted.jobs[0]["job_id"]
            self.server.job_runner = runner
            try:
                payload = {"manifest": sample_manifest(), "edit_revision": "edit-r1"}
                self.assertEqual(self.request("/v1/jobs", payload)[0], 401)
                self.assertEqual(self.request("/v1/jobs", payload, token=self.token)[0], 404)
                self.assertEqual(runner.create_calls, 4)  # only the four-style admission creates work

                status, receipt = self.request(f"/v1/jobs/{runner.job_id}", token=self.token)
                self.assertEqual(status, 200)
                self.assertEqual(receipt["state"], "PENDING")
                status, started = self.request(f"/v1/jobs/{runner.job_id}/run",
                                               token=self.token, method="POST")
                self.assertEqual(status, 202)
                self.assertEqual(started["state"], "RUNNING")
                self.assertTrue(runner.ran.wait(2))
                self.assertEqual(runner.run_calls, 1)
                status, completed = self.request(f"/v1/jobs/{runner.job_id}/run",
                                                 token=self.token, method="POST")
                self.assertEqual(status, 200)
                self.assertEqual(completed["state"], "SUCCEEDED")
                self.assertEqual(self.request("/v1/jobs/er-invalid", token=self.token)[0], 404)
            finally:
                self.server.job_runner = None

    def test_standalone_or_partial_batch_job_cannot_be_run(self):
        class UnboundRunner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.run_calls = 0
                self.job_id = "er-" + "d" * 32

            def status(self, job_id):
                return {"job_id": job_id, "state": "PENDING", "stages": []}

            def run(self, job_id):
                self.run_calls += 1

        with tempfile.TemporaryDirectory() as root:
            runner = UnboundRunner(Path(root) / "jobs.sqlite3")
            self.server.job_runner = runner
            try:
                status, response = self.request(f"/v1/jobs/{runner.job_id}/run",
                                                token=self.token, method="POST")
                self.assertEqual(status, 409)
                self.assertEqual(response["error"], "job_not_bound_to_ready_batch")
                self.assertEqual(runner.run_calls, 0)
            finally:
                self.server.job_runner = None

    def test_batch_api_admits_four_styles_and_freezes_target_date(self):
        class BatchRunner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.calls = []

            def create_or_get(self, manifest, *, edit_revision):
                self.calls.append((manifest["style_id"], edit_revision))
                suffix = hashlib.sha256(manifest["style_id"].encode()).hexdigest()[:32]
                return {"job_id": f"er-{suffix}", "state": "PENDING"}

        with tempfile.TemporaryDirectory() as root:
            runner = BatchRunner(Path(root) / "jobs.sqlite3")
            self.server.job_runner = runner
            try:
                payload = {"manifests": fixture_batch(), "edit_revision": "edit-r1"}
                self.assertEqual(self.request("/v1/batches", payload)[0], 401)
                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 5, 10, 0, tzinfo=IST)):
                    status, body = self.request("/v1/batches", payload, token=self.token)
                self.assertEqual(status, 202)
                self.assertEqual(body["content_id"], "FIXTURE_001")
                self.assertEqual(body["offer_id"], "OFFER_FIXTURE_001")
                self.assertTrue(body["eligible"])
                self.assertEqual(body["original_run_date_ist"], "2026-12-05")
                self.assertEqual(body["target_date"], "2026-12-15")
                self.assertEqual(len(body["jobs"]), 4)
                self.assertEqual({state for _, state in runner.calls}, {"2026-12-05:edit-r1"})
                status, receipt = self.request(f"/v1/batches/{body['batch_id']}", token=self.token)
                self.assertEqual(status, 200)
                self.assertEqual(receipt["target_date"], "2026-12-15")

                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 10, 10, 0, tzinfo=IST)):
                    status, skipped = self.request("/v1/batches", payload, token=self.token)
                self.assertEqual(status, 200)
                self.assertFalse(skipped["eligible"])
                self.assertEqual(skipped["reason"], "target_date_is_sunday")
                self.assertEqual(skipped["jobs"], [])
            finally:
                self.server.job_runner = None

    def test_interrupted_batch_has_durable_status_and_resume_route(self):
        class InterruptingRunner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.calls = []
                self.fail_once = True

            def create_or_get(self, manifest, *, edit_revision):
                self.calls.append((manifest["style_id"], edit_revision))
                if self.fail_once and manifest["style_id"] == "STYLE_02":
                    self.fail_once = False
                    raise OSError("synthetic interruption")
                return {"job_id": f"er-{hashlib.sha256(manifest['style_id'].encode()).hexdigest()[:32]}",
                        "state": "PENDING"}

            def status(self, job_id):
                return {"job_id": job_id, "state": "PENDING"}

        with tempfile.TemporaryDirectory() as root:
            runner = InterruptingRunner(Path(root) / "jobs.sqlite3")
            self.server.job_runner = runner
            try:
                payload = {"manifests": fixture_batch(), "edit_revision": "edit-r2"}
                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 5, 10, 0, tzinfo=IST)):
                    status, interrupted = self.request("/v1/batches", payload, token=self.token)
                self.assertEqual(status, 503)
                batch_id = interrupted["batch_id"]
                status, snapshot = self.request(f"/v1/batches/{batch_id}", token=self.token)
                self.assertEqual(status, 200)
                self.assertEqual(snapshot["status"], "PARTIAL")
                partial_job_id = "er-" + hashlib.sha256(b"STYLE_01").hexdigest()[:32]
                status, blocked = self.request(f"/v1/jobs/{partial_job_id}/run",
                                              token=self.token, method="POST")
                self.assertEqual(status, 409)
                self.assertEqual(blocked["error"], "job_not_bound_to_ready_batch")
                status, resumed = self.request(f"/v1/batches/{batch_id}/resume", {},
                                               token=self.token, method="POST")
                self.assertEqual(status, 202)
                self.assertEqual(resumed["status"], "READY")
                self.assertEqual(resumed["original_run_date_ist"], "2026-12-05")
                self.assertEqual(resumed["target_date"], "2026-12-15")
            finally:
                self.server.job_runner = None

    def test_artifact_download_requires_accepted_digest_bound_final_stage(self):
        data = b"synthetic final mp4 bytes"
        digest = hashlib.sha256(data).hexdigest()
        job_id = "er-" + "b" * 32
        with tempfile.TemporaryDirectory() as output_root:
            output = Path(output_root) / "STYLE_01.mp4"
            output.write_bytes(data)

            class ArtifactRunner:
                def __init__(self, state="SUCCEEDED", path=output):
                    self.output_root = Path(output_root)
                    self.state = state
                    self.path = path

                def status(self, requested_job_id):
                    if requested_job_id != job_id:
                        raise KeyError(requested_job_id)
                    return {"job_id": job_id, "state": self.state, "stages": [{
                        "stage_name": "render_05", "status": "SUCCEEDED",
                        "output_path": str(self.path), "output_size_bytes": len(data),
                        "output_sha256": digest,
                    }]}

            self.server.job_runner = ArtifactRunner()
            try:
                self.assertEqual(self.artifact_request(f"/v1/jobs/{job_id}/artifact",
                                                       token="wrong")[0], 401)
                status, headers, body = self.artifact_request(f"/v1/jobs/{job_id}/artifact",
                                                              token=self.token)
                self.assertEqual(status, 200)
                self.assertEqual(body, data)
                self.assertEqual(headers["X-Content-SHA256"], digest)
                self.assertEqual(headers["Content-Length"], str(len(data)))

                self.server.job_runner = ArtifactRunner(state="UNCERTAIN")
                status, payload = self.request(f"/v1/jobs/{job_id}/artifact", token=self.token)
                self.assertEqual(status, 409)
                self.assertEqual(payload["error"], "render_not_accepted")
            finally:
                self.server.job_runner = None

    def test_worker_http_handler_capacity_is_bounded(self):
        server = BoundedThreadingHTTPServer(("127.0.0.1", 0), Handler)
        try:
            acquired = [server._request_slots.acquire(blocking=False)
                        for _ in range(server.max_handlers)]
            self.assertTrue(all(acquired))
            worker_socket, client_socket = socket.socketpair()
            try:
                server.process_request(worker_socket, ("local", 0))
                client_socket.settimeout(2)
                response = client_socket.recv(512)
                self.assertIn(b"503 Service Unavailable", response)
                self.assertIn(b"Connection: close", response)
            finally:
                client_socket.close()
                for _ in acquired:
                    server._request_slots.release()
        finally:
            server.server_close()

    def test_total_request_deadline_stops_a_slow_body(self):
        server = BoundedThreadingHTTPServer(
            ("127.0.0.1", 0), Handler, total_request_timeout_seconds=1)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = socket.create_connection(server.server_address, timeout=3)
        try:
            client.sendall((
                "POST /v1/manifests/validate HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{server.server_port}\r\n"
                f"Authorization: Bearer {self.token}\r\n"
                "Content-Type: application/json\r\n"
                "Content-Length: 2\r\n"
                "Connection: close\r\n\r\n{").encode())
            time.sleep(1.2)
            response = client.recv(1024)
            self.assertIn(b"408 Request Timeout", response)
            self.assertIn(b"request_deadline_exceeded", response)
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)

    def test_total_request_deadline_rejects_late_handler_response(self):
        class SlowHandler(Handler):
            def do_GET(self):
                time.sleep(1.2)
                self._json(200, {"ok": True})

        server = BoundedThreadingHTTPServer(
            ("127.0.0.1", 0), SlowHandler, total_request_timeout_seconds=1)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        client = socket.create_connection(server.server_address, timeout=3)
        try:
            client.sendall((
                "GET /health HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{server.server_port}\r\n"
                "Connection: close\r\n\r\n").encode())
            response = client.recv(1024)
            self.assertIn(b"408 Request Timeout", response)
            self.assertNotIn(b"200 OK", response)
        finally:
            client.close()
            server.shutdown()
            server.server_close()
            thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()
