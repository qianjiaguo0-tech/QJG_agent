"""Stable boundaries; adapters must not expose credentials to model messages."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Mapping, Protocol, Sequence

from .policy import RunPolicy


@dataclass(frozen=True)
class ToolCall:
    name: str
    arguments: Mapping[str, Any]


@dataclass(frozen=True)
class Turn:
    # v1 serializes tool execution: exactly one call OR a final answer per turn.
    answer: str | None = None
    call: ToolCall | None = None
    usage: Mapping[str, int] | None = None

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
        self, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolDefinition]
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

@dataclass(frozen=True)
class ToolDefinition:
    """Public tool description: no validator, executor reference, or policy."""
    name: str
    description: str
    input_schema: Mapping[str, Any]


class RunStore(Protocol):
    def insert(self, run: dict[str, Any], kind: str) -> None: ...
    def load(self, run_id: str) -> dict[str, Any]: ...
    def save(self, run: dict[str, Any], kind: str, data: Any = None) -> None: ...
    def events(self, run_id: str) -> list[dict[str, Any]]: ...


class LoopSession(Protocol):
    @property
    def policy(self) -> RunPolicy: ...
    @property
    def run_id(self) -> str: ...
    @property
    def steps(self) -> int: ...
    @property
    def messages(self) -> list[dict[str, Any]]: ...
    def model_requested(self) -> None: ...
    def record_intent(self, request: ExecutionRequest) -> None: ...
    def record_result(self, operation_id: str, result: str) -> None: ...
    def complete(self, answer: str) -> dict[str, Any]: ...
    def finish(self, status: str, kind: str, data: Any = None) -> dict[str, Any]: ...


class Gateway(Protocol):
    def definitions(self, policy: RunPolicy) -> Sequence[ToolDefinition]: ...
    def prepare(self, run_id: str, call: ToolCall, policy: RunPolicy) -> ExecutionRequest: ...
    async def execute(self, request: ExecutionRequest, policy: RunPolicy) -> str: ...


class Loop(Protocol):
    async def run(self, session: LoopSession, gateway: Gateway) -> dict[str, Any]: ...
