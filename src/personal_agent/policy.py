from __future__ import annotations

from dataclasses import dataclass
import math


@dataclass(frozen=True)
class RunPolicy:
    allowed_tools: tuple[str, ...] = ()
    max_steps: int = 20
    model_timeout_seconds: float = 60
    tool_timeout_seconds: float = 60
    max_message_chars: int = 32_000
    max_context_chars: int = 128_000

    def __post_init__(self) -> None:
        object.__setattr__(self, "allowed_tools", tuple(self.allowed_tools))
        for value in (self.max_steps, self.max_message_chars, self.max_context_chars):
            if type(value) is not int or value <= 0:
                raise ValueError("Limits must be positive integers")
        for value in (self.model_timeout_seconds, self.tool_timeout_seconds):
            if not math.isfinite(value) or value <= 0:
                raise ValueError("Timeouts must be positive and finite")
        if not all(isinstance(name, str) and name for name in self.allowed_tools):
            raise ValueError("Invalid tool allowlist")

    def permits(self, name: str) -> bool:
        return name in self.allowed_tools
