"""Shared logic for chat-style servers (Ollama, OpenAI-compatible): history, memory window, protocols."""

from __future__ import annotations

import json
import time
import uuid
from abc import abstractmethod
from dataclasses import dataclass, field
from typing import Any, AsyncIterator

import httpx2

from ..config import ModelConfig
from .base import Acted, Event, Failed, Notice, Provider, Text, Thinking, Usage
from .protocol import (
    JSON_INSTRUCTIONS, TEXT_INSTRUCTIONS, ProtocolError, ThinkSplitter,
    action_from_json, action_from_text, action_from_tool, strip_thinking,
)

PROTOCOL_ORDER = ["tools", "json", "text"]
TOOLS_INSTRUCTIONS = "Act by calling exactly one tool per reply (usually game_command). Keep any text outside the tool call short."

# What the model is told about turns that have dropped out of the window. The header says what the
# block is *not*, because a model that mistakes the log for the state stops reading STATE.
DIGEST_HEADER = ("SUMMARY OF EARLIER TURNS (their raw text has dropped out of this conversation; "
                 "the STATE block in each observation is still complete and current):")
# Room reserved for the summary block when the window's token budget is worked out. The digest is
# capped by lines (state.DIGEST_LINES), so a fixed reserve is enough and keeps the window choice
# independent of what the digest happens to hold this turn.
DIGEST_RESERVE = 900


class ServerError(Exception):
    def __init__(self, message: str, status: int | None = None, fatal: bool = False, no_tools: bool = False,
                 no_think: bool = False, kind: str = "", short: str = ""):
        super().__init__(message)
        self.status, self.fatal, self.no_tools, self.no_think = status, fatal, no_tools, no_think
        self.kind, self.short = kind, short


@dataclass
class Reply:
    """One assembled model reply."""
    text: str = ""
    thinking: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)   # {"id", "name", "arguments"}
    usage: Usage = field(default_factory=Usage)
    finish: str | None = None


