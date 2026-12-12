import copy
import json
import pathlib
import subprocess
import sys
import tempfile
import unittest

from durable import application, capture, create_fixture, read_rows, request
from replay import compare


class DurableReplayTests(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = pathlib.Path(scratch.name)

    def test_lost_ack_is_committed_and_retry_does_not_duplicate(self):
        root = self.root / "run"
        create_fixture(root)
        result = request(application(root, True, False), "retry")
        self.assertEqual(result["status"], 503)
        self.assertEqual(read_rows(root / "provider.db", "receipts"), [["retry", 1]])
        self.assertEqual(read_rows(root / "app.db", "renewals"), [])

        result = request(application(root, False, False), "retry")
        self.assertEqual(result, {"status": 200, "payload": {"receipt": 1}})
        self.assertEqual(read_rows(root / "provider.db", "receipts"), [["retry", 1]])
        self.assertEqual(read_rows(root / "app.db", "outbox"), [["retry", 1]])

    def test_same_response_statuses_can_hide_an_unexplained_effect(self):
        base = capture(self.root / "reference")
        candidate = capture(self.root / "bad", duplicate=True)
        self.assertEqual(
            [row["status"] for row in base["response"]["results"]],
            [row["status"] for row in candidate["response"]["results"]],
        )
        self.assertEqual(compare(base, base, {})["decision"], "passed")
        self.assertEqual(compare(base, candidate, {})["decision"], "blocked")
        shared_failure = compare(candidate, candidate, {})
        self.assertEqual(shared_failure["replay"], "matches_policy")
        self.assertEqual(shared_failure["decision"], "blocked")
        self.assertIn(
            "duplicate_provider_receipt",
            {entry["rule"] for entry in shared_failure["candidate_violations"]},
        )

    def test_three_agreeing_observers_still_require_the_expected_renewal(self):
        candidate = capture(self.root / "reference")
        candidate["observations"] = {"provider": [], "renewals": [], "outbox": []}
        result = compare(candidate, candidate, {})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(
            result["candidate_violations"][0]["rule"], "expected_intents_observed"
        )

    def test_missing_or_malformed_effect_observer_is_not_a_pass(self):
        base = capture(self.root / "reference")
        candidate = copy.deepcopy(base)
        missing_file = self.root / "unavailable.db"
        candidate["observations"]["provider"] = read_rows(missing_file, "receipts")
        self.assertFalse(missing_file.exists())
        result = compare(base, candidate, {})
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(
            result["unavailable_observations"], {"candidate": ["provider"]}
        )

        candidate["observations"]["provider"] = [["renewal-01", True]]
        self.assertEqual(compare(base, candidate, {})["decision"], "inconclusive")

    def test_explicit_state_difference_cannot_waive_charge_invariant(self):
        base = capture(self.root / "reference")
        base["final_state"]["charges"] = 0
        candidate = copy.deepcopy(base)
        candidate["final_state"]["charges"] = 1
        rule = {"path": "/final_state/charges", "before": 0, "after": 1}
        result = compare(base, candidate, {"permitted": [rule]})
        self.assertEqual(result["replay"], "matches_policy")
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(
            result["candidate_violations"][0]["rule"], "charge_count_matches_events"
        )

    def test_cli_returns_a_failure_with_a_reproducible_report(self):
        script = pathlib.Path(__file__).with_name("durable.py")
        result = subprocess.run(
            [sys.executable, str(script), str(self.root / "replay"), "--duplicate"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["decision"], "blocked")


if __name__ == "__main__":
    unittest.main()
