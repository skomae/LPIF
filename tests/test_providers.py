import json

import anthropic
import httpx2
import pytest

from ifagent.config import resolve_model
from ifagent.providers import Acted, Failed, Notice, Thinking, Text, Usage
from ifagent.providers.claude import ClaudeProvider
from ifagent.providers.ollama import OllamaProvider
from ifagent.providers.openai_compat import OpenAICompatProvider
from ifagent.providers.protocol import ThinkSplitter, action_from_json, action_from_text


async def collect(provider, obs="GAME OUTPUT: hi", note=None, **kw):
    return [ev async for ev in provider.step(obs, note, **kw)]


def acted(events):
    return [e.action for e in events if isinstance(e, Acted)]


# ----------------------------------------------------------------- protocol parsing

def test_text_protocol_parsing():
    a, thought = action_from_text("THOUGHT: the mailbox may hold something\nNOTES: - mailbox\n- shed north\nINTENT: look inside\nCOMMAND: open mailbox\n")
    assert a.command == "open mailbox" and a.notes == "- mailbox\n- shed north" and "mailbox" in thought
    a, _ = action_from_text("**Thought:** go\n**Command:** `north`")
    assert a.command == "north"
    a, _ = action_from_text("THOUGHT: risky\nSAVE: before-well")
    assert a.kind == "save" and a.slot == "before-well"


def test_json_protocol_parsing():
    a, t = action_from_json('<think>hmm</think>```json\n{"thought":"x","action":"command","command":"take lamp","intent":"light"}\n```')
    assert a.command == "take lamp" and t == "x"
    a, _ = action_from_json('{"thought":"x","action":"restore","command":"","slot":"s1","intent":"retry"}')
    assert a.kind == "restore" and a.slot == "s1"


def test_think_splitter_across_chunks():
    s = ThinkSplitter()
    out = []
    for chunk in ["<thi", "nk>abc</th", "ink>COMMAND: n"]:
        out += s.feed(chunk)
    out += s.flush()
    thinking = "".join(t for k, t in out if k == "thinking")
    text = "".join(t for k, t in out if k == "text")
    assert thinking == "abc" and text == "COMMAND: n"


# ----------------------------------------------------------------- Ollama

def ollama_lines(*chunks):
    return "\n".join(json.dumps(c) for c in chunks) + "\n"


async def test_ollama_tool_call_and_thinking():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        return httpx2.Response(200, text=ollama_lines(
            {"message": {"role": "assistant", "content": "", "thinking": "The mailbox looks promising."}, "done": False},
            {"message": {"role": "assistant", "content": "", "tool_calls": [
                {"function": {"name": "game_command", "arguments": {"command": "open mailbox", "intent": "look inside", "notes": "mailbox here"}}}]}, "done": False},
            {"message": {"role": "assistant", "content": ""}, "done": True, "prompt_eval_count": 120, "eval_count": 30, "eval_duration": 1_500_000_000},
        ))

    cfg = resolve_model("ollama:qwen3:14b", think=True)
    p = OllamaProvider(cfg, transport=httpx2.MockTransport(handler))
    p.start("SYSTEM PROMPT")
    events = await collect(p)
    [a] = acted(events)
    assert a.command == "open mailbox" and a.notes == "mailbox here"
    assert any(isinstance(e, Thinking) and "mailbox" in e.text for e in events)
    body = seen[0]
    assert body["think"] is True and body["options"]["num_ctx"] == cfg.context
    assert body["tools"][0]["function"]["name"] == "game_command"
    assert p.stats.tokens_out == 30 and p.stats.tokens_per_second == 20.0
    # second step: the observation goes back as a tool message
    await collect(p, "GAME OUTPUT: You open the mailbox.")
    msgs = seen[1]["messages"]
    assert msgs[-1]["role"] == "tool" and "You open the mailbox" in msgs[-1]["content"]
    assert msgs[-2]["role"] == "assistant" and msgs[-2]["tool_calls"]


