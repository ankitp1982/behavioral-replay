"""Replay a renewal across an application and a separately persisted payment ledger."""

import argparse
import json
import sqlite3
from collections.abc import Callable
from contextlib import closing
from io import BytesIO
from pathlib import Path
from typing import Any
from wsgiref.handlers import SimpleHandler
from wsgiref.util import setup_testing_defaults

from replay import compare

SCENARIO = {
    "scenario_id": "lost-renewal-ack",
    "operations": [
        {"intent_id": "renewal-01", "lose_ack": True},
        {"intent_id": "renewal-01", "lose_ack": False},
    ],
    "expected_intents": ["renewal-01"],
}
APP_SCHEMA = """
CREATE TABLE renewals (intent TEXT PRIMARY KEY, receipt INTEGER NOT NULL);
CREATE TABLE outbox (intent TEXT PRIMARY KEY, receipt INTEGER NOT NULL);
"""
PROVIDER_SCHEMA = """
CREATE TABLE receipts (receipt INTEGER PRIMARY KEY, intent TEXT NOT NULL);
CREATE INDEX provider_intent ON receipts (intent);
"""


def create_fixture(root: Path) -> None:
    root.mkdir()
    for filename, schema in (("app.db", APP_SCHEMA), ("provider.db", PROVIDER_SCHEMA)):
        with closing(sqlite3.connect(root / filename)) as db:
            db.executescript(schema)


def pay(db_path: Path, intent_id: str, duplicate: bool) -> int:
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            "SELECT receipt FROM receipts WHERE intent = ? ORDER BY receipt",
            (intent_id,),
        ).fetchone()
        if previous and not duplicate:
            return previous[0]
        receipt = db.execute(
            "INSERT INTO receipts (intent) VALUES (?)", (intent_id,)
        ).lastrowid
        if receipt is None:
            raise RuntimeError("payment fixture did not return a receipt")
        return receipt


def renew(
    root: Path, intent_id: str, lose_ack: bool, duplicate: bool
) -> tuple[str, dict]:
    with closing(sqlite3.connect(root / "app.db")) as db, db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT receipt FROM renewals WHERE intent = ?", (intent_id,)
        ).fetchone()
        if existing:
            return "200 OK", {"receipt": existing[0]}
        receipt = pay(root / "provider.db", intent_id, duplicate)
        if lose_ack:
            return "503 Service Unavailable", {"retry": True}
        db.execute("INSERT INTO renewals VALUES (?, ?)", (intent_id, receipt))
        db.execute("INSERT INTO outbox VALUES (?, ?)", (intent_id, receipt))
        return "200 OK", {"receipt": receipt}


def application(root: Path, lose_ack: bool, duplicate: bool) -> Callable:
    def handle(environ: dict[str, Any], start_response: Callable) -> list[bytes]:
        if (environ.get("REQUEST_METHOD"), environ.get("PATH_INFO")) != (
            "POST",
            "/renew",
        ):
            status, result = "404 Not Found", {"error": "unknown route"}
        else:
            try:
                length = int(environ.get("CONTENT_LENGTH", 0))
                if not 1 <= length <= 4096:
                    raise ValueError("invalid request length")
                payload = json.load(BytesIO(environ["wsgi.input"].read(length)))
                intent_id = payload["intent_id"]
                if not isinstance(intent_id, str) or not intent_id.strip():
                    raise ValueError("missing intent ID")
            except (KeyError, TypeError, ValueError):
                status, result = "400 Bad Request", {"error": "invalid renewal request"}
            else:
                status, result = renew(root, intent_id, lose_ack, duplicate)
        body = json.dumps(result).encode()
        start_response(
            status,
            [("Content-Type", "application/json"), ("Content-Length", str(len(body)))],
        )
        return [body]

    return handle


def request(handler: Callable, intent_id: str) -> dict:
    body = json.dumps({"intent_id": intent_id}).encode()
    environ = {
        "REQUEST_METHOD": "POST",
        "PATH_INFO": "/renew",
        "CONTENT_LENGTH": str(len(body)),
    }
    setup_testing_defaults(environ)
    stdout, stderr = BytesIO(), BytesIO()
    response_handler = SimpleHandler(BytesIO(body), stdout, stderr, environ)
    response_handler.run(handler)
    headers, separator, content = stdout.getvalue().partition(b"\r\n\r\n")
    if not separator or stderr.getvalue():
        raise RuntimeError("renewal request did not return a valid response")
    status = int(headers.splitlines()[0].split()[1])
    return {"status": status, "payload": json.loads(content)}


def read_rows(path: Path, table: str) -> list[list] | None:
    if not path.is_file():
        return None
    try:
        with closing(
            sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)
        ) as db:
            queries = {
                "receipts": "SELECT intent, receipt FROM receipts ORDER BY receipt",
                "renewals": "SELECT intent, receipt FROM renewals ORDER BY intent",
                "outbox": "SELECT intent, receipt FROM outbox ORDER BY intent",
            }
            return [list(row) for row in db.execute(queries[table])]
    except sqlite3.Error:
        return None


def capture(root: Path, *, duplicate: bool = False) -> dict:
    create_fixture(root)
    responses = []
    for step in SCENARIO["operations"]:
        responses.append(
            request(application(root, step["lose_ack"], duplicate), step["intent_id"])
        )
    observed = {
        "provider": read_rows(root / "provider.db", "receipts"),
        "renewals": read_rows(root / "app.db", "renewals"),
        "outbox": read_rows(root / "app.db", "outbox"),
    }
    return {
        "scenario_id": SCENARIO["scenario_id"],
        "inputs": SCENARIO,
        "initial_state": {},
        "response": {"results": responses},
        "events": [],
        "final_state": {},
        "observations": observed,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "run_dir", type=Path, help="New directory for the two isolated runs"
    )
    parser.add_argument(
        "--duplicate",
        action="store_true",
        help="Run a lost-ack replay with a faulty provider",
    )
    args = parser.parse_args()
    args.run_dir.mkdir()
    baseline = capture(args.run_dir / "baseline")
    candidate = capture(args.run_dir / "candidate", duplicate=args.duplicate)
    result = compare(baseline, candidate, {"require_effects": True})
    print(json.dumps(result, indent=2))
    return {"passed": 0, "blocked": 1, "inconclusive": 2}[result["decision"]]


if __name__ == "__main__":
    raise SystemExit(main())
