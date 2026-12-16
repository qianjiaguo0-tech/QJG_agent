import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from personal_agent.capabilities.novel.store import WritingStore
from personal_agent.plugins.catalog import build_manager
from personal_agent.plugins.rpc import execute
from personal_agent.contracts import Turn, ToolCall
from personal_agent.errors import Conflict


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=WritingStore(Path(self.temp.name)/'novels.db')
        self.store.bind('run','book','write');self.store.update('run',plan='write')
        self.store.write('run','doc','chapter_001','first',0)
        self.args={'name':'hero','kind':'character','content':'主角林雨','source':'chapter_001','source_revision':1,'expected_revision':0}
    def test_locked_change_is_proposal_and_manual_edit_is_versioned(self):
        first=self.store.memory_call('run','m1','save_memory',self.args)
        self.store.memory.manual('book',{'name':'hero','expected_revision':1,'content':'主角林雨','locked':True})
        proposal=self.store.memory_call('run','m2','save_memory',dict(self.args,content='主角张三',expected_revision=2))
        self.assertEqual(proposal['content'],'主角林雨');self.assertEqual(proposal['proposal']['content'],'主角张三')
        self.assertTrue(proposal['locked'])
        self.assertEqual(self.store.memory_call('run','m2','save_memory',dict(self.args,content='主角张三',expected_revision=2)),proposal)
        with self.assertRaises(Conflict): self.store.memory.manual('book',{'name':'hero','expected_revision':2,'content':'bad','locked':False})
        self.assertEqual(self.store.memory.items('other'),[])
    def test_source_versions_and_checkpoint_survive_reopen(self):
        self.store.memory_call('run','m','save_memory',dict(self.args,name='summary_001',kind='summary'))
        self.store.memory_call('run','p','plan_chapters',{'chapters':'chapter_001,chapter_002','expected_revision':0})
        with self.assertRaises(Conflict): self.store.memory_call('run','done','complete_chapter',{'name':'chapter_001'})
        self.store.update('run',reviews=[{'passed':True,'versions':{'chapter_001':1}}])
        self.store.memory_call('run','done','complete_chapter',{'name':'chapter_001'})
        reopened=WritingStore(self.store.path)
        self.assertEqual([x['status'] for x in reopened.memory.progress('book')['chapters']],['completed','pending'])
        reopened.update('run',reads={'chapter_001':1})
        reopened.write('run','doc2','chapter_001','second',1)
        self.assertTrue(reopened.memory.items('book')[0]['stale_source'])
        self.assertEqual(reopened.memory.progress('book')['chapters'][0]['status'],'needs_review')
        with self.assertRaises(Conflict): reopened.memory_call('run','new','save_memory',dict(self.args,source_revision=99))


class SerialModel:
    def __init__(self,start,count,plan_revision):
        calls=[]
        names=[f'chapter_{i:03}' for i in range(1,start+count)]
        calls.append(('plan_chapters',{'chapters':','.join(names),'expected_revision':plan_revision}))
        calls.append(('save_plan',{'content':'逐章写作、审稿、保存摘要，再推进'}))
        for i in range(start,start+count):
            name=f'chapter_{i:03}'
            calls.extend([
                ('write_document',{'name':name,'content':f'林雨开始第{i}天的旅程。','expected_revision':0}),
                ('review_changes',{}),
                ('save_memory',{'name':f'summary_{i:03}','kind':'summary','content':f'第{i}天旅程开始','source':name,'source_revision':1,'expected_revision':0}),
                ('complete_chapter',{'name':name})])
        self.calls=iter(calls);self.seen=[]
    async def next_turn(self,messages,tools):
        if not tools: return Turn(answer=json.dumps({'passed':True,'issues':[],'summary':'检查当前章节'}))
        self.seen.extend(m['content'] for m in messages if m['role']=='tool')
        call=next(self.calls,None)
        return Turn(call=ToolCall(*call)) if call else Turn(answer='章节已完成')


class ContinuousTests(unittest.IsolatedAsyncioTestCase):
    async def test_five_chapters_then_continue_in_new_worker(self):
        with tempfile.TemporaryDirectory() as folder:
            model=SerialModel(1,5,0)
            manager=build_manager(data_dir=Path(folder),provider='deepseek',model_override=model)
            await manager.start()
            try:
                feature=manager.feature('novel');run=feature.create('book','主角林雨','写五章')
                result=await execute(feature,run)
                self.assertEqual(result['status'],'completed')
                progress=feature.workspace('book')['progress']
                self.assertEqual(len(progress['chapters']),5)
                self.assertTrue(all(c['status']=='completed' for c in progress['chapters']))
                memory=feature.workspace('book')['memories'][0]
                feature.action('book','edit_memory',{'name':memory['name'],'expected_revision':memory['revision'],'content':'林雨发现此前记忆存在矛盾，续写需核对','locked':True})
                second=SerialModel(6,1,progress['revision']);feature.runtime.model=second
                run2=feature.create('book','主角林雨','继续第六章')
                result=await execute(feature,run2)
                self.assertEqual(result['status'],'completed')
                self.assertIn('此前记忆存在矛盾',''.join(second.seen))
                self.assertEqual(len(feature.workspace('book')['progress']['chapters']),6)
            finally: await manager.close()
