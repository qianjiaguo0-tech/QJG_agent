"""Trusted plugin lifecycle, dependency validation and owned registrations."""
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
import inspect
import platform
from types import MappingProxyType
from .manifest import PluginManifest
from ..errors import Conflict


@dataclass(frozen=True)
class Definition:
    manifest: PluginManifest
    apply: object


class Context:
    def __init__(self, manager, plugin_id):
        self._manager, self.id = manager, plugin_id
        self.options = MappingProxyType(manager.options)
        self._undo, self._start = [], []

    def require(self, name):
        owner, value = self._manager.services[name]
        declared = {d.id for d in self._manager.definitions[self.id].manifest.dependencies}
        if owner != self.id and owner not in declared:
            raise ValueError("Undeclared service dependency: " + name)
        return value

    def provide(self, name, value):
        if name in self._manager.services: raise ValueError("Duplicate service: " + name)
        self._manager.services[name] = (self.id, value)
        self._undo.append(lambda: self._manager.services.pop(name, None))

    def feature(self, implementation):
        descriptor = deepcopy(implementation.descriptor)
        if descriptor["id"] != self.id: raise ValueError("Feature ID must match manifest")
        if self.id in self._manager.features: raise ValueError("Duplicate feature")
        if not isinstance(descriptor.get("title"), str): raise ValueError("Feature title required")
        for action, settings in implementation.actions.items():
            if not isinstance(action,str) or type(settings.get("mutates")) is not bool:
                raise ValueError("Actions must declare mutation behavior")
        if self.options.get("wrap_feature") is not None:
            implementation = self.options["wrap_feature"](implementation)
        self._manager.features[self.id] = implementation
        self._undo.append(lambda: self._manager.features.pop(self.id, None))

    def on_start(self, callback):
        self._start.append(callback)

    def on_dispose(self, callback):
        self._undo.append(callback)


async def invoke(callback):
    value = callback()
    if inspect.isawaitable(value): await value


class PluginManager:
    def __init__(self, definitions, *, enabled, grants, options=None):
        self.definitions = {}
        for definition in definitions:
            key=definition.manifest.id
            if key in self.definitions: raise ValueError("Duplicate plugin ID")
            self.definitions[key]=definition
        self.enabled=list(enabled)
        if len(set(self.enabled))!=len(self.enabled): raise ValueError("Duplicate enabled plugin")
        self.grants=grants
        self.options=dict(options or {})
        self.services,self.features,self.contexts={}, {}, {}
        self.states={key:"PENDING" for key in self.enabled}
        self.active={}
        self.order=[]
        self.started=False

    def _preflight(self):
        versions={key:self.definitions[key].manifest.version for key in self.enabled if key in self.definitions}
        for key in self.enabled:
            if key not in self.definitions: raise ValueError("Unknown trusted plugin: "+key)
            manifest=self.definitions[key].manifest
            manifest.check_compatibility("0.1.0",platform.python_version(),versions)
            if manifest.execution!="inprocess": raise ValueError("Worker execution is not implemented")
            if not set(manifest.requested_permissions)<=set(self.grants.get(key,())):
                raise ValueError("Missing host grants for "+key)
        result=[]; visiting=set()
        def visit(key):
            if key in visiting: raise ValueError("Cyclic plugin dependency")
            if key in result:return
            visiting.add(key)
            for dependency in self.definitions[key].manifest.dependencies: visit(dependency.id)
            visiting.remove(key);result.append(key)
        for key in self.enabled:visit(key)
        return result

    async def start(self):
        if self.started:return
        order=self._preflight()  # No apply code runs before all declarations are checked.
        try:
            for key in order:
                self.states[key]="LOADING"
                context=Context(self,key)
                self.contexts[key]=context
                self.order.append(key)
                await invoke(lambda:self.definitions[key].apply(context))
                for callback in context._start: await invoke(callback)
                self.states[key]="ACTIVE"
            self.started=True
        except BaseException:
            self.states[key]="FAILED"
            await self._dispose_all(failed=key)
            raise

    def feature(self,key):
        if self.states.get(key)!="ACTIVE" or key not in self.features:
            raise ValueError("功能插件未启用："+str(key))
        return self.features[key]

    def catalog(self):
        return [deepcopy(feature.descriptor) for key,feature in self.features.items() if self.states[key]=="ACTIVE"]

    @contextmanager
    def use(self,key):
        feature=self.feature(key)
        self.active[key]=self.active.get(key,0)+1
        try:yield feature
        finally:self.active[key]-=1

    async def _dispose(self,key):
        self.states[key]="UNLOADING"
        errors=[]
        context=self.contexts.pop(key,None)
        if context:
            for callback in reversed(context._undo):
                try:await invoke(callback)
                except Exception as error:errors.append(type(error).__name__)
        if key in self.order:self.order.remove(key)
        self.states[key]="DISPOSED"
        if errors:raise RuntimeError("Plugin cleanup failed: "+",".join(errors))

    async def unload(self,key):
        if self.active.get(key,0):raise Conflict("插件有运行中的任务")
        for child in self.order:
            if child!=key and any(d.id==key for d in self.definitions[child].manifest.dependencies):
                raise Conflict("请先卸载依赖此插件的功能")
        await self._dispose(key)

    async def _dispose_all(self,failed=None):
        errors=[]
        for key in list(reversed(self.order)):
            try:await self._dispose(key)
            except Exception as error:errors.append(type(error).__name__)
        if failed:self.states[failed]="FAILED"
        self.started=False
        if errors and not failed:raise RuntimeError("Plugin shutdown failed")

    async def close(self):
        if any(self.active.values()):raise Conflict("请先停止插件任务")
        await self._dispose_all()
