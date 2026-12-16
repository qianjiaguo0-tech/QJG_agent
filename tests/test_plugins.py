import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4
from personal_agent.plugins.manifest import PluginManifest
from personal_agent.plugins.runtime import Definition, PluginManager
from personal_agent.plugins.catalog import build_manager
from personal_agent.chat.service import ChatService
from personal_agent.storage.chat_sqlite import SQLiteChatStore


def definition(key,apply,deps=None,permissions=(),execution="inprocess"):
    manifest=PluginManifest.from_dict({
        "schema_version":1,"id":key,"version":"0.1.0","entrypoint":"test.plugin:apply",
        "execution":execution,"compatibility":{"harness":">=0.1.0","python":">=3.10.0"},
        "dependencies":deps or {},"requested_permissions":list(permissions)})
    return Definition(manifest,apply)


class PluginTests(unittest.IsolatedAsyncioTestCase):
    async def test_dependency_order_and_reverse_cleanup(self):
        events=[]
        def base(ctx):
            events.append("base")
            ctx.provide("base",42)
            async def dispose():await asyncio.sleep(0);events.append("base.close")
            ctx.on_dispose(dispose)
        def child(ctx):
            self.assertEqual(ctx.require("base"),42)
            events.append("child")
            ctx.on_dispose(lambda:events.append("child.close"))
        manager=PluginManager([definition("base",base),definition("child",child,{"base":">=0.1.0"})],
                              enabled=["child","base"],grants={})
        await manager.start()
        self.assertEqual(events,["base","child"])
        with self.assertRaises(Exception):await manager.unload("base")
        await manager.close()
        self.assertEqual(events,["base","child","child.close","base.close"])
        self.assertEqual(manager.services,{})

    async def test_invalid_configuration_never_applies(self):
        seen=[]
        a=definition("a",lambda c:seen.append("a"),permissions=("network",))
        b=definition("b",lambda c:seen.append("b"),{"a":">=2.0.0"})
        for defs,enabled,grants in [
            ([a],["a"],{}),
            ([b],["b"],{}),
            ([a,b],["a","b"],{"a":["network"]}),
            ([definition("a",lambda c:seen.append("a"),{"b":">=0.1.0"}),definition("b",lambda c:seen.append("b"),{"a":">=0.1.0"})],["a","b"],{}),
            ([definition("a",lambda c:seen.append("a"),execution="worker")],["a"],{}),
        ]:
            with self.assertRaises(ValueError):
                await PluginManager(defs,enabled=enabled,grants=grants).start()
        self.assertEqual(seen,[])

    async def test_failed_apply_rolls_back_all_owned_effects(self):
        cleaned=[]
        def base(ctx):ctx.provide("shared","value");ctx.on_dispose(lambda:cleaned.append("base"))
        def broken(ctx):
            ctx.provide("temporary","x")
            ctx.on_dispose(lambda:cleaned.append("broken"))
            raise RuntimeError("failed")
        manager=PluginManager([definition("base",base),definition("broken",broken,{"base":">=0.1.0"})],
                              enabled=["base","broken"],grants={})
        with self.assertRaises(RuntimeError):await manager.start()
        self.assertEqual(manager.services,{})
        self.assertEqual(cleaned,["broken","base"])
        self.assertEqual(manager.states["broken"],"FAILED")

    async def test_undeclared_service_dependency_fails(self):
        manager=PluginManager([definition("a",lambda c:c.provide("service",1)),
                               definition("b",lambda c:c.require("service"))],
                              enabled=["a","b"],grants={})
        with self.assertRaises(ValueError):await manager.start()
        self.assertEqual(manager.services,{})

    async def test_second_feature_uses_same_host_without_business_branches(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            manager=build_manager(data_dir=root,provider="mock",task_execution="inprocess")
            class EchoFeature:
                descriptor={"id":"echo","title":"测试能力","create_label":"新建测试",
                            "max_input":32000,"creation_form":False,"shortcuts":[],"workspace":None}
                def __init__(self,runtime):self.harness=runtime.harness_factory(runtime.model,runtime.runs)
                def validate(self,brief,title):pass
                def create(self,project,brief,request,*,history=()):return self.harness.create(request,history=history)
                async def run(self,run_id):return await self.harness.run(run_id)
                def workspace(self,project):return {"available":False,"documents":[],"tasks":[]}
                actions={"echo":{"mutates":False}}
                def action(self,project,action,args):return {"scope":project,"value":args["value"]}
            def mount(ctx):ctx.feature(EchoFeature(ctx.require("runtime")))
            manager.definitions["echo"]=definition("echo",mount,{"runtime":">=0.1.0"},("model.use",))
            manager.enabled.append("echo");manager.states["echo"]="PENDING";manager.grants["echo"]=["model.use"]
            service=ChatService(manager,SQLiteChatStore(root/"chat.db"))
            await service.start()
            try:
                project=await service.create("echo","","测试")
                await service.send(project["id"],"hello",uuid4().hex)
                for _ in range(150):
                    if not (await service.get(project["id"]))["active_message_id"]:break
                    await asyncio.sleep(.01)
                self.assertEqual((await service.get(project["id"]))["messages"][-1]["status"],"completed")
                self.assertEqual((await service.action(project["id"],"echo",{"value":"ok"}))["value"],"ok")
                self.assertIn("echo",[x["id"] for x in service.catalog()])
                with manager.use("echo"):
                    with self.assertRaises(Exception):await manager.unload("echo")
                await manager.unload("echo")
                self.assertNotIn("echo",[x["id"] for x in service.catalog()])
                with self.assertRaises(ValueError):await service.send(project["id"],"x",uuid4().hex)
                self.assertEqual((await service.get(project["id"]))["title"],"测试")
            finally:await service.close()

    async def test_profile_can_disable_novel_without_erasing_records(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);profile=root/"profile.json"
            profile.write_text(json.dumps({"plugins":["runtime","chat"],"grants":{"runtime":["model.use","storage.write"],"chat":["model.use"]}}),encoding="utf-8")
            store=SQLiteChatStore(root/"chat.db")
            old=store.create_conversation("novel","保留设定","旧作品")
            manager=build_manager(data_dir=root,provider="mock",profile=profile)
            service=ChatService(manager,store)
            await service.start()
            try:
                self.assertEqual([x["id"] for x in service.catalog()],["chat"])
                self.assertEqual((await service.get(old["id"]))["brief"],"保留设定")
                with self.assertRaises(ValueError):await service.send(old["id"],"继续",uuid4().hex)
            finally:await service.close()

    def test_catalog_rejects_unknown_code_entry(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);profile=root/"profile.json"
            profile.write_text(json.dumps({"plugins":["arbitrary.python"],"grants":{}}),encoding="utf-8")
            with self.assertRaises(ValueError):build_manager(data_dir=root,profile=profile)
