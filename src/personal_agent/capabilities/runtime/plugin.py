"""Shared model, persistence and Harness factory provider."""
import os
from types import SimpleNamespace
from ...harness import Harness
from ...adapters.chat_mock import ChatMockModel
from ...storage.sqlite import SQLiteStore


def apply(context):
    provider=context.options["provider"]
    if provider=="auto":provider="deepseek" if os.environ.get("DEEPSEEK_API_KEY","").strip() else "mock"
    if provider not in {"mock","deepseek"}:raise ValueError("Unknown model provider")
    model=context.options.get("model_override")
    if model is None:
        if provider=="deepseek":
            from ...adapters.deepseek import DeepSeekModel
            model=DeepSeekModel.from_environment()
        else:model=ChatMockModel()
    public={"mode":provider,"model":"deepseek-v4-pro" if provider=="deepseek" else "离线演示"}
    runtime=SimpleNamespace(model=model,runs=SQLiteStore(context.options["data_dir"]/"runs.sqlite3"),
                            harness_factory=Harness,public=public)
    context.provide("runtime",runtime)
