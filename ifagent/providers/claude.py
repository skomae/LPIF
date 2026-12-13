"""Claude through the Anthropic Python SDK (Messages API, our own loop, streaming)."""

from __future__ import annotations

import time
from typing import Any, AsyncIterator

import anthropic

from ..config import ModelConfig
from .base import Acted, Event, Failed, Notice, Provider, Text, Thinking, Usage
from .protocol import ProtocolError, action_from_tool, tools_for

# Models that accept {"role": "system"} entries inside `messages` (used for goal changes).
MID_CONVERSATION_SYSTEM = {
    "claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-sonnet-5-5", "claude-haiku-5-5",
    "claude-fable-5", "claude-fable-5-1", "claude-fable-5-2",
}
# Models with server-side refusal fallbacks ("default" routing). Haiku has none.
SERVER_FALLBACKS = {"claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5", "claude-fable-5-1", "claude-fable-5-2"}
COMPACTION_BETA = "compact-2026-01-12"
FALLBACK_BETA = "server-side-fallback-2026-07-01"

NUDGE = "Please take your next action now by calling one of the tools (usually game_command)."


class ClaudeProvider(Provider):
    def __init__(self, cfg: ModelConfig, client: anthropic.AsyncAnthropic | None = None):
        super().__init__(cfg)
        self.stats.protocol = "tools"
        self.client = client or anthropic.AsyncAnthropic(api_key=cfg.api_key, timeout=cfg.timeout)
        self.messages: list[dict[str, Any]] = []
        self.pending_tool_id: str | None = None

    # ------------------------------------------------------------------ request
    def _request_kwargs(self) -> dict[str, Any]:
        cfg = self.cfg
        kw: dict[str, Any] = dict(
            model=cfg.model,
            max_tokens=max(cfg.max_output, 16000),
            system=[{"type": "text", "text": self.system, "cache_control": {"type": "ephemeral"}}],
            messages=self.messages,
            tools=tools_for(self.saves_enabled),
            tool_choice={"type": "auto", "disable_parallel_tool_use": True},
            cache_control={"type": "ephemeral"},
        )
        if cfg.model.startswith("claude-haiku-4"):
            kw["thinking"] = {"type": "enabled", "budget_tokens": 4000}
        else:
            kw["thinking"] = {"type": "adaptive", "display": "summarized"}
        if cfg.effort:
            kw["output_config"] = {"effort": cfg.effort}
        betas = []
        if cfg.memory == "full" and cfg.extra.get("compaction", True):
            betas.append(COMPACTION_BETA)
            kw["context_management"] = {"edits": [{"type": "compact_20260112"}]}
        if cfg.model in SERVER_FALLBACKS and cfg.extra.get("fallbacks", True):
            betas.append(FALLBACK_BETA)
            kw["fallbacks"] = "default"
        if betas:
            kw["betas"] = betas
        return kw

    # ------------------------------------------------------------------ step
    async def step(self, observation: str, system_note: str | None = None,
                   digest: list[tuple[int, str]] | None = None,
                   turn: int | None = None) -> AsyncIterator[Event]:
        # `digest` is the window-mode summary of aged-out turns and is not used here: memory is
        # "full" for Claude, so nothing ages out — the vendor's own compaction edits the history.
        if self.pending_tool_id:
            content: list[dict[str, Any]] = [
                {"type": "tool_result", "tool_use_id": self.pending_tool_id, "content": observation}]
            self.pending_tool_id = None
        else:
            content = [{"type": "text", "text": observation}]
        if system_note and self.cfg.model not in MID_CONVERSATION_SYSTEM:
            content.append({"type": "text", "text": f"[Operator note] {system_note}"})
        self.messages.append({"role": "user", "content": content})
        if system_note and self.cfg.model in MID_CONVERSATION_SYSTEM:
            self.messages.append({"role": "system", "content": system_note})

        for attempt in range(3):
            started = time.monotonic()
            try:
                async with self.client.beta.messages.stream(**self._request_kwargs()) as stream:
                    async for ev in stream:
                        if ev.type == "content_block_delta":
                            if ev.delta.type == "thinking_delta" and ev.delta.thinking:
                                yield Thinking(ev.delta.thinking)
                            elif ev.delta.type == "text_delta" and ev.delta.text:
                                yield Text(ev.delta.text)
                    final = await stream.get_final_message()
            except anthropic.AuthenticationError:
                yield Failed("Anthropic authentication failed. Run `ant auth login` or set ANTHROPIC_API_KEY.", fatal=True)
                return
            except anthropic.NotFoundError as e:
                yield Failed(f"Model not found: {self.cfg.model} ({e.message})", fatal=True)
                return
            except anthropic.BadRequestError as e:
                yield Failed(f"Request rejected: {e.message}", fatal=True)
                return
            except anthropic.RateLimitError:
                yield Failed("Rate limited by the Anthropic API (after retries).")
                return
            except anthropic.APIStatusError as e:
                yield Failed(f"Anthropic API error {e.status_code}: {e.message}")
                return
            except anthropic.APIConnectionError as e:
                yield Failed(f"Could not reach the Anthropic API: {e}")
                return

            yield self._usage(final, time.monotonic() - started)
            self.stats.calls += 1
            served = getattr(final, "model", self.cfg.model)
            if served and served != self.cfg.model:
                yield Notice(f"This turn was answered by {served} (server-side fallback).")

            if final.stop_reason == "refusal":
                details = getattr(final, "stop_details", None)
                cat = getattr(details, "category", None) if details else None
                # The refused turn is not added; the next observation continues the conversation.
                yield Failed(f"The model declined this turn{f' ({cat})' if cat else ''}.")
                return

            self.messages.append({"role": "assistant", "content": final.content})
            tool_uses = [b for b in final.content if b.type == "tool_use"]

            if final.stop_reason == "max_tokens" or not tool_uses:
                self.stats.protocol_failures += 1
                if tool_uses:  # truncated tool input: answer it so the history stays valid
                    self.messages.append({"role": "user", "content": [
                        {"type": "tool_result", "tool_use_id": tool_uses[0].id, "is_error": True,
                         "content": "Your reply was cut off. " + NUDGE}]})
                else:
                    self.messages.append({"role": "user", "content": [{"type": "text", "text": NUDGE}]})
                yield Notice("The model replied without acting; asking it to use a tool.")
                continue

            call = tool_uses[0]
            try:
                action = action_from_tool(call.name, call.input, call.id)
            except ProtocolError as e:
                self.stats.protocol_failures += 1
                self.messages.append({"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": call.id, "is_error": True, "content": f"Invalid call: {e}"}]})
                yield Notice(f"Invalid tool call ({e}); asking again.")
                continue
            self.pending_tool_id = call.id
            yield Acted(action)
            return
        yield Failed("The model did not take an action after 3 attempts.")

    def _usage(self, final: Any, seconds: float) -> Usage:
        u = final.usage
        cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
        usage = Usage(tokens_in=u.input_tokens or 0, tokens_out=u.output_tokens or 0,
                      cache_read=cache_read, cache_write=cache_write, seconds=seconds)
        usage.cost = self.cfg.cost(usage.tokens_in, usage.tokens_out, cache_read, cache_write)
        self.stats.add(usage)
        return usage

    async def aclose(self) -> None:
        await self.client.close()
