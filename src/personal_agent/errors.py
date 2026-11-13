"""Shared errors; no infrastructure dependencies."""


class Conflict(RuntimeError):
    pass


class ToolDenied(RuntimeError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason

# Public errors are a closed vocabulary; raw provider text must never be persisted.
MODEL_ERRORS = {
    "authentication": "DeepSeek API Key 无效，请检查后端环境变量。",
    "balance": "DeepSeek 账户余额不足，请前往官方控制台检查。",
    "access": "DeepSeek 拒绝访问，请检查账户权限。",
    "rate_limit": "DeepSeek 请求过于频繁，请稍后手动重试。",
    "upstream": "DeepSeek 服务暂时不可用，请稍后重试。",
    "timeout": "模型回复超时，请稍后重试或缩短问题。",
    "network": "无法连接 DeepSeek，请检查后端网络。",
    "invalid_response": "模型响应格式异常，请稍后重试。",
    "output_limit": "回复达到输出限额，请缩小问题范围后重试。",
    "unsupported_tools": "此模型适配器当前仅支持文字聊天。",
}


class ModelError(RuntimeError):
    def __init__(self, code):
        self.code = code if code in MODEL_ERRORS else "upstream"
        super().__init__(self.code)
