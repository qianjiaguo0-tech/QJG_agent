"""Visible offline demo adapter, with no external service calls."""
import asyncio

from ..contracts import Turn


class ChatMockModel:
    async def next_turn(self, messages, tools):
        await asyncio.sleep(0.7)
        turns = sum(message["role"] == "user" for message in messages)
        return Turn(answer=(
            "已收到你的消息。\n\n"
            "当前是离线演示模式，还没有连接真实 AI 模型，所以我暂时不能进行推理或执行任务。"
            f"这段会话已包含 {turns} 轮用户消息；聊天记录和会话切换已经可以使用。"
        ))
