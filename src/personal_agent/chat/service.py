from __future__ import annotations

import asyncio
import re
from typing import Any

from .contracts import ChatAgent, ChatStore, NovelAgent
from ..errors import MODEL_ERRORS
from ..novel import prepare_prompt, validate_project


class ChatService:
    def __init__(self, agent: ChatAgent, store: ChatStore, novelist: NovelAgent | None = None) -> None:
        self._agent, self._store = agent, store
        self._novelist = novelist
        self._tasks: dict[str, asyncio.Task] = {}

    async def start(self) -> None:
        # The web composition root holds an exclusive data-directory lock.
        self._store.interrupt_pending()
        if self._novelist: self._novelist.start()

    async def create(self, mode="chat", brief="", title="新会话") -> dict[str, Any]:
        validate_project(mode, brief, title)
        return self._store.create_conversation(mode, brief.strip(), title.strip())

    async def list(self) -> list[dict[str, Any]]:
        return self._store.list_conversations()

    async def get(self, conversation_id: str) -> dict[str, Any]:
        return self._store.conversation(conversation_id)

    async def send(self, conversation_id: str, content: str, request_id: str) -> dict[str, Any]:
        if not isinstance(content, str) or not content.strip() or len(content) > 32_000:
            raise ValueError("消息不能为空，且不能超过 32000 个字符")
        if not isinstance(request_id, str) or not re.fullmatch(r"[a-f0-9-]{32,36}", request_id):
            raise ValueError("无效的请求编号")
        conversation = self._store.conversation(conversation_id)
        if conversation["mode"] == "novel" and len(content) > 24000:
            raise ValueError("小说单次输入最多 24000 字符")
        message_id, created = self._store.enqueue(conversation_id, content.strip(), request_id)
        if created:
            task = asyncio.create_task(self._reply(conversation_id, message_id))
            self._tasks[message_id] = task
            task.add_done_callback(lambda done: self._tasks.pop(message_id, None))
        return self._store.conversation(conversation_id)

    async def _reply(self, conversation_id: str, message_id: str) -> None:
        try:
            conversation = self._store.conversation(conversation_id)
            pending_index = next(i for i, m in enumerate(conversation["messages"]) if m["id"] == message_id)
            preceding = conversation["messages"][:pending_index]
            prompt = preceding[-1]["content"]
            history = [
                {"role": m["role"], "content": m["content"]}
                for m in preceding[:-1] if m["status"] == "completed"
            ]
            if conversation["mode"] == "novel" and self._novelist:
                run_id = self._novelist.create(conversation_id, conversation["brief"], prompt, history=history)
                agent = self._novelist
            else:
                if conversation["mode"] == "novel":
                    prompt = prepare_prompt(conversation["brief"], prompt)
                run_id = self._agent.create(prompt, history=history)
                agent = self._agent
            self._store.attach_run(message_id, run_id)
            result = await agent.run(run_id)
            status = result["status"]
            content = result.get("answer") or MODEL_ERRORS.get(result.get("error_code")) or {
                "cancelled": "已停止回复。",
                "exhausted": "本次会话已达到运行或上下文限额，请新建会话。",
                "blocked": "当前操作未获授权。",
                "needs_review": "任务结果需要核对，未自动重试。",
            }.get(status, "本次回复未完成，请稍后重试。")
            self._store.finish(message_id, status, content)
        except asyncio.CancelledError:
            self._store.finish(message_id, "cancelled", "已停止回复。")
            raise
        except Exception:
            # Never expose adapter exception text / credentials to the browser.
            self._store.finish(message_id, "failed", "回复失败，请重试或新建会话。")

    async def workspace(self, conversation_id):
        conversation=self._store.conversation(conversation_id)
        if conversation["mode"]!="novel" or self._novelist is None:
            return {"documents":[],"tasks":[],"available":False}
        return dict(self._novelist.workspace(conversation_id),available=True)

    async def document(self, conversation_id, name, revision=0):
        await self.workspace(conversation_id)
        if self._novelist is None: raise ValueError("Writing backend unavailable")
        return self._novelist.document(conversation_id,name,revision)

    async def change_document(self, conversation_id, name, expected, action, revision=0):
        conversation=self._store.conversation(conversation_id)
        if conversation["active_message_id"]:
            from ..errors import Conflict
            raise Conflict("请先停止当前创作再修改版本")
        if self._novelist is None or conversation["mode"]!="novel": raise ValueError("Not a novel")
        return self._novelist.change_document(conversation_id,name,expected,action,revision)

    async def cancel(self, conversation_id: str) -> dict[str, Any]:
        conversation = self._store.conversation(conversation_id)
        message_id = conversation["active_message_id"]
        task = self._tasks.get(message_id)
        if task is not None:
            task.cancel()
            # Handle cancellation before coroutine's first instruction as well.
            self._store.finish(message_id, "cancelled", "已停止回复。")
        return self._store.conversation(conversation_id)

    async def close(self) -> None:
        tasks = list(self._tasks.items())
        for message_id, task in tasks:
            task.cancel()
            self._store.finish(message_id, "cancelled", "服务已停止，本次回复已取消。")
        await asyncio.gather(*(task for _, task in tasks), return_exceptions=True)
