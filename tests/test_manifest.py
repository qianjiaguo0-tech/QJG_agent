import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from personal_agent.plugins.manifest import (
    MAX_MANIFEST_BYTES, ManifestError, PluginManifest, load_manifest, satisfies,
)
from personal_agent.policy import RunPolicy

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / "examples/plugins/example/plugin.json"


class ManifestTests(unittest.TestCase):
    def setUp(self):
        self.raw = json.loads(EXAMPLE.read_text(encoding="utf-8"))

    def test_example_roundtrip_and_compatibility(self):
        manifest = load_manifest(EXAMPLE)
        manifest.check_compatibility("0.1.0", "3.10.18")
        self.assertEqual(manifest.to_dict(), self.raw)

    def test_unknown_missing_and_invalid_fields_are_rejected(self):
        invalid = [
            {"schema_version": True}, {"schema_version": 2}, {"id": "../bad"},
            {"version": "1.0"}, {"version": "01.0.0"}, {"version": "1.0.0-beta"},
            {"entrypoint": "python -c bad"}, {"entrypoint": "../bad.py:run"},
            {"execution": "shell"}, {"dependencies": []},
            {"dependencies": {"example.noop": ">=0.1.0"}},
            {"requested_permissions": "*"}, {"requested_permissions": ["*"]},
            {"requested_permissions": ["files.read", "files.read"]},
            {"compatibility": {"harness": "*", "python": ">=3.10.0"}},
            {"extra": True},
        ]
        for patch in invalid:
            with self.subTest(patch=patch), self.assertRaises(ManifestError):
                PluginManifest.from_dict(dict(self.raw, **patch))
        for key in self.raw:
            raw = copy.deepcopy(self.raw)
            del raw[key]
            with self.subTest(missing=key), self.assertRaises(ManifestError):
                PluginManifest.from_dict(raw)

    def test_version_constraints_and_boundaries(self):
        self.assertTrue(satisfies("0.1.0", ">=0.1.0,<0.2.0"))
        self.assertFalse(satisfies("0.2.0", ">=0.1.0,<0.2.0"))
        self.assertTrue(satisfies("3.10.18", ">3.10.0,<=3.10.18"))
        self.assertTrue(satisfies("1.2.3", "==1.2.3"))
        for bad in ("*", "^1.0.0", "~1.0.0", ">=1.0.0 || <2.0.0", ">=1.0.0,"):
            with self.subTest(bad=bad), self.assertRaises(ManifestError):
                satisfies("1.0.0", bad)

    def test_runtime_and_dependency_compatibility(self):
        self.raw["dependencies"] = {"core.helper": ">=1.0.0,<2.0.0"}
        manifest = PluginManifest.from_dict(self.raw)
        for harness, python, installed in [
            ("0.2.0", "3.10.18", {"core.helper": "1.1.0"}),
            ("0.1.0", "3.9.0", {"core.helper": "1.1.0"}),
            ("0.1.0", "3.10.18", {}),
            ("0.1.0", "3.10.18", {"core.helper": "2.0.0"}),
        ]:
            with self.subTest(installed=installed), self.assertRaises(ManifestError):
                manifest.check_compatibility(harness, python, installed)
        manifest.check_compatibility("0.1.0", "3.10.18", {"core.helper": "1.1.0"})

    def test_parsing_is_inert_and_permissions_are_only_requests(self):
        self.raw["entrypoint"] = "module_that_does_not_exist:register"
        self.raw["requested_permissions"] = ["files.read", "network.connect"]
        manifest = PluginManifest.from_dict(self.raw)
        self.raw["requested_permissions"].append("files.write")
        self.assertEqual(manifest.requested_permissions, ("files.read", "network.connect"))
        self.assertNotIn("module_that_does_not_exist", sys.modules)
        self.assertFalse(RunPolicy().permits("files.read"))

    def test_reject_duplicate_keys_invalid_encoding_and_large_payload(self):
        bad_payloads = [
            b'{"id":"first","id":"second"}', b'{"value":NaN}', b"[]",
            b"\xff", b"{", b" " * (MAX_MANIFEST_BYTES + 1),
        ]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "plugin.json"
            for payload in bad_payloads:
                path.write_bytes(payload)
                with self.assertRaises(ManifestError):
                    load_manifest(path)

    def test_cli_checks_without_creating_database(self):
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                [sys.executable, str(ROOT / "manage.py"), "validate-plugin", str(EXAMPLE)],
                cwd=directory, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["id"], "example.noop")
            self.assertFalse((Path(directory) / ".runtime").exists())
            bad = Path(directory) / "bad.json"
            bad.write_text("{}", encoding="utf-8")
            result = subprocess.run(
                [sys.executable, str(ROOT / "manage.py"), "validate-plugin", str(bad)],
                cwd=directory, capture_output=True, text=True, timeout=10,
            )
            self.assertEqual(result.returncode, 2)
            self.assertNotIn("Traceback", result.stderr)
