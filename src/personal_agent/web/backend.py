"""Trusted chat composition. Provider choice and credentials stay server-side."""
import os

from ..adapters.chat_mock import ChatMockModel
from ..harness import Harness
from ..policy import RunPolicy


class ChatBackend:
    def __init__(self, model, store, *, provider, model_name):
        self.model, self.runs = model, store
        self._harness = Harness(model, store)
        self._policy = RunPolicy(model_timeout_seconds=120 if provider == "deepseek" else 60)
        self.public = {"mode": provider, "model": model_name}

    def create(self, prompt, *, history=()):
        return self._harness.create(prompt, self._policy, history=history)

    async def run(self, run_id):
        return await self._harness.run(run_id)


def make_backend(store, provider="auto"):
    if provider not in {"auto", "mock", "deepseek"}:
        raise ValueError("Unknown chat provider")
    if provider == "auto":
        provider = "deepseek" if os.environ.get("DEEPSEEK_API_KEY", "").strip() else "mock"
    if provider == "deepseek":
        from ..adapters.deepseek import DeepSeekModel, MODEL
        return ChatBackend(DeepSeekModel.from_environment(), store,
                           provider="deepseek", model_name=MODEL)
    return ChatBackend(ChatMockModel(), store, provider="mock", model_name="离线演示")
