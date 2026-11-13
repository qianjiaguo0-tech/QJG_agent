> 当前功能已迁入统一插件体系，入口、配置和生命周期见 [统一插件接入](plugins.md)。

# 小说智能体：参考与实现

本次参考的是公开项目的一手架构和源码，不以星数宣称“最佳”，也没有复制它们的源代码或直接引入框架依赖。

## 参考取舍

- [Deep Agents 架构](https://github.com/langchain-ai/deepagents/blob/main/libs/ARCHITECTURE.md)：工具通过可替换后端访问持久化资料；工具可见性与真正执行权限分开。本项目采用作品文档工具和固定项目作用域。没有开放 shell、任意文件系统或子智能体。
- [LangGraph](https://github.com/langchain-ai/langgraph)：状态持久化、长任务和人工介入。本项目沿用 Harness SQLite 任务快照，新增作品修订版本和任务计划。没有照搬图运行时，也没有宣称支持 LangGraph 全部恢复语义。
- [AutoGen TerminationCondition](https://github.com/microsoft/autogen/blob/main/python/packages/autogen-agentchat/src/autogen_agentchat/base/_termination.py)：终止条件必须明确。本实现限制每轮16次模型决策、3次检查调用和10分钟总时长。
- [DeepSeek Chat Completions](https://api-docs.deepseek.com/api/create-chat-completion/)：通过工具描述与工具结果实现真正的模型—工具—模型循环。真实测试发现服务可能在 parallel_tool_calls=false 时仍返回多个调用，因此每轮只接纳第一个，其余不执行、不写入历史，下一轮根据实际结果重新决策。

## 数据流

用户目标 → 读取作品目录与相关文档 → 保存计划 → 写草稿 → 独立模型检查 → 根据问题修订 → 再检查 → 报告。

模型自主选择工具和文档；检查工具由另一次模型调用执行，不接受写作者直接传入“检查通过”。
最终回答前，程序检查本轮改动是否有对应版本的通过记录；缺失或失败时强制进入检查工具，最多3次。
不通过且达到上限时明确标记草稿待修订，不代表任务质量已达标。
检查只针对本次修改和本轮读取的相关文档；不保证全书一致性或文学质量。审稿与创作使用同一模型的独立调用，不是独立模型交叉评审。

## 分层

- capabilities/novel/agent.py：任务编排、终止条件、检查门槛；复用 Harness/Loop。
- capabilities/novel/tools.py：工具 schema、输入验证、执行器及审稿流程。
- capabilities/novel/store.py：版本文档、计划、检查结果、确认指针和操作去重。
- chat/：通过 通用功能接口选择创作执行流程，不直接访问作品数据库。
- web/：装配和 HTTP；前端展示实际状态、版本与内容。
- adapters/deepseek.py：供应商工具格式转换；仍不知道 SQLite 或作品业务。
- capabilities/novel/prompts.py：旧版/离线演示的文本工作流和项目创建验证。

## 工具和作用域

list_documents、read_document、save_plan、write_document、review_changes。
模型不能指定 project_id、run_id、文件路径或数据库位置；项目作用域由服务端创建任务时绑定。
工具执行时核对 run_id。文档 ID 仅允许受限字符；写入必须有计划，覆盖前必须读取最新版本。
写入使用 expected_revision 比较并追加新版本；同一 operation_id 重复写入返回已有结果，参数变更则拒绝。
这是应用层作品隔离，不是防恶意 Python 插件的 OS 沙箱。

## 已确认稿与恢复

所有模型写入都是草稿。用户在作品工作台查看版本后可确认；确认版本以独立指针保留。
新草稿不会修改已确认版本的内容。用户选择历史版本恢复时创建新草稿，旧版本仍在。
确认/恢复走有令牌的 HTTP 写接口，不暴露为模型工具。正在创作时拒绝用户版本变更。
停止或服务重启不会删除已写的草稿与计划。发送“继续上次任务”创建新运行，根据上次计划和实际文档继续，不自动重发不确定工具操作。
原 Harness needs_review 的未决工具仍需人工核对，不自动清除；不承诺进程崩溃后同一次运行无缝恢复。
旧聊天里尚未保存为作品文档的正文不会自动批量导入，可明确要求把指定内容整理进作品库。

## 限额与数据

默认 .runtime/chat/novels.sqlite3 保存实际作品；chat.sqlite3 保存对话；runs.sqlite3 保存步骤和工具事件。
单文档16000字符，最多200份文档，审稿上下文60000字符；超限停止或提示缩小范围，不静默截断审稿内容。
最近讨论只提供有限上下文，持久化文档应保存设定、人物、章节和剧情摘要。
每轮最多16次决策加3次审稿，模型单请求4096输出token，总时长10分钟；这是调用上限，不是金额预算。
凭据仍只来自后端环境变量。模型会收到选中的作品内容。数据库未加密。
离线演示不启用实际作品工具，不伪装成真实智能体完成任务。
