"""Synthetic compatibility check for the three packaged A3 skills."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CHECK = r'''
import json, sys, tempfile
from datetime import datetime, timezone
from pathlib import Path
root = Path.cwd()
s = root / ".agents/skills"
s1, s2, s3 = (s / "a3-editorial-intelligence", s / "a3-ffmpeg-execution",
              s / "a3-content-registry-delivery")
sys.path[:0] = [str(s1 / "scripts"), str(s2 / "scripts"),
                str(s3 / "scripts"), str(s3 / "tests")]
from validate_decision import validate as validate01
from editorial_validation import validate as validate02
from input_identity import validate_set
from test_delivery import FakeGoogle, config, fixture
from deliver import run
d1 = json.loads((s1 / "evaluation/v5.3-reference-decision.json").read_text())
d2 = json.loads((s2 / "examples/v5.3-reference-decision.json").read_text())
assert not validate01(d1) and not validate02(d2)
with tempfile.TemporaryDirectory() as td:
 p = Path(td); data = validate_set(fixture(p), p); cfg = config()
 cfg.update(accounts=[f"SYNTHETIC_ACCOUNT_{i}" for i in range(1,5)],
            accounts_verified=True, account_source_reference="synthetic fixture only")
 api = FakeGoogle(data); api.accounts = cfg["accounts"]
 result = run("plan", data, cfg, p/"plan-state.json", api,
              datetime(2027,1,8,8,tzinfo=timezone.utc), None, None)
 assert result["target_date"] == "2027-01-11" and len(result["records"]) == 16
 assert api.uploads == 0 and api.appends == 0
 print(json.dumps({"skill01":"PASS","skill02_decision_contract":"PASS",
                   "skill03_receipt_input":"PASS","plan":"PASS",
                   "records_planned":16,"external_writes":0,
                   "fixture":"package synthetic fixtures only"}))
'''


class ThreeSkillSyntheticTests(unittest.TestCase):
    def test_decision_receipts_and_delivery_plan_contract(self):
        result = subprocess.run(
            [sys.executable, "-c", CHECK], cwd=ROOT, check=True,
            capture_output=True, text=True)
        evidence = json.loads(result.stdout)
        self.assertEqual(evidence["records_planned"], 16)
        self.assertEqual(evidence["external_writes"], 0)
        self.assertEqual(evidence["fixture"], "package synthetic fixtures only")


if __name__ == "__main__":
    unittest.main()
