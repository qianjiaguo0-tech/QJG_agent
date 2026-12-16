"""Ordinary chat implements the same feature port as every other capability."""
from ...policy import RunPolicy


class ChatFeature:
    descriptor={"id":"chat","title":"普通聊天","create_label":"新建会话","brief_label":"背景信息",
                "creation_form":False,"brief_required":False,"workspace":None,"max_input":32000,"shortcuts":[],"limits":""}
    actions={}

    def __init__(self,runtime):
        self.runtime=runtime
        self.harness=runtime.harness_factory(runtime.model,runtime.runs)
        self.policy=RunPolicy(model_timeout_seconds=120)

    def worker_rpc(self,run_id):
        from ...plugins.rpc import runtime_services
        return ({"factory":"personal_agent.capabilities.chat.plugin:worker_factory","public":self.runtime.public}, runtime_services(self.runtime,run_id))

    def validate(self,brief,title):
        pass

    def create(self,project,brief,request,*,history=()):
        prompt=request if not brief else "背景：\n"+brief+"\n当前要求：\n"+request
        return self.harness.create(prompt,self.policy,history=history)

    async def run(self,run_id):
        return await self.harness.run(run_id)

    def worker_stopped(self,run_id,reason):
        return self.harness.worker_stopped(run_id,reason)

    def workspace(self,project):
        return {"available":False,"documents":[],"tasks":[]}

    def action(self,project,action,arguments):
        raise ValueError("Unsupported action")


def apply(context):
    context.feature(ChatFeature(context.require("runtime")))


def worker_factory(runtime, artifacts):
    return ChatFeature(runtime)
