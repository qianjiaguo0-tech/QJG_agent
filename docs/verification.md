# 本次验证

验证环境：Windows，Python 3.10.18。

- `python manage.py test`：15 项测试通过。
- 离线 CLI demo：任务进入 completed，事件版本递增，状态写入工作目录测试数据库。
- `python -m compileall -q src tests manage.py`：语法编译检查完成。
- GitHub Actions 配置覆盖 Windows / Linux 与 Python 3.10 / 3.12；本次没有触发远程 CI，不代表这些组合已实际验证。

当前受限执行环境阻塞 Windows asyncio 初始化所需的本机回环 socket。
首次测试因此停在 Python 标准库 socket.accept；使用故障堆栈定位后，在放开该限制的环境中完成测试与 CLI 验证。
没有修改运行时绕过隔离，也没有连接模型或外部网络服务。

这些验证覆盖框架控制逻辑，不覆盖真实模型质量、系统沙箱隔离、跨主机调度或生产负载。

## 插件清单阶段验证

新增 7 项插件清单测试，共 22 项测试在 Windows / Python 3.10.18 上通过。覆盖格式拒绝、版本边界、依赖匹配、权限只申请不授予、无代码导入、文件大小限制，以及 CLI 不创建数据库。
