from __future__ import annotations

import argparse
import asyncio
import json
import platform

from . import __version__
from .adapters.mock import MockModel
from .plugins.manifest import ManifestError, load_manifest
from .harness import Harness
from .storage.sqlite import SQLiteStore


def main() -> None:
    parser = argparse.ArgumentParser(description="Personal harness: offline framework diagnostics")
    parser.add_argument("--db", default=".runtime/agent.sqlite3")
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Run offline mock model; no business tools")
    demo.add_argument("--prompt", default="Check the framework")
    validate = commands.add_parser("validate-plugin", help="Validate metadata only; never load code")
    validate.add_argument("manifest")
    for name in ("inspect", "events"):
        command = commands.add_parser(name)
        command.add_argument("run_id")
    args = parser.parse_args()
    if args.command == "validate-plugin":
        try:
            manifest = load_manifest(args.manifest)
            manifest.check_compatibility(__version__, platform.python_version())
        except ManifestError as error:
            parser.error(str(error))
        print(json.dumps(manifest.to_dict(), ensure_ascii=False, indent=2))
        return
    store = SQLiteStore(args.db)
    if args.command == "demo":
        harness = Harness(MockModel(), store)
        result = asyncio.run(harness.run(harness.create(args.prompt)))
    elif args.command == "inspect":
        result = store.load(args.run_id)
    else:
        result = store.events(args.run_id)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
