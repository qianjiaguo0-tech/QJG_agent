# 统一插件接入

## 当前运行链路

配置 profile → 可信插件目录 → 清单/版本/依赖/权限预检 → 插件生命周期 → 服务与功能注册 → 通用 ChatService → 插件任务 → 同一个 Harness + AgentLoop。

普通聊天和小说都走这条链路。web/server.py 不再导入 WritingAgent；chat/service.py 不再按 novel 分支或保留 NovelAgent 专用字段。前端从 /api/bootstrap 的 features 生成入口、表单标签、快捷操作和工作台显示。

## 包结构

- plugins/manifest.py：v1静态清单校验，保持 validate-plugin 命令无代码执行。
- plugins/runtime.py：PluginManager、Context、依赖排序、受管注册、启动/卸载及失败回滚。
- plugins/catalog.py：显式可信目录；只有已登记的包可以加载，profile不能提供任意Python路径。
- profiles/default.json：默认启用 runtime、chat、novel，以及宿主授予的权限。
- capabilities/runtime/：公共模型、任务存储和 Harness 工厂服务。
- capabilities/chat/：普通聊天插件。
- capabilities/novel/：小说插件，包含清单、入口、agent、tools、store及离线提示词。

runtime 是一个基础服务组合插件，不等同于把核心内部的每个类拆成插件。小说与普通聊天共享同一工厂和任务内核，小说仅增加领域工具及检查策略。

## 生命周期与所有权

PENDING → LOADING → ACTIVE；失败标记 FAILED，回滚当前和已挂载插件的注册。
卸载经过 UNLOADING → DISPOSED，按注册相反顺序执行同步/异步清理。
ctx.provide 注册服务；ctx.require 只能获取当前插件或声明的直接依赖所提供的服务。
ctx.feature 注册通用功能；ctx.on_start 与 ctx.on_dispose 管理资源。
任务持有功能租约，运行中不能卸载。存在已挂载依赖者时不能先卸载提供者。
关闭应用先取消并等待任务，再按依赖相反顺序卸载插件。
目前没有文件热重载、运行中自动替换提供者、子插件树或远程插件市场。

## 通用功能接口

每个功能实现 descriptor、actions、validate、create、run、workspace、action。
create 接收服务端绑定的项目ID、背景、用户目标、历史，返回任务ID。
run 使用公共 Harness 服务运行任务。
actions 声明动作是否修改状态；宿主在任务运行时拒绝修改动作。插件继续负责具体参数和版本校验。
前端通用创建字段为名称/背景，插件声明标签、必填性、快捷提示词、输入限额和工作台类型；当前支持通用文档工作台，不支持下载任意远程前端脚本。

HTTP：
- GET /api/bootstrap：模型信息、当前功能目录。
- POST /api/conversations：mode为插件ID（兼容已有chat/novel记录）。
- POST /api/conversations/{id}/messages：统一任务入口。
- GET /api/conversations/{id}/workspace：统一状态入口。
- POST /api/conversations/{id}/actions：{action, arguments}，转发给该会话绑定的插件。
- 原先 document/confirm/restore 专用路径已统一为 actions。

## 增加一个功能

1. 新建 capabilities/<id>/ 包及 plugin.json，声明依赖 runtime 和所需权限。
2. apply(ctx) 获取公共 runtime 服务，注册满足通用接口的功能及清理回调。
3. 实现领域逻辑和工具；通过 runtime.harness_factory 运行，不另起一套调度框架。
4. 在可信目录登记准确的清单路径和入口（代码审查信任步骤）。
5. 在 profile 中启用并单独授予权限，重启服务。
6. 添加功能测试；无需修改 ChatService、HTTP路由或聊天页面里的能力分支。

tests/test_plugins.py 用第二种测试功能证明这条接入路径，并验证卸载后注册消失、历史保留。

## 启用/禁用

默认配置：src/personal_agent/profiles/default.json。
自定义配置使用：

    python manage.py chat --provider deepseek --profile path/to/profile.json

只保留聊天的样例见 profiles/chat-only.json（同一包目录）。
改变配置后重启服务。关闭插件不删除历史；其会话会显示“未启用”，无法提交新任务，重新启用后可继续访问原数据。

## 权限和隔离

清单请求权限不会自授权；宿主 profile 的 grants 必须满足要求，否则在执行任何插件代码前拒绝启动。
此权限预检及服务依赖约束是可信插件的工程契约，不是对恶意同进程Python代码的安全沙箱。
当前只加载可信本地 inprocess 插件；worker声明会明确拒绝，不悄悄降级。同进程插件可以访问宿主权限，因此不支持直接安装运行未经审查的第三方插件。
API Key仍从后端环境读取，不存入profile、清单或网页。

## 数据兼容

数据库位置保持不变：chat.sqlite3、runs.sqlite3、novels.sqlite3。
小说包迁移只改变代码位置，不搬动或删除作品。conversation.mode保留原值，并作为通用插件ID。
旧插件清单schema v1不变，静态校验不负责安装或授予权限。

## DeepSeek Harness参考

- [架构](https://deepseek-harness.github.io/deepseek-harness/en/reference/)：通过插件贡献共享服务。
- [生命周期](https://deepseek-harness.github.io/deepseek-harness/en/develop/framework/)：注册归属和卸载清理。
- [服务依赖](https://deepseek-harness.github.io/deepseek-harness/en/develop/framework/service)：声明依赖后获得服务。
- [Web Slots](https://deepseek-harness.github.io/deepseek-harness/en/reference/subsystems/slots)：功能贡献UI而非相互导入组件。

本实现借鉴这些原则，仍使用Python和原有自研Harness，不依赖Cordis或LangGraph，也不声称具备DeepSeek Harness全部能力。
