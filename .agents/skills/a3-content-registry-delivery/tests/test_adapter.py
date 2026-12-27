"""Exercise the actual Google adapter with a synthetic HTTP boundary."""
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from deliver import DEST, FOLDER
from google_adapter import GoogleAPI, GoogleError
from registry_records import HEADERS


class AdapterTests(unittest.TestCase):
    def test_upload_queries_same_session_after_lost_chunk(self):
        class UploadStub(GoogleAPI):
            def __init__(self):
                self.calls = []

            def request(self, method, url, body=None, headers=None, **kwargs):
                self.calls.append((method, headers or {}))
                if method == "POST":
                    return {}, {"Location": "https://www.googleapis.com/upload/drive/v3/files?upload_id=synthetic"}
                if len(self.calls) == 2:
                    raise GoogleError("synthetic timeout")
                if headers["Content-Range"].startswith("bytes */"):
                    return {}, {"__http_status__": 308, "Range": "bytes=0-262143"}
                return {}, {"__http_status__": 200}

        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "test.mp4"
            path.write_bytes(b"x" * 300000)
            api = UploadStub()
            api.upload(path, "synthetic_id_01", FOLDER, "key", "a" * 64, "test.mp4")
            self.assertEqual(len(api.calls), 4)
            self.assertEqual(api.calls[2][1]["Content-Range"], "bytes */300000")
            self.assertEqual(api.calls[3][1]["Content-Range"], "bytes 262144-299999/300000")

    def test_append_uses_native_date_time_and_mapped_headers(self):
        class AppendStub(GoogleAPI):
            def request(self, method, url, body=None, **kwargs):
                self.body = body
                return {}, {}

        api = AppendStub()
        row = {h: "" for h in HEADERS}
        row.update(CONTENT_DATE="2027-01-11", POSTING_TIME="15:00")
        headers = list(reversed(HEADERS))
        api.append_records(DEST, 0, headers, [row])
        cells = api.body["requests"][0]["appendCells"]["rows"][0]["values"]
        self.assertEqual(cells[headers.index("POSTING_TIME")]["userEnteredValue"]["numberValue"], 15 / 24)
        self.assertEqual(cells[headers.index("CONTENT_DATE")]["userEnteredFormat"]["numberFormat"]["type"], "DATE")

    def test_display_mismatch_is_detected(self):
        class DisplayStub(GoogleAPI):
            def request(self, method, url, **kwargs):
                return {"valueRanges": [{"values": [["2027-01-11"]]}, {"values": [["12:00"]]}]}, {}

        row = dict(zip(HEADERS, ["c", "a", "o", "STYLE_01", "2027-01-11", "09:00"] + [""] * 9))
        with self.assertRaises(ValueError):
            DisplayStub().verify_display(DEST, "Sheet1", list(HEADERS),
                [{"row": 2, "key": ("c", "o", "STYLE_01", "a")}], [row])


if __name__ == "__main__":
    unittest.main()
