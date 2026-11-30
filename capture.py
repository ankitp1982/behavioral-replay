"""Execute a small in-memory subscription model and capture observable effects."""

import argparse
import json
from pathlib import Path
from typing import Any


def execute(
    inputs: dict[str, Any], initial: dict[str, Any], variant: str = "correct"
) -> dict[str, Any]:
    if variant not in {"correct", "duplicate", "ignore_pause"}:
        raise ValueError("unknown implementation")
    paused = set(initial.get("paused_subscriptions", []))
    charged: set[str] = set(initial.get("charged_intents", []))
    events: list[dict[str, Any]] = []
    responses: list[dict[str, Any]] = []
    for operation in inputs["operations"]:
        sid = operation["subscription_id"]
        kind = operation["type"]
        if kind in {"pause", "resume"}:
            if kind == "pause":
                paused.add(sid)
            else:
                paused.discard(sid)
            events.append(
                {
                    "type": "subscription_paused"
                    if kind == "pause"
                    else "subscription_resumed",
                    "subscription_id": sid,
                }
            )
            responses.append({"status": 200})
        elif kind == "renew":
            intent = operation["intent_id"]
            if sid in paused and variant != "ignore_pause":
                responses.append({"status": 409})
            elif intent in charged and variant != "duplicate":
                responses.append({"status": 200, "replayed": True})
            else:
                charged.add(intent)
                events.append(
                    {
                        "type": "charge_succeeded",
                        "subscription_id": sid,
                        "intent_id": intent,
                    }
                )
                responses.append({"status": 200, "replayed": False})
        else:
            raise ValueError(f"unknown operation: {kind}")
    return {
        "scenario_id": inputs["scenario_id"],
        "inputs": inputs,
        "initial_state": initial,
        "response": {"results": responses},
        "events": events,
        "final_state": {
            "paused_subscriptions": sorted(paused),
            "charged_intents": sorted(charged),
            "new_charges": sum(e["type"] == "charge_succeeded" for e in events),
        },
    }


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("scenario", type=Path)
    p.add_argument(
        "--variant", choices=["correct", "duplicate", "ignore_pause"], default="correct"
    )
    a = p.parse_args()
    scenario = json.loads(a.scenario.read_text())
    print(
        json.dumps(
            execute(scenario["inputs"], scenario["initial_state"], a.variant), indent=2
        )
    )


if __name__ == "__main__":
    main()
