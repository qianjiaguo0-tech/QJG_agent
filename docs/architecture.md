# 架构与模块边界

## 目标与当前状态

单用户、单机优先的 Python Harness + Agent Loop。当前完成模块职责隔离、
显式依赖接口、工具执行网关及统一插件生命周期。尚未实现操作系统沙箱或插件热替换。
模块化和数据副本保护用于降低耦合，不是恶意 Python 代码的安全沙箱。

## 依赖方向

```mermaid
flowchart TD
    CLI[CLI：具体依赖的装配入口] --> H[Harness：应用门面]
    CLI --> SQL[SQLiteStore：存储适配器]
    H --> R[Runner：运行与异常分类]
    H --> L[AgentLoop：决策循环]
    H --> G[ToolGateway：工具权限与执行]
    H --> LC[RunLifecycle：状态与恢复]
    R --> LC
    R -.Loop 协议.-> L
    L -.LoopSession 协议.-> LC
    L -.Gateway 协议.-> G
    LC -.RunStore 协议.-> SQL
    L -.Model 协议.-> M[模型适配器]
    G -.Executor 协议.-> E[执行适配器 / 后续隔离服务]
```

图中虚线是依赖接口后的运行时调用，不代表模块导入具体实现。
Harness 组装实现；Runner 仅依赖 Loop/Gateway 协议；Loop 不导入 Runtime、执行器或 SQLite。

| 模块 | 唯一职责 | 禁止依赖 |
|---|---|---|
| harness.py | 组装组件，提供 create/run/recover/resolve 门面 | SQLite、网络、进程执行实现 |
| loop.py | 模型→工具→模型的串行决策循环 | Harness、Runtime 实现、存储实现、执行器实现 |
| runtime/runner.py | 领取任务，处理取消和异常结果 | 具体模型、具体工具、SQLite |
| runtime/lifecycle.py | 任务状态、写前意图、结果提交、恢复 | 具体数据库、插件、模型厂商 |
| runtime/state.py | 合法状态迁移 | 数据库及业务服务 |
| execution/gateway.py | 工具可见性、参数验证、执行时授权、超时 | Harness、Runtime、存储 |
| storage/sqlite.py | 读写、事件事务、乐观版本检查 | 模型、策略决策、任务恢复规则 |
| contracts.py | 数据结构与接口协议 | 具体实现 |
| plugins/ | 清单校验、受管注册、依赖排序、生命周期 | 具体业务实现（仅可信目录延迟装载） |

tests/test_architecture.py 在 CI 检查相对/绝对静态导入、循环依赖和敏感基础设施导入。
测试也注入违反依赖方向的源码片段，确认规则确实会拒绝。
这些规则是工程约束，不能阻止恶意代码通过反射或动态导入绕过。

## 数据与权限边界

- Model 只收到 ToolDefinition（名称、描述、参数 schema），不暴露 validator、executor 或 RunPolicy。
- Loop 接收会话消息副本；模型和执行器不能通过共享字典意外修改已保存状态。
- Gateway 保存独立工具注册表；prepare 和 execute 均校验权限与参数。
- 请求中的 timeout_seconds 不能覆盖可信策略的执行时间限额。
- RunPolicy 将允许列表复制为不可变 tuple，调用方修改原列表不会改变授权。
- Lifecycle 经 RunStore 协议持久化；SQLite 无 create/recover/resolve 业务方法。
- 状态修改使用候选快照，事务成功后才替换会话内存状态。
- 若工具结果持久化失败，保留 pending，不伪造已成功提交的工具结果。

## 任务状态与恢复

ready / failed / cancelled 可进入 running。completed、blocked、exhausted 不直接重启。
工具结果不明进入 needs_review，确认结果后回到 ready。
单任务通过状态与版本检查阻止重复领取；不同任务持有独立 RunSession。
模型超时或取消不含未决工具时可恢复，步数不重置。

工具执行过程：

1. Gateway 验证并生成 operation_id。
2. Lifecycle 原子记录工具意图。
3. Gateway 再次验证执行时权限，调用 Executor。
4. Lifecycle 原子保存结果并清除 pending。
5. 中断、异常或存储失败时，Runner 根据 pending 进入 needs_review 或 failed。

进程硬崩溃不会自动过期接管。操作员确认旧 worker 停止后调用 harness.recover(run_id)。
结果不明的工具必须通过外部服务查询，随后调用 harness.resolve(run_id, operation_id, observed_result)。
不能猜测结果或清空 pending 后直接重试。本版本仍没有全局业务去重账本。

## API 迁移

原先的导入已移除，防止兼容层重新引入反向依赖：

```python
from personal_agent.harness import Harness
from personal_agent.storage.sqlite import SQLiteStore
from personal_agent.errors import Conflict

harness = Harness(model, SQLiteStore("agent.sqlite3"))
run_id = harness.create("task")
# 操作员接口：
# harness.recover(run_id)
# harness.resolve(run_id, operation_id, verified_result)
```

旧 SQLite 数据字段保持不变，不要求迁移既有任务数据库。
RunStore 自定义适配器需实现 insert/load/save/events；见测试中的独立 MemoryStore。
插件清单格式保持 v1；execution=worker 仍只是声明，不会启动任何进程或沙箱。

## 后续建设

插件生命周期管理和服务注册表已实现；通用事件总线、真实隔离执行器和热替换仍属于后续工作。
新增能力必须遵守导入约束和网关授权路径。

## 聊天入口

新增 web/ 本地 HTTP 与静态界面、chat/ 会话应用层和 storage/chat_sqlite.py。chat/ 只通过 ChatAgent/ChatStore 协议工作，核心不反向依赖聊天层。
Harness.create 新增可选 history 关键字参数，只接受普通 user/assistant 消息；具体边界见 [聊天说明](chat.md)。

## 小说工具循环
capabilities/novel/ 是小说插件，通过既有 Harness 执行受限文档工具；capabilities/novel/store.py 保存作品版本和任务状态。chat 只依赖 通用功能接口。Loop/Runtime 不依赖小说业务。详见 novel-agent.md。

## 统一装配
web只加载插件管理器和通用会话服务；ChatService按会话mode选择已注册功能，不导入小说。功能通过公共runtime服务提供的Harness工厂运行，前端由功能目录生成入口。详见 plugins.md。
