"""Run the subscription model against two deliberately faulty variants."""

import json
from pathlib import Path

from capture import execute
from replay import compare


def main() -> None:
    scenario = json.loads(Path("fixtures/retry-scenario.json").read_text())
    good = execute(scenario["inputs"], scenario["initial_state"])
    duplicate = execute(scenario["inputs"], scenario["initial_state"], "duplicate")
    pause = {
        "scenario_id": "paused",
        "operations": [{"type": "renew", "subscription_id": "s1", "intent_id": "r1"}],
    }
    shared = execute(pause, {"paused_subscriptions": ["s1"]}, "ignore_pause")
    print(
        json.dumps(
            {
                "retry": compare(good, duplicate, {}),
                "shared_bug": compare(shared, shared, {}),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
