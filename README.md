# Behavioral replay

Compare two recordings of the same synthetic subscription scenario. A recording contains inputs, initial state, response, ordered events and final state. The comparator distinguishes missing values from nulls, preserves duplicate events, and accepts only explicitly permitted scalar response or state differences. Independent business invariants inspect both recordings.

```sh
python -m unittest -v
python replay.py fixtures/baseline.json fixtures/duplicate-charge.json
python replay.py fixtures/shared-bug.json fixtures/shared-bug.json
```

Both example commands return exit status 1. The second has no replay difference: both recordings charge a paused subscription. An invariant blocks the result anyway.

Recordings are hand-authored synthetic fixtures, not captured production traffic or an executed payment service. An optional unordered-event comparison is only valid for event sets whose order is irrelevant; the invariant evaluator still uses the original event order. This small oracle covers duplicate intent charges and paused subscriptions, not a full billing system. A caller must capture all relevant effects and trust the source of the recordings.

## Execute the reference model

```sh
python capture.py fixtures/retry-scenario.json > baseline.json
python capture.py fixtures/retry-scenario.json --variant duplicate > candidate.json
python replay.py baseline.json candidate.json
python run_experiment.py
```

The reference model executes synthetic pause, resume and renewal operations in memory. The duplicate variant omits the retry guard; the ignore-pause variant permits a charge after suspension. The experiment evaluates emitted effects rather than comparing source code. The service model has no database, concurrency, external payment provider or hidden input set; those are separate verification problems. The capture adapter is deliberately separate from comparison so a future HTTP driver can emit the same recording format.

The independent checks also count initial charged intent identifiers, so a retry of an already completed intent is considered a repeated charge even if it appears only once in the new event recording. Stable recording inputs are necessary to compare candidate behavior; if initial state or inputs differ, the comparator rejects the comparison.
