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
    return {
        "scenario_id": base["scenario_id"],
        "replay": "different"
        if any(not d["permitted"] for d in diffs)
        else "matches_policy",
        "differences": diffs,
        "baseline_violations": baseline_bad,
        "candidate_violations": candidate_bad,
        "decision": "blocked"
        if candidate_bad or any(not d["permitted"] for d in diffs)
        else "passed",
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
    return int(result["decision"] == "blocked")


if __name__ == "__main__":
    raise SystemExit(main())
