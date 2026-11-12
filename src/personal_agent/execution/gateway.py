"""Only this module routes tool calls to executors."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Mapping, Sequence
from uuid import uuid4

from ..contracts import ExecutionRequest, Executor, ToolCall, ToolDefinition, ToolSpec
from ..errors import ToolDenied
from ..policy import RunPolicy
from ..serialization import encode


class ToolGateway:
    def __init__(self, tools: Sequence[ToolSpec], executors: Mapping[str, Executor]) -> None:
        self._tools = {tool.name: deepcopy(tool) for tool in tools}
        if len(self._tools) != len(tools):
            raise ValueError("Duplicate tool name")
        self._executors = dict(executors)

    def definitions(self, policy: RunPolicy) -> tuple[ToolDefinition, ...]:
        return tuple(
            ToolDefinition(tool.name, tool.description, deepcopy(tool.input_schema))
            for tool in self._tools.values() if policy.permits(tool.name)
        )

    def _validate(self, call: ToolCall, policy: RunPolicy) -> tuple[ToolSpec, dict]:
        spec = self._tools.get(call.name)
        if spec is None or not policy.permits(call.name):
            raise ToolDenied("tool_denied")
        if spec.executor not in self._executors:
            raise ToolDenied("executor_unavailable")
        try:
            arguments = deepcopy(dict(call.arguments))
            if len(encode(arguments)) > policy.max_message_chars:
                raise ToolDenied("arguments_limit")
            spec.validate(deepcopy(arguments))
        except (ValueError, TypeError):
            raise ToolDenied("arguments_invalid") from None
        return spec, arguments

    def prepare(self, run_id: str, call: ToolCall, policy: RunPolicy) -> ExecutionRequest:
        _, arguments = self._validate(call, policy)
        return ExecutionRequest(
            run_id, uuid4().hex, call.name, arguments, policy.tool_timeout_seconds,
        )

    async def execute(self, request: ExecutionRequest, policy: RunPolicy) -> str:
        # Re-check at execution time, even for directly constructed requests.
        spec, arguments = self._validate(ToolCall(request.tool_name, request.arguments), policy)
        isolated_request = ExecutionRequest(
            request.run_id, request.operation_id, request.tool_name, arguments,
            policy.tool_timeout_seconds,
        )
        result = await asyncio.wait_for(
            self._executors[spec.executor].execute(isolated_request),
            timeout=policy.tool_timeout_seconds,
        )
        if not isinstance(result, str):
            raise TypeError("Tool result must be text")
        if len(result) > policy.max_message_chars:
            raise ValueError("Tool result exceeds message limit")
        return result
