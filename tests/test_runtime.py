import asyncio
from pathlib import Path
import tempfile
import unittest

from personal_agent.contracts import ToolCall, ToolSpec, Turn
from personal_agent.policy import RunPolicy
from personal_agent.harness import Harness
from personal_agent.errors import Conflict
from personal_agent.storage.sqlite import SQLiteStore
from personal_agent.runtime.lifecycle import RunLifecycle


def validate(arguments):
    if set(arguments) != {"text"} or not isinstance(arguments["text"], str):
        raise ValueError("Expected text")


SPEC = ToolSpec(
    name="test.echo", description="Test fixture only",
    input_schema={"type": "object", "properties": {"text": {"type": "string"}},
                  "required": ["text"], "additionalProperties": False},
    executor="fixture", validate=validate,
)


class ScriptModel:
    def __init__(self, *turns):
        self.turns = iter(turns)
        self.visible = []

    async def next_turn(self, messages, tools):
        self.visible = [tool.name for tool in tools]
        turn = next(self.turns)
        if isinstance(turn, Exception):
            raise turn
        return turn


class FixtureExecutor:
    def __init__(self, fail=False, wait=False):
        self.calls = []
        self.fail = fail
        self.wait = wait
        self.entered = asyncio.Event()

    async def execute(self, request):
        self.calls.append(request)
        self.entered.set()
        if self.wait:
            await asyncio.Event().wait()
        if self.fail:
            raise ConnectionError("secret-that-must-not-be-logged")
        return request.arguments["text"]


class RuntimeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = SQLiteStore(Path(self.temp.name) / "runs.db")
        self.lifecycle = RunLifecycle(self.store)

    def harness(self, model, executor=None):
        return Harness(model, self.store, [SPEC], {"fixture": executor} if executor else {})

    def policy(self, **kwargs):
        return RunPolicy(allowed_tools=(SPEC.name,), **kwargs)

    async def test_tool_roundtrip_and_persistence(self):
        executor = FixtureExecutor()
        model = ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hello"})), Turn(answer="done"))
        harness = self.harness(model, executor)
        run_id = harness.create("test", self.policy())
        result = await harness.run(run_id)
        self.assertEqual(result["status"], "completed")
        self.assertEqual(result["answer"], "done")
        self.assertEqual(len(executor.calls), 1)
        self.assertIsNone(result["pending"])
        reopened = SQLiteStore(self.store.path)
        self.assertEqual(reopened.load(run_id), result)
        events = reopened.events(run_id)
        self.assertEqual([e["version"] for e in events], list(range(result["version"] + 1)))
        self.assertIn("tool_completed", [e["kind"] for e in events])

    async def test_default_deny_even_if_model_invents_call(self):
        executor = FixtureExecutor()
        model = ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hello"})))
        harness = self.harness(model, executor)
        result = await harness.run(harness.create("test"))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(model.visible, [])
        self.assertEqual(executor.calls, [])

    async def test_missing_executor_fails_closed(self):
        harness = self.harness(ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hi"}))))
        result = await harness.run(harness.create("test", self.policy()))
        self.assertEqual(result["status"], "blocked")
        self.assertIsNone(result["pending"])

    async def test_invalid_arguments_never_execute(self):
        executor = FixtureExecutor()
        harness = self.harness(ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": 42}))), executor)
        result = await harness.run(harness.create("test", self.policy()))
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(executor.calls, [])

    async def test_ambiguous_failure_requires_verified_outcome_without_retry(self):
        executor = FixtureExecutor(fail=True)
        harness = self.harness(ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hi"}))), executor)
        run_id = harness.create("test", self.policy())
        result = await harness.run(run_id)
        self.assertEqual(result["status"], "needs_review")
        self.assertNotIn("secret-that", str(self.store.events(run_id)))
        with self.assertRaises(Conflict):
            await harness.run(run_id)
        with self.assertRaises(Conflict):
            self.lifecycle.resolve(run_id, "wrong-operation", "verified")
        self.lifecycle.resolve(run_id, result["pending"]["operation_id"], "Verified successful externally")
        resumed = self.harness(ScriptModel(Turn(answer="done")), executor)
        self.assertEqual((await resumed.run(run_id))["status"], "completed")
        self.assertEqual(len(executor.calls), 1)

    async def test_tool_timeout_is_uncertain(self):
        executor = FixtureExecutor(wait=True)
        harness = self.harness(ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hi"}))), executor)
        result = await harness.run(harness.create("test", self.policy(tool_timeout_seconds=0.02)))
        self.assertEqual(result["status"], "needs_review")
        self.assertEqual(len(executor.calls), 1)

    async def test_cancel_during_tool_preserves_intent(self):
        executor = FixtureExecutor(wait=True)
        harness = self.harness(ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hi"}))), executor)
        run_id = harness.create("test", self.policy())
        task = asyncio.create_task(harness.run(run_id))
        await asyncio.wait_for(executor.entered.wait(), 1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        result = self.store.load(run_id)
        self.assertEqual(result["status"], "needs_review")
        self.assertIsNotNone(result["pending"])

    async def test_single_writer_and_cancel_during_model(self):
        entered = asyncio.Event()

        class WaitingModel:
            async def next_turn(self, messages, tools):
                entered.set()
                await asyncio.Event().wait()

        harness = self.harness(WaitingModel())
        run_id = harness.create("test")
        task = asyncio.create_task(harness.run(run_id))
        await asyncio.wait_for(entered.wait(), 1)
        with self.assertRaises(Conflict):
            await harness.run(run_id)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(self.store.load(run_id)["status"], "cancelled")

    async def test_model_failure_can_resume(self):
        harness = self.harness(ScriptModel(ConnectionError("private"), Turn(answer="ok")))
        run_id = harness.create("test")
        self.assertEqual((await harness.run(run_id))["status"], "failed")
        self.assertEqual((await harness.run(run_id))["status"], "completed")

    async def test_step_limit_is_persistent(self):
        executor = FixtureExecutor()
        harness = self.harness(ScriptModel(Turn(call=ToolCall(SPEC.name, {"text": "hi"}))), executor)
        run_id = harness.create("test", self.policy(max_steps=1))
        self.assertEqual((await harness.run(run_id))["status"], "exhausted")
        with self.assertRaises(Conflict):
            await harness.run(run_id)

    async def test_context_limit_stops_before_model(self):
        harness = self.harness(ScriptModel())
        run_id = harness.create("test", RunPolicy(max_context_chars=1))
        self.assertEqual((await harness.run(run_id))["status"], "exhausted")

    async def test_adapter_cannot_mutate_saved_context(self):
        class MutatingModel:
            async def next_turn(self, messages, tools):
                messages[0]["content"] = "mutated"
                return Turn(answer="ok")
        harness = self.harness(MutatingModel())
        result = await harness.run(harness.create("original"))
        self.assertEqual(result["messages"][0]["content"], "original")

    def test_stale_snapshot_cannot_overwrite_state(self):
        run = self.store.load(self.lifecycle.create("test", RunPolicy()))
        stale = self.store.load(run["id"])
        self.store.save(run, "changed")
        with self.assertRaises(Conflict):
            self.store.save(stale, "overwrite")
        self.assertEqual(len(self.store.events(run["id"])), 2)

    def test_orphaned_runs_recover_conservatively(self):
        for pending, status in ((None, "ready"), ({"operation_id": "op"}, "needs_review")):
            run = self.store.load(self.lifecycle.create("test", RunPolicy()))
            run.update(status="running", pending=pending)
            self.store.save(run, "simulated_crash")
            self.assertEqual(self.lifecycle.recover(run["id"])["status"], status)

    def test_policy_and_turn_validation(self):
        for arguments in ({"max_steps": 0}, {"max_steps": True}, {"tool_timeout_seconds": float("nan")}):
            with self.assertRaises(ValueError):
                RunPolicy(**arguments)
        with self.assertRaises(ValueError):
            Turn()
        with self.assertRaises(ValueError):
            Turn(answer="x", call=ToolCall("x", {}))


if __name__ == "__main__":
    unittest.main()
