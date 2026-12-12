# Behavioral replay

Compare two recordings of the same synthetic subscription scenario. A recording contains inputs, initial state, response, ordered events and final state. The comparator distinguishes missing values from nulls, preserves duplicate events, and accepts only explicitly permitted scalar response or state differences. Independent business invariants inspect both recordings.

```sh
python -m unittest -v
python replay.py fixtures/baseline.json fixtures/duplicate-charge.json
python replay.py fixtures/shared-bug.json fixtures/shared-bug.json
```

Both example commands return exit status 1. The second has no replay difference: both recordings charge a paused subscription. An invariant blocks the result anyway.

The checked-in recordings are hand-authored fixtures. Use unordered comparison only when event order is immaterial. The invariant evaluator always reads the original order.

## Execute the reference model

```sh
python capture.py fixtures/retry-scenario.json > baseline.json
python capture.py fixtures/retry-scenario.json --variant duplicate > candidate.json
python replay.py baseline.json candidate.json
python run_experiment.py
```

The reference model runs pause, resume and renewal in memory. The duplicate variant skips the retry guard. The ignore-pause variant permits a charge after suspension. Each run writes a recording that the comparator can inspect.

The independent checks also count initial charged intent identifiers, so a retry of an already completed intent is considered a repeated charge even if it appears only once in the new event recording. Stable recording inputs are necessary to compare candidate behavior; if initial state or inputs differ, the comparator rejects the comparison.

## Replay a lost acknowledgement

```sh
python -m unittest discover -q
python durable.py /tmp/renewal-good
python durable.py /tmp/renewal-duplicate --duplicate
```

The runner expects new output directories. It calls a local WSGI application with an injected lost acknowledgement after a fake provider has committed its receipt, then retries the same intent. The application database and provider database are separate SQLite files. The observer opens each read-only, collecting provider receipts, committed renewals, and outbox rows. The normal run reconciles one receipt. The faulty provider run returns the same HTTP status sequence and writes a second receipt.

The report separates a difference from a consistency failure. Both recordings can agree while both violate the same invariant. An unavailable observer makes verification inconclusive. Exit code 0 means the check passed, 1 means it found a failure, and 2 means a required observation was unavailable. The harness invokes the WSGI handler in process, so no listening socket, local service setup, or hosted dependency is needed.
