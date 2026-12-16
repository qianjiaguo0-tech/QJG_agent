"""Novel feature: its own business rules and artifacts, shared runtime and ports."""
from .agent import WritingAgent
from .store import WritingStore
from .prompts import prepare_prompt
from ...policy import RunPolicy

SHORTCUTS=[
 {"label":"人物与设定","prompt":"读取已有资料，根据我的要求完善人物与世界观，保存并检查。"},
 {"label":"生成大纲","prompt":"读取已有资料，遵循我的篇幅要求自主规划大纲，保存并检查；未指定部分给出暂定方案。"},
 {"label":"写第一章","prompt":"读取设定和大纲，规划并创作第一章，遵循我的字数与风格要求，保存章节、更新摘要并检查修订。"},
 {"label":"续写下一章","prompt":"读取已有章节和摘要，自主判断下一章，按我的要求续写、保存、更新摘要并检查修订。"},
 {"label":"一致性检查","prompt":"读取相关设定与章节，检查人物、时间线和伏笔，列出具体问题及修改建议。"}
]


class NovelFeature:
    descriptor={"id":"novel","title":"小说创作","create_label":"新建小说","brief_label":"创作设定",
                "creation_form":True,"brief_required":True,"workspace":"documents","max_input":24000,"shortcuts":SHORTCUTS,
                "phase_labels":{"writing":"写作","planning":"规划","reviewing":"检查","revising":"修订"},
                "limits":"每轮最多64次决策、9次模型检查、10分钟。新草稿不覆盖已确认版本。"}
    actions={"query_graph":{"mutates":False},"workspace_page":{"mutates":False},"document":{"mutates":False},"confirm":{"mutates":True},"restore":{"mutates":True},"edit_memory":{"mutates":True},"accept_chapter":{"mutates":True},"lock_fact":{"mutates":True}}

    def __init__(self,runtime,data_dir=None,store=None):
        self.runtime=runtime
        self.agent=WritingAgent(runtime.model,runtime.runs,store if store is not None else WritingStore(data_dir/"novels.sqlite3"),
                                harness_factory=runtime.harness_factory)
        self.offline=runtime.public["mode"]=="mock"
        self.mock=runtime.harness_factory(runtime.model,runtime.runs)

    def worker_rpc(self,run_id):
        from ...plugins.rpc import runtime_services
        from .tools import valid_name
        services=runtime_services(self.runtime,run_id)
        store=self.agent.store
        if not self.offline:
            project=store.state(run_id)["project"]
            def state(key):
                if key!=run_id: raise PermissionError()
                return store.state(key)
            def update(key,**changes):
                if key!=run_id or set(changes)-{"plan","reads","written","reviews","phase","listed","memory_loaded","memory_context","chapter_cards"}: raise PermissionError()
                return store.update(key,**changes)
            def listing(key):
                if key!=project: raise PermissionError()
                return store.directory(key)
            def read(key,name,revision=0):
                if key!=project: raise PermissionError()
                valid_name(name)
                return store.read(key,name,revision)
            def write(key,operation,name,content,expected):
                if key!=run_id: raise PermissionError()
                pending=self.runtime.runs.load(run_id)["pending"]
                if not pending or pending["operation_id"]!=operation or pending["tool_name"]!="write_document": raise PermissionError()
                if pending["arguments"]!={"name":name,"content":content,"expected_revision":expected}: raise PermissionError()
                valid_name(name)
                if not isinstance(content,str) or len(content)>16000: raise ValueError()
                return store.write(key,operation,name,content,expected)
            def memory_call(key,operation,tool,args):
                if key!=run_id: raise PermissionError()
                pending=self.runtime.runs.load(run_id)["pending"]
                if not pending or pending["operation_id"]!=operation or pending["tool_name"]!=tool or pending["arguments"]!=args: raise PermissionError()
                return store.memory_call(key,operation,tool,args)
            def review_graph(key):
                if key!=run_id: raise PermissionError()
                return store.review_graph(key)
            services["artifacts.review_graph"]=review_graph
            services["artifacts.memory_call"]=memory_call
            services.update({"artifacts.state":state,"artifacts.update":update,"artifacts.directory":listing,"artifacts.read":read,"artifacts.write":write})
        return ({"factory":"personal_agent.capabilities.novel.plugin:worker_factory","public":self.runtime.public},services)

    def start(self):
        self.agent.start()

    def validate(self,brief,title):
        if not brief.strip():raise ValueError("请填写创作设定")

    def create(self,project,brief,request,*,history=()):
        if self.offline:return self.mock.create(prepare_prompt(brief,request),RunPolicy(),history=history)
        return self.agent.create(project,brief,request,history=history)

    async def run(self,run_id):
        return await (self.mock.run(run_id) if self.offline else self.agent.run(run_id))

    def worker_stopped(self,run_id,reason):
        result = self.mock.worker_stopped(run_id,reason)
        if not self.offline:
            self.agent.store.update(run_id,phase=result["status"])
        return result

    def workspace(self,project,offset=0):
        if type(offset) is not int or offset<0:
            raise ValueError("Invalid page")
        data=self.agent.workspace(project)
        canon=data["canon"]
        counts={}
        for container,key in ((data,"documents"),(data,"memories"),(data["progress"],"chapters"),
                              (canon,"facts"),(canon,"candidates")):
            rows=container[key]
            counts[key]=len(rows)
            container[key]=rows[offset:offset+20]
        names={c["name"] for c in canon["candidates"]}
        canon["cards"]=[c for c in canon["cards"] if c["name"] in names]
        canon["accepted"]=[{"name":c["name"],"candidate_revision":c["candidate_revision"]}
                           for c in canon["accepted"] if c["name"] in names]
        data["tasks"]=[{k:t[k] for k in ("run_id","plan","phase","reviews") if k in t}
                       for t in data["tasks"]]
        return dict(data,available=not self.offline,paging={"offset":offset,"counts":counts,
                    "next":offset+20 if max(counts.values())>offset+20 else None})

    def action(self,project,action,arguments):
        if action=="query_graph":
            from .graph import query
            if set(arguments)!={"entity","chapter","mode","offset"}: raise ValueError("Invalid graph fields")
            return query(self.agent.store, project, **arguments)
        if action=="workspace_page":
            return self.workspace(project,arguments.get("offset"))
        if action=="lock_fact":
            return self.agent.store.canon.lock(project,arguments)
        if action=="accept_chapter":
            return self.agent.store.canon.accept(project,arguments)
        if action=="edit_memory":
            return self.agent.store.memory.manual(project,arguments)
        if action=="document":
            if set(arguments)-{"name","revision"}:raise ValueError("Unknown arguments")
            return self.agent.document(project,arguments.get("name"),arguments.get("revision",0))
        if action in ("confirm","restore"):
            if set(arguments)-{"name","expected_revision","revision"}:raise ValueError("Unknown arguments")
            return self.agent.change_document(project,arguments.get("name"),arguments.get("expected_revision"),action,arguments.get("revision",0))
        raise ValueError("Unknown action")


def apply(context):
    feature=NovelFeature(context.require("runtime"),context.options["data_dir"])
    context.feature(feature)
    context.on_start(feature.start)


def worker_factory(runtime, artifacts):
    return NovelFeature(runtime,store=artifacts)
