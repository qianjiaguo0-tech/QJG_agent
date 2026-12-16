"""Executable dependency rules: a folder rename alone must not pass this suite."""
import ast
import importlib.util
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1] / "src/personal_agent"
ALLOWED = {
    "__init__": set(),
    "errors": set(), "serialization": set(), "policy": set(),
    "contracts": {"policy"},
    "loop": {"contracts", "errors", "serialization"},
    "execution": {"contracts", "errors", "policy", "serialization", "execution"},
    "runtime": {"contracts", "errors", "policy", "serialization", "runtime"},
    "storage": {"errors", "serialization", "storage"},
    "adapters": {"contracts", "adapters", "errors"},
    "plugins": {"plugins", "errors", "contracts", "harness"},
    "harness": {"contracts", "policy", "loop", "execution", "runtime"},
    "cli": {"__init__", "adapters", "plugins", "harness", "storage", "web"},
    "chat": {"chat", "errors"},
    "web": {"web", "chat", "storage", "errors", "plugins"},
    "capabilities": {"capabilities", "contracts", "harness", "policy", "errors", "storage", "adapters", "plugins"},
}


def dependencies(source, module, is_package=False):
    package = module if is_package else module.rpartition(".")[0]
    result = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            result.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            target = node.module or ""
            if node.level:
                target = importlib.util.resolve_name("." * node.level + target, package)
            result.add(target)
    return result


def violations(source, module, is_package=False):
    layer = module.split(".")[1] if "." in module else "__init__"
    found = []
    for dependency in dependencies(source, module, is_package):
        if dependency == "personal_agent":
            target = "__init__"
        elif dependency.startswith("personal_agent."):
            target = dependency.split(".")[1]
        else:
            # Infrastructure access must stay outside the trusted decision/runtime layers.
            if layer in {"contracts", "policy", "loop", "runtime", "harness"} and dependency.split(".")[0] in {
                "sqlite3", "subprocess", "socket", "urllib", "importlib", "httpx", "requests",
            }:
                found.append(dependency)
            continue
        if target not in ALLOWED[layer]:
            found.append(dependency)
    return found


class ArchitectureTests(unittest.TestCase):
    def test_all_modules_follow_dependency_direction(self):
        for path in ROOT.rglob("*.py"):
            parts = path.relative_to(ROOT).with_suffix("").parts
            package = parts[-1] == "__init__"
            name = ".".join(("personal_agent",) + (parts[:-1] if package else parts))
            with self.subTest(module=name):
                self.assertEqual(violations(path.read_text(encoding="utf-8"), name, package), [])

    def test_rule_detects_real_boundary_violations(self):
        for module, source in (
            ("personal_agent.loop", "from .storage.sqlite import SQLiteStore"),
            ("personal_agent.runtime.runner", "from ..harness import Harness"),
            ("personal_agent.storage.sqlite", "from ..runtime.lifecycle import RunLifecycle"),
            ("personal_agent.plugins.example", "from ..execution.gateway import ToolGateway"),
            ("personal_agent.loop", "import subprocess"),
            ("personal_agent.chat.service", "from ..web.server import serve"),
            ("personal_agent.chat.service", "from ..storage.chat_sqlite import SQLiteChatStore"),
        ):
            with self.subTest(module=module):
                self.assertTrue(violations(source, module))

    def test_import_graph_has_no_cycles(self):
        graph = {}
        for path in ROOT.rglob("*.py"):
            parts = path.relative_to(ROOT).with_suffix("").parts
            package = parts[-1] == "__init__"
            name = ".".join(("personal_agent",) + (parts[:-1] if package else parts))
            graph[name] = dependencies(path.read_text(encoding="utf-8"), name, package)
        visited = set()
        def visit(node, active):
            self.assertNotIn(node, active, f"Circular dependency through {node}")
            if node in visited:
                return
            for target in graph.get(node, ()):
                if target in graph:
                    visit(target, active | {node})
            visited.add(node)
        for node in graph:
            visit(node, set())

    def test_hosts_do_not_reference_concrete_features(self):
        for directory in ("chat","web"):
            for path in (ROOT/directory).rglob("*"):
                if path.suffix in {".py",".js",".html"}:
                    source=path.read_text(encoding="utf-8")
                    self.assertNotIn("WritingAgent",source,str(path))
                    self.assertNotIn("_novelist",source,str(path))
                    self.assertNotIn('mode"] == "novel"',source,str(path))
                    self.assertNotIn('mode === "novel"',source,str(path))
        self.assertTrue(violations("from ..capabilities.novel.agent import WritingAgent","personal_agent.web.server"))
        self.assertTrue(violations("from ..capabilities.novel.agent import WritingAgent","personal_agent.chat.service"))
