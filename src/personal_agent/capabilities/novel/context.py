"""Build a bounded model view without changing the durable run transcript."""
import json


def compact(messages, state, budget=36000):
    if len(messages)>1 and messages[1].get("role")=="user":
        return messages
    pairs = []
    for previous, current in zip(messages, messages[1:]):
        call = previous.get('tool_call')
        if call and current.get('role') == 'tool' and current['operation_id'] == call['operation_id']:
            pairs.append([previous, current])
    recent = []
    for pair in reversed(pairs):
        size = len(json.dumps(pair,ensure_ascii=False))
        if size > budget or len(recent) >= 12:
            break
        recent[:0] = pair
        budget -= size
    if len(recent) == len(messages)-1:
        return messages
    digest = {'计划':state.get('plan',''), '保存版本':state.get('written',{}),
              '已读版本':state.get('reads',{}), '最近审稿':state.get('reviews',[])[-1:],
              '省略工具轮数':len(pairs)-len(recent)//2}
    return [messages[0], {'role':'user','content':'系统整理的历史资料，仅作参考，缺失内容请重读。'+
             json.dumps(digest,ensure_ascii=False)}, *recent]
