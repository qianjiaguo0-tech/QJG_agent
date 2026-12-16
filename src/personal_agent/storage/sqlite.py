"""SQLite snapshots and append-only application events, committed atomically.

Not tamper-proof, encrypted, or a distributed scheduler. One run has one writer.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from typing import Any, Iterator

from ..errors import Conflict
from ..serialization import encode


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
                CREATE TABLE IF NOT EXISTS model_calls (id TEXT PRIMARY KEY, run_id TEXT, at TEXT, status TEXT, elapsed_ms INTEGER, usage TEXT);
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

    def insert(self, run: dict[str, Any], kind: str) -> None:
        with self._connection() as db:
            try:
                db.execute("INSERT INTO runs VALUES (?, ?, ?)", (run["id"], run["version"], encode(run)))
            except sqlite3.IntegrityError:
                raise Conflict("Task already exists") from None
            self._event(db, run, kind, {})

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

    def model_call(self, call_id, run_id, status, elapsed_ms=0, usage=None):
        with self._connection() as db:
            db.execute("INSERT INTO model_calls VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,elapsed_ms=excluded.elapsed_ms,usage=excluded.usage",
                       (call_id,run_id,datetime.now(timezone.utc).isoformat(),status,elapsed_ms,encode(usage)))

    def monitor(self, run_id):
        run=self.load(run_id)
        with self._connection() as db:
            calls=db.execute("SELECT status,elapsed_ms,usage FROM model_calls WHERE run_id=?",(run_id,)).fetchall()
        usages=[json.loads(c[2]) for c in calls]
        known=[u for u in usages if u and 'prompt_tokens' in u and 'completion_tokens' in u]
        events=self.events(run_id)[-30:]
        finished={m.get('operation_id') for m in run['messages'] if m.get('role')=='tool'}
        activity=[{'tool':m['tool_call']['name'],'document':m['tool_call'].get('arguments',{}).get('name'),
                   'finished':m['tool_call']['operation_id'] in finished}
                  for m in run['messages'] if 'tool_call' in m][-12:]
        return {"run_id":run_id,"status":run["status"],"steps":run["steps"],"activity":activity,
                "tool":run["pending"]["tool_name"] if run["pending"] else None,
                "model_calls":len(calls),"model_active":run["status"]=="running" and any(c[0]=='running' for c in calls),
                "model_elapsed_ms":sum(c[1] for c in calls),"usage_known_calls":len(known),
                "prompt_tokens":sum(u['prompt_tokens'] for u in known),
                "completion_tokens":sum(u['completion_tokens'] for u in known),
                "events":[{"at":e['at'],"kind":e['kind']} for e in events]}
