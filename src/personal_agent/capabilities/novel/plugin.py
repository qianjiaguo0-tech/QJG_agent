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
                "limits":"每轮最多16次决策、3次模型检查、10分钟。新草稿不覆盖已确认版本。"}
    actions={"document":{"mutates":False},"confirm":{"mutates":True},"restore":{"mutates":True}}

    def __init__(self,runtime,data_dir):
        self.runtime=runtime
        self.agent=WritingAgent(runtime.model,runtime.runs,WritingStore(data_dir/"novels.sqlite3"),
                                harness_factory=runtime.harness_factory)
        self.offline=runtime.public["mode"]=="mock"
        self.mock=runtime.harness_factory(runtime.model,runtime.runs)

    def start(self):
        self.agent.start()

    def validate(self,brief,title):
        if not brief.strip():raise ValueError("请填写创作设定")

    def create(self,project,brief,request,*,history=()):
        if self.offline:return self.mock.create(prepare_prompt(brief,request),RunPolicy(),history=history)
        return self.agent.create(project,brief,request,history=history)

    async def run(self,run_id):
        return await (self.mock.run(run_id) if self.offline else self.agent.run(run_id))

    def workspace(self,project):
        return dict(self.agent.workspace(project),available=not self.offline)

    def action(self,project,action,arguments):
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
