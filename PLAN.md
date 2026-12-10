# IF Agent: a terminal app where an AI plays interactive fiction

Status: **phases 1–5 built** (see README.md). Decisions so far:
- Python + Textual, in its own repo at the top level (LPIF).
- Default model: Claude Sonnet 5.5 (`sonnet` preset). Local models through Ollama and OpenAI-compatible servers.
- Saves are *earned*: saving costs a token, earned by scoring or exploring; restoring is free.
- Glulx is supported through RemGlk (tested against a stand-in interpreter only so far).

## 1. What we're building

A terminal app (TUI) where a Claude agent plays a classic text adventure
(Zork, Colossal Cave Adventure, Inform games and so on) while you watch and can step in.

- **Watch the AI think.** Its reasoning summary and a short "why I'm doing this"
  note stream live next to the game.
- **Goals.** The agent starts with a goal: "finish the game", "get the max score",
  or something you write, like "get the lamp and map the cellar". You can change it at any time.
- **You can step in.** Pause, step one move at a time, give the agent advice
  ("try going up the chimney"), or take over and type commands yourself.
- **Shared game state.** One structured snapshot (room, inventory, score, moves,
  visited-room map, objects, the agent's notes) is shown to you and is also
  sent to the agent every turn. You and the agent always see the same thing.
- **Many game formats** through one interpreter interface: Z-machine first, then Glulx,
  with room for TADS and Hugo.
- **Any model.** Claude, or local models through Ollama, LM Studio, llama.cpp, vLLM and
  other OpenAI-compatible servers.
- **Benchmark mode.** Run several models on the same games with the same move budget
  and compare scores, so new models can be tested as they come out.

## 2. Architecture

```
┌──────────────────────── Textual TUI ─────────────────────────┐
│ Game transcript │ AI thinking / rationale │ State panel       │
│                 │                         │ (room, inv, score,│
│                 │                         │  map, notes, goal)│
│ [input: command / instruction / :slash-commands]              │
└───────────────▲──────────────────────────────▲────────────────┘
                │ events (asyncio queue)       │
        ┌───────┴────────┐            ┌────────┴────────┐
        │  Orchestrator  │◄──────────►│   Agent loop     │
        │ (turn loop,    │  actions   │  ModelProvider:  │
        │  modes, saves, │            │  claude | ollama │
        │  bench runner) │            │  | openai-compat │
        └───────┬────────┘            └─────────────────┘
                │ GameBackend interface
   ┌────────────┼──────────────┬─────────────────┐
 Jericho     RemGlk JSON     dumb-terminal
 (Z-machine, (glulxe/git,    subprocess fallback
 rich state)  bocfel, …)     (dfrotz, anything)
```

### 2.1 Interpreter layer (`backends/`)

A common interface:

```python
class GameBackend(Protocol):
    def start(self, story_path: str) -> str                 # opening text
    def send(self, command: str) -> TurnResult              # output text + raw status line
    def snapshot(self) -> GameState                         # structured state
    def save(self, slot: str) -> None; def restore(self, slot: str) -> None
    capabilities: set[str]  # {"object_tree", "valid_actions", "score", "save", ...}
```

| Backend | Formats | How | State richness |
|---|---|---|---|
| **Jericho** (Python lib, Linux) | Z-machine `.z3/.z5/.z8` (Zork, Advent, Curses, most Infocom & Inform 6 games) | in-process | Best: location object, inventory, score, moves, world object tree, valid-action list, cheap save/restore |
| **RemGlk** | Glulx `.ulx/.gblorb` (Inform 7) through `glulxe`/`git`; Z-machine through `bocfel` | subprocess, JSON over stdin/stdout | Good: separate status-line window (room / score / moves), clean text |
| **Dumb terminal** | Anything with a dumb-terminal build (`dfrotz`, TADS `frob`, `hugo`, …) | subprocess + prompt detection | Basic: text, plus status line parsed by heuristics |

The app picks a backend from the file extension and what is installed.
Everything above this layer sees only `TurnResult` and `GameState`.

### 2.2 Game state (`state.py`)

```
GameState: room, room_description, inventory[], score, max_score, moves,
           visited_rooms + exits graph (auto-map), last_output,
           objects_in_room[] (if backend supports), valid_actions[] (if supported),
           agent_notes, current_goal, turn_number
```

- Backend facts (room, score, inventory) come from the interpreter when it can tell us.
  Otherwise they're parsed from the status line or by sending the `inventory` and `look`
  commands. That costs game moves, so it is off by default.
- The **auto-map** is a graph we build from (room before, command, room after).
- The **agent's notes** are a scratchpad the agent edits (puzzles, locked doors, ideas).
- The same snapshot is drawn in the state panel and sent, as compact text,
  in each tool result to the agent.

### 2.3 Agent and model providers (`agent.py`, `providers/`)

The agent loop is the same for every model. Only the provider changes.
One loop, one prompt, one set of tools: that keeps a benchmark fair.

```python
class ModelProvider(Protocol):
    async def step(self, ctx: AgentContext) -> AsyncIterator[AgentEvent]
        # yields ThinkingDelta / TextDelta / Action(tool, args) / Usage / Error
    capabilities: set[str]   # {"native_tools", "reasoning_stream", "prompt_cache", "compaction", ...}
    context_window: int
```

| Provider | Covers | Talks to |
|---|---|---|
| `claude` | Claude models | Anthropic Python SDK (Messages API) |
| `ollama` | Ollama | Ollama's native `/api/chat` (has `think`, `format` JSON schema, `num_ctx`) |
| `openai-compat` | LM Studio, llama.cpp `llama-server`, vLLM, SGLang, LocalAI, Jan, OpenRouter and other hosted APIs | OpenAI-style `/v1/chat/completions` at any `base_url` |

Models are chosen with one string, e.g. `--model claude:claude-opus-5-5`,
`--model ollama:qwen3:14b`, `--model lmstudio:gemma-3-27b`. Names like `lmstudio` are presets
in `models.toml` (provider, `base_url`, context size, protocol, price per token or 0).
A new model that comes out is one line in that file.

**Action protocol.** The agent always does the same five things: `game_command(command, rationale)`,
`update_notes`, `set_subgoal`, `save_game`, `restore_game`. Models can send them in three ways:

1. `tools`: native tool calling (Claude, and local models that do it well)
2. `json`: the model must answer with one JSON object, forced by a JSON schema (Ollama `format`, `response_format` on OpenAI-compatible servers)
3. `text`: plain lines like `THINK: …` / `COMMAND: open mailbox`, parsed leniently (works with any model, even tiny ones)

The default is `auto`: try `tools`, and switch down a level if the model keeps getting it wrong.
Every parse failure is counted, because "can it follow the protocol" is itself a benchmark result.

**Showing thinking.** Every provider's reasoning is turned into the same thinking events for the pane:
- Claude: adaptive thinking with `display: "summarized"`
- Ollama: the `thinking` field (`think: true`)
- OpenAI-compatible servers: the `reasoning_content` field, or `<think>…</think>` tags in the text, split out
- Models with no reasoning: the `rationale` they write for each command

**Context (memory).** Local models often have 8–32K context, so memory doesn't depend on the provider:
every turn the agent gets the goal, the notes, the map and the state snapshot, plus the last *N* turns
of game text (*N* fits the model's context window). Older turns fall out of the window.
For Claude we can instead keep the full conversation and use prompt caching
plus server-side compaction (`compact-2026-01-12`), which is cheaper and keeps more detail.
Both are options of `--memory window|full`.

**Claude settings:** default model `claude-opus-5-5`; `thinking: {type: "adaptive", display: "summarized"}`;
`output_config.effort` can be changed (default `medium`); streaming; server-side refusal `fallbacks` on
(so a false-positive refusal on game violence doesn't stop a run); `tool_choice: auto` plus `strict: true`
tools. User guidance goes in as a message between turns; a goal change goes in as a mid-conversation
`system` message, which keeps the prompt cache.

**Local settings:** `temperature` and `seed` set for repeatable runs; `num_ctx` set from `models.toml`
(Ollama's default context is small); timeouts long enough for slow hardware; we show tokens/second instead of cost.

**Guards (all providers):** maximum moves per run, a token/cost budget shown live in the status bar,
loop detection (same command more than 3 times with no state change leads to a gentle nudge).

### 2.4 Benchmark (`bench.py`)

For testing new models as they come out:

```
ifagent bench --models ollama:qwen3:14b,lmstudio:gemma-3-27b,claude:claude-opus-5-5 \
              --games games/advent.z5,games/zork1.z5 --moves 250 --runs 3
```

- Runs headless, same prompt, same tools, same move budget, same game seed for every model.
- Per run it records: score / max score, rooms found, distinct items picked up, moves used,
  invalid or unrecognized commands, protocol failures, deaths, tokens in/out, wall time,
  tokens/second, cost.
- Writes `bench/<date>/results.jsonl` and a summary table (best, mean and spread per model per game),
  and keeps each run's full transcript so you can watch exactly where a model got stuck.
- `ifagent bench --compare` puts runs side by side: a simple leaderboard in the terminal.

### 2.5 Orchestrator (`session.py`)

Modes, switched with keys or `:` commands:

| Mode | Behavior |
|---|---|
| `auto` | Agent plays continuously (optional delay between moves) |
| `step` | Agent proposes a move; you press Enter to run it, `e` to edit it, `n` to reject it with a note |
| `manual` | You type game commands; the agent watches and can comment or suggest |
| `pause` | Nothing runs |

Input box: plain text in manual mode is a game command. Otherwise it is an instruction
to the agent. `:goal …`, `:save`, `:restore`, `:mode step`, `:notes`, `:map`, `:quit`.

Everything is logged to `runs/<timestamp>/transcript.jsonl` (game I/O, thinking,
tool calls, token usage) so runs can be replayed and compared.

### 2.6 TUI (`tui.py`): Textual

- Left: game transcript (styled like a classic terminal)
- Middle: thinking and rationale stream, tool calls highlighted
- Right: state panel (room, score/moves, inventory, goal, subgoal, notes, small ASCII map)
- Bottom: input line and status bar (mode, model, moves, tokens/$ so far)
- Also `--headless` for plain stdout runs (scripts, evals, CI)

## 3. Layout

```
LPIF/                     # the repo is the app: everything lives at the top level
  pyproject.toml          # anthropic, openai, httpx, textual, jericho (optional extra)
  README.md
  models.toml             # model presets: provider, base_url, context size, protocol, price
  ifagent/
    cli.py                # `ifagent play story.z5 --model ollama:qwen3:14b --goal "..." --mode step`
    session.py  agent.py  state.py  automap.py  prompts.py  tui.py  log.py  bench.py
    backends/  base.py jericho_backend.py remglk_backend.py dumb_backend.py
    providers/ base.py claude.py ollama.py openai_compat.py protocol.py  # protocol = tools/json/text parsing
  games/                  # gitignored; user puts story files here
  tests/                  # backend tests against a free test game, agent loop with a fake model
```

## 4. Phases

1. **Interpreter layer + manual play.** Jericho backend and dumb-terminal backend,
   `GameState`, auto-map, a plain CLI where *you* play. Test with Colossal Cave Adventure (`advent.z5`, free).
2. **Headless agent, every provider.** The agent loop with the provider interface and all three
   providers (Claude, Ollama, OpenAI-compatible), the three action protocols, notes, goals, logging,
   budget/move limits. Prints to stdout. Done when Claude and at least one local model make real
   progress in Advent on their own.
3. **Textual TUI.** The three panes, streamed thinking, modes, user instructions, take-over.
4. **More formats.** RemGlk backend for Glulx / Inform 7 games, and bocfel as a second Z-machine path.
5. **Benchmark.** `ifagent bench`, results files, leaderboard, replay viewer.
   (Can move ahead of phase 3 or 4 if testing models matters most to you.)

## 5. Game files

We don't ship story files. Free, redistributable ones (Adventure, Curses, many Inform games)
are on the IF Archive. For Zork, the user supplies their own story files (check the license
on whatever copy they have).

## 6. Open questions

1. Python + Textual OK? (The repo is already Python.)
2. ~~Put it in this repo under `if-agent/`, or in its own repo?~~ Settled: its own repo (LPIF), at the top level.
3. Default model: Claude Opus 5.5, or a local model (so it costs nothing out of the box)?
6. Which local servers do you run: just Ollama, or also LM Studio / llama.cpp / vLLM? And roughly what
   hardware (that sets sensible default context sizes and timeouts)?
7. Should the benchmark come before the full TUI?
4. Should the agent be allowed to save/restore, or must it play "for real"?
5. Formats for v1: Z-machine only first (covers Zork, Adventure, Inform 6), then Glulx in phase 4?
