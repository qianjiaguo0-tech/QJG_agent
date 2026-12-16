import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from personal_agent.plugins.rpc import Broker, execute, pack, worker_environment
from personal_agent.plugins.catalog import build_manager
from test_writing import ScriptModel


class RPCTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_novel_worker_uses_host_model_and_versioned_store(self):
        with tempfile.TemporaryDirectory() as directory:
            model=ScriptModel()
            manager=build_manager(data_dir=Path(directory),provider='deepseek',model_override=model)
            await manager.start()
            try:
                feature=manager.feature('novel')
                run=feature.create('book_a','主角林雨','写开头')
                with patch.dict(os.environ, {'DEEPSEEK_API_KEY':'test-secret-not-for-worker'}):
                    result=await execute(feature,run)
                self.assertEqual(result['status'],'completed')
                self.assertEqual(model.reviews,2)
                self.assertEqual(feature.agent.store.read('book_a','chapter_001')['revision'],2)
                _,services=feature.worker_rpc(run)
                broker=Broker(services)
                for number,method,args in [(1,'runs.load',['another-run']),(2,'artifacts.read',['another-book','chapter_001']),(3,'artifacts.confirm',['book_a','chapter_001',2])]:
                    reply=await broker.handle({'v':1,'id':number,'method':method,'args':args,'kwargs':{}})
                    self.assertIn('error',reply)
                with self.assertRaises(ValueError):
                    await broker.handle({'v':1,'id':3,'method':'runs.load','args':[run],'kwargs':{}})
            finally:
                await manager.close()

    async def test_environment_and_size_limit(self):
        with patch.dict(os.environ,{'DEEPSEEK_API_KEY':'secret','OTHER_TOKEN':'secret','PYTHONPATH':'bad'}):
            env=worker_environment()
            self.assertNotIn('DEEPSEEK_API_KEY',env)
            self.assertNotIn('OTHER_TOKEN',env)
            self.assertNotIn('PYTHONPATH',env)
        with self.assertRaises(ValueError): pack({'data':'x'*2_000_000})

    async def test_cancel_during_host_model_does_not_replay(self):
        class WaitingModel:
            calls=0
            async def next_turn(self,messages,tools):
                self.calls+=1
                await asyncio.sleep(30)
        with tempfile.TemporaryDirectory() as directory:
            model=WaitingModel()
            manager=build_manager(data_dir=Path(directory),provider='mock',model_override=model)
            await manager.start()
            try:
                feature=manager.feature('chat')
                run=feature.create('a','','hello')
                task=asyncio.create_task(execute(feature,run))
                for _ in range(200):
                    if model.calls: break
                    await asyncio.sleep(.01)
                self.assertEqual(model.calls,1)
                task.cancel()
                with self.assertRaises(asyncio.CancelledError): await task
                result=feature.worker_stopped(run,'cancelled')
                self.assertEqual(result['status'],'cancelled')
                self.assertEqual(model.calls,1)
            finally: await manager.close()

class RPCErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_safe_model_and_argument_errors(self):
        from personal_agent.errors import ModelError
        def invalid(): raise ValueError('private detail')
        async def model(): raise ModelError('balance')
        broker=Broker({'invalid':invalid,'model':model})
        a=await broker.handle({'v':1,'id':1,'method':'invalid','args':[],'kwargs':{}})
        self.assertEqual(a,{'v':1,'id':1,'error':'invalid_arguments'})
        b=await broker.handle({'v':1,'id':2,'method':'model','args':[],'kwargs':{}})
        self.assertEqual(b,{'v':1,'id':2,'error':'model','code':'balance'})
    async def test_model_error_survives_real_worker(self):
        from personal_agent.errors import ModelError
        class FailedModel:
            async def next_turn(self,messages,tools): raise ModelError('balance')
        with tempfile.TemporaryDirectory() as folder:
            manager=build_manager(data_dir=Path(folder),provider='mock',model_override=FailedModel())
            await manager.start()
            try:
                feature=manager.feature('chat');run=feature.create('p','','hello')
                result=await execute(feature,run)
                self.assertEqual(result['error_code'],'balance')
                self.assertEqual(result['status'],'failed')
            finally: await manager.close()

class StoryErrorTests(unittest.IsolatedAsyncioTestCase):
    async def test_story_evidence_error_is_preserved(self):
        from personal_agent.errors import StoryConflict
        def reject():raise StoryConflict('evidence')
        reply=await Broker({'stage':reject}).handle({'v':1,'id':1,'method':'stage','args':[],'kwargs':{}})
        self.assertEqual(reply,{'v':1,'id':1,'error':'story_conflict','code':'evidence'})
    async def test_repeated_identical_failures_stop_before_model_call(self):
        from personal_agent.capabilities.novel.agent import GuardedModel
        messages=[]
        for i in range(3):
            key=str(i)
            messages.extend([{'role':'assistant','tool_call':{'name':'stage_chapter','arguments':{'name':'chapter_001'},'operation_id':key}}, {'role':'tool','operation_id':key,'content':'{"error":"bad evidence"}'}])
        result=await GuardedModel(None,None,'r').next_turn(messages,[])
        self.assertIn('失败3次',result.answer)
