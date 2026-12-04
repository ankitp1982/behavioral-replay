import unittest
from copy import deepcopy

from replay import compare, reconcile


class ReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.scenario = {
            "scenario_id": "renewal",
            "inputs": {"expected_intents": ["r1"]},
            "initial_state": {},
            "response": {},
            "events": [],
            "final_state": {},
            "observations": {
                "provider": [["r1", 1]],
                "renewals": [["r1", 1]],
                "outbox": [["r1", 1]],
            },
        }

    def test_duplicate_outbox_row_cannot_be_erased_by_set_comparison(self):
        self.scenario["observations"]["outbox"].append(["r1", 1])
        unavailable, failures = reconcile(self.scenario)
        self.assertEqual(unavailable, [])
        self.assertEqual(
            failures,
            [
                {
                    "rule": "receipt_reconciliation",
                    "source": "outbox",
                    "missing": [],
                    "unexpected": [["r1", 1]],
                }
            ],
        )

    def test_same_intent_with_wrong_receipt_is_detected(self):
        self.scenario["observations"]["renewals"] = [["r1", 2]]
        result = compare(self.scenario, self.scenario, {})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["candidate_violations"][0]["missing"], [["r1", 1]])
        self.assertEqual(result["candidate_violations"][0]["unexpected"], [["r1", 2]])

    def test_required_effects_absent_from_both_recordings(self):
        del self.scenario["observations"]
        result = compare(self.scenario, self.scenario, {"require_effects": True})
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(
            result["unavailable_observations"]["candidate"],
            ["provider", "renewals", "outbox"],
        )

    def test_known_response_regression_survives_missing_observations(self):
        del self.scenario["observations"]
        self.scenario["response"] = {"status": 200}
        broken = {**self.scenario, "response": {"status": 500}}
        result = compare(self.scenario, broken, {"require_effects": True})
        self.assertEqual(result["decision"], "blocked")
        self.assertIn("provider", result["unavailable_observations"]["candidate"])
        self.assertEqual(result["differences"][0]["path"], "/response/status")

    def test_omitting_only_one_ledger_remains_inconclusive(self):
        partial = deepcopy(self.scenario)
        del partial["observations"]["outbox"]
        result = compare(self.scenario, partial, {"require_effects": True})
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(result["unavailable_observations"]["candidate"], ["outbox"])

    def test_change_in_available_ledgers_blocks_with_outbox_missing(self):
        del self.scenario["observations"]["outbox"]
        changed = deepcopy(self.scenario)
        for source in ("provider", "renewals"):
            changed["observations"][source] = [["r1", 2]]
        result = compare(self.scenario, changed, {"require_effects": True})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["unavailable_observations"]["candidate"], ["outbox"])
        self.assertEqual(result["candidate_violations"], [])

    def test_known_provider_violation_survives_missing_outbox(self):
        self.scenario["observations"]["provider"].append(["r1", 2])
        del self.scenario["observations"]["outbox"]
        result = compare(self.scenario, self.scenario, {"require_effects": True})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(result["unavailable_observations"]["candidate"], ["outbox"])
        self.assertEqual(
            result["candidate_violations"],
            [
                {"rule": "duplicate_provider_receipt", "intent_id": "r1", "count": 2},
                {
                    "rule": "receipt_reconciliation",
                    "source": "renewals",
                    "missing": [["r1", 2]],
                    "unexpected": [],
                },
            ],
        )

    def test_known_event_gap_survives_missing_observations(self):
        del self.scenario["observations"]
        self.scenario["final_state"]["charged_intents"] = ["r1"]
        result = compare(self.scenario, self.scenario, {"require_effects": True})
        self.assertEqual(result["decision"], "blocked")
        self.assertIn("provider", result["unavailable_observations"]["candidate"])
        self.assertIn(
            {"rule": "missing_charge_evidence", "intent_id": "r1"},
            result["candidate_violations"],
        )

    def test_supplied_final_intents_retain_prior_and_new_charges(self):
        self.scenario["initial_state"]["charged_intents"] = ["prior"]
        self.scenario["events"] = [{"type": "charge_succeeded", "intent_id": "r1"}]
        self.scenario["final_state"]["charged_intents"] = []
        result = compare(self.scenario, self.scenario, {})
        self.assertEqual(result["decision"], "blocked")
        self.assertEqual(
            result["candidate_violations"],
            [
                {"rule": "missing_final_charge", "intent_id": "prior"},
                {"rule": "missing_final_charge", "intent_id": "r1"},
            ],
        )

    def test_invalid_final_intent_list_is_a_violation(self):
        for bad in (None, "r1", [{"intent_id": "r1"}]):
            with self.subTest(bad=bad):
                self.scenario["final_state"]["charged_intents"] = bad
                result = compare(self.scenario, self.scenario, {})
                self.assertEqual(result["decision"], "blocked")
                self.assertIn(
                    {"rule": "invalid_charged_intents"}, result["candidate_violations"]
                )

    def test_legacy_count_mismatch_is_blocked(self):
        self.scenario["final_state"]["charges"] = 1
        result = compare(self.scenario, self.scenario, {})
        self.assertEqual(result["replay"], "matches_policy")
        self.assertEqual(result["decision"], "blocked")
        self.assertIn(
            {"rule": "charge_count_matches_events", "field": "charges", "events": 0},
            result["candidate_violations"],
        )
