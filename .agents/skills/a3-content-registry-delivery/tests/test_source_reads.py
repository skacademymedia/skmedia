"""Check bounded source reads and physical row alignment."""
import sys
import unittest
import urllib.parse
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from google_adapter import GoogleAPI


class SourceReadTests(unittest.TestCase):
    def test_selected_columns_preserve_row_positions(self):
        class Stub(GoogleAPI):
            def spreadsheet(self, sid, tab):
                return {}, {"sheetId": 7, "gridProperties": {"rowCount": 4, "columnCount": 3}}

            def request(self, method, url, **kwargs):
                if "/values/" in url:
                    return {"values": [["OFFER_ID", "UNUSED", "CONTENT_ID"]]}, {}
                self.query = urllib.parse.parse_qs(urllib.parse.urlsplit(url).query)
                return {"valueRanges": [{"values": [["c1"], [], ["c3"]]},
                                        {"values": [["o1"], ["o2"]]}]}, {}

        api = Stub()
        _, sheet, rows = api.select_table("synthetic_sheet_01", "Sheet1", ("CONTENT_ID", "OFFER_ID"))
        self.assertEqual(sheet["sheetId"], 7)
        self.assertEqual(rows, [["CONTENT_ID", "OFFER_ID"], ["c1", "o1"], ["", "o2"], ["c3", ""]])
        self.assertEqual(api.query["ranges"], ["'Sheet1'!C2:C4", "'Sheet1'!A2:A4"])

    def test_duplicate_header_rejected_before_column_read(self):
        class Stub(GoogleAPI):
            def spreadsheet(self, sid, tab):
                return {}, {"gridProperties": {"rowCount": 4, "columnCount": 3}}

            def request(self, method, url, **kwargs):
                return {"values": [["CONTENT_ID", "CONTENT_ID", "OFFER_ID"]]}, {}

        with self.assertRaises(ValueError):
            Stub().select_table("synthetic_sheet_01", "Sheet1", ("CONTENT_ID", "OFFER_ID"))


if __name__ == "__main__":
    unittest.main()