async def test_ollama_downgrades_when_model_has_no_tools():
    calls = []

    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        if "tools" in body:
            return httpx2.Response(400, json={"error": "registry.ollama.ai/library/tiny-model does not support tools"})
        assert "format" in body   # json protocol next
        return httpx2.Response(200, text=ollama_lines(
            {"message": {"content": '{"thought":"go north","action":"command","command":"n","intent":"explore"}'}, "done": False},
            {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}))

    p = OllamaProvider(resolve_model("ollama:tiny-model"), transport=httpx2.MockTransport(handler))
    p.start("SYS")
    events = await collect(p)
    assert acted(events)[0].command == "n"
    assert p.protocol == "json"
    assert any(isinstance(e, Notice) and "json" in e.text for e in events)


async def test_ollama_model_missing_is_fatal():
    p = OllamaProvider(resolve_model("ollama:nope"), transport=httpx2.MockTransport(
        lambda r: httpx2.Response(404, json={"error": "model 'nope' not found"})))
    p.start("SYS")
    [f] = [e for e in await collect(p) if isinstance(e, Failed)]
    assert f.fatal and "not found" in f.reason


# ----------------------------------------------------------------- OpenAI-compatible

def sse(*chunks):
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


async def test_openai_streamed_tool_call_with_reasoning():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=sse(
            {"choices": [{"delta": {"reasoning_content": "Shed is north."}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "c1", "function": {"name": "game_command", "arguments": '{"comm'}}]}}]},
            {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'and": "n", "intent": "go"}'}}]}, "finish_reason": "tool_calls"}]},
            {"choices": [], "usage": {"prompt_tokens": 50, "completion_tokens": 12}},
        ))

    p = OpenAICompatProvider(resolve_model("lmstudio:qwen/qwen3-8b"), transport=httpx2.MockTransport(handler))
    p.start("SYS")
    events = await collect(p)
    assert acted(events)[0].command == "n"
    assert any(isinstance(e, Thinking) and "Shed" in e.text for e in events)
    assert seen[0]["stream_options"] == {"include_usage": True}
    await collect(p, "GAME OUTPUT: Tool Shed")
    last = seen[1]["messages"]
    assert last[-1] == {"role": "tool", "tool_call_id": "c1", "content": "GAME OUTPUT: Tool Shed"}


async def test_openai_text_protocol_with_think_tags():
    def handler(request):
        body = json.loads(request.content)
        assert "tools" not in body and "COMMAND:" in body["messages"][0]["content"]
        return httpx2.Response(200, text=sse(
            {"choices": [{"delta": {"content": "<think>I should look</think>THOUGHT: check\nCOMMAND: look"}}]}))

    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text"), transport=httpx2.MockTransport(handler))
    p.start("SYS")
    events = await collect(p)
    assert acted(events)[0].command == "look"
    assert "".join(e.text for e in events if isinstance(e, Thinking)) == "I should look"
    assert "COMMAND: look" in "".join(e.text for e in events if isinstance(e, Text))


async def test_window_memory_drops_old_turns():
    def handler(request):
        return httpx2.Response(200, text=sse({"choices": [{"delta": {"content": "COMMAND: wait"}}]}))

    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text", context=4000),
                             transport=httpx2.MockTransport(handler))
    p.cfg.extra["window_turns"] = 3
    p.start("SYS")
    for i in range(6):
        await collect(p, f"GAME OUTPUT: turn {i}")
    msgs = p.build_messages()
    users = [m["content"] for m in msgs if m["role"] == "user"]
    assert users[0].endswith("turn 3") and users[-1].endswith("turn 5") and len(users) == 3


# ----------------------------------------------------------------- server-resource errors

GUARD = ("oMLX prefill memory guard rejected this prompt: Prefill would require ~85.36 GB peak "
         "(current 85.22 GB + KV+SDPA 145.54 MB) but the prefill limit is 84.38 GB "
         "(dynamic ceiling 91.71 GB - safety margin 7.34 GB). Close other apps to free RAM.")


