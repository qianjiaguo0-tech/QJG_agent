"""Explicit task transitions, independent of persistence."""
from ..errors import Conflict

TRANSITIONS = {
    "ready": frozenset({"running"}),
    "failed": frozenset({"running"}),
    "cancelled": frozenset({"running"}),
    "running": frozenset({
        "completed", "blocked", "failed", "cancelled", "exhausted", "needs_review", "ready",
    }),
    "needs_review": frozenset({"ready"}),
    "completed": frozenset(),
    "blocked": frozenset(),
    "exhausted": frozenset(),
}


def transition(previous: str, target: str) -> None:
    if target not in TRANSITIONS.get(previous, ()):
        raise Conflict(f"Invalid task transition: {previous} -> {target}")
