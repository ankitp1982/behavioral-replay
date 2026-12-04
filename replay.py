"""Compare recorded synthetic scenarios and evaluate separate business invariants."""

import argparse
import json
from collections import Counter
from collections.abc import Iterator
from pathlib import Path
from typing import Any

MISSING = object()


def pointer(parts: tuple) -> str:
    return "".join("/" + str(p).replace("~", "~0").replace("/", "~1") for p in parts)


def stable(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def differences(a: Any, b: Any, parts: tuple = ()) -> Iterator[dict]:
    if type(a) is type(b) and isinstance(a, dict):
        for key in sorted(a.keys() | b.keys()):
            yield from differences(
                a.get(key, MISSING), b.get(key, MISSING), (*parts, key)
            )
    elif type(a) is type(b) and isinstance(a, list):
        for i in range(max(len(a), len(b))):
            yield from differences(
                a[i] if i < len(a) else MISSING,
                b[i] if i < len(b) else MISSING,
                (*parts, i),
            )
    elif a is MISSING or b is MISSING or type(a) is not type(b) or a != b:
        yield {
            "path": pointer(parts),
            "before_present": a is not MISSING,
            "after_present": b is not MISSING,
            "before": None if a is MISSING else a,
            "after": None if b is MISSING else b,
        }


def normalize(scenario: dict, unordered: bool) -> dict:
    value = json.loads(stable(scenario))
    if unordered:
        events = value["events"]
        # Retain duplicates: a multiset, not a set. Only use if event order has no semantic meaning.
        value["events"] = sorted(events, key=stable)
    return value


def invariants(scenario: dict) -> list[dict]:
    charges = [e for e in scenario["events"] if e["type"] == "charge_succeeded"]
    counts = Counter(scenario["initial_state"].get("charged_intents", []))
    counts.update(e["intent_id"] for e in charges)
    violations = [
        {"rule": "at_most_one_charge_per_intent", "intent_id": key, "count": count}
        for key, count in sorted(counts.items())
        if count > 1
    ]
    if "charged_intents" in scenario["final_state"]:
        final_intents = scenario["final_state"]["charged_intents"]
        if not isinstance(final_intents, list) or any(
            not isinstance(intent, str) or not intent for intent in final_intents
        ):
            violations.append({"rule": "invalid_charged_intents"})
        else:
            # Prior charges and successful events must account for the final state.
            reported = set(final_intents)
            violations.extend(
                {"rule": "missing_charge_evidence", "intent_id": intent_id}
                for intent_id in sorted(reported - counts.keys())
            )
            violations.extend(
                {"rule": "missing_final_charge", "intent_id": intent_id}
                for intent_id in sorted(counts.keys() - reported)
            )
    for field in ("charges", "new_charges"):
        if field in scenario["final_state"]:
            reported = scenario["final_state"][field]
            if type(reported) is not int or reported != len(charges):
                violations.append(
                    {
                        "rule": "charge_count_matches_events",
                        "field": field,
                        "events": len(charges),
                    }
                )
    paused = set(scenario["initial_state"].get("paused_subscriptions", []))
    for event in scenario["events"]:
        sid = event.get("subscription_id")
        if event["type"] == "subscription_paused":
            paused.add(sid)
        elif event["type"] == "subscription_resumed":
            paused.discard(sid)
        elif event["type"] == "charge_succeeded" and sid in paused:
            violations.append(
                {
                    "rule": "no_charge_while_paused",
                    "subscription_id": sid,
                    "intent_id": event["intent_id"],
                }
            )
    return violations


def reconcile(scenario: dict) -> tuple[list[str], list[dict]]:
    raw = scenario.get("observations")
    observations = raw if isinstance(raw, dict) else {}
    ledgers = {}
    unavailable = []
    for source in ("provider", "renewals", "outbox"):
        rows = observations.get(source)
        if not isinstance(rows, list) or any(
            not isinstance(row, list)
            or len(row) != 2
            or not isinstance(row[0], str)
            or not row[0]
            or type(row[1]) is not int
            or row[1] < 1
            for row in rows
        ):
            unavailable.append(source)
            continue
        ledgers[source] = Counter(tuple(row) for row in rows)
    provider = ledgers.get("provider")
    if provider is None:
        return unavailable, []

    counts = Counter()
    for (intent, _), count in provider.items():
        counts[intent] += count
    violations = [
        {"rule": "duplicate_provider_receipt", "intent_id": intent, "count": count}
        for intent, count in sorted(counts.items())
        if count > 1
    ]
    expected = scenario["inputs"].get("expected_intents")
    if (
        not isinstance(expected, list)
        or any(not isinstance(intent, str) or not intent for intent in expected)
        or len(set(expected)) != len(expected)
    ):
        unavailable.append("expected_intents")
    else:
        absent = set(expected) - counts.keys()
        extra = counts.keys() - set(expected)
        if absent or extra:
            violations.append(
                {
                    "rule": "expected_intents_observed",
                    "missing": sorted(absent),
                    "unexpected": sorted(extra),
                }
            )
    for source in ("renewals", "outbox"):
        if source in ledgers and provider != ledgers[source]:
            violations.append(
                {
                    "rule": "receipt_reconciliation",
                    "source": source,
                    "missing": [
                        list(key)
                        for key in sorted((provider - ledgers[source]).elements())
                    ],
                    "unexpected": [
                        list(key)
                        for key in sorted((ledgers[source] - provider).elements())
                    ],
                }
            )
    return unavailable, violations


def confirmed_replay_difference(diffs: list[dict], unavailable: dict) -> bool:
    missing_paths = {
        f"/observations/{source}"
        for sources in unavailable.values()
        for source in sources
    }
    if unavailable:
        missing_paths.add("/observations")
    for diff in diffs:
        # A missing observer can change the recording structurally by itself.
        field = "/".join(diff["path"].split("/", 3)[:3])
        if not diff["permitted"] and field not in missing_paths:
            return True
    return False


def compare(base: dict, candidate: dict, policy: dict) -> dict:
    if (
        base["scenario_id"] != candidate["scenario_id"]
        or stable(base["inputs"]) != stable(candidate["inputs"])
        or stable(base["initial_state"]) != stable(candidate["initial_state"])
    ):
        raise ValueError("scenario, initial state and inputs must match")
    unordered = policy.get("unordered_events", False)
    # The supplied invariants are order-sensitive, so unordered comparisons do not change their evaluation.
    allow = {}
    for rule in policy.get("permitted", []):
        key = rule["path"]
        if key in allow:
            raise ValueError("duplicate permitted path")
        if not key.startswith(("/response/", "/final_state/")):
            raise ValueError(
                "only exact response or final-state leaf differences may be permitted"
            )
        if any(isinstance(rule[field], (dict, list)) for field in ("before", "after")):
            raise ValueError("permitted differences must be scalar leaves")
        allow[key] = rule
    diffs = list(
        differences(normalize(base, unordered), normalize(candidate, unordered))
    )
    for diff in diffs:
        rule = allow.get(diff["path"])
        diff["permitted"] = bool(
            rule
            and diff["before_present"]
            and diff["after_present"]
            and stable(diff["before"]) == stable(rule["before"])
            and stable(diff["after"]) == stable(rule["after"])
        )
    baseline_bad = invariants(base)
    candidate_bad = invariants(candidate)
    unavailable = {}
    if (
        policy.get("require_effects")
        or "observations" in base
        or "observations" in candidate
    ):
        for side, scenario, violations in (
            ("baseline", base, baseline_bad),
            ("candidate", candidate, candidate_bad),
        ):
            missing, found = reconcile(scenario)
            if missing:
                unavailable[side] = missing
            violations.extend(found)
    different = any(not diff["permitted"] for diff in diffs)
    decision = "passed"
    if candidate_bad or confirmed_replay_difference(diffs, unavailable):
        decision = "blocked"
    elif unavailable:
        decision = "inconclusive"
    return {
        "scenario_id": base["scenario_id"],
        "replay": "different" if different else "matches_policy",
        "differences": diffs,
        "baseline_violations": baseline_bad,
        "candidate_violations": candidate_bad,
        "unavailable_observations": unavailable,
        "decision": decision,
    }


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("baseline", type=Path)
    p.add_argument("candidate", type=Path)
    p.add_argument("--policy", type=Path)
    a = p.parse_args()
    load = lambda path: json.loads(path.read_text())
    result = compare(
        load(a.baseline), load(a.candidate), load(a.policy) if a.policy else {}
    )
    print(json.dumps(result, indent=2))
    return {"passed": 0, "blocked": 1, "inconclusive": 2}[result["decision"]]


if __name__ == "__main__":
    raise SystemExit(main())
