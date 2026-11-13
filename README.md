# Personal Agent Harness

个人专属智能体的运行内核。当前支持统一插件式聊天和小说创作，未实现剪辑、直播、发布等业务功能。

采用 **轻量 Harness + Agent Loop + 可替换适配器**，运行时只依赖 Python 3.10+ 标准库。
支持可选 DeepSeek V4 Pro 接入；不自动读取个人资料，也不会执行 shell。本地聊天界面通过本机回环 HTTP 工作。

## 运行

在本项目目录运行：

```powershell
python manage.py chat --open
python manage.py test
python manage.py demo
python manage.py inspect <run_id>
python manage.py events <run_id>
```

`demo` 使用明确标记的 MockModel，仅验证创建任务、模型适配接口、循环和持久化。
默认数据库在当前工作目录的 `.runtime/agent.sqlite3`；可用 `python manage.py --db <path> demo` 指定。
运行命令不需要 pip、API key、云端服务或修改系统环境。

需要安装为包时，在独立虚拟环境执行 `python -m pip install -e .`，随后使用 `personal-agent` 命令。
构建可能需要获取 setuptools；无需安装即可运行上述验证命令。

## 已实现

- 模型、工具执行器、记忆及沙箱生命周期接口。
- 串行工具调用循环：每轮一个工具调用或最终答案。
- 默认拒绝工具，按任务保存明确的工具白名单。
- 工具参数校验入口，未配置执行器时拒绝执行。
- 步数、上下文及单条消息大小限制；模型和工具调用超时。
- SQLite 任务快照和事件原子提交；版本冲突检测与单任务独占运行。
- 工具调用前保存操作标识；结果不明时停止，禁止自动重发。
- asyncio 取消、模型错误恢复、孤儿任务人工恢复、工具结果人工核对接口。
- 离线诊断 CLI 和故障场景测试。

## 目录

```text
src/personal_agent/
  contracts.py       模型、工具、执行器、记忆和沙箱接口
  policy.py          每个任务的权限和运行限额
  harness.py         组件组装与应用门面
  loop.py            Agent 决策循环（仅依赖接口）
  runtime/           任务生命周期、状态迁移、取消及恢复
  execution/         工具网关、执行时授权与执行器调度
  storage/           SQLite 事务和持久化适配器
  errors.py          公共异常
  serialization.py   JSON 编解码约定
  plugins/           清单、可信目录、生命周期及服务注册
  capabilities/      runtime、chat、novel 插件包
  profiles/          插件启用与宿主权限配置
  adapters/mock.py   离线模型替身
  chat/              会话服务与接口
  web/               本地 HTTP 入口与聊天界面
  cli.py             启动与诊断命令
tests/               权限、故障、取消、持久化及恢复测试
docs/                架构边界、扩展约定和安全说明
```

## 明确的边界

**这是可以运行和扩展的框架基线，不是经过加固的生产沙箱平台。**

`SandboxProvider` 目前只有接口；未实现 gVisor、microVM、容器、网络隔离或 GPU 资源管理。
Python 类、进程内权限判断和工作目录都不等同于系统安全边界。
生产使用前必须接入经过验证的隔离执行服务，并在服务端再次鉴权。

数据库保存提示词、工具参数和结果，当前未加密。不要写入真实凭据或敏感个人资料。
没有自动记忆注入、上下文摘要、模型费用预算、远程部署 API、插件下载或自动启动的后台常驻服务。
没有 exactly-once 外部操作保证；发生不确定结果时采用保守暂停。

详细设计见 [架构](docs/architecture.md)、[安全及扩展约定](docs/security.md) 和 [本次验证记录](docs/verification.md)。

## 插件基础设施：第一步

已支持 plugin.json 的静态校验。运行 python manage.py validate-plugin examples/plugins/example/plugin.json。
详细格式和边界见 [插件清单](docs/plugin-manifest.md)。validate-plugin 静态校验不会加载代码或授予权限；运行服务时按可信目录和profile加载插件。

## 模块边界验证

Harness、Loop、Runtime、工具网关和存储已分离。核心通过 RunStore 接口支持替换存储，模型只收到不含执行器和校验函数的工具描述。
python manage.py test 同时检查依赖方向、循环依赖、执行时授权、数据副本和事务失败恢复。
这些是代码架构与状态隔离，不等同于操作系统级安全沙箱。导入路径及恢复 API 调整见 docs/architecture.md。

## 本地 Chatbox

运行 `python manage.py chat --open`，打开 http://127.0.0.1:8765。支持会话列表、连续对话、历史恢复、停止回复和移动端布局。
默认 auto：存在 DEEPSEEK_API_KEY 时使用 DeepSeek，否则使用明确标注的离线演示模型。模块设计、数据目录和安全边界见 [聊天界面](docs/chat.md)。

## DeepSeek V4 Pro

先安装可选依赖：python -m pip install -e ".[deepseek]"。
在 Windows 的“编辑账户的环境变量”中配置用户变量 DEEPSEEK_API_KEY，值为官方 API Key。
重新打开终端后，在 E:\QJG_agent 运行：

    python manage.py chat --provider deepseek --open

已有服务须先停止；可用 --port 8767 启动另一个端口（同时指定不同 --data-dir）。
密钥只从后端环境读取；不会自动读取 .env，也不需要把密钥写入代码。
聊天会将当前会话上下文发往 https://api.deepseek.com/chat/completions。
当前为文字聊天、非思考模式、完整回复，单次最多 4096 输出 token，120 秒超时。
停止会关闭本地请求，不能保证远端立即停止计费。不会自动重试付费请求。
--provider mock 可强制使用离线演示。

官方模型名称及接口：https://api-docs.deepseek.com/

## 小说创作
聊天页点击“新建小说”，填写书名与设定，支持大纲、正文、续写、一致性检查和 Markdown 创作记录导出。使用方法与限制见 [小说创作](docs/novel.md)。

## 小说智能体工作台
DeepSeek 模式的小说会话已接入真实作品工具：自动规划、读取资料、保存草稿、独立检查和按反馈修订。
在“作品工作台”查看任务计划、检查结论、正文及历史版本，可确认稿件、恢复旧版本、下载单份文档。
停止后发送“继续上次任务”会结合持久化计划与作品重新推进。详见 [智能体设计与边界](docs/novel-agent.md)。

## 统一插件架构
普通聊天与小说现在都通过插件清单、生命周期及通用功能接口接入。新增功能无需再向聊天/HTTP添加业务分支。配置和开发方法见 [统一插件接入](docs/plugins.md)。
