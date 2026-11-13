# 第一步：插件清单

本阶段实现静态声明与校验，不安装、导入、启动或卸载插件。
运行：`python manage.py validate-plugin examples/plugins/example/plugin.json`。

## 清单契约 v1

所有字段必填；未知字段和重复 JSON 键均拒绝。

| 字段 | 约定 |
|---|---|
| schema_version | 整数 1，清单格式版本 |
| id | 小写字母开头，可含数字、点和短横线 |
| version | 稳定版本 MAJOR.MINOR.PATCH |
| entrypoint | Python 模块:工厂函数，仅检查字符串格式，不导入 |
| execution | inprocess 或 worker，仅声明预期执行方式 |
| compatibility.harness | Harness 版本约束 |
| compatibility.python | Python 版本约束 |
| dependencies | 插件 ID 到版本约束的映射 |
| requested_permissions | 权限申请名称数组，空数组表示不申请 |

版本约束支持逗号连接的 >=、>、<=、<、==，各条件同时满足。
示例：>=0.1.0,<0.2.0。Python 也使用三段版本，例如 >=3.10.0。
v1 不支持预发布版本、通配符、^、~、OR 或完整 PEP 440 语法。
清单大小最多 64 KiB，依赖与权限各最多 128 项。

## 权限与执行边界

requested_permissions 只能表达申请，不改变 RunPolicy，不赋予文件、网络或工具权限。
execution=worker 不会创建进程或沙箱；inprocess 也不会得到受信任资格。
示例清单的 example_noop:register 是占位入口，故意不附带可执行代码。
校验成功只代表格式及所检查的兼容条件通过，不代表插件可靠或获准执行。

CLI 使用当前 Harness/Python 版本校验，按没有已安装依赖处理。
程序可使用 check_compatibility(harness_version, python_version, installed_plugins) 传入已安装插件版本映射。
此阶段不解析依赖树、检测跨插件依赖环、安装依赖或实现签名验证。

## 后续阶段

生命周期管理器将负责依赖解析、启停和资源清理；服务注册表、事件接口与执行网关随后接入。
本阶段没有修改现有 Agent Loop 或工具执行权限。

## 运行时加载补充
本页描述的 validate-plugin 仍只做静态校验。现已有独立的可信插件运行时，负责profile、依赖、宿主授权、装配和卸载；见 [统一插件接入](plugins.md)。worker执行尚未实现，运行时会明确拒绝。
