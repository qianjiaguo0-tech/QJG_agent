"""Stable boundaries; adapters must not expose credentials to model messages."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class Turn:
    # v1 serializes tool execution: exactly one call OR a final answer per turn.
    answer: str | None = None
    call: ToolCall | None = None

    def __post_init__(self) -> None:
        if (self.answer is None) == (self.call is None):
            raise ValueError("A turn must contain exactly one answer or tool call")


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    input_schema: Mapping[str, Any]
    executor: str
    validate: Callable[[Mapping[str, Any]], None] = field(repr=False, compare=False)


@dataclass(frozen=True)
class ExecutionRequest:
    run_id: str
    operation_id: str
    tool_name: str
    arguments: Mapping[str, Any]
    timeout_seconds: float


class Model(Protocol):
    async def next_turn(
        self, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolSpec]
    ) -> Turn: ...


class Executor(Protocol):
    """Trusted transport adapter to an execution service, never model-generated code.

    The service MUST authenticate, enforce its own capability/resource boundaries,
    and use operation_id for deduplication/status lookup. Coroutine cancellation
    alone does not prove that a remote operation stopped.
    """

    async def execute(self, request: ExecutionRequest) -> str: ...


class Memory(Protocol):
    """Future scoped memory adapter. No global memory is automatically loaded."""

    async def retrieve(self, scope: str, query: str, limit: int) -> Sequence[str]: ...


class SandboxProvider(Protocol):
    """Future lifecycle adapter; an implementation must establish OS isolation."""

    async def create(self, run_id: str, profile: str) -> str: ...

    async def destroy(self, sandbox_id: str) -> None: ...