def test_a_memory_guard_400_is_a_server_resource_error():
    from ifagent.providers.errors import classify_error, short_reason

    assert classify_error(400, GUARD) == "server_resource"
    assert short_reason("omlx", 400, GUARD) == "omlx 400 memory guard (server RAM pressure)"


def test_rate_limits_and_transient_five_hundreds_are_resource_errors():
    from ifagent.providers.errors import classify_error, short_reason

    assert classify_error(429, "Too Many Requests") == "server_resource"
    assert short_reason("omlx", 429, "Too Many Requests") == "omlx 429 rate limited"
    for status in (500, 502, 503, 504):
        assert classify_error(status, "") == "server_resource", status
    assert short_reason("omlx", 503, "Service Unavailable") == "omlx 503 unavailable"
    assert short_reason("omlx", 504, "") == "omlx 504 gateway timeout"


def test_context_and_memory_words_in_a_400_are_resource_errors():
    from ifagent.providers.errors import classify_error, short_reason

    assert classify_error(400, "prompt is too long: context length is 16384") == "server_resource"
    assert classify_error(400, "please reduce context and retry") == "server_resource"
    assert classify_error(400, "out of memory while loading weights") == "server_resource"
    assert short_reason("omlx", 400, "please reduce context") == "omlx 400 context too long for the server"
    # "room" is not OOM: a game or a server may well say there is no room for something.
    assert classify_error(400, "no room left in the batch") == "protocol"


def test_a_plain_400_is_the_prompts_fault_not_the_servers():
    from ifagent.providers.errors import classify_error, short_reason

    assert classify_error(400, "invalid request: messages must not be empty") == "protocol"
    assert classify_error(422, "bad tool schema") == "protocol"
    # The protocol downgrade has to win: this is about the request, not the server's memory.
    assert classify_error(400, "this model does not support tools", no_tools=True) == "protocol"
    assert classify_error(500, "model has no tool support", no_tools=True) == "protocol"
    assert short_reason("omlx", 400, "invalid request") == "omlx 400 bad request"


def test_an_auth_failure_is_classified_and_stays_fatal():
    from ifagent.providers.errors import classify_error

    assert classify_error(401, "invalid api key") == "auth"
    assert classify_error(403, "forbidden") == "auth"
    assert classify_error(404, "model 'nope' not found") == "auth"


async def test_a_memory_guard_rejection_arrives_as_a_short_retryable_failure():
    def handler(request):
        return httpx2.Response(400, json={"error": {"message": GUARD}})

    p = OpenAICompatProvider(resolve_model("omlx:Qwen4-35B-A3B-oQ4e-mtp"),
                             transport=httpx2.MockTransport(handler))
    p.start("SYS")
    [f] = [e for e in await collect(p) if isinstance(e, Failed)]
    assert f.kind == "server_resource" and not f.fatal
    assert "Prefill would require" in f.reason, "the transcript keeps the server's own words"
    assert f.short == "omlx 400 memory guard (server RAM pressure)"
    assert len(p.units) == 0, "a prompt the server refused was never answered: a retry must not send it twice"


async def test_an_auth_error_stays_fatal_and_keeps_its_kind():
    def handler(request):
        return httpx2.Response(401, json={"error": {"message": "invalid api key sk-…"}})

    p = OpenAICompatProvider(resolve_model("omlx:any"), transport=httpx2.MockTransport(handler))
    p.start("SYS")
    [f] = [e for e in await collect(p) if isinstance(e, Failed)]
    assert f.fatal and f.kind == "auth" and "401" in f.reason


