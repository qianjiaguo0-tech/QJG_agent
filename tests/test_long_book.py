import json
import tempfile
import unittest
from pathlib import Path
from personal_agent.capabilities.novel.store import WritingStore
from personal_agent.capabilities.novel.context import compact
from personal_agent.capabilities.novel.agent import WritingAgent
from personal_agent.storage.sqlite import SQLiteStore


class LongBookTests(unittest.TestCase):
    def test_thousand_chapters_reopen_and_search(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/"book.db"
            store=WritingStore(path)
            store.bind("run","book","write")
            store.update("run",plan="test")
            store.bind("other","different","test")
            store.update("other",plan="test")
            store.write("other","other","secret","旧城银钥匙，绝不可跨书返回",0)
            names=[f"chapter_{n:04}" for n in range(1,1001)]
            for n,name in enumerate(names):
                store.write("run",name,name,"旧城银钥匙" if n==7 else "长街细雨",0)
                store.memory_call("run","m"+name,"save_memory",dict(name=name,
                    kind="summary",content="不许泄露真相" if n==999 else "主角启程",
                    source=name,source_revision=1,expected_revision=0))
            for n in range(10):
                store.memory_call("run",str(n),"append_chapters",
                    dict(chapters=",".join(names[n*100:n*100+100]),expected_revision=n))
            store=WritingStore(path)
            self.assertEqual(store.directory("book")["total"],1000)
            def call(tool,**args):
                return store.memory_call("run","query",tool,args)
            self.assertEqual(call("search_memory",query="全部")["progress"]["total"],1000)
            page=call("browse_book",section="progress",chapter=1000,offset=960)
            self.assertEqual(page["items"][-1]["name"],names[-1])
            hits=call("search_passages",query="旧城的银钥匙",offset=0)
            self.assertEqual([item["name"] for item in hits["items"]],[names[7]])
            self.assertEqual(call("memory_page",query="主角",offset=980)["total"],1000)
            store.memory.manual("book",dict(name=names[-1],expected_revision=1,
                content="不许泄露真相",locked=True))
            agent=WritingAgent(None,SQLiteStore(Path(folder)/"runs.db"),store)
            run=agent.create("book","test","continue")
            self.assertEqual(store.state(run)["locked_constraints"][0]["content"],"不许泄露真相")

    def test_compression_preserves_latest_pairs_and_original(self):
        messages=[{"role":"user","content":"keep objective"}]
        for n in range(50):
            messages.extend([{"role":"assistant","tool_call":{"name":"read_document","operation_id":str(n)}},
                             {"role":"tool","operation_id":str(n),"content":"x"*2000}])
        view=compact(messages,{"written":{"draft":2}})
        self.assertEqual(len(messages),101)
        self.assertEqual(view[0],messages[0])
        self.assertEqual(view[-2:],messages[-2:])
        self.assertLess(len(json.dumps(view)),36000)
        for i in range(2,len(view),2):
            self.assertEqual(view[i]["tool_call"]["operation_id"],view[i+1]["operation_id"])
