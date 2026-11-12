from __future__ import annotations

import asyncio
from copy import deepcopy
from dataclasses import asdict
from typing import Any, Sequence
from uuid import uuid4

from .contracts import ExecutionRequest, Executor, Model, ToolSpec, Turn
from .policy import RunPolicy
from .store import Conflict, SQLiteStore, encode


class Harness:
    def __init__(
        self, model: Model, store: SQLiteStore, tools: Sequence[ToolSpec] = (),
        executors: dict[str, Executor] | None = None,
    ) -> None:
        self.model, self.store = model, store
        self.tools = {tool.name: tool for tool in tools}
        if len(self.tools) != len(tools):
            raise ValueError("Duplicate tool name")
        self.executors = dict(executors or {})

    def create(self, prompt: str, policy: RunPolicy | None = None) -> str:
        return self.store.create(prompt, policy or RunPolicy())["id"]

    async def run(self, run_id: str) -> dict[str, Any]:
        run = self.store.load(run_id)
        if run["status"] not in {"ready", "failed", "cancelled"}:
            raise Conflict(f"Cannot start run in state {run['status']}")
        if run["pending"]:
            raise Conflict("Resolve uncertain operation before resuming")
        policy = RunPolicy(**run["policy"])
        run["status"] = "running"
        # Optimistic compare-and-swap prevents two workers from claiming one run.
        self.store.save(run, "started")
        try:
            while run["steps"] < policy.max_steps:
                if len(encode(run["messages"])) > policy.max_context_chars:
                    return self._finish(run, "exhausted", "context_limit")
                run["steps"] += 1
                self.store.save(run, "model_requested")
                visible = [deepcopy(t) for t in self.tools.values() if policy.permits(t.name)]
                turn = await asyncio.wait_for(
                    self.model.next_turn(deepcopy(run["messages"]), visible),
                    timeout=policy.model_timeout_seconds,
                )
                if not isinstance(turn, Turn):
                    raise TypeError("Model adapter must return Turn")
                if turn.answer is not None:
                    if not isinstance(turn.answer, str):
                        raise TypeError("Answer must be text")
                    if len(turn.answer) > policy.max_message_chars:
                        return self._finish(run, "exhausted", "answer_limit")
                    run["answer"] = turn.answer
                    run["messages"].append({"role": "assistant", "content": turn.answer})
                    return self._finish(run, "completed", "completed")
                assert turn.call is not None
                call = turn.call
                spec = self.tools.get(call.name)
                if spec is None or not policy.permits(call.name):
                    return self._finish(run, "blocked", "tool_denied")
                executor = self.executors.get(spec.executor)
                if executor is None:
                    return self._finish(run, "blocked", "executor_unavailable")
                arguments = deepcopy(dict(call.arguments))
                if len(encode(arguments)) > policy.max_message_chars:
                    return self._finish(run, "blocked", "arguments_limit")
                try:
                    spec.validate(deepcopy(arguments))
                except (ValueError, TypeError):
                    return self._finish(run, "blocked", "arguments_invalid")
                request = ExecutionRequest(
                    run_id=run_id, operation_id=uuid4().hex, tool_name=call.name,
                    arguments=arguments, timeout_seconds=policy.tool_timeout_seconds,
                )
                # Write-ahead intent: even a crash before dispatch is treated as uncertain.
                run["pending"] = asdict(request)
                run["messages"].append({
                    "role": "assistant", "tool_call": {
                        "name": call.name, "arguments": arguments,
                        "operation_id": request.operation_id,
                    },
                })
                self.store.save(run, "tool_dispatched", {"operation_id": request.operation_id})
                result = await asyncio.wait_for(
                    executor.execute(request), timeout=policy.tool_timeout_seconds,
                )
                if not isinstance(result, str):
                    raise TypeError("Tool result must be text")
                if len(result) > policy.max_message_chars:
                    raise ValueError("Tool result exceeds message limit")
                run["messages"].append({
                    "role": "tool", "operation_id": request.operation_id, "content": result,
                })
                # Save result and clear pending in the same transaction.
                pending = run["pending"]
                run["pending"] = None
                try:
                    self.store.save(run, "tool_completed", {"operation_id": request.operation_id})
                except Exception:
                    run["pending"] = pending
                    run["messages"].pop()
                    raise
            return self._finish(run, "exhausted", "step_limit")
        except asyncio.CancelledError:
            self._finish(run, "needs_review" if run["pending"] else "cancelled", "cancelled")
            raise
        except Conflict:
            raise
        except Exception as error:
            # Exception messages may contain credentials: persist only the class name.
            status = "needs_review" if run["pending"] else "failed"
            return self._finish(run, status, "error", {"type": type(error).__name__})

    def _finish(
        self, run: dict[str, Any], status: str, kind: str, data: Any = None,
    ) -> dict[str, Any]:
        run["status"] = status
        self.store.save(run, kind, data)
        return run
