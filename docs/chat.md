# 本地聊天界面

## 启动

在项目目录运行：

```powershell
python manage.py chat --open
```

默认地址 http://127.0.0.1:8765。可使用 --port 8767 更改端口，
--data-dir .runtime/chat 更改本地数据目录。同一数据目录只允许一个服务进程。
前台运行时按 Ctrl+C 正常退出。

支持 --provider auto/mock/deepseek。auto 在存在 DEEPSEEK_API_KEY 时选择 deepseek-v4-pro，否则离线演示。真实模式将当前会话发往 DeepSeek，仍不执行工具；密钥配置见 README。
支持新建/切换会话、消息发送、连续上下文、复制回复、取消、
刷新后恢复历史、会话内草稿，以及窄屏侧栏。
当前为轮询状态和完整回复，不提供逐 token 流式输出或 Markdown/HTML 渲染。

## 模块边界

- web/：本机 HTTP 传输、静态界面、服务装配及数据目录锁。
- chat/：会话应用服务，只依赖 ChatAgent/ChatStore 协议，不导入 HTTP、Harness 或 SQLite。
- storage/chat_sqlite.py：聊天列表与消息持久化。
- Harness：继续负责每轮任务，历史经 create(history=...) 进入内核。
- 原有 Loop、Runner、工具网关不依赖聊天层或网页层。

网页不能注册工具、设置权限、执行命令或修改模型配置。
历史只接受 user/assistant 的 role/content 字段，不接受伪造 system/tool 消息。
任务状态和聊天记录使用独立数据库，聊天服务只通过接口访问它们。

## 数据与安全

仅绑定 IPv4 本机回环，不支持 --host 或局域网暴露。
Host/Origin/Sec-Fetch-Site 检查限制跨站访问，写请求须携带每次启动生成的令牌。
静态资源使用明确路径白名单；页面禁止嵌入，消息以 textContent 渲染。
这些限制不能防御同机恶意程序、浏览器扩展或操作系统管理员。

默认数据位置：
- .runtime/chat/chat.sqlite3：聊天记录、消息状态与会话列表。
- .runtime/chat/runs.sqlite3：Harness 任务及模型上下文。
- .runtime/chat/chat.lock：单实例锁文件。

SQLite 文件未加密。此版本不提供删除/导出入口，请勿把运行目录提交到 Git。
浏览器 localStorage 仅保存当前会话 ID；输入草稿保存在页面内存中，刷新会丢失未发送草稿。
API 不记录请求正文；普通异常不会把原始错误或凭据发给浏览器。

## 异常行为

同一会话只允许一个正在回复的请求。request_id 防止网络重试造成重复消息；
重复编号且内容不同会被拒绝。停止请求取消当前 asyncio 任务。
服务重启后，未完成回复标记为 interrupted，不自动重发。
原 Harness 任务保留其实际状态；此界面不进行有副作用任务的自动恢复。
当前未接执行工具，未来接入时须额外处理远程取消与 needs_review。

## 验证

Python 测试覆盖会话持久化、多轮上下文、重复请求、取消、
会话隔离、单实例锁、重启标记、特权历史拒绝、HTTP 契约和跨站请求拒绝。
本地 Edge 浏览器已验证桌面/窄屏、发送、切换、刷新、停止、草稿和文本注入防护。
浏览器测试截图、依赖与临时数据库放在忽略的 work/ 目录。
