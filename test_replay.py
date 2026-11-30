import copy
import unittest

from replay import compare

BASE = {
    "scenario_id": "renew",
    "inputs": {"intent_id": "r1"},
    "initial_state": {"paused_subscriptions": []},
    "response": {"status": 200, "message": "old"},
    "events": [
        {"type": "charge_succeeded", "intent_id": "r1", "subscription_id": "s1"}
    ],
    "final_state": {"charges": 1},
}


class ReplayTests(unittest.TestCase):
    def test_identical(self):
        self.assertEqual(compare(BASE, BASE, {})["decision"], "passed")

    def test_approved_leaf_change(self):
        new = copy.deepcopy(BASE)
        new["response"]["message"] = "new"
        policy = {
            "permitted": [
                {"path": "/response/message", "before": "old", "after": "new"}
            ]
        }
        self.assertEqual(compare(BASE, new, policy)["decision"], "passed")
        new["response"]["status"] = 500
        self.assertEqual(compare(BASE, new, policy)["decision"], "blocked")

    def test_duplicate_event_not_erased(self):
        new = copy.deepcopy(BASE)
        new["events"] += new["events"]
        result = compare(BASE, new, {"unordered_events": True})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["candidate_violations"][0]["count"], 2)

    def test_same_bug_in_both(self):
        bad = copy.deepcopy(BASE)
        bad["initial_state"]["paused_subscriptions"] = ["s1"]
        result = compare(bad, bad, {})
        self.assertEqual(result["replay"], "matches_policy")
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(
            result["candidate_violations"][0]["rule"], "no_charge_while_paused"
        )

    def test_order_can_matter(self):
        base = copy.deepcopy(BASE)
        base["events"].insert(
            0, {"type": "subscription_paused", "subscription_id": "s1"}
        )
        base["events"].insert(
            1, {"type": "subscription_resumed", "subscription_id": "s1"}
        )
        new = copy.deepcopy(base)
        new["events"][1], new["events"][2] = new["events"][2], new["events"][1]
        result = compare(base, new, {"unordered_events": True})
        self.assertEqual(result["replay"], "matches_policy")
        self.assertEqual(result["decision"], "blocked")

    def test_missing_and_null_differ(self):
        new = copy.deepcopy(BASE)
        new["response"]["optional"] = None
        result = compare(BASE, new, {})
        self.assertFalse(result["differences"][0]["before_present"])
        self.assertEqual(result["decision"], "blocked")

    def test_inputs_and_initial_state_must_match(self):
        new = copy.deepcopy(BASE)
        new["inputs"]["intent_id"] = "r2"
        with self.assertRaises(ValueError):
            compare(BASE, new, {})

    def test_prior_charge_must_not_repeat(self):
        bad = copy.deepcopy(BASE)
        bad["initial_state"]["charged_intents"] = ["r1"]
        result = compare(bad, bad, {})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["candidate_violations"][0]["count"], 2)

    def test_no_permitted_event_change(self):
        with self.assertRaises(ValueError):
            compare(
                BASE,
                BASE,
                {
                    "permitted": [
                        {"path": "/events/0/type", "before": "x", "after": "y"}
                    ]
                },
            )

    def test_bool_not_integer(self):
        new = copy.deepcopy(BASE)
        new["final_state"]["charges"] = True
        self.assertEqual(compare(BASE, new, {})["decision"], "blocked")


if __name__ == "__main__":
    unittest.main()
