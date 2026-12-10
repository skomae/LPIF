# IF Agent: a terminal app where an AI plays interactive fiction

Status: **draft plan, nothing built yet**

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
        │  Orchestrator  │◄──────────►│   Agent (Claude) │
        │ (turn loop,    │  tool calls│  Messages API    │
        │  modes, saves) │            │  manual loop     │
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

### 2.3 Agent (`agent.py`): Claude through the Anthropic Python SDK

**Messages API with our own loop.** Managed Agents is the other option, but this agent is
interactive: it pauses, steps one move at a time, and lets the user approve or take over.
It also has to drive a local interpreter process. Our own loop fits that best.

- Model: `claude-opus-5-5` by default, chosen with `--model` (a cheaper Sonnet or Haiku helps on long runs).
- `thinking: {type: "adaptive", display: "summarized"}`, so the reasoning
  summary can be streamed into the "thinking" pane. `output_config.effort` can be changed (default `medium`).
- Responses stream, so thoughts appear as they are generated.
- Server-side refusal `fallbacks` are on (so a false-positive refusal on game violence doesn't stop a run).
- **Tools** (`strict: true`, `tool_choice: auto` plus a prompt instruction to always act through a tool):
  - `game_command(command, rationale)`: sends one command; the result is the new game text plus the state snapshot
  - `update_notes(notes)`: rewrites the agent's scratchpad
  - `set_subgoal(subgoal)`: shows the agent's current sub-plan in the UI
  - `save_game(slot)` / `restore_game(slot)`: lets the agent back out of deaths
    (can be turned off for "honest" play)
- **User guidance** goes in as a message added between turns ("Player says: …").
  A goal change goes in as a mid-conversation `system` message, which keeps the prompt cache.
- **Long games** (hundreds of moves): the conversation is append-only, so prompt
  caching works and saved reasoning stays valid. Server-side **compaction**
  (`compact-2026-01-12`) summarizes old turns. The notes, map and full state are
  re-sent every turn, so nothing important depends on old history.
- **Guards**: maximum moves per run, a cost/token budget shown live in the status bar,
  loop detection (same command more than 3 times with no state change leads to a gentle nudge).

### 2.4 Orchestrator (`session.py`)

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

### 2.5 TUI (`tui.py`): Textual

- Left: game transcript (styled like a classic terminal)
- Middle: thinking and rationale stream, tool calls highlighted
- Right: state panel (room, score/moves, inventory, goal, subgoal, notes, small ASCII map)
- Bottom: input line and status bar (mode, model, moves, tokens/$ so far)
- Also `--headless` for plain stdout runs (scripts, evals, CI)

## 3. Layout

```
if-agent/
  pyproject.toml          # anthropic, textual, jericho (optional extra)
  README.md
  ifagent/
    cli.py                # `ifagent play story.z5 --goal "..." --mode step`
    session.py  agent.py  state.py  automap.py  prompts.py  tui.py  log.py
    backends/ base.py jericho_backend.py remglk_backend.py dumb_backend.py
  games/                  # gitignored; user puts story files here
  tests/                  # backend tests against a free test game, agent loop with a fake model
```

## 4. Phases

1. **Interpreter layer + manual play.** Jericho backend and dumb-terminal backend,
   `GameState`, auto-map, a plain CLI where *you* play. Test with Colossal Cave Adventure (`advent.z5`, free).
2. **Headless agent.** Claude loop with tools, notes, goals, logging, budget/move limits.
   Prints to stdout. Done when it makes real progress in Advent on its own.
3. **Textual TUI.** The three panes, streamed thinking, modes, user instructions, take-over.
4. **More formats.** RemGlk backend for Glulx / Inform 7 games, and bocfel as a second Z-machine path.
5. **Polish.** Replay viewer, cost dashboard, a small benchmark that compares models
   and effort levels by score per dollar across a few games.

## 5. Game files

We don't ship story files. Free, redistributable ones (Adventure, Curses, many Inform games)
are on the IF Archive. For Zork, the user supplies their own story files (check the license
on whatever copy they have).

## 6. Open questions

1. Python + Textual OK? (The repo is already Python.)
2. Put it in this repo under `if-agent/`, or in its own repo?
3. Default model and budget: Opus 5.5 at medium effort, or something cheaper by default?
4. Should the agent be allowed to save/restore, or must it play "for real"?
5. Formats for v1: Z-machine only first (covers Zork, Adventure, Inform 6), then Glulx in phase 4?