async def test_a_tool_unsupported_400_still_downgrades_the_protocol():
    seen = []

    def handler(request):
        body = json.loads(request.content)
        seen.append(body)
        if "tools" in body:
            return httpx2.Response(400, json={"error": {"message": "this model does not support tools"}})
        return httpx2.Response(200, text=sse({"choices": [{"delta": {"content": json.dumps(
            {"thought": "x", "action": "command", "command": "n", "intent": "go"})}}]}))

    p = OpenAICompatProvider(resolve_model("lmstudio:qwen/qwen3-8b"), transport=httpx2.MockTransport(handler))
    p.start("SYS")
    events = await collect(p)
    assert acted(events)[0].command == "n" and p.protocol == "json"
    assert not [e for e in events if isinstance(e, Failed)], "a downgrade is not a failure"
    assert any(isinstance(e, Notice) for e in events)


# ----------------------------------------------------------------- Claude (mocked SSE)

def anthropic_sse(events):
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events)


CLAUDE_STREAM = [
    {"type": "message_start", "message": {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-sonnet-5-5",
                                          "content": [], "stop_reason": None, "stop_sequence": None,
                                          "usage": {"input_tokens": 900, "output_tokens": 1, "cache_read_input_tokens": 800,
                                                    "cache_creation_input_tokens": 0}}},
    {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": "", "signature": ""}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "The leaflet may hint at the key."}},
    {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}},
    {"type": "content_block_stop", "index": 0},
    {"type": "content_block_start", "index": 1, "content_block": {"type": "tool_use", "id": "toolu_1", "name": "game_command", "input": {}}},
    {"type": "content_block_delta", "index": 1, "delta": {"type": "input_json_delta", "partial_json": '{"command": "read leaflet", "intent": "find hints", "subgoal": "find the key"}'}},
    {"type": "content_block_stop", "index": 1},
    {"type": "message_delta", "delta": {"stop_reason": "tool_use", "stop_sequence": None}, "usage": {"output_tokens": 60}},
    {"type": "message_stop"},
]


