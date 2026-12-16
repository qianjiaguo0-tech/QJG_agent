"""Generic conversation host. Feature behavior comes exclusively from plugins."""
from __future__ import annotations
import asyncio
import re
from typing import Any
from .contracts import ChatStore
from ..errors import MODEL_ERRORS, Conflict, ContextOverflow


class ChatService:
    def __init__(self, plugins, store: ChatStore):
        self.plugins,self._store=plugins,store
        self._tasks={}

    async def start(self):
        await self.plugins.start()
        self._store.interrupt_pending()

    def catalog(self):
        return self.plugins.catalog()

    async def create(self,mode="chat",brief="",title="新会话"):
        if not isinstance(mode,str):raise ValueError("Invalid feature")
        feature=self.plugins.feature(mode)
        if not isinstance(title,str) or not title.strip() or len(title)>80:raise ValueError("Invalid title")
        if not isinstance(brief,str) or len(brief)>4000:raise ValueError("Invalid background")
        feature.validate(brief,title)
        return self._store.create_conversation(mode,brief.strip(),title.strip())

    async def list(self):
        return self._store.list_conversations()

    async def get(self,conversation_id):
        conversation=self._store.conversation(conversation_id)
        latest=next((m.get("run_id") for m in reversed(conversation["messages"]) if m.get("run_id")),None)
        if latest:
            conversation["monitor"]=self.plugins.services["runtime"][1].runs.monitor(latest)
        return conversation

    async def send(self,conversation_id,content,request_id):
        conversation=self._store.conversation(conversation_id)
        feature=self.plugins.feature(conversation["mode"])
        limit=min(32000,feature.descriptor["max_input"])
        if not isinstance(content,str) or not content.strip() or len(content)>limit:
            raise ValueError("Invalid message")
        if not isinstance(request_id,str) or not re.fullmatch(r"[a-f0-9-]{32,36}",request_id):
            raise ValueError("Invalid request ID")
        message_id,created=self._store.enqueue(conversation_id,content.strip(),request_id)
        if created:
            task=asyncio.create_task(self._reply(conversation_id,message_id))
            self._tasks[message_id]=task
            task.add_done_callback(lambda done:self._tasks.pop(message_id,None))
        return await self.get(conversation_id)

    async def _reply(self,conversation_id,message_id):
        try:
            conversation=self._store.conversation(conversation_id)
            index=next(i for i,m in enumerate(conversation["messages"]) if m["id"]==message_id)
            preceding=conversation["messages"][:index]
            history=[{"role":m["role"],"content":m["content"]} for m in preceding[:-1] if m["status"]=="completed"]
            # Lease covers create+run: a provider cannot be unloaded during a feature task.
            with self.plugins.use(conversation["mode"]) as feature:
                run_id=feature.create(conversation_id,conversation["brief"],preceding[-1]["content"],history=history)
                self._store.attach_run(message_id,run_id)
                result=await feature.run(run_id)
            status=result["status"]
            content=result.get("answer") or MODEL_ERRORS.get(result.get("error_code")) or {
                "cancelled":"已停止回复。",
                "exhausted":"达到本次运行限额。已保存成果可在工作台查看，请缩小目标或发送继续指令。",
                "blocked":"当前操作未获授权。",
                "needs_review":"任务结果需要核对，未自动重试。",
            }.get(status,"本次回复未完成，请稍后重试。")
            self._store.finish(message_id,status,content)
        except ContextOverflow:
            self._store.finish(message_id,"blocked","锁定设定超过本轮容量，已停止生成。请先精简锁定内容。")
        except asyncio.CancelledError:
            self._store.finish(message_id,"cancelled","已停止回复。")
            raise
        except Exception:
            self._store.finish(message_id,"failed","回复失败，请检查功能插件状态或稍后重试。")

    async def workspace(self,conversation_id):
        c=self._store.conversation(conversation_id)
        with self.plugins.use(c["mode"]) as feature:return feature.workspace(conversation_id)

    async def action(self,conversation_id,action,arguments):
        if not isinstance(action,str) or not isinstance(arguments,dict):raise ValueError("Invalid action")
        c=self._store.conversation(conversation_id)
        with self.plugins.use(c["mode"]) as feature:
            declaration=feature.actions.get(action)
            if declaration is None:raise ValueError("Unsupported plugin action")
            if declaration["mutates"] and c["active_message_id"]:raise Conflict("请先停止当前任务再修改版本")
            return feature.action(conversation_id,action,arguments)

    async def cancel(self,conversation_id):
        c=self._store.conversation(conversation_id)
        message_id=c["active_message_id"]
        task=self._tasks.get(message_id)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self._store.finish(message_id,"cancelled","已停止回复。")
        return await self.get(conversation_id)

    async def close(self):
        tasks=list(self._tasks.items())
        for message_id,task in tasks:
            task.cancel()

        await asyncio.gather(*(task for _,task in tasks),return_exceptions=True)
        for message_id, task in tasks:
            self._store.finish(message_id,"cancelled","服务已停止，本次回复已取消。")
        await self.plugins.close()
