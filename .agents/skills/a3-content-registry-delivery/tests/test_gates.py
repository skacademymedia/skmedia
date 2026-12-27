"""Verify account, status and authorization gates without external writes."""
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from test_delivery import FakeGoogle, config, fixture
from deliver import check_accounts, run
from input_identity import validate_set


class GateTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name)
        self.data = validate_set(fixture(self.path), self.path)
        self.cfg = config()
        self.api = FakeGoogle(self.data)
        self.clock = datetime(2027, 1, 8, 8, tzinfo=timezone.utc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_account_rejected(self):
        self.api.accounts.pop()
        with self.assertRaises(ValueError):
            check_accounts(self.api, self.cfg["accounts"])

    def test_duplicate_account_rejected(self):
        self.api.accounts.append(self.api.accounts[0])
        with self.assertRaises(ValueError):
            check_accounts(self.api, self.cfg["accounts"])

    def test_unrecognized_downstream_status_preserved(self):
        state = self.path / "journal.json"
        run("deliver", self.data, self.cfg, state, self.api, self.clock, "synthetic", lambda: None)
        self.api.rows[0]["STATUS"] = "UNRECOGNIZED"
        with self.assertRaises(ValueError):
            run("deliver", self.data, self.cfg, state, self.api, self.clock, "synthetic", lambda: None)
        self.assertEqual(self.api.rows[0]["STATUS"], "UNRECOGNIZED")
        self.assertEqual(self.api.appends, 1)

    def test_authorization_rechecked_before_registry_write(self):
        calls = []
        def guard():
            calls.append(True)
            if len(calls) == 5:
                raise ValueError("Synthetic authorization expired")
        with self.assertRaises(ValueError):
            run("deliver", self.data, self.cfg, self.path / "journal.json", self.api, self.clock,
                "synthetic", guard)
        self.assertEqual(self.api.uploads, 4)
        self.assertEqual(self.api.appends, 0)


if __name__ == "__main__":
    unittest.main()
