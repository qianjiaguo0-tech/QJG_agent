"""DeepSeek text-chat adapter. Credentials never enter messages or persisted state."""
from __future__ import annotations

import asyncio
import json
import os

from ..contracts import Turn, ToolCall
from ..errors import ModelError

ENDPOINT = "https://api.deepseek.com/chat/completions"
MODEL = "deepseek-v4-pro"


class DeepSeekModel:
    def __init__(self, api_key: str, *, transport=None):
        if not isinstance(api_key, str) or not api_key.strip() or any(c.isspace() for c in api_key):
            raise ValueError("DEEPSEEK_API_KEY is missing or invalid")
        # Optional dependency: offline framework remains usable with stdlib only.
        try:
            import httpx
        except ImportError:
            raise RuntimeError('Install DeepSeek support: python -m pip install -e ".[deepseek]"') from None
        self._httpx = httpx
        self._api_key = api_key
        self._transport = transport

    @classmethod
    def from_environment(cls):
        return cls(os.environ.get("DEEPSEEK_API_KEY", "").strip())

    async def next_turn(self, messages, tools):
        clean = []
        for message in messages:
            if message.get("role") == "assistant" and "tool_call" in message:
                call=message["tool_call"]
                clean.append({"role":"assistant","content":None,"tool_calls":[{
                    "id":call["operation_id"],"type":"function","function":{
                    "name":call["name"],"arguments":json.dumps(call["arguments"],ensure_ascii=False)}}]})
                continue
            if message.get("role") == "tool":
                clean.append({"role":"tool","tool_call_id":message["operation_id"],"content":message["content"]})
                continue
            if message.get("role") not in {"system", "user", "assistant"} or not isinstance(message.get("content"), str):
                raise ModelError("invalid_response")
            clean.append({"role": message["role"], "content": message["content"]})
        payload = {
            "model": MODEL, "messages": clean, "stream": False,
            "thinking": {"type": "disabled"}, "max_tokens": 4096,
        }
        if tools:
            payload["tools"]=[{"type":"function","function":{"name":t.name,"description":t.description,"parameters":dict(t.input_schema)}} for t in tools]
            payload["parallel_tool_calls"]=False
        try:
            # No redirects: Authorization cannot be forwarded to another endpoint.
            # Per-request client is closed on completion, cancellation and timeout.
            async with self._httpx.AsyncClient(
                timeout=self._httpx.Timeout(110, connect=15),
                follow_redirects=False, transport=self._transport,
            ) as client:
                async with client.stream(
                    "POST", ENDPOINT, json=payload,
                    headers={"Authorization": "Bearer " + self._api_key},
                ) as response:
                    if response.status_code != 200:
                        code = {401: "authentication", 402: "balance", 403: "access",
                                429: "rate_limit"}.get(response.status_code, "upstream")
                        raise ModelError(code)
                    raw = bytearray()
                    async for chunk in response.aiter_bytes():
                        raw.extend(chunk)
                        if len(raw) > 2_000_000:
                            raise ModelError("invalid_response")
            data = json.loads(raw)
            usage={k:v for k,v in data.get("usage",{}).items() if k in {"prompt_tokens","completion_tokens"} and type(v) is int and v>=0}
            choice = data["choices"][0]
            message = choice["message"]
            if message.get("tool_calls"):
                calls=message["tool_calls"]
                if not tools or not isinstance(calls,list) or choice.get("finish_reason")!="tool_calls":
                    raise ModelError("invalid_response")
                # Some providers ignore parallel_tool_calls=False. Admit only one action;
                # omit unexecuted siblings from history so the next turn must replan.
                function=calls[0]["function"]
                arguments=json.loads(function["arguments"])
                if not isinstance(arguments,dict) or not isinstance(function["name"],str):
                    raise ModelError("invalid_response")
                return Turn(call=ToolCall(function["name"],arguments),usage=usage)
            if choice.get("finish_reason") == "length":
                raise ModelError("output_limit")
            if choice.get("finish_reason") != "stop":
                raise ModelError("invalid_response")
            content = message.get("content")
            if not isinstance(content, str) or not content.strip():
                raise ModelError("invalid_response")
            return Turn(answer=content,usage=usage)
        except asyncio.CancelledError:
            raise
        except ModelError:
            raise
        except self._httpx.TimeoutException:
            raise ModelError("timeout") from None
        except self._httpx.HTTPError:
            raise ModelError("network") from None
        except (ValueError, KeyError, TypeError, IndexError):
            raise ModelError("invalid_response") from None
