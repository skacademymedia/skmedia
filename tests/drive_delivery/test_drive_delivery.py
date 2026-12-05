import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
from a3_cce_edit_room.drive_delivery import (  # noqa: E402
    DRIVE_SCOPE,
    DriveConflict,
    DriveDeliveryError,
    GoogleDriveDelivery,
    HttpResponse,
    UploadInterrupted,
)


class FakeAuth:
    def __init__(self):
        self.scopes = []

    def access_token(self, scopes):
        self.scopes.append(scopes)
        return "mock-only-bearer"


class FakeTransport:
    def __init__(self, handler):
        self.handler = handler
        self.requests = []

    def request(self, method, url, headers, body, **kwargs):
        request = {"method": method, "url": url, "headers": dict(headers), "body": body, **kwargs}
        self.requests.append(request)
        return self.handler(request)


def response(status, payload=b"", headers=None):
    if isinstance(payload, dict):
        payload = json.dumps(payload).encode()
    return HttpResponse(status, headers or {}, payload)


class DriveDeliveryTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        os.chmod(self.root, 0o700)
        self.local = self.root / "approved.mp4"
        self.data = b"fixture-media-bytes-for-digest-verification"
        self.local.write_bytes(self.data)
        self.sha = hashlib.sha256(self.data).hexdigest()
        self.db = self.root / "receipts.sqlite3"
        self.auth = FakeAuth()
        self.upload_id = "content-1-style-1-rev-abc"
        self.identity_props = {
            "a3UploadId": self.upload_id,
            "a3ContentId": "CONTENT_001",
            "a3StyleId": "STYLE_01",
            "a3EditRevision": "rev-abc",
            "a3Sha256": self.sha,
        }

    def tearDown(self):
        self.temp.cleanup()

    def args(self):
        return {
            "upload_id": self.upload_id,
            "local_file": self.local,
            "name": "CONTENT_001_STYLE_01_rev-abc.mp4",
            "folder_id": "authorized-folder-123",
            "content_id": "CONTENT_001",
            "style_id": "STYLE_01",
            "edit_revision": "rev-abc",
            "expected_sha256": self.sha,
        }

    def metadata(self, file_id="drive-file-1", data=None):
        payload = self.data if data is None else data
        return {
            "id": file_id,
            "name": self.args()["name"],
            "mimeType": "video/mp4",
            "size": str(len(payload)),
            "parents": ["authorized-folder-123"],
            "appProperties": dict(self.identity_props),
            "trashed": False,
        }

    def media_response(self, request, data=None):
        data = self.data if data is None else data
        range_header = request["headers"]["Range"]
        start, end = map(int, range_header.removeprefix("bytes=").split("-"))
        return HttpResponse(206, {"Content-Range": f"bytes {start}-{end}/{len(data)}"}, data[start:end + 1])

    def test_fresh_upload_is_resumable_bound_and_byte_verified(self):
        seen_metadata = []

        def handler(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": []})
            if req["method"] == "POST" and parsed.path == "/upload/drive/v3/files":
                body = json.loads(req["body"])
                seen_metadata.append(body)
                return response(200, b"", {"Location": "https://www.googleapis.com/upload/session/mock-session"})
            if req["method"] == "PUT" and parsed.path == "/upload/session/mock-session":
                self.assertEqual(req["headers"]["Content-Range"], f"bytes 0-{len(self.data)-1}/{len(self.data)}")
                self.assertEqual(req["body"], self.data)
                return response(200, {"id": "drive-file-1"})
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1" and parse_qs(parsed.query).get("alt") is None:
                return response(200, self.metadata())
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1":
                return self.media_response(req)
            self.fail(f"unexpected mocked request: {req['method']} {parsed.path}")

        transport = FakeTransport(handler)
        client = GoogleDriveDelivery(self.auth, transport, self.db, output_root=self.root,
                                     chunk_size=256 * 1024)
        receipt = client.deliver(**self.args())

        self.assertEqual(receipt.status, "accepted")
        self.assertEqual(receipt.drive_file_id, "drive-file-1")
        self.assertEqual(receipt.sha256, self.sha)
        self.assertEqual(self.auth.scopes, [(DRIVE_SCOPE,)] * len(transport.requests))
        self.assertEqual(len(seen_metadata), 1)
        self.assertEqual(seen_metadata[0]["parents"], ["authorized-folder-123"])
        self.assertEqual(seen_metadata[0]["appProperties"], self.identity_props)
        self.assertNotIn("permissions", seen_metadata[0])
        self.assertEqual(os.stat(self.db).st_mode & 0o777, 0o600)
        with sqlite3.connect(self.db) as db:
            row = db.execute("SELECT status,drive_file_id,expected_sha256 FROM uploads").fetchone()
        self.assertEqual(row, ("accepted", "drive-file-1", self.sha))

    def test_concurrent_same_identity_serializes_reconciliation_and_upload(self):
        remote = {"files": []}
        sessions = {"count": 0}

        def handler(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": list(remote["files"]), "nextPageToken": None})
            if req["method"] == "POST" and parsed.path == "/upload/drive/v3/files":
                sessions["count"] += 1
                time.sleep(0.05)
                return response(200, b"", {"Location": "https://www.googleapis.com/upload/session/concurrent"})
            if req["method"] == "PUT" and parsed.path == "/upload/session/concurrent":
                remote["files"] = [{"id": "drive-file-1", "appProperties": dict(self.identity_props)}]
                return response(200, {"id": "drive-file-1"})
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1" and "Range" not in req["headers"]:
                return response(200, self.metadata())
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1":
                return self.media_response(req)
            self.fail(f"unexpected concurrent mock request: {req['method']} {parsed.path}")

        transport = FakeTransport(handler)
        client = GoogleDriveDelivery(self.auth, transport, self.db,
                                     output_root=self.root, chunk_size=256 * 1024)
        barrier = threading.Barrier(3)
        receipts = []
        errors = []

        def upload():
            barrier.wait()
            try:
                receipts.append(client.deliver(**self.args()))
            except Exception as exc:  # captured to assert worker-thread outcomes
                errors.append(exc)

        workers = [threading.Thread(target=upload) for _ in range(2)]
        for worker in workers:
            worker.start()
        barrier.wait()
        for worker in workers:
            worker.join(timeout=5)
        self.assertFalse(any(worker.is_alive() for worker in workers))
        self.assertEqual(errors, [])
        self.assertEqual(len(receipts), 2)
        self.assertTrue(all(receipt.drive_file_id == "drive-file-1" for receipt in receipts))
        self.assertEqual(sessions["count"], 1)
        before = len(transport.requests)
        with self.assertRaises(DriveConflict):
            client.deliver(**dict(self.args(), upload_id="different-upload-id"))
        self.assertEqual(len(transport.requests), before)

    def test_existing_matching_identity_is_verified_and_reused(self):
        def handler(req):
            parsed = urlsplit(req["url"])
            if parsed.path == "/drive/v3/files" and req["method"] == "GET":
                return response(200, {"files": [{"id": "drive-file-1", "appProperties": self.identity_props}]})
            if parsed.path == "/drive/v3/files/drive-file-1" and req["method"] == "GET" and "Range" not in req["headers"]:
                return response(200, self.metadata())
            if parsed.path == "/drive/v3/files/drive-file-1" and req["method"] == "GET":
                return self.media_response(req)
            self.fail(f"duplicate reconciliation must not upload: {req['method']} {parsed.path}")

        transport = FakeTransport(handler)
        receipt = GoogleDriveDelivery(self.auth, transport, self.db,
                                      output_root=self.root).deliver(**self.args())
        self.assertEqual(receipt.status, "accepted")
        self.assertFalse(any(req["method"] in ("POST", "PUT") for req in transport.requests))

    def test_interruption_reconciles_session_offset_before_resuming(self):
        upload_attempt = {"count": 0}

        def handler(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": []})
            if req["method"] == "POST":
                return response(200, b"", {"Location": "https://www.googleapis.com/upload/session/restartable"})
            if req["method"] == "PUT" and parsed.path == "/upload/session/restartable":
                content_range = req["headers"]["Content-Range"]
                if content_range.startswith("bytes */"):
                    return response(308, b"", {"Range": "bytes=0-4"})
                upload_attempt["count"] += 1
                if upload_attempt["count"] == 1:
                    raise UploadInterrupted("mock transport lost response")
                self.assertEqual(content_range, f"bytes 5-{len(self.data)-1}/{len(self.data)}")
                self.assertEqual(req["body"], self.data[5:])
                return response(200, {"id": "drive-file-1"})
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1" and "Range" not in req["headers"]:
                return response(200, self.metadata())
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1":
                return self.media_response(req)
            self.fail(f"unexpected mocked request: {req['method']} {parsed.path}")

        transport = FakeTransport(handler)
        client = GoogleDriveDelivery(self.auth, transport, self.db, output_root=self.root,
                                     chunk_size=256 * 1024)
        with self.assertRaises(UploadInterrupted):
            client.deliver(**self.args())
        with sqlite3.connect(self.db) as db:
            row = db.execute("SELECT status,session_url FROM uploads").fetchone()
        self.assertEqual(row[0], "interrupted")
        self.assertEqual(row[1], "https://www.googleapis.com/upload/session/restartable")

        receipt = client.deliver(**self.args())
        self.assertEqual(receipt.status, "accepted")
        ranges = [r["headers"].get("Content-Range") for r in transport.requests if r["method"] == "PUT"]
        self.assertIn(f"bytes */{len(self.data)}", ranges)
        self.assertIn(f"bytes 5-{len(self.data)-1}/{len(self.data)}", ranges)

    def test_duplicate_drive_identity_is_a_conflict(self):
        def handler(req):
            if req["method"] == "GET" and urlsplit(req["url"]).path == "/drive/v3/files":
                return response(200, {"files": [
                    {"id": "file-a", "appProperties": self.identity_props},
                    {"id": "file-b", "appProperties": self.identity_props},
                ]})
            self.fail("duplicate conflict must stop before upload")

        transport = FakeTransport(handler)
        client = GoogleDriveDelivery(self.auth, transport, self.db, output_root=self.root)
        with self.assertRaises(DriveConflict):
            client.deliver(**self.args())
        self.assertFalse(any(r["method"] == "POST" for r in transport.requests))

    def test_same_content_style_revision_under_another_upload_id_conflicts(self):
        other_props = dict(self.identity_props)
        other_props["a3UploadId"] = "different-upload-id"

        def handler(req):
            if req["method"] == "GET" and urlsplit(req["url"]).path == "/drive/v3/files":
                return response(200, {"files": [{"id": "old-file", "appProperties": other_props}]})
            self.fail("identity collision must stop before creating a resumable session")

        transport = FakeTransport(handler)
        with self.assertRaises(DriveConflict):
            GoogleDriveDelivery(self.auth, transport, self.db,
                                output_root=self.root).deliver(**self.args())
        self.assertFalse(any(req["method"] == "POST" for req in transport.requests))

    def test_acknowledged_chunks_persist_and_resume_from_server_offset(self):
        chunk = 256 * 1024
        large_data = b"v" * (chunk * 2 + 123)
        self.local.write_bytes(large_data)
        self.sha = hashlib.sha256(large_data).hexdigest()
        self.identity_props["a3Sha256"] = self.sha
        args = self.args()
        args["expected_sha256"] = self.sha
        upload_chunks = {"calls": 0}
        post_calls = {"count": 0}

        def handler(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": []})
            if req["method"] == "POST":
                post_calls["count"] += 1
                return response(200, b"", {"Location": "https://www.googleapis.com/upload/session/multi"})
            if req["method"] == "PUT" and parsed.path == "/upload/session/multi":
                content_range = req["headers"]["Content-Range"]
                if content_range == f"bytes */{len(large_data)}":
                    return response(308, b"", {"Range": f"bytes=0-{chunk-1}"})
                if content_range.startswith("bytes 0-"):
                    self.assertEqual(req["body"], large_data[:chunk])
                    return response(308, b"", {"Range": f"bytes=0-{chunk-1}"})
                if content_range.startswith(f"bytes {chunk}-"):
                    upload_chunks["calls"] += 1
                    if upload_chunks["calls"] == 1:
                        raise UploadInterrupted("mock interruption after first acknowledged chunk")
                    self.assertEqual(req["body"], large_data[chunk:chunk * 2])
                    return response(308, b"", {"Range": f"bytes=0-{chunk * 2 - 1}"})
                if content_range.startswith(f"bytes {chunk * 2}-"):
                    self.assertEqual(req["body"], large_data[chunk * 2:])
                    return response(200, {"id": "drive-file-1"})
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1" and "Range" not in req["headers"]:
                return response(200, self.metadata(data=large_data))
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1":
                return self.media_response(req, data=large_data)
            self.fail(f"unexpected mocked request: {req['method']} {parsed.path}")

        transport = FakeTransport(handler)
        client = GoogleDriveDelivery(self.auth, transport, self.db, output_root=self.root,
                                     chunk_size=chunk)
        with self.assertRaises(UploadInterrupted):
            client.deliver(**args)
        with sqlite3.connect(self.db) as db:
            row = db.execute("SELECT acknowledged_bytes,status FROM uploads").fetchone()
        self.assertEqual(row, (chunk, "interrupted"))

        receipt = client.deliver(**args)
        self.assertEqual(receipt.status, "accepted")
        self.assertEqual(post_calls["count"], 1)
        probe_ranges = [r["headers"].get("Content-Range") for r in transport.requests if r["method"] == "PUT"]
        self.assertIn(f"bytes */{len(large_data)}", probe_ranges)
        self.assertFalse(any(value and value.startswith("bytes 0-") for value in probe_ranges[1:]))

    def test_incomplete_drive_search_blocks_duplicate_sensitive_upload(self):
        def handler(req):
            if req["method"] == "GET" and urlsplit(req["url"]).path == "/drive/v3/files":
                return response(200, {"files": [], "incompleteSearch": True})
            self.fail("an incomplete duplicate search must stop before upload")

        transport = FakeTransport(handler)
        with self.assertRaises(DriveDeliveryError):
            GoogleDriveDelivery(self.auth, transport, self.db,
                                output_root=self.root).deliver(**self.args())
        self.assertFalse(any(req["method"] == "POST" for req in transport.requests))

    def test_untrusted_resumable_location_is_rejected_before_chunk_transfer(self):
        def handler(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": []})
            if req["method"] == "POST":
                return response(200, b"", {"Location": "https://uploads.attacker.example/session"})
            self.fail("off-host resumable URL must never receive file bytes")

        transport = FakeTransport(handler)
        with self.assertRaises(DriveDeliveryError):
            GoogleDriveDelivery(self.auth, transport, self.db,
                                output_root=self.root).deliver(**self.args())
        self.assertFalse(any(req["method"] == "PUT" for req in transport.requests))

    def test_local_digest_mismatch_is_rejected_before_network(self):
        transport = FakeTransport(lambda req: self.fail("must not call transport"))
        client = GoogleDriveDelivery(self.auth, transport, self.db, output_root=self.root)
        args = self.args()
        args["expected_sha256"] = "0" * 64
        with self.assertRaises(DriveConflict):
            client.deliver(**args)
        self.assertEqual(transport.requests, [])

    def test_wrong_downloaded_bytes_fail_acceptance(self):
        wrong = b"x" * len(self.data)

        def handler(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": [{"id": "drive-file-1", "appProperties": self.identity_props}]})
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1" and "Range" not in req["headers"]:
                return response(200, self.metadata(data=wrong))
            if req["method"] == "GET" and parsed.path == "/drive/v3/files/drive-file-1":
                return self.media_response(req, data=wrong)
            self.fail("expected only remote read/verification calls")

        client = GoogleDriveDelivery(self.auth, FakeTransport(handler), self.db,
                                     output_root=self.root)
        with self.assertRaises(DriveConflict):
            client.deliver(**self.args())
        with sqlite3.connect(self.db) as db:
            status = db.execute("SELECT status FROM uploads").fetchone()[0]
        self.assertEqual(status, "conflict")

    def test_upload_id_cannot_be_rebound_to_another_revision(self):
        def interrupted(req):
            parsed = urlsplit(req["url"])
            if req["method"] == "GET" and parsed.path == "/drive/v3/files":
                return response(200, {"files": []})
            if req["method"] == "POST":
                return response(200, b"", {"Location": "https://www.googleapis.com/upload/session/restartable"})
            if req["method"] == "PUT":
                raise UploadInterrupted("mock interruption")
            self.fail("unexpected request")

        client = GoogleDriveDelivery(self.auth, FakeTransport(interrupted), self.db,
                                     output_root=self.root)
        with self.assertRaises(UploadInterrupted):
            client.deliver(**self.args())
        changed = self.args()
        changed["edit_revision"] = "different-revision"
        with self.assertRaises(DriveConflict):
            client.deliver(**changed)


if __name__ == "__main__":
    unittest.main()
