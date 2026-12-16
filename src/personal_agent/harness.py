"""Composition root and application facade. No execution loop or database implementation."""
from __future__ import annotations

from typing import Any, Mapping, Sequence

from .contracts import Executor, Model, RunStore, ToolSpec
from .execution.gateway import ToolGateway
from .loop import AgentLoop
from .policy import RunPolicy
from .runtime.lifecycle import RunLifecycle
from .runtime.runner import Runner


class Harness:
    def __init__(
        self, model: Model, store: RunStore, tools: Sequence[ToolSpec] = (),
        executors: Mapping[str, Executor] | None = None,
    ) -> None:
        self._lifecycle = RunLifecycle(store)
        self._runner = Runner(
            AgentLoop(model), self._lifecycle, ToolGateway(tools, executors or {}),
        )

    def create(
        self, prompt: str, policy: RunPolicy | None = None,
        *, history: Sequence[Mapping[str, Any]] = (),
    ) -> str:
        return self._lifecycle.create(prompt, policy or RunPolicy(), history=history)

    async def run(self, run_id: str) -> dict[str, Any]:
        return await self._runner.run(run_id)

    def recover(self, run_id: str) -> dict[str, Any]:
        """Operator only; confirm the previous worker has stopped first."""
        return self._lifecycle.recover(run_id)

    def resolve(self, run_id: str, operation_id: str, observed_result: str) -> dict[str, Any]:
        return self._lifecycle.resolve(run_id, operation_id, observed_result)

    def worker_stopped(self, run_id: str, reason: str) -> dict[str, Any]:
        return self._lifecycle.worker_stopped(run_id, reason)
