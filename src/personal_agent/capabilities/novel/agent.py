"""Bounded plan/tool/review loop using the existing Harness."""
import asyncio
import json
from ...contracts import ToolCall, Turn
from ...harness import Harness
from ...policy import RunPolicy
from .tools import TOOLS, WritingExecutor, valid_name

INSTRUCTIONS = """
你是有作品工具的小说创作智能体，必须实际使用工具完成任务，不能用聊天正文冒充已保存作品。
先 list_documents 并读取相关设定、memory、大纲和章节，再 save_plan 拆解本次目标。
根据读取到的实际内容自主决定步骤、更新计划、写入作品文档。
工具名称不是文件路径，不能访问其他小说。不要在工具参数提供项目ID。
用户明确要求优先；人物、风格、篇幅由用户指定，未指定时提出暂定方案。
初始设定不能随意推翻，重大冲突在最终答复提问；旧确认版本受保护，所有写入是新草稿。
一轮处理有限范围，避免一口气生成整本书。修改前读取，使用准确 expected_revision。
写作后更新相关人物/伏笔/剧情摘要（memory），再 review_changes。
检查发现问题则读取最新稿并修订，再检查；最多3次检查，16次决策，10分钟。
检查不能保证文学质量。达到限额要如实报告未完成项。
最终简短列出真正保存的文档与版本、检查结论和剩余问题，不重复整篇正文。
如果用户只询问或信息不足，可以不写稿；不要声称已经完成不存在的工作。
"""


class GuardedModel:
    def __init__(self, model, store, run_id):
        self.model,self.store,self.run_id=model,store,run_id

    async def next_turn(self,messages,tools):
        turn=await self.model.next_turn([{"role":"system","content":INSTRUCTIONS},*messages],tools)
        state=self.store.state(self.run_id)
        if turn.answer is not None and state["written"]:
            reviews=state["reviews"]
            current=reviews and reviews[-1]["versions"]==state["written"]
            passed=current and reviews[-1]["passed"]
            if not passed and len(reviews)<3:
                # Tool feedback re-enters the loop; the model cannot skip review by saying "done".
                return Turn(call=ToolCall("review_changes",{}))
            if not passed:
                return Turn(answer="草稿已保存，但检查尚未通过或已达到检查上限，请查看作品工作台。\n"+turn.answer)
        return turn


class WritingAgent:
    def __init__(self,model,runs,store,*,harness_factory=Harness):
        self.model,self.runs,self.store=model,runs,store
        self.harness_factory=harness_factory

    def _harness(self,run_id):
        return self.harness_factory(GuardedModel(self.model,self.store,run_id),self.runs,TOOLS,
                       {"writing":WritingExecutor(self.store,self.model,run_id)})

    def create(self, project, brief, request, *, history=()):
        # Previous chat provides intent only; durable documents are authoritative artifacts.
        context="\n".join(m["role"]+": "+m["content"][:500] for m in history[-4:])
        base="初始设定：\n"+brief+"\n当前目标：\n"+request
        previous=self.store.workspace(project)["tasks"]
        continuation=json.dumps(previous[0],ensure_ascii=False)[:3500] if previous else ""
        prompt=base+"\n上次任务与最近讨论（可能过时，需读取作品核对）：\n"+(continuation+"\n"+context)[:max(0,31000-len(base))]
        policy=RunPolicy(allowed_tools=tuple(t.name for t in TOOLS),max_steps=16,
                         model_timeout_seconds=120,tool_timeout_seconds=125,
                         max_context_chars=180000)
        # Creation only requires the same tool names; binding is established before running.
        run_id=self.harness_factory(self.model,self.runs).create(prompt,policy)
        self.store.bind(run_id,project,request+"\n初始设定："+brief)
        return run_id

    async def run(self,run_id):
        try:
            result=await asyncio.wait_for(self._harness(run_id).run(run_id),600)
            state=self.store.state(run_id)
            phase=result["status"]
            if phase=="completed" and state["written"] and (not state["reviews"] or not state["reviews"][-1]["passed"] or state["reviews"][-1]["versions"]!=state["written"]):
                phase="review_failed"
            self.store.update(run_id,phase=phase)
            return result
        except asyncio.CancelledError:
            self.store.update(run_id,phase="cancelled")
            raise
        except asyncio.TimeoutError:
            self.store.update(run_id,phase="exhausted")
            return {"status":"exhausted","answer":"达到10分钟限额；已保存草稿和计划，可发送继续指令。"}
        except Exception:
            self.store.update(run_id,phase="failed")
            raise

    def workspace(self,project):
        return self.store.workspace(project)

    def start(self):
        self.store.interrupt_pending()

    def document(self, project, name, revision=0):
        valid_name(name)
        if type(revision) is not int or revision<0: raise ValueError("Invalid revision")
        return dict(self.store.read(project,name,revision),versions=self.store.versions(project,name))

    def change_document(self,project,name,expected,action,revision=0):
        valid_name(name)
        if type(expected) is not int or expected<1: raise ValueError("Invalid version")
        if action=="confirm": return self.store.confirm(project,name,expected)
        if action=="restore" and type(revision) is int and revision>0:
            return self.store.restore(project,name,revision,expected)
        raise ValueError("Invalid action")
