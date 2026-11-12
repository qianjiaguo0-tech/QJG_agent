"""SQLite snapshots and append-only application events, committed atomically.

Not tamper-proof, encrypted, or a distributed scheduler. One run has one writer.
"""
from __future__ import annotations

from contextlib import contextmanager
from dataclasses import asdict
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator
from uuid import uuid4

from .policy import RunPolicy


class Conflict(RuntimeError):
    pass


def encode(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False)


class SQLiteStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._connection() as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS runs (
                    id TEXT PRIMARY KEY, version INTEGER NOT NULL, payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS events (
                    run_id TEXT NOT NULL REFERENCES runs(id),
                    version INTEGER NOT NULL, at TEXT NOT NULL,
                    kind TEXT NOT NULL, data TEXT NOT NULL,
                    PRIMARY KEY (run_id, version)
                );
                PRAGMA user_version=1;
            """)

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=5)
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, prompt: str, policy: RunPolicy) -> dict[str, Any]:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Prompt must be non-empty text")
        if len(prompt) > policy.max_message_chars:
            raise ValueError("Prompt exceeds message limit")
        run = {
            "id": uuid4().hex, "version": 0, "status": "ready", "steps": 0,
            "policy": asdict(policy), "messages": [{"role": "user", "content": prompt}],
            "pending": None, "answer": None,
        }
        with self._connection() as db:
            db.execute("INSERT INTO runs VALUES (?, ?, ?)", (run["id"], 0, encode(run)))
            self._event(db, run, "created", {})
        return run

    def load(self, run_id: str) -> dict[str, Any]:
        with self._connection() as db:
            row = db.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return json.loads(row[0])

    def save(self, run: dict[str, Any], kind: str, data: Any = None) -> None:
        previous = run["version"]
        updated = dict(run, version=previous + 1)
        with self._connection() as db:
            cursor = db.execute(
                "UPDATE runs SET version=?, payload=? WHERE id=? AND version=?",
                (updated["version"], encode(updated), run["id"], previous),
            )
            if cursor.rowcount != 1:
                raise Conflict("Run changed; reload before writing")
            self._event(db, updated, kind, {} if data is None else data)
        run["version"] = updated["version"]

    @staticmethod
    def _event(db: sqlite3.Connection, run: dict[str, Any], kind: str, data: Any) -> None:
        db.execute("INSERT INTO events VALUES (?, ?, ?, ?, ?)", (
            run["id"], run["version"], datetime.now(timezone.utc).isoformat(),
            kind, encode(data),
        ))

    def events(self, run_id: str) -> list[dict[str, Any]]:
        with self._connection() as db:
            rows = db.execute(
                "SELECT version, at, kind, data FROM events WHERE run_id=? ORDER BY version",
                (run_id,),
            ).fetchall()
        return [dict(version=v, at=at, kind=k, data=json.loads(d)) for v, at, k, d in rows]

    def recover(self, run_id: str) -> dict[str, Any]:
        """Operator only: original worker MUST be stopped before this is called."""
        run = self.load(run_id)
        if run["status"] != "running":
            raise Conflict("Only an orphaned running task can be recovered")
        run["status"] = "needs_review" if run["pending"] else "ready"
        self.save(run, "operator_recovered")
        return run

    def resolve(self, run_id: str, operation_id: str, observed_result: str) -> dict[str, Any]:
        """Record externally verified outcome. This never reissues the operation."""
        run = self.load(run_id)
        pending = run["pending"]
        if run["status"] != "needs_review" or not pending:
            raise Conflict("Run has no uncertain operation")
        if pending["operation_id"] != operation_id:
            raise Conflict("Operation ID does not match")
        if not isinstance(observed_result, str) or not observed_result.strip():
            raise ValueError("Provide the verified outcome")
        policy = RunPolicy(**run["policy"])
        if len(observed_result) > policy.max_message_chars:
            raise ValueError("Outcome exceeds message limit")
        run["messages"].append({
            "role": "tool", "operation_id": operation_id, "content": observed_result,
        })
        run["pending"] = None
        run["status"] = "ready"
        self.save(run, "operator_resolved", {"operation_id": operation_id})
        return run
