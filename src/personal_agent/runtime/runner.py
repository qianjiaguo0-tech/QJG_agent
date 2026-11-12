"""Task ownership, cancellation and failure classification; no agent decision logic."""
from __future__ import annotations

import asyncio
from typing import Any

from ..contracts import Gateway, Loop
from ..errors import Conflict
from .lifecycle import RunLifecycle


class Runner:
    def __init__(self, loop: Loop, lifecycle: RunLifecycle, gateway: Gateway) -> None:
        self._loop = loop
        self._lifecycle = lifecycle
        self._gateway = gateway

    async def run(self, run_id: str) -> dict[str, Any]:
        session = self._lifecycle.claim(run_id)
        try:
            return await self._loop.run(session, self._gateway)
        except asyncio.CancelledError:
            session.finish("needs_review" if session.has_pending else "cancelled", "cancelled")
            raise
        except Conflict:
            raise
        except Exception as error:
            status = "needs_review" if session.has_pending else "failed"
            return session.finish(status, "error", {"type": type(error).__name__})
