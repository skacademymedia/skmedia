"""Batch execution is explicit, sequential and stops on external failures."""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from delivery_receipt import atomic_json
from deliver_batch import batch_jobs, execute_batch


class BatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.manifest = self.root / "batch.json"
        self.jobs = []
        for i in range(2):
            atomic_json(self.root / f"input{i}.json", {"content_id": f"C{i}", "offer_id": f"O{i}"})
            atomic_json(self.root / f"config{i}.json", {})
            self.jobs.append({"input": f"input{i}.json", "config": f"config{i}.json", "state": f"state{i}.json"})
        self.save()

    def save(self):
        atomic_json(self.manifest, {"schema_version": "a3-content-delivery-batch/v1", "jobs": self.jobs})

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_requires_explicit_authorization(self):
        with self.assertRaises(ValueError):
            batch_jobs(self.manifest, "deliver", False)

    def test_duplicate_state_rejected(self):
        self.jobs[1]["state"] = self.jobs[0]["state"]
        self.save()
        with self.assertRaises(ValueError):
            batch_jobs(self.manifest, "plan", False)

    def test_external_failure_stops_batch(self):
        calls = []
        def invoke(command, **kwargs):
            calls.append(command)
            return SimpleNamespace(returncode=1, stdout="", stderr='{"state":"NEEDS_REVIEW"}')
        result = execute_batch(self.manifest, "plan", invoke=invoke)
        self.assertEqual((len(calls), result["processed"], result["requested"]), (1, 1, 2))

    def test_skip_invalid_inputs_only_when_requested(self):
        def unexpected(*args, **kwargs):
            raise AssertionError("Invalid inputs must not reach the external executor")
        result = execute_batch(self.manifest, "plan", invoke=unexpected, skip_invalid=True)
        self.assertEqual(result["processed"], 2)
        self.assertEqual({r["result"]["state"] for r in result["results"]}, {"INPUT_PENDING"})


if __name__ == "__main__":
    unittest.main()
