"""Explicit trust catalog. A profile selects IDs, never arbitrary Python paths."""
import importlib
import json
from pathlib import Path
from .manifest import load_manifest
from .runtime import Definition, PluginManager

ROOT=Path(__file__).resolve().parents[1]
TRUSTED={
    "runtime":("capabilities/runtime/plugin.json","personal_agent.capabilities.runtime.plugin:apply"),
    "chat":("capabilities/chat/plugin.json","personal_agent.capabilities.chat.plugin:apply"),
    "novel":("capabilities/novel/plugin.json","personal_agent.capabilities.novel.plugin:apply"),
}
DEFAULT_PROFILE=ROOT/"profiles/default.json"


def build_manager(*,data_dir,provider="auto",profile=None,model_override=None):
    raw=json.loads(Path(profile or DEFAULT_PROFILE).read_text(encoding="utf-8"))
    if not isinstance(raw,dict) or set(raw)!={"plugins","grants"}:raise ValueError("Profile requires plugins and grants")
    if not isinstance(raw["plugins"],list) or not all(isinstance(x,str) for x in raw["plugins"]):raise ValueError("Invalid plugins")
    if not isinstance(raw["grants"],dict) or not all(isinstance(v,list) and all(isinstance(x,str) for x in v) for v in raw["grants"].values()):raise ValueError("Invalid grants")
    definitions=[]
    for key in raw["plugins"]:
        if key not in TRUSTED:raise ValueError("Plugin is not in trusted catalog: "+key)
        path,entry=TRUSTED[key]
        manifest=load_manifest(ROOT/path)
        if manifest.id!=key or manifest.entrypoint!=entry:raise ValueError("Trusted entrypoint mismatch")
        # Delay imports until dependency/permission preflight has succeeded.
        def apply(context,entry=entry):
            module,name=entry.split(":")
            getattr(importlib.import_module(module),name)(context)
        definitions.append(Definition(manifest,apply))
    return PluginManager(definitions,enabled=raw["plugins"],grants=raw["grants"],
                         options={"data_dir":Path(data_dir),"provider":provider,"model_override":model_override})
