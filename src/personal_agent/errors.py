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

class StoryConflict(Conflict):
    MESSAGES = {
        'evidence': '候选证据或生效章节不匹配：quote必须是当前正文中连续、逐字一致的原句，不得用省略号拼接；valid_from必须等于任务卡chapter。请read_document后重提取。',
        'candidate_version': '候选版本冲突：expected_revision取candidates中同名候选的revision；没有候选时为0。不要使用顶层正式事实版本或任务卡版本。',
        'card_version': '任务卡或正式事实基线已改变：请read_story_state核对同名任务卡revision和canon_revision后重新提交。',
        'document_version': '正文版本已改变：请重新读取正文，并使用当前文档revision。',
    }
    def __init__(self,code):
        self.code=code if code in self.MESSAGES else 'candidate_version'
        super().__init__(self.MESSAGES[self.code])


class ContextOverflow(ValueError):
    """Required project constraints exceed the model input budget."""
