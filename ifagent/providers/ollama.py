"""Ollama through its native /api/chat endpoint (streams NDJSON; supports think, format, num_ctx)."""

from __future__ import annotations

import json
from typing import Any, AsyncIterator

from .base import Usage
from .chat import ChatProvider, Reply, ServerError, new_call_id
from .errors import classify_error, short_reason
from .protocol import JSON_SCHEMA, openai_tools


class OllamaProvider(ChatProvider):
    async def _stream_chat(self, messages: list[dict], protocol: str) -> AsyncIterator[tuple[str, Any]]:
        cfg = self.cfg
        options: dict[str, Any] = {"num_ctx": cfg.context, "num_predict": self.reply_tokens}
        if cfg.temperature is not None:
            options["temperature"] = cfg.temperature
        if cfg.seed is not None:
            options["seed"] = cfg.seed
        body: dict[str, Any] = {"model": cfg.model, "messages": messages, "stream": True, "options": options}
        if self.think is not None:
            body["think"] = self.think
        if protocol == "tools":
            body["tools"] = openai_tools(self.saves_enabled)
        elif protocol == "json":
            body["format"] = JSON_SCHEMA
        if "keep_alive" in cfg.extra:
            body["keep_alive"] = cfg.extra["keep_alive"]

        url = (cfg.base_url or "http://localhost:11434").rstrip("/") + "/api/chat"
        reply = Reply()
        async with self.http.stream("POST", url, json=body) as resp:
            if resp.status_code >= 400:
                raw = (await resp.aread()).decode(errors="replace")
                try:
                    msg = json.loads(raw).get("error", raw)
                except json.JSONDecodeError:
                    msg = raw
                low = msg.lower()
                no_tools = "does not support tools" in low
                raise ServerError(
                    f"Ollama error {resp.status_code}: {msg}", resp.status_code,
                    fatal=resp.status_code == 404 or "not found" in low,
                    no_tools=no_tools,
                    no_think="does not support thinking" in low,
                    kind=classify_error(resp.status_code, str(msg), no_tools=no_tools),
                    short=short_reason(cfg.server, resp.status_code, str(msg)),
                )
            async for line in resp.aiter_lines():
                if not line.strip():
                    continue
                chunk = json.loads(line)
                if "error" in chunk:
                    err = str(chunk["error"])
                    raise ServerError(f"Ollama error: {err}", kind=classify_error(None, err),
                                      short=short_reason(cfg.server, None, err))
                msg = chunk.get("message") or {}
                if msg.get("thinking"):
                    reply.thinking += msg["thinking"]
                    yield "thinking", msg["thinking"]
                if msg.get("content"):
                    reply.text += msg["content"]
                    yield "text", msg["content"]
                for tc in msg.get("tool_calls") or []:
                    fn = tc.get("function", {})
                    reply.tool_calls.append({"id": tc.get("id") or new_call_id(), "name": fn.get("name", ""),
                                             "arguments": fn.get("arguments", {})})
                if chunk.get("done"):
                    reply.finish = chunk.get("done_reason")
                    reply.usage = Usage(tokens_in=chunk.get("prompt_eval_count", 0) or 0,
                                        tokens_out=chunk.get("eval_count", 0) or 0,
                                        seconds=(chunk.get("total_duration", 0) or 0) / 1e9)
                    # tokens/second should reflect generation speed, not prompt loading
                    if chunk.get("eval_duration"):
                        reply.usage.seconds = chunk["eval_duration"] / 1e9
        yield "reply", reply

    def _assistant_message(self, reply: Reply) -> dict[str, Any]:
        msg: dict[str, Any] = {"role": "assistant", "content": reply.text}
        if reply.tool_calls:
            msg["tool_calls"] = [{"function": {"name": c["name"], "arguments": c["arguments"]}} for c in reply.tool_calls]
        return msg

    def _tool_result_message(self, call: dict[str, Any], content: str) -> dict[str, Any]:
        return {"role": "tool", "content": content, "tool_name": call.get("name", "")}

    async def list_models(self) -> list[str]:
        url = (self.cfg.base_url or "http://localhost:11434").rstrip("/") + "/api/tags"
        resp = await self.http.get(url)
        resp.raise_for_status()
        return [m["name"] for m in resp.json().get("models", [])]
