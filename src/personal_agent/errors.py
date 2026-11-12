"""Shared errors; no infrastructure dependencies."""


class Conflict(RuntimeError):
    pass


class ToolDenied(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason
