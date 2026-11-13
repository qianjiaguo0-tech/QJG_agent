import asyncio
from pathlib import Path
import sqlite3
import tempfile
import unittest
from uuid import uuid4
from personal_agent.chat.service import ChatService
from personal_agent.plugins.catalog import build_manager
from personal_agent.contracts import Turn
from personal_agent.harness import Harness
from personal_agent.storage.sqlite import SQLiteStore
from personal_agent.storage.chat_sqlite import SQLiteChatStore

class NovelTests(unittest.IsolatedAsyncioTestCase):
    async def test_novel_context_isolated_and_title_persisted(self):
        class Model:
            def __init__(self): self.seen=[]
            async def next_turn(self,messages,tools):
                self.seen.append(messages)
                return Turn(answer="第一章\n雨落下来。")
        with tempfile.TemporaryDirectory() as d:
            model=Model()
            store=SQLiteChatStore(Path(d)/"chat.db")
            service=ChatService(build_manager(data_dir=Path(d),provider="mock",model_override=model),store)
            await service.start()
            novel=await service.create("novel","主角林雨，背景海城","雨城")
            plain=await service.create()
            try:
                for c in (novel,plain):
                    await service.send(c["id"],"开始",uuid4().hex)
                    for _ in range(100):
                        if not (await service.get(c["id"]))["active_message_id"]: break
                        await asyncio.sleep(.01)
                    self.assertFalse((await service.get(c["id"]))["active_message_id"])
                self.assertIn("主角林雨",model.seen[0][-1]["content"])
                self.assertEqual(model.seen[1], [{"role":"user","content":"开始"}])
                restored=SQLiteChatStore(store.path).conversation(novel["id"])
                self.assertEqual(restored["title"],"雨城")
                self.assertEqual(restored["brief"],"主角林雨，背景海城")
                self.assertEqual(restored["messages"][-1]["status"],"completed")
                for args in [("other","","x"),("novel","","x"),("novel","x"*4001,"x")]:
                    with self.assertRaises(ValueError): await service.create(*args)
            finally: await service.close()

    async def test_old_database_migrates_without_losing_history(self):
        with tempfile.TemporaryDirectory() as d:
            path=Path(d)/"old.db"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE conversations(id TEXT PRIMARY KEY,title TEXT NOT NULL,created_at TEXT NOT NULL,updated_at TEXT NOT NULL,active_message_id TEXT)")
                db.execute("INSERT INTO conversations VALUES('old','旧会话','t','t',NULL)")
            db.close()
            store=SQLiteChatStore(path)
            self.assertEqual(store.conversation("old")["mode"],"chat")
            self.assertEqual(store.conversation("old")["title"],"旧会话")
            self.assertEqual(SQLiteChatStore(path).conversation("old")["brief"],"")
