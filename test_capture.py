import unittest

from capture import execute
from replay import compare


class CaptureTests(unittest.TestCase):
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
