import asyncio
import multiprocessing
import os
from pathlib import Path
import tempfile
import time
import unittest
from personal_agent.plugins.worker import supervise
from personal_agent.plugins.catalog import build_manager


def hanging(pipe):
    time.sleep(30)


def crashing(pipe):
    os._exit(7)


class WorkerTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_plugin_process(self):
        with tempfile.TemporaryDirectory() as directory:
            manager = build_manager(data_dir=Path(directory), provider='mock')
            await manager.start()
            try:
                feature = manager.feature('chat')
                self.assertEqual(type(feature).__name__, 'ProcessFeature')
                run = feature.create('project', '', 'hello')
                result = await feature.run(run)
                self.assertEqual(result['status'], 'completed')
            finally:
                await manager.close()

    async def test_timeout_reaps_process(self):
        before = {p.pid for p in multiprocessing.active_children()}
        with self.assertRaises(TimeoutError):
            await supervise(hanging, (), timeout=.1)
        self.assertEqual(before, {p.pid for p in multiprocessing.active_children()})

    async def test_cancellation_reaps_process(self):
        before = {p.pid for p in multiprocessing.active_children()}
        task = asyncio.create_task(supervise(hanging, ()))
        await asyncio.sleep(.1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(before, {p.pid for p in multiprocessing.active_children()})

    async def test_crash_does_not_retry(self):
        with self.assertRaises(RuntimeError):
            await supervise(crashing, ())

class WorkerFinalizationTests(unittest.IsolatedAsyncioTestCase):
    async def test_stop_reasons_persist_and_are_idempotent(self):
        from personal_agent.runtime.lifecycle import RunLifecycle
        from personal_agent.storage.sqlite import SQLiteStore
        from personal_agent.policy import RunPolicy
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory)/'runs.db')
            lifecycle = RunLifecycle(store)
            for reason, status in [('cancelled','cancelled'),('timeout','exhausted'),('crashed','failed')]:
                run = lifecycle.create('task', RunPolicy())
                lifecycle.claim(run)
                lifecycle.worker_stopped(run, reason)
                version = store.load(run)['version']
                lifecycle.worker_stopped(run, reason)
                reopened = SQLiteStore(store.path).load(run)
                self.assertEqual(reopened['status'], status)
                self.assertEqual(reopened['version'], version)
                self.assertEqual(reopened['stop_reason'], reason)

    async def test_uncertain_operation_survives_stop_and_restart(self):
        from personal_agent.runtime.lifecycle import RunLifecycle
        from personal_agent.storage.sqlite import SQLiteStore
        from personal_agent.policy import RunPolicy
        from personal_agent.contracts import ExecutionRequest
        with tempfile.TemporaryDirectory() as directory:
            store = SQLiteStore(Path(directory)/'runs.db')
            lifecycle = RunLifecycle(store)
            run = lifecycle.create('task', RunPolicy())
            session = lifecycle.claim(run)
            request = ExecutionRequest(run_id=run, operation_id='uncertain', tool_name='write', arguments={}, timeout_seconds=5)
            session.record_intent(request)
            lifecycle.worker_stopped(run,'crashed')
            reopened = SQLiteStore(store.path).load(run)
            self.assertEqual(reopened['status'],'needs_review')
            self.assertEqual(reopened['pending']['operation_id'],'uncertain')
            with self.assertRaises(Exception):
                lifecycle.claim(run)

    async def test_cancelled_proxy_returns_persisted_status(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            manager = build_manager(data_dir=Path(directory), provider='mock')
            await manager.start()
            try:
                feature = manager.feature('chat')
                run = feature.create('project','','hello')
                with patch('personal_agent.plugins.rpc.execute', side_effect=asyncio.CancelledError):
                    result = await feature.run(run)
                self.assertEqual(result['status'],'cancelled')
                self.assertIn('已停止',result['answer'])
                self.assertEqual(manager.services['runtime'][1].runs.load(run)['status'],'cancelled')
            finally:
                await manager.close()