class ChatProvider(Provider):
    """Subclasses implement _stream_chat(messages, protocol) yielding ("thinking"|"text", str) pieces
    and finally ("reply", Reply)."""

    def __init__(self, cfg: ModelConfig, transport: httpx2.AsyncBaseTransport | None = None):
        super().__init__(cfg)
        headers = {"Authorization": f"Bearer {cfg.api_key}"} if cfg.api_key else {}
        self.http = httpx2.AsyncClient(timeout=httpx2.Timeout(cfg.timeout, connect=10.0),
                                       transport=transport, headers=headers)
        self.protocol = "tools" if cfg.protocol == "auto" else cfg.protocol
        self.stats.protocol = self.protocol
        self.units: list[list[dict[str, Any]]] = []   # one list of messages per step
        # The turn number each unit belongs to, and the digest the session keeps for turns that have
        # aged out: together they let the window boundary be found exactly, even after a retry.
        self.unit_turns: list[int] = []
        self.digest: list[tuple[int, str]] = []
        self.pending_call: dict[str, Any] | None = None
        self._consecutive_failures = 0
        self.think = cfg.think

    @property
    def reply_tokens(self) -> int:
        """Room left for the reply: never more than half the context window."""
        return min(self.cfg.max_output, max(512, self.cfg.context // 2))

    # ------------------------------------------------------------------ prompts & history
    def system_prompt(self) -> str:
        extra = {"tools": TOOLS_INSTRUCTIONS, "json": JSON_INSTRUCTIONS, "text": TEXT_INSTRUCTIONS}[self.protocol]
        return f"{self.system}\n\n# How to reply\n{extra}"

    def _estimate_tokens(self, msgs: list[dict]) -> int:
        return sum(len(json.dumps(m, ensure_ascii=False)) for m in msgs) // 3

    def build_messages(self) -> list[dict[str, Any]]:
        system = {"role": "system", "content": self.system_prompt()}
        units = self.units
        turns = self.unit_turns or list(range(len(units)))
        if self.cfg.memory == "window":
            budget = int(self.cfg.context * 0.75) - self._estimate_tokens([system]) - self.reply_tokens // 2
            if self.digest and self.cfg.extra.get("digest", True):
                budget -= DIGEST_RESERVE      # the summary block is not part of the window
            keep: list[list[dict]] = []
            used = 0
            start = len(units)
            max_units = int(self.cfg.extra.get("window_turns", 12))
            for i in reversed(range(len(units))):
                cost = self._estimate_tokens(units[i])
                if keep and (used + cost > budget or len(keep) >= max_units):
                    break
                keep.append(units[i])
                used += cost
                start = i
            units = units[start:]
            turns = turns[start:]
        msgs = [m for unit in units for m in unit]
        # A tool result whose call was trimmed away becomes a plain user message.
        if msgs and msgs[0]["role"] == "tool":
            msgs[0] = {"role": "user", "content": "Result of your previous action:\n" + msgs[0]["content"]}
        digest = self._digest_message(turns[0]) if turns else None
        self.sent_summary = digest["content"] if digest else ""
        self.raw_turns_sent = len(units)
        return [system, *([digest] if digest else []), *msgs]

    def _digest_message(self, before_turn: int) -> dict[str, Any] | None:
        """What the model still gets about turns older than the window: one line each, or a fold.

        Nothing is sent while every turn is still raw, so the summary cannot restate what the model
        can already read in full.
        """
        if self.cfg.memory != "window" or not self.cfg.extra.get("digest", True):
            return None
        lines = [text for turn, text in self.digest if turn < before_turn]
        if not lines:
            return None
        return {"role": "user", "content": DIGEST_HEADER + "\n" + "\n".join(lines)}

    def _downgrade(self, why: str) -> str | None:
        if self.cfg.protocol != "auto":
            return None
        i = PROTOCOL_ORDER.index(self.protocol)
        if i + 1 >= len(PROTOCOL_ORDER):
            return None
        self.protocol = PROTOCOL_ORDER[i + 1]
        self.stats.protocol = self.protocol
        self._flatten_history()
        msg = f"Switching to the '{self.protocol}' reply format ({why})."
        self.stats.notices.append(msg)
        return msg

    def _flatten_history(self) -> None:
        """Rewrite tool-call history as plain messages so it reads naturally in json/text formats."""
        for unit in self.units:
            for i, m in enumerate(unit):
                if m["role"] == "tool":
                    unit[i] = {"role": "user", "content": m["content"]}
                elif m["role"] == "assistant" and m.get("tool_calls"):
                    calls = "; ".join(f"{c['function']['name']}({_args_text(c['function']['arguments'])})"
                                      for c in m["tool_calls"])
                    unit[i] = {"role": "assistant", "content": (m.get("content") or "") + f"\n[action: {calls}]"}
        if self.pending_call:
            self.pending_call = None

    # ------------------------------------------------------------------ hooks for subclasses
    @abstractmethod
    def _stream_chat(self, messages: list[dict], protocol: str) -> AsyncIterator[tuple[str, Any]]: ...

    @abstractmethod
    def _assistant_message(self, reply: Reply) -> dict[str, Any]: ...

    @abstractmethod
    def _tool_result_message(self, call: dict[str, Any], content: str) -> dict[str, Any]: ...

    # ------------------------------------------------------------------ step
    async def step(self, observation: str, system_note: str | None = None,
                   digest: list[tuple[int, str]] | None = None,
                   turn: int | None = None) -> AsyncIterator[Event]:
        if digest is not None:
            self.digest = digest
        if system_note:
            observation = f"[Operator note] {system_note}\n\n{observation}"
        if self.pending_call and self.protocol == "tools":
            unit = [self._tool_result_message(self.pending_call, observation)]
        else:
            unit = [{"role": "user", "content": observation}]
        self.pending_call = None
        self.units.append(unit)
        self.unit_turns.append(turn if turn is not None else len(self.unit_turns))

        for attempt in range(4):
            started = time.monotonic()
            reply: Reply | None = None
            splitter = ThinkSplitter()
            try:
                async for kind, payload in self._stream_chat(self.build_messages(), self.protocol):
                    if kind == "thinking" and payload:
                        yield Thinking(payload)
                    elif kind == "text" and payload:
                        for k, piece in splitter.feed(payload):
                            yield Thinking(piece) if k == "thinking" else Text(piece)
                    elif kind == "reply":
                        reply = payload
                for k, piece in splitter.flush():
                    yield Thinking(piece) if k == "thinking" else Text(piece)
            except ServerError as e:
                if e.no_think and self.think:
                    self.think = None
                    yield Notice("This model does not support thinking mode; continuing without it.")
                    continue
                if e.no_tools and self.protocol == "tools":
                    msg = self._downgrade("the server says this model has no tool support")
                    if msg:
                        yield Notice(msg)
                        continue
                if self.units and self.units[-1] is unit:
                    # Never answered, so it is not history: a retried turn must not send it twice.
                    self.units.pop()
                    self.unit_turns.pop()
                yield Failed(str(e), fatal=e.fatal, kind=e.kind, short=e.short)
                return
            except httpx2.ConnectError as e:
                yield Failed(f"Could not connect to {self.cfg.server} at {self.cfg.base_url}: {e}", fatal=True)
                return
            except httpx2.TimeoutException:
                yield Failed(f"{self.cfg.server} timed out after {self.cfg.timeout:.0f}s.")
                return
            except httpx2.HTTPError as e:
                yield Failed(f"HTTP error talking to {self.cfg.server}: {e}")
                return

            assert reply is not None, "stream ended without a reply"
            # Reasoning was streamed to the watcher; it is never re-sent. A model that writes
            # <think>…</think> inside its text would otherwise carry its whole reasoning into every
            # later request, and it is the largest, least useful thing in the conversation.
            reply.text = strip_thinking(reply.text)
            reply.usage.seconds = reply.usage.seconds or (time.monotonic() - started)
            reply.usage.cost = self.cfg.cost(reply.usage.tokens_in, reply.usage.tokens_out)
            self.stats.add(reply.usage)
            self.stats.calls += 1
            yield reply.usage

            try:
                action, call = self._parse(reply)
            except ProtocolError as e:
                self.stats.protocol_failures += 1
                self._consecutive_failures += 1
                unit.append(self._assistant_message(reply))
                fix = {"tools": "Call one of the tools.", "json": "Reply with only the JSON object.",
                       "text": "End your reply with a line COMMAND: <what to type>."}[self.protocol]
                if reply.tool_calls and self.protocol == "tools":
                    unit.append(self._tool_result_message(reply.tool_calls[0], f"Error: {e}. {fix}"))
                else:
                    unit.append({"role": "user", "content": f"I could not read your reply ({e}). {fix}"})
                yield Notice(f"Could not read the model's move ({e}).")
                if self._consecutive_failures >= 2:
                    msg = self._downgrade(f"{self._consecutive_failures} unreadable replies")
                    if msg:
                        self._consecutive_failures = 0
                        yield Notice(msg)
                continue

            self._consecutive_failures = 0
            unit.append(self._assistant_message(reply))
            self.pending_call = call
            yield Acted(action)
            return
        yield Failed("The model did not produce a usable move after 4 attempts.")

    def _parse(self, reply: Reply):
        if self.protocol == "tools":
            if not reply.tool_calls:
                # Some models write the JSON call as text; accept it.
                try:
                    action, _ = action_from_json(reply.text)
                    return action, None
                except ProtocolError:
                    raise ProtocolError("no tool call in the reply") from None
            call = reply.tool_calls[0]
            return action_from_tool(call["name"], call["arguments"], call["id"]), call
        if self.protocol == "json":
            action, _thought = action_from_json(reply.text)
            return action, None
        action, _thought = action_from_text(reply.text)
        return action, None

    async def aclose(self) -> None:
        await self.http.aclose()


def _args_text(args: Any) -> str:
    if isinstance(args, str):
        return args
    return json.dumps(args, ensure_ascii=False)


def new_call_id() -> str:
    return "call_" + uuid.uuid4().hex[:12]
