"""Any OpenAI-compatible /v1/chat/completions server: LM Studio, llama.cpp, vLLM, MLX, Jan, OpenRouter, ..."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

from .base import Usage
from .chat import ChatProvider, Reply, ServerError, new_call_id
from .errors import classify_error, short_reason
from .protocol import JSON_SCHEMA, openai_tools


class OpenAICompatProvider(ChatProvider):
    async def _stream_chat(self, messages: list[dict], protocol: str) -> AsyncIterator[tuple[str, Any]]:
        cfg = self.cfg
        body: dict[str, Any] = {"model": cfg.model, "messages": messages, "stream": True,
                                "max_tokens": self.reply_tokens}
        if cfg.extra.get("stream_usage", True):
            body["stream_options"] = {"include_usage": True}
        if cfg.temperature is not None:
            body["temperature"] = cfg.temperature
        if cfg.seed is not None:
            body["seed"] = cfg.seed
        if protocol == "tools":
            body["tools"] = openai_tools(self.saves_enabled)
            body["tool_choice"] = "auto"
            if cfg.extra.get("parallel_tool_calls") is not None:
                body["parallel_tool_calls"] = cfg.extra["parallel_tool_calls"]
        elif protocol == "json":
            mode = cfg.extra.get("json_mode", "json_schema")
            if mode == "json_schema":
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "action", "schema": JSON_SCHEMA}}
            elif mode == "json_object":
                body["response_format"] = {"type": "json_object"}
        for k, v in (cfg.extra.get("body") or {}).items():   # anything server-specific, from models.toml
            body[k] = v

        url = (cfg.base_url or "http://localhost:8080/v1").rstrip("/") + "/chat/completions"
        reply = Reply()
        calls: dict[int, dict[str, Any]] = {}
        async with self.http.stream("POST", url, json=body) as resp:
            if resp.status_code >= 400:
                raw = (await resp.aread()).decode(errors="replace")
                try:
                    err = json.loads(raw).get("error", raw)
                    msg = err.get("message", str(err)) if isinstance(err, dict) else str(err)
                except json.JSONDecodeError:
                    msg = raw
                low = msg.lower()
                no_tools = protocol == "tools" and resp.status_code in (400, 422, 500) and "tool" in low
                raise ServerError(
                    f"{cfg.server} error {resp.status_code}: {msg[:500]}", resp.status_code,
                    fatal=resp.status_code in (401, 403, 404) or "model" in low and "not found" in low,
                    no_tools=no_tools,
                    kind=classify_error(resp.status_code, msg, no_tools=no_tools),
                    short=short_reason(cfg.server, resp.status_code, msg),
                )
            async for line in resp.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"):
                    continue
                data = line[5:].strip()
                if data == "[DONE]":
                    break
                chunk = json.loads(data)
                if chunk.get("error"):
                    err = str(chunk["error"])
                    raise ServerError(f"{cfg.server} error: {err}", kind=classify_error(None, err),
                                      short=short_reason(cfg.server, None, err))
                if chunk.get("usage"):
                    u = chunk["usage"]
                    reply.usage = Usage(tokens_in=u.get("prompt_tokens", 0) or 0,
                                        tokens_out=u.get("completion_tokens", 0) or 0)
                for choice in chunk.get("choices") or []:
                    delta = choice.get("delta") or {}
                    think = delta.get("reasoning_content") or delta.get("reasoning")
                    if think:
                        reply.thinking += think
                        yield "thinking", think
                    if delta.get("content"):
                        reply.text += delta["content"]
                        yield "text", delta["content"]
                    for tc in delta.get("tool_calls") or []:
                        slot = calls.setdefault(tc.get("index", 0), {"id": None, "name": "", "arguments": ""})
                        if tc.get("id"):
                            slot["id"] = tc["id"]
                        fn = tc.get("function") or {}
                        if fn.get("name"):
                            slot["name"] += fn["name"]
                        if fn.get("arguments"):
                            args = fn["arguments"]
                            slot["arguments"] += args if isinstance(args, str) else json.dumps(args)
                    if choice.get("finish_reason"):
                        reply.finish = choice["finish_reason"]
        for i in sorted(calls):
            c = calls[i]
            c["id"] = c["id"] or new_call_id()
            reply.tool_calls.append(c)
        yield "reply", reply

    def _assistant_message(self, reply: Reply) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": reply.text or None}
        if reply.tool_calls:
            msg["tool_calls"] = [
                {"id": c["id"], "type": "function",
                 "function": {"name": c["name"], "arguments": c["arguments"] if isinstance(c["arguments"], str)
                              else json.dumps(c["arguments"])}}
                for c in reply.tool_calls]
        if msg["content"] is None and not reply.tool_calls:
            msg["content"] = ""
        return msg

    def _tool_result_message(self, call: dict[str, Any], content: str) -> dict[str, Any]:
        return {"role": "tool", "tool_call_id": call.get("id") or "", "content": content}

    async def list_models(self) -> list[str]:
        url = (self.cfg.base_url or "http://localhost:8080/v1").rstrip("/") + "/models"
        resp = await self.http.get(url)
        resp.raise_for_status()
        return [m["id"] for m in resp.json().get("data", [])]