async def test_claude_stream_tool_use_and_request_shape():
    seen = []

    def handler(request):
        seen.append((dict(request.headers), json.loads(request.content)))
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, text=anthropic_sse(CLAUDE_STREAM))

    client = anthropic.AsyncAnthropic(api_key="test", http_client=anthropic.DefaultAsyncHttpxClient(
        transport=httpx2.MockTransport(handler)), max_retries=0)
    p = ClaudeProvider(resolve_model("sonnet"), client=client)
    p.start("SYSTEM")
    events = await collect(p, "GAME OUTPUT: Garden", note="New goal: find the idol")
    [a] = acted(events)
    assert a.command == "read leaflet" and a.subgoal == "find the key"
    assert any(isinstance(e, Thinking) and "leaflet" in e.text for e in events)
    usage = [e for e in events if isinstance(e, Usage)][0]
    assert usage.cache_read == 800 and usage.cost > 0
    headers, body = seen[0]
    assert body["model"] == "claude-sonnet-5-5"
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert body["output_config"] == {"effort": "medium"}
    assert body["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}
    assert body["fallbacks"] == "default"
    assert "compact-2026-01-12" in headers["anthropic-beta"] and "server-side-fallback-2026-07-01" in headers["anthropic-beta"]
    assert body["messages"][-1] == {"role": "system", "content": "New goal: find the idol"}
    # next step: tool_result for toolu_1, thinking block passed back unchanged
    await collect(p, "GAME OUTPUT: The key is in the shed.")
    _, body2 = seen[1]
    assert body2["messages"][2]["content"][0]["type"] == "thinking"
    assert body2["messages"][3]["content"][0] == {"type": "tool_result", "tool_use_id": "toolu_1",
                                                  "content": "GAME OUTPUT: The key is in the shed."}


async def test_claude_refusal_is_reported():
    stream = [CLAUDE_STREAM[0], {"type": "message_delta", "delta": {"stop_reason": "refusal", "stop_sequence": None},
                                 "usage": {"output_tokens": 0}}, {"type": "message_stop"}]
    client = anthropic.AsyncAnthropic(api_key="test", max_retries=0, http_client=anthropic.DefaultAsyncHttpxClient(
        transport=httpx2.MockTransport(lambda r: httpx2.Response(200, headers={"content-type": "text/event-stream"},
                                                                 text=anthropic_sse(stream)))))
    p = ClaudeProvider(resolve_model("sonnet"), client=client)
    p.start("SYS")
    [f] = [e for e in await collect(p) if isinstance(e, Failed)]
    assert "declined" in f.reason and not f.fatal


def test_a_notebook_survives_all_three_protocols():
    from ifagent.providers.protocol import action_from_tool

    tool = action_from_tool("game_command", {"command": "n", "intent": "go",
                                             "notebook": ["key is in the shed", "well kills you"]})
    assert tool.notebook == ["key is in the shed", "well kills you"]

    js, _ = action_from_json(json.dumps({"thought": "hm", "action": "command", "command": "n",
                                         "intent": "go", "notebook": ["a", "b"]}))
    assert js.notebook == ["a", "b"]

    txt, _ = action_from_text("THOUGHT: hm\nNOTEBOOK: key is in the shed | well kills you\n"
                              "INTENT: go\nCOMMAND: n")
    assert txt.notebook == ["key is in the shed", "well kills you"]


def test_a_notebook_sent_as_a_string_still_parses():
    from ifagent.providers.protocol import action_from_tool

    a = action_from_tool("game_command", {"command": "n", "intent": "go",
                                          "notebook": "one | two\nthree"})
    assert a.notebook == ["one", "two", "three"]


def test_no_notebook_means_leave_it_alone():
    from ifagent.providers.protocol import action_from_tool

    a = action_from_tool("game_command", {"command": "n", "intent": "go"})
    assert a.notebook is None, "None must mean 'unchanged', not 'wipe it'"


def test_add_drop_and_replace_all_parse():
    from ifagent.providers.protocol import action_from_tool

    a = action_from_tool("game_command", {"command": "n", "intent": "go",
                                          "notebook": ["one"], "notebookAdd": ["two"],
                                          "notebookDrop": ["3", "well"]})
    assert a.notebook == ["one"] and a.notebook_add == ["two"] and a.notebook_drop == [3, "well"]

    txt, _ = action_from_text("THOUGHT: t\nNOTEBOOK-ADD: one | two\nNOTEBOOK-DROP: 4 | well\n"
                              "INTENT: i\nCOMMAND: n")
    assert txt.notebook_add == ["one", "two"] and txt.notebook_drop == [4, "well"]


# ----------------------------------------------------------------- the window and its summary
def wait_handler(request):
    return httpx2.Response(200, text=sse({"choices": [{"delta": {"content": "COMMAND: wait"}}]}))


async def played(provider, turns: int) -> list[dict]:
    """Play `turns` observations, offering the digest exactly as the session does (this turn's own
    line does not exist yet), then return the messages the next request would carry."""
    digest: list[tuple[int, str]] = []
    for turn in range(1, turns + 1):
        await collect(provider, f"GAME OUTPUT: turn {turn}", digest=list(digest), turn=turn)
        digest.append((turn, f"  T{turn} walk → Room{turn}"))
    return provider.build_messages()


async def test_turns_that_age_out_are_replaced_by_a_summary_the_model_still_sees():
    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text", context=4000),
                             transport=httpx2.MockTransport(wait_handler))
    p.cfg.extra["window_turns"] = 3
    p.start("SYS")
    msgs = await played(p, 6)

    assert msgs[1]["role"] == "user" and msgs[1]["content"].startswith("SUMMARY OF EARLIER TURNS")
    summary = msgs[1]["content"]
    assert "T1 " in summary and "T3 " in summary
    assert "T4 " not in summary, "a turn still in the window must not be summarised as well"
    raw = [m["content"] for m in msgs if m["role"] == "user" and "GAME OUTPUT" in m["content"]]
    assert len(raw) == 3 and raw[-1].endswith("turn 6")


