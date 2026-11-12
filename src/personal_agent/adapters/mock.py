from __future__ import annotations

from typing import Any, Mapping, Sequence

from ..contracts import ToolSpec, Turn


class MockModel:
    """Offline smoke-test adapter; not a real AI model."""

    async def next_turn(
        self, messages: Sequence[Mapping[str, Any]], tools: Sequence[ToolSpec]
    ) -> Turn:
        return Turn(answer="Harness is running. No model, network, or business tools are connected.")
