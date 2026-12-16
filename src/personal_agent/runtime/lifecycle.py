"""Owns task state and recovery decisions. Persists through RunStore only."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import asdict
from typing import Any, Mapping, Sequence
from uuid import uuid4

from ..contracts import ExecutionRequest, RunStore
from ..errors import Conflict
from ..policy import RunPolicy
from ..serialization import encode
from .state import transition


class RunSession:
    def __init__(self, store: RunStore, snapshot: dict[str, Any]) -> None:
        self._store = store
        self._run = deepcopy(snapshot)
        self.policy = RunPolicy(**self._run["policy"])

    @property
    def run_id(self) -> str:
        return self._run["id"]

    @property
    def steps(self) -> int:
        return self._run["steps"]

    @property
    def messages(self) -> list[dict[str, Any]]:
        return deepcopy(self._run["messages"])

    @property
    def has_pending(self) -> bool:
        return self._run["pending"] is not None

    def snapshot(self) -> dict[str, Any]:
        return deepcopy(self._run)

    def _commit(self, candidate: dict[str, Any], kind: str, data: Any = None) -> None:
        # Update in-memory state only AFTER the transaction succeeds.
        self._store.save(candidate, kind, data)
        self._run = candidate

    def model_requested(self) -> None:
        candidate = self.snapshot()
        if candidate["status"] != "running" or self.has_pending:
            raise Conflict("Cannot request a model turn in this state")
        candidate["steps"] += 1
        self._commit(candidate, "model_requested")

    def record_intent(self, request: ExecutionRequest) -> None:
        if self.has_pending or request.run_id != self.run_id or self._run["status"] != "running":
            raise Conflict("Invalid tool intent")
        candidate = self.snapshot()
        candidate["pending"] = asdict(request)
        candidate["messages"].append({
            "role": "assistant", "tool_call": {
                "name": request.tool_name, "arguments": deepcopy(dict(request.arguments)),
                "operation_id": request.operation_id,
            },
        })
        self._commit(candidate, "tool_dispatched", {"operation_id": request.operation_id})

    def record_result(self, operation_id: str, result: str) -> None:
        pending = self._run["pending"]
        if not pending or pending["operation_id"] != operation_id:
            raise Conflict("Operation ID does not match")
        candidate = self.snapshot()
        candidate["messages"].append({
            "role": "tool", "operation_id": operation_id, "content": result,
        })
        candidate["pending"] = None
        self._commit(candidate, "tool_completed", {"operation_id": operation_id})

    def complete(self, answer: str) -> dict[str, Any]:
        if self.has_pending:
            raise Conflict("Cannot complete a task with an uncertain operation")
        candidate = self.snapshot()
        transition(candidate["status"], "completed")
        candidate["status"], candidate["answer"] = "completed", answer
        candidate["messages"].append({"role": "assistant", "content": answer})
        self._commit(candidate, "completed")
        return self.snapshot()

    def finish(self, status: str, kind: str, data: Any = None) -> dict[str, Any]:
        if status not in {"blocked", "failed", "cancelled", "exhausted", "needs_review"}:
            raise Conflict("Unsupported finish state")
        if self.has_pending and status != "needs_review":
            raise Conflict("Pending operations require review")
        if status == "needs_review" and not self.has_pending:
            raise Conflict("No uncertain operation to review")
        candidate = self.snapshot()
        transition(candidate["status"], status)
        candidate["status"] = status
        self._commit(candidate, kind, data)
        return self.snapshot()


class RunLifecycle:
    def __init__(self, store: RunStore) -> None:
        self._store = store

    def create(
        self, prompt: str, policy: RunPolicy, *, history: Sequence[Mapping[str, Any]] = (),
    ) -> str:
        if not isinstance(prompt, str) or not prompt.strip():
            raise ValueError("Prompt must be non-empty text")
        if len(prompt) > policy.max_message_chars:
            raise ValueError("Prompt exceeds message limit")
        messages = []
        for message in history:
            if not isinstance(message, Mapping) or set(message) != {"role", "content"}:
                raise ValueError("History must contain only role/content")
            if message["role"] not in ("user", "assistant"):
                raise ValueError("History cannot inject system or tool messages")
            if not isinstance(message["content"], str) or len(message["content"]) > policy.max_message_chars:
                raise ValueError("Invalid history content")
            messages.append(dict(message))
        messages.append({"role": "user", "content": prompt})
        if history and len(encode(messages)) > policy.max_context_chars:
            raise ValueError("History exceeds context limit")
        run = {
            "id": uuid4().hex, "version": 0, "status": "ready", "steps": 0,
            "policy": asdict(policy), "messages": messages,
            "pending": None, "answer": None,
        }
        self._store.insert(run, "created")
        return run["id"]

    def claim(self, run_id: str) -> RunSession:
        run = self._store.load(run_id)
        if run["pending"]:
            raise Conflict("Resolve uncertain operation before resuming")
        transition(run["status"], "running")
        run["status"] = "running"
        self._store.save(run, "started")
        return RunSession(self._store, run)

    def worker_stopped(self, run_id: str, reason: str) -> dict[str, Any]:
        """Supervisor only: call after the worker has been reaped, never retry."""
        if reason not in {"cancelled", "timeout", "crashed"}:
            raise ValueError("Unknown worker stop reason")
        run = self._store.load(run_id)
        if run["status"] not in {"ready", "running"}:
            return run
        target = "needs_review" if run["pending"] else {
            "cancelled": "cancelled", "timeout": "exhausted", "crashed": "failed"
        }[reason]
        # A worker may die before claiming a ready task.
        run["status"] = target
        run["stop_reason"] = reason
        self._store.save(run, "worker_stopped", {"reason": reason})
        return run

    def recover(self, run_id: str) -> dict[str, Any]:
        """Operator only: original worker MUST be stopped before calling."""
        run = self._store.load(run_id)
        if run["status"] != "running":
            raise Conflict("Only an orphaned running task can be recovered")
        target = "needs_review" if run["pending"] else "ready"
        transition(run["status"], target)
        run["status"] = target
        self._store.save(run, "operator_recovered")
        return run

    def resolve(self, run_id: str, operation_id: str, observed_result: str) -> dict[str, Any]:
        run = self._store.load(run_id)
        pending = run["pending"]
        if run["status"] != "needs_review" or not pending:
            raise Conflict("Run has no uncertain operation")
        if pending["operation_id"] != operation_id:
            raise Conflict("Operation ID does not match")
        policy = RunPolicy(**run["policy"])
        if not isinstance(observed_result, str) or not observed_result.strip():
            raise ValueError("Provide the verified outcome")
        if len(observed_result) > policy.max_message_chars:
            raise ValueError("Outcome exceeds message limit")
        transition(run["status"], "ready")
        run["messages"].append({
            "role": "tool", "operation_id": operation_id, "content": observed_result,
        })
        run["pending"], run["status"] = None, "ready"
        self._store.save(run, "operator_resolved", {"operation_id": operation_id})
        return run
