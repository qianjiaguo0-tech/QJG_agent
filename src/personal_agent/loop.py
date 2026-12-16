"""Agent decision loop. Uses ports only; no SQLite, executor implementation or runtime imports."""
from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Any

from .contracts import Gateway, LoopSession, Model, Turn
from .errors import ToolDenied
from .serialization import encode


class AgentLoop:
    def __init__(self, model: Model) -> None:
        self._model = model

    async def run(self, session: LoopSession, gateway: Gateway) -> dict[str, Any]:
        policy = session.policy
        while session.steps < policy.max_steps:
            messages = session.messages
            if len(encode(messages)) > policy.max_context_chars:
                # Optional bounded view. The persisted transcript is never truncated.
                prepare = getattr(self._model, "context_view", None)
                if prepare is not None:
                    messages = prepare(messages)
                if len(encode(messages)) > policy.max_context_chars:
                    return session.finish("exhausted", "context_limit")
            session.model_requested()
            turn = await asyncio.wait_for(
                self._model.next_turn(messages, gateway.definitions(policy)),
                timeout=policy.model_timeout_seconds,
            )
            if not isinstance(turn, Turn):
                raise TypeError("Model adapter must return Turn")
            if turn.answer is not None:
                if not isinstance(turn.answer, str):
                    raise TypeError("Answer must be text")
                if len(turn.answer) > policy.max_message_chars:
                    return session.finish("exhausted", "answer_limit")
                return session.complete(turn.answer)
            assert turn.call is not None
            try:
                request = gateway.prepare(session.run_id, deepcopy(turn.call), policy)
            except ToolDenied as error:
                return session.finish("blocked", error.reason)
            session.record_intent(request)
            result = await gateway.execute(request, policy)
            session.record_result(request.operation_id, result)
        return session.finish("exhausted", "step_limit")
