import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from capture import execute
from replay import compare


class CaptureTests(unittest.TestCase):
    def test_cli_blocks_identical_recordings_missing_charge_evidence(self):
        inputs = {
            "scenario_id": "missing-evidence",
            "operations": [
                {"type": "renew", "subscription_id": "s1", "intent_id": "r1"},
                {"type": "renew", "subscription_id": "s1", "intent_id": "r2"},
            ],
        }
        recording = execute(inputs, {})
        first, second = recording["events"]
        cases = (
            ("missing event", [first], 2),
            ("missing event with matching count", [first], 1),
            (
                "wrong intent with matching count",
                [first, {**second, "intent_id": "r3"}],
                2,
            ),
        )
        expected = {"rule": "missing_charge_evidence", "intent_id": "r2"}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "recording.json"
            for name, events, count in cases:
                with self.subTest(name=name):
                    corrupted = {
                        **recording,
                        "events": events,
                        "final_state": {
                            **recording["final_state"],
                            "new_charges": count,
                        },
                    }
                    path.write_text(json.dumps(corrupted), encoding="utf-8")
                    result = subprocess.run(
                        [sys.executable, "replay.py", str(path), str(path)],
                        cwd=Path(__file__).resolve().parent,
                        check=False,
                        capture_output=True,
                        text=True,
                    )
                    self.assertEqual(
                        result.returncode, 1, result.stdout + result.stderr
                    )
                    report = json.loads(result.stdout)
                    self.assertEqual(report["replay"], "matches_policy")
                    self.assertEqual(report["decision"], "blocked")
                    self.assertIn(expected, report["baseline_violations"])
                    self.assertIn(expected, report["candidate_violations"])

    def test_idempotent_retry_needs_only_one_event_for_each_new_intent(self):
        op = {"type": "renew", "subscription_id": "s1", "intent_id": "r1"}
        inputs = {"scenario_id": "retry", "operations": [op, op]}
        for initial_intents, expected_events in [([], 1), (["r1"], 0)]:
            with self.subTest(initial_intents=initial_intents):
                recording = execute(inputs, {"charged_intents": initial_intents})
                self.assertEqual(len(recording["events"]), expected_events)
                self.assertEqual(
                    compare(recording, recording, {})["decision"], "passed"
                )

    def test_duplicate_retry_is_observable(self):
        op = {"type": "renew", "subscription_id": "s1", "intent_id": "r1"}
        inputs = {"scenario_id": "retry", "operations": [op, op]}
        baseline = execute(inputs, {})
        candidate = execute(inputs, {}, "duplicate")
        self.assertEqual(baseline["final_state"]["new_charges"], 1)
        self.assertEqual(candidate["final_state"]["new_charges"], 2)
        self.assertEqual(compare(baseline, candidate, {})["decision"], "blocked")

    def test_shared_bug_after_pause(self):
        inputs = {
            "scenario_id": "paused",
            "operations": [
                {"type": "pause", "subscription_id": "s1"},
                {"type": "renew", "subscription_id": "s1", "intent_id": "r1"},
            ],
        }
        bad = execute(inputs, {}, "ignore_pause")
        result = compare(bad, bad, {})
        self.assertEqual(result["replay"], "matches_policy")
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(
            compare(execute(inputs, {}), execute(inputs, {}), {})["decision"], "passed"
        )

    def test_resume_permits_new_charge(self):
        inputs = {
            "scenario_id": "resume",
            "operations": [
                {"type": "resume", "subscription_id": "s1"},
                {"type": "renew", "subscription_id": "s1", "intent_id": "r1"},
            ],
        }
        baseline = execute(inputs, {"paused_subscriptions": ["s1"]})
        self.assertEqual(compare(baseline, baseline, {})["decision"], "passed")


if __name__ == "__main__":
    unittest.main()
