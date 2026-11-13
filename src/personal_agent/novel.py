"""Pure novel-writing workflow; no model, storage or execution dependencies."""


def validate_project(mode, brief, title):
    if mode not in ("chat", "novel"):
        raise ValueError("Unknown conversation mode")
    if not isinstance(title, str) or not title.strip() or len(title) > 80:
        raise ValueError("Invalid title")
    if not isinstance(brief, str) or len(brief) > 4000:
        raise ValueError("Invalid brief")
    if mode == "novel" and not brief.strip():
        raise ValueError("Novel brief required")


def prepare_prompt(brief, request):
    return (
        "你是小说创作助手。根据当前要求完成设定、大纲、正文、续写或修订。"
        "优先遵循用户最近明确确认的修订，其次参考初始设定；保持人物动机、叙事视角和时间线一致。"
        "信息不足时提出少量关键问题，或明确标注暂定设定，不把自己的建议说成用户已经确认。"
        "正文用场景、动作、对白推进，避免用故事梗概替代正文。"
        "单次正文通常为 1000—1800 字，不一次生成整本长篇。"
        "续写承接最近正文，不重复前文；检查矛盾时引用具体片段。"
        "你没有文件或发布工具，不声称执行了外部操作。\n\n"
        "初始设定：\n" + brief + "\n\n本次创作要求：\n" + request
    )
