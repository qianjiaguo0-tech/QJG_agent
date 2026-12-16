"""Versioned, bounded JSON RPC over private stdio; no automatic replay."""
import asyncio
import time
from uuid import uuid4
from dataclasses import asdict
import importlib
import json
import os
from pathlib import Path
import sys
from types import SimpleNamespace
from ..contracts import Turn, ToolCall, ToolDefinition
from ..errors import Conflict, ModelError, StoryConflict

LIMIT = 2_000_000


def pack(value):
    data = json.dumps(value, ensure_ascii=False).encode('utf-8') + b'\n'
    if len(data) > LIMIT:
        raise ValueError('RPC message too large')
    return data


class Client:
    def __init__(self): self.sequence = 0
    def call(self, method, args=(), kwargs=None):
        self.sequence += 1
        request = {'v':1,'id':self.sequence,'method':method,'args':args,'kwargs':kwargs or {}}
        sys.stdout.buffer.write(pack(request)); sys.stdout.buffer.flush()
        data = sys.stdin.buffer.readline(LIMIT+1)
        if not data or len(data)>LIMIT: raise RuntimeError('RPC disconnected')
        response = json.loads(data)
        if response.get('v')!=1 or response.get('id')!=self.sequence: raise RuntimeError('RPC mismatch')
        if 'error' in response:
            if response['error']=='story_conflict': raise StoryConflict(response.get('code'))
            if response['error']=='conflict': raise Conflict('RPC version or state conflict')
            if response['error']=='model': raise ModelError(response.get('code'))
            if response['error']=='invalid_arguments': raise ValueError('工具参数无效，请检查字段、章节号和版本；未执行写入')
            if response['error']=='missing': raise KeyError('RPC resource missing')
            raise RuntimeError('RPC request rejected')
        return response['result']


class StoreProxy:
    def __init__(self, client, prefix): self.client,self.prefix=client,prefix
    def __getattr__(self, name):
        def call(*args, **kwargs):
            result=self.client.call(self.prefix+'.'+name,args,kwargs)
            if name=='save': args[0]['version']=result
            return result
        return call


class ModelProxy:
    def __init__(self, client): self.client=client
    async def next_turn(self, messages, tools):
        raw=self.client.call('model.next_turn',(messages,[asdict(t) for t in tools]))
        return Turn(answer=raw['answer'],call=ToolCall(**raw['call']) if raw['call'] else None)


class Broker:
    def __init__(self, services):
        self.services=services
        self.sequence=0
    async def handle(self, request):
        if set(request)!={'v','id','method','args','kwargs'} or request['v']!=1 or type(request['id']) is not int or request['id']!=self.sequence+1:
            raise ValueError('Invalid RPC envelope')
        self.sequence=request['id']
        response={'v':1,'id':self.sequence}
        try:
            if not isinstance(request['args'],list) or not isinstance(request['kwargs'],dict): raise ValueError()
            handler=self.services[request['method']]
            result=handler(*request['args'],**request['kwargs'])
            if hasattr(result,'__await__'): result=await asyncio.wait_for(result,125)
            response['result']=result
        except StoryConflict as error: response.update(error='story_conflict',code=error.code)
        except ModelError as error: response.update(error='model',code=error.code)
        except ValueError: response['error']='invalid_arguments'
        except Conflict: response['error']='conflict'
        except KeyError: response['error']='missing'
        except Exception: response['error']='rejected'
        return response


def runtime_services(runtime, run_id):
    original=runtime.runs.load(run_id)
    def load(key):
        if key!=run_id: raise PermissionError()
        return runtime.runs.load(key)
    def save(run,kind,data=None):
        if run.get('id')!=run_id or run.get('policy')!=original['policy']: raise PermissionError()
        runtime.runs.save(run,kind,data)
        return run['version']
    async def model(messages,tools):
        if len(json.dumps(messages))>800000: raise ValueError()
        allowed=set(original['policy']['allowed_tools'])
        if any(t['name'] not in allowed for t in tools): raise PermissionError()
        call_id=uuid4().hex;start=time.monotonic()
        runtime.runs.model_call(call_id,run_id,'running')
        usage=None;status='failed'
        try:
            turn=await runtime.model.next_turn(messages,[ToolDefinition(**t) for t in tools])
            usage=turn.usage;status='completed'
            return asdict(turn)
        except asyncio.CancelledError:
            status='cancelled';raise
        finally:
            runtime.runs.model_call(call_id,run_id,status,round((time.monotonic()-start)*1000),usage)
    return {'runs.load':load,'runs.save':save,'model.next_turn':model}


def worker_environment():
    return {key:value for key,value in os.environ.items() if key.upper() in {"SYSTEMROOT","WINDIR","TEMP","TMP","PATH"}}


async def execute(feature,run_id):
    spec,services=feature.worker_rpc(run_id)
    broker=Broker(services)
    # An explicit environment prevents inheriting API keys, proxy credentials, etc.
    env=worker_environment()
    root=str(Path(__file__).resolve().parents[2])
    bootstrap='import sys;sys.path.insert(0,'+repr(root)+');from personal_agent.plugins.rpc import child_main;child_main()'
    process=await asyncio.create_subprocess_exec(sys.executable,'-I','-c',bootstrap,stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,env=env,limit=LIMIT,creationflags=0x08000000 if os.name=="nt" else 0)
    try:
        process.stdin.write(pack(dict(spec,run_id=run_id))); await process.stdin.drain()
        async def serve():
            while True:
                raw=await process.stdout.readline()
                if not raw or len(raw)>LIMIT: raise RuntimeError('RPC worker disconnected')
                message=json.loads(raw)
                if message.get('type')=='result': return message['result']
                response=await broker.handle(message)
                process.stdin.write(pack(response)); await process.stdin.drain()
        return await asyncio.wait_for(serve(),660)
    finally:
        if process.returncode is None:
            process.kill()
        await process.wait()
        process.stdin.close()


def child_main():
    spec=json.loads(sys.stdin.buffer.readline(LIMIT+1))
    client=Client()
    # Trusted entrypoint is supplied by the host, never the model or RPC caller.
    module,name=spec['factory'].split(':')
    factory=getattr(importlib.import_module(module),name)
    runtime=SimpleNamespace(model=ModelProxy(client),runs=StoreProxy(client,'runs'),public=spec['public'])
    from ..harness import Harness
    runtime.harness_factory=Harness
    feature=factory(runtime,StoreProxy(client,'artifacts'))
    result=asyncio.run(feature.run(spec['run_id']))
    sys.stdout.buffer.write(pack({'type':'result','result':result}));sys.stdout.buffer.flush()
