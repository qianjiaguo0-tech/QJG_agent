import asyncio
import json
import unittest
try:
    import httpx
except ImportError:
    httpx = None
from personal_agent.adapters.deepseek import DeepSeekModel
from personal_agent.errors import ModelError

@unittest.skipIf(httpx is None, "Install deepseek extra")
class DeepSeekTests(unittest.IsolatedAsyncioTestCase):
    async def test_request_and_response(self):
        def respond(request):
            self.assertEqual(str(request.url), "https://api.deepseek.com/chat/completions")
            payload = json.loads(request.content)
            self.assertEqual(payload["model"], "deepseek-v4-pro")
            self.assertNotIn("test-secret", request.content.decode())
            return httpx.Response(200,json={"choices":[{"finish_reason":"stop","message":{"content":"hello"}}]})
        model=DeepSeekModel("test-secret",transport=httpx.MockTransport(respond))
        self.assertEqual((await model.next_turn([{"role":"user","content":"hi"}],[])).answer,"hello")

    async def test_errors_are_safe_and_not_retried(self):
        for status, code in [(401,"authentication"),(402,"balance"),(429,"rate_limit"),(500,"upstream"),(302,"upstream")]:
            calls=[]
            def respond(request):
                calls.append(request)
                return httpx.Response(status,text="test-secret",headers={"location":"https://example.com"})
            model=DeepSeekModel("test-secret",transport=httpx.MockTransport(respond))
            with self.assertRaises(ModelError) as caught:
                await model.next_turn([{"role":"user","content":"hi"}],[])
            self.assertEqual(caught.exception.code,code)
            self.assertNotIn("test-secret",str(caught.exception))
            self.assertEqual(len(calls),1)

    async def test_cancellation_propagates(self):
        started=asyncio.Event()
        async def respond(request):
            started.set()
            await asyncio.Event().wait()
        model=DeepSeekModel("test-secret",transport=httpx.MockTransport(respond))
        task=asyncio.create_task(model.next_turn([{"role":"user","content":"hi"}],[]))
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_incomplete_response_rejected(self):
        model=DeepSeekModel("test-secret",transport=httpx.MockTransport(lambda req: httpx.Response(200,json={"choices":[{"finish_reason":"length","message":{"content":"partial"}}]})))
        with self.assertRaises(ModelError) as caught:
            await model.next_turn([{"role":"user","content":"hi"}],[])
        self.assertEqual(caught.exception.code,"output_limit")
