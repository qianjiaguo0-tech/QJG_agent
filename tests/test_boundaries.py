import asyncio
from copy import deepcopy
from dataclasses import replace
import unittest

from personal_agent.contracts import ExecutionRequest, ToolCall, ToolSpec, Turn
from personal_agent.errors import Conflict, ToolDenied
from personal_agent.execution.gateway import ToolGateway
from personal_agent.harness import Harness
from personal_agent.policy import RunPolicy
from personal_agent.runtime.lifecycle import RunLifecycle


class MemoryStore:
    """Independent adapter: proves Harness/Runtime do not require SQLite."""
    def __init__(self):
        self.runs = {}
        self.records = {}
        self.fail_result_once = False

    def insert(self, run, kind):
        if run["id"] in self.runs:
            raise Conflict("duplicate")
        self.runs[run["id"]] = deepcopy(run)
        self.records[run["id"]] = [kind]

    def load(self, run_id):
        return deepcopy(self.runs[run_id])

    def save(self, run, kind, data=None):
        if self.fail_result_once and kind == "tool_completed":
            self.fail_result_once = False
            raise OSError("simulated transaction failure")
        if run["version"] != self.runs[run["id"]]["version"]:
            raise Conflict("stale")
        run["version"] += 1
        self.runs[run["id"]] = deepcopy(run)
        self.records[run["id"]].append(kind)

    def events(self, run_id):
        return list(self.records[run_id])


def validate(arguments):
    if set(arguments) != {"text"} or not isinstance(arguments["text"], str):
        raise ValueError("invalid")


def spec():
    return ToolSpec("test.echo", "Fixture", {"type": "object"}, "fixture", validate)


class Echo:
    def __init__(self):
        self.calls = 0

    async def execute(self, request):
        self.calls += 1
        original = request.arguments["text"]
        request.arguments["text"] = "executor mutation"
        return original


class Model:
    async def next_turn(self, messages, tools):
        if messages[-1]["role"] == "tool":
            return Turn(answer=messages[-1]["content"])
        return Turn(call=ToolCall("test.echo", {"text": messages[0]["content"]}))


class BoundaryTests(unittest.IsolatedAsyncioTestCase):
    async def test_in_memory_adapter_and_executor_argument_separation(self):
        store = MemoryStore()
        harness = Harness(Model(), store, [spec()], {"fixture": Echo()})
        run_id = harness.create("original", RunPolicy(allowed_tools=("test.echo",)))
        result = await harness.run(run_id)
        self.assertEqual(result["answer"], "original")
        self.assertEqual(result["messages"][1]["tool_call"]["arguments"]["text"], "original")
        self.assertFalse(hasattr(harness, "executors"))
        self.assertFalse(hasattr(harness, "store"))

    async def test_parallel_tasks_keep_distinct_state(self):
        store = MemoryStore()
        harness = Harness(Model(), store, [spec()], {"fixture": Echo()})
        policy = RunPolicy(allowed_tools=("test.echo",))
        ids = [harness.create(value, policy) for value in ("alpha", "beta")]
        results = await asyncio.gather(*(harness.run(run_id) for run_id in ids))
        self.assertEqual([result["answer"] for result in results], ["alpha", "beta"])
        ops = [result["messages"][1]["tool_call"]["operation_id"] for result in results]
        self.assertNotEqual(*ops)

    async def test_model_has_only_public_tool_definitions(self):
        gateway = ToolGateway([spec()], {"fixture": Echo()})
        policy = RunPolicy(allowed_tools=("test.echo",))
        definition = gateway.definitions(policy)[0]
        self.assertFalse(hasattr(definition, "executor"))
        self.assertFalse(hasattr(definition, "validate"))
        definition.input_schema["type"] = "mutated"
        self.assertEqual(gateway.definitions(policy)[0].input_schema["type"], "object")

    async def test_direct_gateway_call_cannot_bypass_policy_or_validation(self):
        executor = Echo()
        gateway = ToolGateway([spec()], {"fixture": executor})
        request = ExecutionRequest("r", "op", "test.echo", {"text": "hi"}, 9999)
        with self.assertRaises(ToolDenied):
            await gateway.execute(request, RunPolicy())
        with self.assertRaises(ToolDenied):
            await gateway.execute(replace(request, arguments={"text": 1}), RunPolicy(allowed_tools=("test.echo",)))
        self.assertEqual(executor.calls, 0)

    async def test_permission_revocation_between_prepare_and_execute(self):
        executor = Echo()
        gateway = ToolGateway([spec()], {"fixture": executor})
        request = gateway.prepare("r", ToolCall("test.echo", {"text": "hi"}), RunPolicy(allowed_tools=("test.echo",)))
        with self.assertRaises(ToolDenied):
            await gateway.execute(request, RunPolicy())
        self.assertEqual(executor.calls, 0)

    async def test_result_transaction_failure_keeps_intent_and_no_false_result(self):
        store = MemoryStore()
        store.fail_result_once = True
        executor = Echo()
        harness = Harness(Model(), store, [spec()], {"fixture": executor})
        run_id = harness.create("hi", RunPolicy(allowed_tools=("test.echo",)))
        result = await harness.run(run_id)
        self.assertEqual(result["status"], "needs_review")
        self.assertIsNotNone(result["pending"])
        self.assertFalse(any(message["role"] == "tool" for message in result["messages"]))
        with self.assertRaises(Conflict):
            await harness.run(run_id)
        self.assertEqual(executor.calls, 1)

    def test_session_state_is_not_shared_through_return_values(self):
        store = MemoryStore()
        lifecycle = RunLifecycle(store)
        run_id = lifecycle.create("private", RunPolicy())
        session = lifecycle.claim(run_id)
        session.messages[0]["content"] = "changed"
        session.snapshot()["policy"]["allowed_tools"] = ["anything"]
        self.assertEqual(session.messages[0]["content"], "private")
        self.assertEqual(session.policy.allowed_tools, ())

    def test_terminal_tasks_cannot_restart_or_finish_twice(self):
        lifecycle = RunLifecycle(MemoryStore())
        run_id = lifecycle.create("hi", RunPolicy())
        session = lifecycle.claim(run_id)
        session.complete("done")
        with self.assertRaises(Conflict):
            lifecycle.claim(run_id)
        with self.assertRaises(Conflict):
            session.complete("again")

    def test_policy_copies_caller_owned_allowlist(self):
        tools = ["test.echo"]
        policy = RunPolicy(allowed_tools=tools)
        tools.append("privileged")
        self.assertFalse(policy.permits("privileged"))
