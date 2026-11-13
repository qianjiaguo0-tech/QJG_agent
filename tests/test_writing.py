import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from personal_agent.contracts import Turn, ToolCall, ExecutionRequest
from personal_agent.errors import Conflict
from personal_agent.storage.sqlite import SQLiteStore
from personal_agent.capabilities.novel.store import WritingStore
from personal_agent.capabilities.novel.agent import WritingAgent
from personal_agent.capabilities.novel.tools import WritingExecutor, TOOLS


class ScriptModel:
    def __init__(self): self.decisions=0; self.reviews=0; self.review_contexts=[]
    async def next_turn(self,messages,tools):
        if not tools:
            self.review_contexts.append(messages[0]["content"])
            self.reviews+=1
            return Turn(answer=json.dumps({"passed":self.reviews>1,"issues":["主角名字不符"] if self.reviews==1 else [],"summary":"人物核对"}))
        self.decisions+=1
        calls=[
            ("list_documents",{}),
            ("save_plan",{"content":"写第一章→检查→按反馈修订"}),
            ("write_document",{"name":"chapter_001","content":"张三走进海城。","expected_revision":0}),
            # Deliberately try to finish without review; guard must request review.
            None,
            ("read_document",{"name":"chapter_001"}),
            ("write_document",{"name":"chapter_001","content":"林雨走进海城。","expected_revision":1}),
            None,None,
        ]
        call=calls[min(self.decisions-1,len(calls)-1)]
        if call is None: return Turn(answer="完成")
        return Turn(call=ToolCall(*call))


class WritingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store=WritingStore(Path(self.temp.name)/"novels.db")
        self.runs=SQLiteStore(Path(self.temp.name)/"runs.db")

    async def test_real_loop_forces_review_and_repairs(self):
        model=ScriptModel()
        agent=WritingAgent(model,self.runs,self.store)
        run=agent.create("book_a","主角林雨","写开头")
        result=await agent.run(run)
        self.assertEqual(result["status"],"completed")
        self.assertEqual(model.reviews,2)
        self.assertIn("execution_plan",model.review_contexts[0])
        self.assertIn("写第一章",model.review_contexts[0])
        self.assertEqual(self.store.read("book_a","chapter_001")["content"],"林雨走进海城。")
        self.assertEqual(len(self.store.versions("book_a","chapter_001")),2)
        self.assertTrue(self.store.state(run)["reviews"][-1]["passed"])
        self.assertGreater(len(self.runs.events(run)),6)

    async def test_version_conflict_idempotency_and_confirmation(self):
        self.store.bind("r","a","goal");self.store.update("r",plan="write")
        first=self.store.write("r","op","bible","first",0)
        self.assertEqual(self.store.write("r","op","bible","first",0),first)
        with self.assertRaises(Conflict): self.store.write("r","op","bible","changed",0)
        with self.assertRaises(Conflict): self.store.write("r","next","bible","changed",1)
        self.store.confirm("a","bible",1)
        self.store.update("r",reads={"bible":1})
        self.store.write("r","next","bible","second",1)
        self.assertEqual(self.store.list("a")[0]["confirmed_revision"],1)
        with self.assertRaises(Conflict): self.store.confirm("a","bible",1)
        self.store.restore("a","bible",1,2)
        self.assertEqual(self.store.read("a","bible")["revision"],3)
        self.assertEqual(self.store.read("a","bible")["content"],"first")
        self.assertEqual(self.store.list("b"),[])

    async def test_scope_and_argument_rejection(self):
        self.store.bind("r","a","goal")
        ex=WritingExecutor(self.store,ScriptModel(),"r")
        with self.assertRaises(ValueError):
            await ex.execute(ExecutionRequest("other","op","list_documents",{},1))
        write=next(t for t in TOOLS if t.name=="write_document")
        for args in [
            {"name":"../secrets","content":"x","expected_revision":0},
            {"name":"bible","content":"x","expected_revision":0,"project":"other"},
            {"name":"bible","content":"x","expected_revision":True},
        ]:
            with self.assertRaises(ValueError): write.validate(args)

    async def test_restart_preserves_artifacts_and_marks_interrupted(self):
        self.store.bind("r","a","goal");self.store.update("r",plan="write")
        self.store.write("r","op","memory","剧情摘要",0)
        reopened=WritingStore(self.store.path);reopened.interrupt_pending()
        self.assertEqual(reopened.state("r")["phase"],"interrupted")
        self.assertEqual(reopened.read("a","memory")["content"],"剧情摘要")

    async def test_cancel_preserves_written_draft(self):
        ready=asyncio.Event()
        class Slow(ScriptModel):
            async def next_turn(inner,messages,tools):
                if inner.decisions>=3:
                    ready.set();await asyncio.Event().wait()
                return await super().next_turn(messages,tools)
        agent=WritingAgent(Slow(),self.runs,self.store)
        run=agent.create("a","设定","写作")
        task=asyncio.create_task(agent.run(run))
        await asyncio.wait_for(ready.wait(),3)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError): await task
        self.assertEqual(self.store.state(run)["phase"],"cancelled")
        self.assertEqual(self.store.read("a","chapter_001")["revision"],1)

    async def test_unending_agent_has_step_limit(self):
        class Endless:
            async def next_turn(self,messages,tools): return Turn(call=ToolCall("list_documents",{}))
        agent=WritingAgent(Endless(),self.runs,self.store)
        run=agent.create("a","x","x")
        result=await agent.run(run)
        self.assertEqual(result["status"],"exhausted")
        self.assertEqual(result["steps"],16)
