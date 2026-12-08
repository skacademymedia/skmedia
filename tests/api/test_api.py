import hashlib
from contextlib import redirect_stdout
from io import StringIO
import base64
import http.client
import json
import os
import sqlite3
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
        cls.previous_dashboard_user = os.environ.get("EDIT_ROOM_DASHBOARD_USER")
        cls.previous_dashboard_password = os.environ.get("EDIT_ROOM_DASHBOARD_PASSWORD")
        os.environ["EDIT_ROOM_API_TOKEN"] = "fixture-token-" + "x" * 40
        cls.token = os.environ["EDIT_ROOM_API_TOKEN"]
        os.environ["EDIT_ROOM_DASHBOARD_USER"] = "dashboard-fixture-user"
        os.environ["EDIT_ROOM_DASHBOARD_PASSWORD"] = "dashboard-fixture-password"
        cls.dashboard_user = os.environ["EDIT_ROOM_DASHBOARD_USER"]
        cls.dashboard_password = os.environ["EDIT_ROOM_DASHBOARD_PASSWORD"]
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
        if cls.previous_dashboard_user is None:
            os.environ.pop("EDIT_ROOM_DASHBOARD_USER", None)
        else:
            os.environ["EDIT_ROOM_DASHBOARD_USER"] = cls.previous_dashboard_user
        if cls.previous_dashboard_password is None:
            os.environ.pop("EDIT_ROOM_DASHBOARD_PASSWORD", None)
        else:
            os.environ["EDIT_ROOM_DASHBOARD_PASSWORD"] = cls.previous_dashboard_password

    def request(self, path, payload=None, token=None, method=None, timeout=3):
        data = None if payload is None else json.dumps(payload).encode()
        headers = {}
        if data is not None:
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.base + path, data=data, headers=headers,
                                         method=method or ("POST" if data is not None else "GET"))
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def wait_for_batch_status(self, batch_id, expected, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status, payload = self.request(f"/v1/batches/{batch_id}", token=self.token)
            if status == 200 and payload.get("status") == expected:
                return payload
            time.sleep(0.02)
        self.fail(f"batch {batch_id} did not reach {expected} within {timeout}s")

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

    def raw_request(self, path, *, authorization=None, method="GET"):
        headers = {} if authorization is None else {"Authorization": authorization}
        request = urllib.request.Request(self.base + path, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=3) as response:
                return response.status, response.headers, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, exc.headers, exc.read()

    def basic_header(self, username=None, password=None):
        username = self.dashboard_user if username is None else username
        password = self.dashboard_password if password is None else password
        token = base64.b64encode(f"{username}:{password}".encode()).decode()
        return f"Basic {token}"

    def test_health_is_non_sensitive(self):
        status, payload = self.request("/health")
        self.assertEqual(status, 200)
        self.assertEqual(payload["mode"], "worker")

    def test_request_log_labels_redact_asset_ids_filenames_and_query(self):
        route = "/v1/assets/CONTENT_987/approved-source.mp4?token=should-not-log"
        self.assertEqual(
            api_module._route_log_label(route),
            "/v1/assets/{content_id}/{filename}",
        )
        self.assertEqual(
            api_module._route_log_label("/v1/jobs/er-" + "a" * 32 + "/artifact"),
            "/v1/jobs/{job_id}/artifact",
        )
        self.assertEqual(api_module._route_log_label("/unrecognized/private-id"), "<unmatched>")

    def test_error_logger_discards_attacker_controlled_parse_text(self):
        handler = object.__new__(Handler)
        handler.command = "POST"
        handler.path = "/v1/assets/PRIVATE_CONTENT/private.mp4?token=raw-request-secret"
        with patch("builtins.print") as print_mock:
            handler.log_error("bad request target %r", handler.path)
        output = print_mock.call_args.args[0]
        self.assertIn("/v1/assets/{content_id}/{filename}", output)
        self.assertNotIn("PRIVATE_CONTENT", output)
        self.assertNotIn("private.mp4", output)
        self.assertNotIn("raw-request-secret", output)

    def test_status_requires_bearer_token(self):
        self.assertEqual(self.request("/v1/status")[0], 401)
        status, payload = self.request("/v1/status", token=self.token)
        self.assertEqual(status, 200)
        self.assertNotIn("render_submission", payload["capabilities"])
        self.assertIn("posting_registry_write", payload["disabled_until_qualified"])

    def test_status_hides_asset_ingest_when_config_exceeds_hard_upload_cap(self):
        prior_file_limit = os.environ.get("EDIT_ROOM_MAX_UPLOAD_BYTES")
        prior_store_limit = os.environ.get("EDIT_ROOM_MAX_ASSET_STORE_BYTES")
        self.server.job_runner = object()
        os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = str(api_module.MAX_ASSET_UPLOAD_BYTES + 1)
        os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = str(api_module.MAX_ASSET_UPLOAD_BYTES + 2)
        try:
            status, payload = self.request("/v1/status", token=self.token)
            self.assertEqual(status, 200)
            self.assertNotIn("bounded_digest_verified_asset_ingest", payload["capabilities"])
        finally:
            self.server.job_runner = None
            if prior_file_limit is None:
                os.environ.pop("EDIT_ROOM_MAX_UPLOAD_BYTES", None)
            else:
                os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = prior_file_limit
            if prior_store_limit is None:
                os.environ.pop("EDIT_ROOM_MAX_ASSET_STORE_BYTES", None)
            else:
                os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = prior_store_limit

    def test_dashboard_routes_require_separate_basic_credentials(self):
        for path in ("/", "/dashboard", "/v1/dashboard-summary"):
            status, headers, body = self.raw_request(path)
            self.assertEqual(status, 401)
            self.assertIn("Basic", headers.get("WWW-Authenticate", ""))
            status, _, _ = self.raw_request(path, authorization=f"Bearer {self.token}")
            self.assertEqual(status, 401)
            status, _, _ = self.raw_request(path, authorization=self.basic_header("wrong", "wrong"))
            self.assertEqual(status, 401)
            status, headers, body = self.raw_request(path, authorization=self.basic_header())
            self.assertEqual(status, 200)
            self.assertIn("no-store", headers.get("Cache-Control", ""))
            if path != "/v1/dashboard-summary":
                self.assertIn("text/html", headers.get("Content-Type", ""))
                page = body.decode()
                self.assertIn("A3 CCE Edit Room", page)
                self.assertNotIn("<script", page.lower())
                self.assertNotIn("https://", page.lower())
                self.assertNotIn("EDIT_ROOM_DASHBOARD_PASSWORD", page)
                self.assertIn("audio processing status", page.lower())
                self.assertIn("caption generation status", page.lower())
                self.assertIn("upcoming scheduled execution", page.lower())
                self.assertIn("last successful execution", page.lower())
                self.assertIn("unconfigured", page.lower())
                self.assertIn("all retained jobs across dates", page.lower())
            else:
                self.assertIn("application/json", headers.get("Content-Type", ""))
                payload = json.loads(body)
                self.assertEqual(payload["integrations"]["production_scheduler"]["state"], "disabled")
                self.assertIsNone(payload["latest_successful_render_at_utc"])
                self.assertEqual(payload["v14_categories"]["last_successful_execution"]["state"],
                                 "unconfigured")
                self.assertEqual(payload["latest_successful_render_state"], "unconfigured")
        self.assertEqual(self.raw_request("/health")[0], 200)

    def test_dashboard_missing_credentials_or_database_fail_closed_without_leaking_details(self):
        with patch.dict(os.environ, {"EDIT_ROOM_DASHBOARD_USER": "",
                                     "EDIT_ROOM_DASHBOARD_PASSWORD": ""}):
            status, _, body = self.raw_request("/v1/dashboard-summary",
                                                authorization=self.basic_header())
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "dashboard_auth_not_configured")

        with patch.dict(os.environ, {"EDIT_ROOM_DASHBOARD_USER": "dashboard-user",
                                     "EDIT_ROOM_DASHBOARD_PASSWORD": self.token}):
            status, _, body = self.raw_request(
                "/dashboard", authorization=self.basic_header("dashboard-user", self.token)
            )
        self.assertEqual(status, 503)
        self.assertEqual(json.loads(body)["error"], "dashboard_auth_not_configured")

        class MissingDatabaseRunner:
            state_path = Path("/missing/dashboard/path/jobs.sqlite3")
            asset_root = Path("/missing/dashboard/assets")
            output_root = Path("/missing/dashboard/outputs")
            ffmpeg_bin = "ffmpeg"
            ffprobe_bin = "ffprobe"

        self.server.job_runner = MissingDatabaseRunner()
        try:
            status, _, body = self.raw_request("/v1/dashboard-summary",
                                                authorization=self.basic_header())
            self.assertEqual(status, 200)
            payload = json.loads(body)
            for section in ("jobs", "stages", "batches"):
                self.assertEqual(payload["aggregates"][section]["state"], "unknown")
                self.assertIsNone(payload["aggregates"][section]["total"])
            self.assertEqual(payload["v14_categories"]["last_successful_execution"]["state"],
                             "unknown")
            self.assertEqual(payload["latest_successful_render_state"], "unknown")
            self.assertEqual(payload["v14_categories"]["failed_or_held_jobs"]["state"],
                             "unknown")
            serialized = body.decode()
            self.assertNotIn("/missing/dashboard", serialized)
            self.assertNotIn("dashboard-fixture-password", serialized)
            status, _, page = self.raw_request("/dashboard", authorization=self.basic_header())
            self.assertEqual(status, 200)
            self.assertIn("unknown", page.decode().lower())
            self.assertNotIn("none recorded", page.decode().lower())
        finally:
            self.server.job_runner = None

        with tempfile.TemporaryDirectory() as root:
            state_path = Path(root) / "jobs.sqlite3"
            with sqlite3.connect(state_path) as db:
                db.executescript("""
                    CREATE TABLE jobs (style_id TEXT, state TEXT);
                    CREATE TABLE stages (status TEXT, stage_name TEXT, finished_at TEXT);
                    INSERT INTO jobs VALUES ('STYLE_01', 'FAILED');
                """)

            class MissingBatchLedgerRunner:
                def __init__(self):
                    self.state_path = state_path
                    self.asset_root = root
                    self.output_root = root
                    self.ffmpeg_bin = "/bin/true"
                    self.ffprobe_bin = "/bin/true"

            self.server.job_runner = MissingBatchLedgerRunner()
            try:
                status, _, body = self.raw_request("/v1/dashboard-summary",
                                                    authorization=self.basic_header())
                self.assertEqual(status, 200)
                payload = json.loads(body)
                self.assertEqual(payload["aggregates"]["jobs"]["state"], "available")
                self.assertEqual(payload["aggregates"]["batches"]["state"], "unknown")
                self.assertEqual(payload["v14_categories"]["failed_or_held_jobs"]["state"],
                                 "partial")
                self.assertIsNone(payload["v14_categories"]["failed_or_held_jobs"]["partial_batches"])
                self.assertEqual(payload["v14_categories"]["last_successful_execution"]["state"],
                                 "none_recorded")
                self.assertEqual(payload["latest_successful_render_state"], "none_recorded")
            finally:
                self.server.job_runner = None

    def test_dashboard_empty_initialized_databases_report_zero_counts(self):
        with tempfile.TemporaryDirectory() as root:
            state_path = Path(root) / "jobs.sqlite3"
            batch_path = Path(root) / "batches.sqlite3"
            with sqlite3.connect(state_path) as db:
                db.executescript("CREATE TABLE jobs (style_id TEXT, state TEXT); CREATE TABLE stages (status TEXT, stage_name TEXT, finished_at TEXT);")
            with sqlite3.connect(batch_path) as db:
                db.execute("CREATE TABLE batches (status TEXT)")

            class EmptyRunner:
                def __init__(self):
                    self.state_path = state_path
                    self.asset_root = root
                    self.output_root = root
                    self.ffmpeg_bin = "/bin/true"
                    self.ffprobe_bin = "/bin/true"

            self.server.job_runner = EmptyRunner()
            try:
                status, _, body = self.raw_request("/v1/dashboard-summary",
                                                    authorization=self.basic_header())
                self.assertEqual(status, 200)
                payload = json.loads(body)
                for section in ("jobs", "stages", "batches"):
                    self.assertEqual(payload["aggregates"][section]["state"], "available")
                    self.assertEqual(payload["aggregates"][section]["total"], 0)
                self.assertEqual(payload["v14_categories"]["last_successful_execution"]["state"],
                                 "none_recorded")
                self.assertEqual(payload["v14_categories"]["failed_or_held_jobs"]["state"],
                                 "available")
            finally:
                self.server.job_runner = None

    def test_dashboard_aggregates_only_sanitized_states_and_final_render_time(self):
        with tempfile.TemporaryDirectory() as root:
            state_path = Path(root) / "jobs.sqlite3"
            batch_path = Path(root) / "batches.sqlite3"
            asset_root = Path(root) / "assets"
            output_root = Path(root) / "outputs"
            asset_root.mkdir()
            output_root.mkdir()
            with sqlite3.connect(state_path) as db:
                db.executescript("""
                    CREATE TABLE jobs (content_id TEXT, style_id TEXT NOT NULL, state TEXT NOT NULL);
                    CREATE TABLE stages (
                        stage_name TEXT, status TEXT NOT NULL, finished_at TEXT
                    );
                    INSERT INTO jobs VALUES
                        ('PRIVATE_CLIENT_NAME', 'STYLE_01', 'SUCCEEDED'),
                        ('PRIVATE_CLIENT_NAME', 'STYLE_01', 'RUNNING'),
                        ('PRIVATE_CLIENT_NAME', 'STYLE_02', 'FAILED'),
                        ('PRIVATE_CLIENT_NAME', 'STYLE_03', 'SUCCEEDED'),
                        ('PRIVATE_CLIENT_NAME', 'STYLE_04', 'PENDING'),
                        ('PRIVATE_CLIENT_NAME', 'PRIVATE_STYLE', 'FAILED');
                    INSERT INTO stages VALUES
                        ('render_01', 'SUCCEEDED', '2026-12-05T10:00:00+00:00'),
                        ('render_05', 'SUCCEEDED', '2026-12-05T10:15:00+00:00'),
                        ('render_05', 'FAILED', '2026-12-05T10:20:00+00:00'),
                        ('PRIVATE_STAGE_NAME', 'PRIVATE_STAGE_STATE', '2026-12-05T10:25:00+00:00');
                """)
            with sqlite3.connect(batch_path) as db:
                db.executescript("""
                    CREATE TABLE batches (status TEXT NOT NULL);
                    INSERT INTO batches VALUES ('READY'), ('PARTIAL'), ('PRIVATE_BATCH_STATE');
                """)

            class ConfiguredRunner:
                def __init__(self):
                    self.state_path = state_path
                    self.asset_root = asset_root
                    self.output_root = output_root
                    self.ffmpeg_bin = "/bin/true"
                    self.ffprobe_bin = "/bin/true"

            self.server.job_runner = ConfiguredRunner()
            prior_upload = os.environ.get("EDIT_ROOM_MAX_UPLOAD_BYTES")
            prior_store = os.environ.get("EDIT_ROOM_MAX_ASSET_STORE_BYTES")
            os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = "10"
            os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = "20"
            try:
                status, _, body = self.raw_request("/v1/dashboard-summary",
                                                    authorization=self.basic_header())
                self.assertEqual(status, 200)
                payload = json.loads(body)
                self.assertEqual(payload["aggregates"]["jobs"]["total"], 6)
                self.assertEqual(payload["aggregates"]["jobs"]["by_state"]["PENDING"], 1)
                self.assertEqual(payload["aggregates"]["jobs"]["by_state"]["RUNNING"], 1)
                self.assertEqual(payload["aggregates"]["jobs"]["by_state"]["SUCCEEDED"], 2)
                self.assertEqual(payload["aggregates"]["jobs"]["by_state"]["FAILED"], 2)
                self.assertEqual(payload["jobs_by_style"]["total"], 6)
                self.assertEqual(payload["jobs_by_style"]["other_style_jobs"], 1)
                self.assertEqual(payload["jobs_by_style"]["scope"],
                                 "all retained jobs across dates")
                self.assertEqual(payload["jobs_by_style"]["by_style"]["STYLE_01"]["SUCCEEDED"], 1)
                self.assertEqual(payload["jobs_by_style"]["by_style"]["STYLE_01"]["RUNNING"], 1)
                self.assertEqual(payload["jobs_by_style"]["by_style"]["STYLE_02"]["FAILED"], 1)
                self.assertEqual(payload["jobs_by_style"]["by_style"]["STYLE_03"]["SUCCEEDED"], 1)
                self.assertEqual(payload["jobs_by_style"]["by_style"]["STYLE_04"]["PENDING"], 1)
                self.assertEqual(payload["aggregates"]["batches"]["by_state"]["READY"], 1)
                self.assertEqual(payload["aggregates"]["batches"]["by_state"]["OTHER"], 1)
                self.assertEqual(payload["aggregates"]["stages"]["total"], 4)
                self.assertEqual(payload["aggregates"]["stages"]["by_state"]["OTHER"], 1)
                self.assertEqual(payload["latest_successful_render_at_utc"], "2026-12-05T10:15:00Z")
                self.assertEqual(payload["completed_video_outputs"]["count"], 1)
                self.assertEqual(payload["v14_categories"]["last_successful_execution"]["state"],
                                 "available")
                self.assertEqual(payload["latest_successful_render_state"], "available")
                self.assertEqual(payload["capabilities"]["render_execution"], "configured")
                self.assertEqual(payload["capabilities"]["render_prerequisites"], "available")
                self.assertEqual(payload["capabilities"]["asset_ingestion"], "configured")
                categories = payload["v14_categories"]
                self.assertEqual(categories["audio_processing_status"],
                                 {"state": "unverified", "tracking": "not tracked by worker"})
                self.assertEqual(categories["caption_generation_status"],
                                 {"state": "unverified", "tracking": "not tracked by worker"})
                self.assertEqual(categories["upcoming_scheduled_execution"]["state"], "disabled")
                self.assertEqual(categories["upcoming_scheduled_execution"]["verification"], "unverified")
                self.assertIsNone(categories["upcoming_scheduled_execution"]["next_run_at_utc"])
                self.assertEqual(categories["drive_delivery_status"]["state"], "disabled")
                self.assertEqual(categories["posting_registry_delivery_status"]["state"], "disabled")
                self.assertEqual(categories["operational_readiness"]["state"], "unverified")
                self.assertNotIn("PRIVATE_CLIENT_NAME", body.decode())
                self.assertNotIn("PRIVATE_STYLE", body.decode())
                self.assertNotIn("PRIVATE_STAGE_NAME", body.decode())
                self.assertNotIn("PRIVATE_STAGE_STATE", body.decode())
                self.assertNotIn("PRIVATE_BATCH_STATE", body.decode())
                self.assertNotIn(str(root), body.decode())
            finally:
                if prior_upload is None:
                    os.environ.pop("EDIT_ROOM_MAX_UPLOAD_BYTES", None)
                else:
                    os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = prior_upload
                if prior_store is None:
                    os.environ.pop("EDIT_ROOM_MAX_ASSET_STORE_BYTES", None)
                else:
                    os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = prior_store
                self.server.job_runner = None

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

                os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = str(
                    api_module.MAX_ASSET_UPLOAD_BYTES + 1
                )
                os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = str(
                    api_module.MAX_ASSET_UPLOAD_BYTES + 2
                )
                status, invalid_limits = self.binary_request(
                    "/v1/assets/CONTENT_001/over-configured.mp4", b"x",
                    token=self.token, digest=digest,
                )
                self.assertEqual(status, 503)
                self.assertEqual(invalid_limits["error"], "asset_ingest_not_configured")
                self.assertFalse((Path(root) / "CONTENT_001/over-configured.mp4").exists())

                os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = str(api_module.MAX_ASSET_UPLOAD_BYTES)
                os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = str(
                    api_module.MAX_ASSET_UPLOAD_BYTES
                )
                connection = http.client.HTTPConnection(
                    "127.0.0.1", self.server.server_port, timeout=3,
                )
                connection.putrequest("POST", "/v1/assets/CONTENT_001/over-body.mp4")
                connection.putheader("Authorization", f"Bearer {self.token}")
                connection.putheader("Content-Type", "application/octet-stream")
                connection.putheader("X-Content-SHA256", digest)
                connection.putheader("Content-Length", str(api_module.MAX_ASSET_UPLOAD_BYTES + 1))
                connection.endheaders()
                response = connection.getresponse()
                self.assertEqual(response.status, 413)
                self.assertEqual(json.loads(response.read())["error"], "asset_size_out_of_bounds")
                connection.close()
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
                self.assertEqual(body["status"], "PENDING")
                self.assertEqual(body["jobs"], [])
                ready = self.wait_for_batch_status(body["batch_id"], "READY")
                self.assertEqual(len(ready["jobs"]), 4)
                self.assertEqual({state for _, state in runner.calls}, {"2026-12-05:edit-r1"})
                status, receipt = self.request(f"/v1/batches/{body['batch_id']}", token=self.token)
                self.assertEqual(status, 200)
                self.assertEqual(receipt["target_date"], "2026-12-15")

                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 5, 10, 0, tzinfo=IST)):
                    retry_status, retry = self.request("/v1/batches", payload, token=self.token)
                self.assertEqual(retry_status, 202)
                self.assertEqual(retry["batch_id"], body["batch_id"])
                self.assertEqual(retry["status"], "READY")
                self.assertEqual(len(retry["jobs"]), 4)

                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 10, 10, 0, tzinfo=IST)):
                    status, skipped = self.request("/v1/batches", payload, token=self.token)
                self.assertEqual(status, 200)
                self.assertFalse(skipped["eligible"])
                self.assertEqual(skipped["reason"], "target_date_is_sunday")
                self.assertEqual(skipped["jobs"], [])
            finally:
                self.server.job_runner = None

    def test_batch_api_returns_durable_id_before_slow_child_admission(self):
        class SlowRunner:
            def __init__(self, state_path):
                self.state_path = state_path
                self.started = threading.Event()
                self.release = threading.Event()

            def create_or_get(self, manifest, *, edit_revision):
                self.started.set()
                self.release.wait(2)
                suffix = hashlib.sha256(manifest["style_id"].encode()).hexdigest()[:32]
                return {"job_id": f"er-{suffix}", "state": "PENDING"}

        with tempfile.TemporaryDirectory() as root:
            runner = SlowRunner(Path(root) / "jobs.sqlite3")
            self.server.job_runner = runner
            try:
                payload = {"manifests": fixture_batch(), "edit_revision": "slow-edit-r1"}
                started = time.monotonic()
                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 5, 10, 0, tzinfo=IST)):
                    status, receipt = self.request(
                        "/v1/batches", payload, token=self.token, timeout=1,
                    )
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertEqual(status, 202)
                self.assertTrue(receipt["batch_id"].startswith("erb-"))
                self.assertEqual(receipt["status"], "PENDING")
                self.assertEqual(receipt["jobs"], [])
                self.assertTrue(runner.started.wait(1))
                runner.release.set()
                self.wait_for_batch_status(receipt["batch_id"], "READY")
            finally:
                runner.release.set()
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
                self.assertEqual(status, 202)
                batch_id = interrupted["batch_id"]
                snapshot = self.wait_for_batch_status(batch_id, "PARTIAL")
                partial_job_id = "er-" + hashlib.sha256(b"STYLE_01").hexdigest()[:32]
                status, blocked = self.request(f"/v1/jobs/{partial_job_id}/run",
                                              token=self.token, method="POST")
                self.assertEqual(status, 409)
                self.assertEqual(blocked["error"], "job_not_bound_to_ready_batch")
                with patch.object(api_module, "_admission_now",
                                  return_value=datetime(2026, 12, 5, 10, 0, tzinfo=IST)):
                    status, resumed_submission = self.request(
                        "/v1/batches", payload, token=self.token,
                    )
                self.assertEqual(status, 202)
                self.assertEqual(resumed_submission["batch_id"], batch_id)
                self.assertEqual(resumed_submission["status"], "PENDING")
                self.assertEqual(resumed_submission["jobs"], [])
                status, resumed = self.request(f"/v1/batches/{batch_id}/resume", {},
                                               token=self.token, method="POST")
                self.assertEqual(status, 202)
                ready = self.wait_for_batch_status(batch_id, "READY")
                self.assertEqual(ready["original_run_date"], "2026-12-05")
                self.assertEqual(ready["target_date"], "2026-12-15")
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
                def __init__(self, state="SUCCEEDED", path=output, preflight_version=1):
                    self.output_root = Path(output_root)
                    self.state = state
                    self.path = path
                    self.preflight_version = preflight_version

                def status(self, requested_job_id):
                    if requested_job_id != job_id:
                        raise KeyError(requested_job_id)
                    return {"job_id": job_id, "state": self.state,
                            "preflight_validation_version": self.preflight_version,
                            "stages": [{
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

                self.server.job_runner = ArtifactRunner(preflight_version=None)
                status, legacy = self.request(f"/v1/jobs/{job_id}/artifact", token=self.token)
                self.assertEqual(status, 409)
                self.assertEqual(legacy["error"], "current_v3_preflight_not_proven")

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

    def test_total_request_deadline_is_hard_capped_at_120_seconds(self):
        server = BoundedThreadingHTTPServer(("127.0.0.1", 0), Handler)
        try:
            self.assertEqual(server.total_request_timeout_seconds, 120)
        finally:
            server.server_close()
        with self.assertRaisesRegex(ValueError, "1 to 120 seconds"):
            BoundedThreadingHTTPServer(
                ("127.0.0.1", 0), Handler, total_request_timeout_seconds=121,
            )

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

    def test_access_logs_redact_content_ids_filenames_queries_and_unknown_paths(self):
        output = StringIO()
        with redirect_stdout(output):
            status, _, _ = self.raw_request(
                "/v1/assets/PRIVATE_CONTENT_ID/private-clip-name.mp4?private-query-value",
                authorization=f"Bearer {self.token}",
            )
            self.assertEqual(status, 404)
            status, _, _ = self.raw_request(
                "/private-customer-path?private-query-value",
                authorization=f"Bearer {self.token}",
            )
            self.assertEqual(status, 404)
        log = output.getvalue()
        self.assertIn("GET /v1/assets/{content_id}/{filename} 404", log)
        self.assertIn("GET <unmatched> 404", log)
        for private_value in ("PRIVATE_CONTENT_ID", "private-clip-name.mp4",
                              "private-query-value", "private-customer-path"):
            self.assertNotIn(private_value, log)

    def test_asset_upload_configuration_has_absolute_128_mib_ceiling(self):
        class StubRunner:
            def __init__(self, root):
                self.asset_root = Path(root)

        with tempfile.TemporaryDirectory() as root:
            self.server.job_runner = StubRunner(root)
            prior_file_limit = os.environ.get("EDIT_ROOM_MAX_UPLOAD_BYTES")
            prior_store_limit = os.environ.get("EDIT_ROOM_MAX_ASSET_STORE_BYTES")
            hard_limit = api_module.MAX_ASSET_UPLOAD_BYTES
            os.environ["EDIT_ROOM_MAX_UPLOAD_BYTES"] = str(hard_limit + 1)
            os.environ["EDIT_ROOM_MAX_ASSET_STORE_BYTES"] = str(hard_limit + 1)
            payload = b"synthetic asset bytes"
            try:
                status, status_payload = self.request("/v1/status", token=self.token)
                self.assertEqual(status, 200)
                self.assertNotIn("bounded_digest_verified_asset_ingest",
                                 status_payload["capabilities"])
                status, error = self.binary_request(
                    "/v1/assets/CONTENT_001/clip.mp4", payload,
                    token=self.token, digest=hashlib.sha256(payload).hexdigest(),
                )
                self.assertEqual(status, 503)
                self.assertEqual(error["error"], "asset_ingest_not_configured")
                self.assertEqual(list(Path(root).iterdir()), [])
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



if __name__ == "__main__":
    unittest.main()