async def test_nothing_is_summarised_while_every_turn_is_still_raw():
    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text", context=4000),
                             transport=httpx2.MockTransport(wait_handler))
    p.cfg.extra["window_turns"] = 6
    p.start("SYS")
    msgs = await played(p, 3)
    assert not any("SUMMARY OF EARLIER TURNS" in (m.get("content") or "") for m in msgs)


async def test_the_summary_stays_small_even_after_sixty_long_turns():
    """The bound that matters is the one the digest is kept under, so this goes through GameState."""
    from ifagent.state import GameState

    state = GameState()
    for i in range(1, 61):
        state.note_turn(i, "take a " + "x" * 80, f"Room{i}", {"new_room": True})
    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text", context=4000),
                             transport=httpx2.MockTransport(wait_handler))
    p.cfg.extra["window_turns"] = 2
    p.start("SYS")
    await collect(p, "GAME OUTPUT: now", digest=state.digest_lines(), turn=61)
    summary = p.build_messages()[1]["content"]
    assert p._estimate_tokens([{"role": "user", "content": summary}]) < 900, summary
    assert "detail dropped" in summary, "the old turns are kept as a fold, not simply forgotten"


async def test_the_summary_can_be_switched_off():
    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text", context=4000),
                             transport=httpx2.MockTransport(wait_handler))
    p.cfg.extra.update({"window_turns": 2, "digest": False})
    p.start("SYS")
    msgs = await played(p, 4)
    assert not any("SUMMARY OF EARLIER TURNS" in (m.get("content") or "") for m in msgs)


# ----------------------------------------------------------------- reasoning never becomes history
def test_think_blocks_are_stripped_from_reply_text():
    from ifagent.providers.protocol import strip_thinking

    assert strip_thinking("<think>secret</think>COMMAND: n") == "COMMAND: n"
    assert strip_thinking("<THINKING>a\nb</THINKING>\nCOMMAND: n") == "COMMAND: n"
    assert strip_thinking("COMMAND: n") == "COMMAND: n"
    assert strip_thinking("<think>unclosed and cut off") == ""


async def test_reasoning_is_shown_to_the_watcher_but_never_sent_back():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(200, text=sse({"choices": [{"delta": {"content":
            "<think>The shed is north; the key is under the mat, and this reasoning would be the "
            "largest thing in the history.</think>COMMAND: n"}}]}))

    p = OpenAICompatProvider(resolve_model("llamacpp:any", protocol="text"),
                             transport=httpx2.MockTransport(handler))
    p.start("SYS")
    events = await collect(p, "GAME OUTPUT: Garden")
    assert any(isinstance(e, Thinking) and "under the mat" in e.text for e in events)
    await collect(p, "GAME OUTPUT: Tool Shed")
    history = " ".join(m.get("content") or "" for m in seen[1]["messages"])
    assert "under the mat" not in history, "reasoning is not paid for twice"
    assistant = [m for m in seen[1]["messages"] if m["role"] == "assistant"]
    assert assistant[-1]["content"] == "COMMAND: n"


async def test_ollama_thinking_is_never_part_of_the_assistant_message():
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        return httpx2.Response(200, text=ollama_lines(
            {"message": {"content": "", "thinking": "SECRET: the lamp is the light source"}, "done": False},
            {"message": {"content": "", "tool_calls": [{"function": {
                "name": "game_command", "arguments": {"command": "n", "intent": "go"}}}]}, "done": False},
            {"message": {"content": ""}, "done": True, "prompt_eval_count": 10, "eval_count": 5}))

    p = OllamaProvider(resolve_model("ollama:qwen3:14b", think=True), transport=httpx2.MockTransport(handler))
    p.start("SYS")
    await collect(p, "GAME OUTPUT: Garden")
    await collect(p, "GAME OUTPUT: Tool Shed")
    history = " ".join(m.get("content") or "" for m in seen[1]["messages"])
    assert "SECRET" not in history
    assert all("thinking" not in m for m in seen[1]["messages"]), "no reasoning channel in the history"
