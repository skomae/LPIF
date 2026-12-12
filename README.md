# ifagent

Watch an AI play classic interactive fiction in your terminal: Zork, Colossal Cave Adventure,
Inform games and more. You see the game, the AI's thinking, and the same game state the AI sees.
You can give it a goal, send it advice, approve its moves one at a time, or take over the keyboard.

It works with Claude and with local models (Ollama, oMLX, LM Studio, llama.cpp, vLLM, MLX, Jan and any
other OpenAI-compatible server), and it has a benchmark mode for comparing models on the same games.

```
┌ GAME ──────────────────────┬ AI THINKING ─────────────┬ STATE (the AI sees this too) ┐
│ > open mailbox             │ ── turn 1 ──             │ Goal   Find the treasure     │
│ You open the mailbox,      │ Mailboxes usually hold a │ Room   Tool Shed             │
│ revealing a leaflet.       │ leaflet with a hint...   │ Score 2  Moves 5  Deaths 0   │
│ > n                        │ ▶ open mailbox  see what │ Map, AI notes, saves ...     │
└────────────────────────────┴──────────────────────────┴──────────────────────────────┘
 AUTO · moves 5/400 · calls 5 · tokens 12,000→900 · cached 10,000 · $0.010 · format tools
 [ Advice for the AI, '> command' for the game, :help ]
```

## Install

```bash
git clone https://github.com/skomae/LPIF.git
cd LPIF
python -m venv .venv && . .venv/bin/activate
pip install -e '.[jericho,dev]'
```

Jericho (the Z-machine backend) is Linux-first. Where it won't install, use `--backend dumb` with `dfrotz`.
For other formats, see [Interpreters](#interpreters).

Story files are not included. Put them in `games/`. Free ones (Adventure, Curses, many Inform games)
are on the [IF Archive](https://ifarchive.org); for Zork, use your own copy.

## Quick start

With Claude (default model: Claude Sonnet 5.5). Sign in with the Anthropic CLI, or set an API key:

```bash
ant auth login        # or: export ANTHROPIC_API_KEY=...
ifagent play games/advent.z5
```

With a local model:

```bash
ollama pull qwen3:14b
ifagent play games/advent.z5 --model ollama:qwen3:14b
ifagent play games/advent.z5 --model lmstudio:google/gemma-3-27b
ifagent play games/advent.z5 --model omlx:MODEL-NAME      # oMLX on port 8000
ifagent models --check          # what your local servers have loaded
```

Other options:

```bash
ifagent play games/zork1.z5 --goal "Get the lamp and map the whole house" --mode step
ifagent play games/zork1.z5 --headless --max-moves 100      # plain output, no UI
ifagent play games/zork1.z5 --saves off --budget 2.00       # no saves; stop at $2
ifagent play games/zork1.z5 --cooldown 3                    # never act more than once per 3s
ifagent play games/zork1.z5 --server-retries 6              # more patience with a busy local server
```

`--cooldown` is a floor on how fast the agent may act, applied in **every** mode, so it
cannot run ahead of you; `--delay` only paces auto mode. The same setting is in the web app.

When a server refuses a prompt because of its own resources — oMLX's prefill memory guard, a
rate limit, a 503 — the turn is not lost and the model is not told about it: the same
observation is re-sent after 5s, 15s and 45s (`--server-retries`, default 4 attempts). If it
still refuses, the run stops with a one-line reason such as
`error: omlx 400 memory guard (server RAM pressure)`; the server's own message stays in the
transcript for debugging.

There is also a browser version: **https://lpif.fr1.x0t.cc** — an installable PWA that runs
the same games on a Z-machine interpreter in the page, with your own model key (see
`web/README.md`). It is Z-machine only, and its game library is a separate list.

## Using the terminal UI

| You type | What happens |
|---|---|
| `text` | Advice for the AI; it sees "Player says: …" on its next turn (in manual mode: a game command) |
| `> open door` | You type a command into the game yourself, in any mode. The AI sees what you did |
| `:goal TEXT` | Give the AI a new goal |
| `:mode auto\|step\|manual\|pause` | Change mode (also F2–F5) |
| `:notes TEXT` | Replace the AI's notes |
| `:more [N]` | Another N moves after the move limit (default: the same budget again) |
| `:help`, `:quit` | |

Modes:
- **auto**: the AI plays on its own (`--delay` slows it down, `--cooldown` sets a hard floor).
- **step**: the AI proposes each move. Press Enter to run it, `e COMMAND` to run your edit instead, or
  `n WHY` to reject it (the AI is told why).
- **manual**: you play and the AI watches. Switch back to auto and it carries on from there.
- **pause**: nothing runs.

When the move budget runs out the run does not end. It stops spending moves, says so, and waits —
the game, the map, the notes, the notebook and the slots all stay loaded — and `:more` grants another
budget the size of the one it started with (400 by default, so 400 → 800 → 1200) so it can finish the
puzzle instead of being thrown away at the best part. `--headless` and `bench` still stop at the limit:
nobody is there to ask, and their budgets have to stay comparable.

A run also usually dies by repetition, so the model is told when it is doing that (`ifagent/loops.py`,
mirrored by `web/js/loops.js`): three turns of the same command with the same answer — or of A, B, A, B
— draw a suggestion; six insist; at ten it is instructed to stop typing that command and do something
else. The comparison is trigram containment rather than equality, so a game that appends a random
sentence to the same answer still counts.

## Saves are earned

By default (`--saves earned`) the AI starts with one save token and can hold three. Saving costs a token;
restoring is free. It earns a token when the score goes up and for every 5 new rooms it finds.
That lets it recover from deaths without saving before every move. Typing `SAVE`, `RESTORE`, `UNDO` or `QUIT`
into the game is blocked; it has to use the save tools. Use `--saves unlimited` or `--saves off` to change this.

A slot holds the interpreter's snapshot plus what ifagent inferred alongside it — score, moves, room,
inventory, notes, subgoal — so going back does not leave the agent carrying a list of things it no
longer has. Deaths and restores are lifetime counts and are not rolled back; both, like the score and
move count, appear in the STATE line and the side panel:

    SCORE: 40 / 350    MOVES: 118    DEATHS: 2    RESTORES: 3

Interpreters with a full object model (jericho's rich build) always re-read inventory from the game.
The others (`remglk`, `dumb`) only know what the last `INVENTORY` printed, which is why the slot carries
a copy and the panel says `(unknown until the AI checks)` when there is nothing trustworthy to show.

## Models

`ifagent/models.toml` holds presets: servers (where to connect) and models (settings and prices).
Add your own in `~/.config/ifagent/models.toml` or `./models.toml`; they're merged over the defaults.
A model that just came out needs no preset: use `SERVER:MODEL`, e.g. `ollama:new-model:7b`.

```toml
[models.my-qwen]
server = "ollama"
model = "qwen3:32b"
context = 32768     # sent as num_ctx
think = true
protocol = "auto"   # auto | tools | json | text
```

Things that differ between models, and how they're handled:

- **How the model sends moves.** Claude uses native tool calls. Local models start with tool calls and
  switch to a JSON reply (forced by a schema), then to plain `THOUGHT:` / `COMMAND:` lines, if they keep
  getting it wrong. The number of unreadable replies is recorded, because it's part of what you're testing.
- **Thinking.** Claude streams a summary of its reasoning. Ollama streams `thinking`;
  OpenAI-compatible servers stream `reasoning_content`, or `<think>` tags that are split out of the text.
  Every model also gives a one-line intent for each move.
- **Memory.** Every turn the model gets the goal, its notes, the map and the current state, so it doesn't
  depend on old turns. Local models (`memory = "window"`) get as many recent turns as fit their
  context. Claude (`memory = "full"`) keeps the whole game, using prompt caching and server-side compaction.
- **Claude settings.** Adaptive thinking with summaries shown, effort from the preset (`--effort`), server-side
  fallback if a turn is declined, and a goal change sent as a system message.

## Benchmark

```bash
ifagent bench --models sonnet,ollama:qwen3:14b,lmstudio:google/gemma-3-27b \
              --games games/advent.z5,games/zork1.z5 --moves 200 --runs 3
ifagent report bench/20261210-120000            # print the leaderboard again (or several dirs)
```

Every model gets the same prompt, tools, move budget and game seeds. Each run records best score,
rooms found, wins, deaths, the share of commands the game didn't understand, unreadable replies,
reply format used, tokens/second, cost and time. Results go to `bench/<time>/results.jsonl`, and every
run's full transcript goes to `bench/<time>/runs/`, so you can see exactly where a model got stuck.
`script:FILE` is a fake "model" that plays the commands in FILE, which is handy for testing a setup offline.

## Interpreters

`ifagent engines` prints the whole matrix for this machine — every format it recognises, the
runner(s) for each, whether that runner is installed, and what to install if it is not.
`ifagent engines games/advent.z5` also sniffs a specific story file.

| Format | Extensions | Preferred runner | Install |
|---|---|---|---|
| Z-machine | `.z1`–`.z8` `.zlb` `.zblorb` | `jericho` (in-process), else `dfrotz` | `pip install 'ifagent[jericho]'` / `brew install frotz` |
| Glulx | `.ulx` `.gblorb` `.glb` `.blb` | `glulxe-cheapglk` | build glulxe against [CheapGlk](https://github.com/erkyrath/cheapglk) |
| TADS 2 / 3 | `.gam` `.t3` | `frob -i plain` | build [frobtads](https://github.com/realnc/frobtads) |
| Hugo | `.hex` `.hug` | `hugo` | build the interpreter from generalcoffee.com — **not** Homebrew's `hugo`, which is a static-site generator |
| Alan | `.acd` `.a3c` | `alan` | build from alanif.se |
| Scott Adams | `.dat` `.sao` | `scottfree` | build from the IF Archive interpreters collection |
| ADRIFT | `.taf` | none | needs frankenadrift under wine; not supported here |

Detection reads the **header, not the extension**: a `.dat` can be Z-code or Scott Adams, and a
`.gblorb` can carry either a Z-machine or a Glulx executable, so the magic bytes (and the
blorb's executable chunk) decide. `--backend`/`--interpreter` still override everything.

| Backend | What it is |
|---|---|
| `jericho` | In-process Z-machine. For the ~50 games Jericho knows, reads room, score, inventory and objects from memory; otherwise parses the status line. Instant save/restore |
| `dumb` | Any interpreter with a plain-text mode, driven over stdin/stdout: `dfrotz`, glulxe+CheapGlk, TADS `frob -i plain`, `scottfree`, ... |
| `remglk` | Interpreter built with [RemGlk](https://github.com/erkyrath/remglk). Speaks JSON, so the status line comes separately. `--interpreter "path/to/glulxe -rngseed {seed} {story}"` |

`dumb` and `remglk` restore a save by restarting with the same random seed and replaying the
commands, so a game with a seeded RNG rewinds exactly.

One trap worth knowing: a Glulx interpreter built against ncurses (Homebrew's `glulxe`) prints
nothing when its stdin is a pipe. Use a CheapGlk build, which is what `glulxe-cheapglk` is.

## Logs

Each run writes `runs/<time>-<game>-<model>/` with `transcript.jsonl` (every observation, thought,
action, game output and token count), `meta.json` and `summary.json`.

## Development

```bash
pytest
```

The tests use a small original game (`tests/fixtures/testgame.inf`, compiled with Inform 6), a stand-in
RemGlk interpreter, and mocked Claude, Ollama and OpenAI-compatible servers.

Known gaps: the RemGlk backend has only been tested against the stand-in, not a real RemGlk build.
Some `dfrotz` builds drop bold text (room titles, "*** You have died ***"), so prefer Jericho for
Z-machine games.

## Measuring the inventory reader

`tools/measure-inventory.py` scores reading an inventory reply into items against hand-labelled
replies from the bundled games. Splitting on commas — the obvious rule — recovers 16% of the items;
the boundary rule the app uses recovers all of them. It exits non-zero if any reply is read
differently from a person, so it can run in CI.

## More than one ending

Some games end several ways. `--endings single` (the default) stops at the first win;
`--endings all` records each ending and restarts to hunt for another. Endings are told apart by the
game's own closing scene, not by its "*** You have won ***" marker, and the ENDINGS SEEN line in STATE
lists what has already been found. The browser app has the same setting in the settings drawer.

## The interpreter's object table is hidden but used

The agent's STATE no longer lists the interpreter's object table. Its names are the parser's
spelling, not prose — `fountabowl`, `(players_coin)`, `(missingOutside)` — and the model could not use
them for anything except copying them into its notebook. The table is still read every turn, and
`ifagent/vocab.py` correlates it with what the game actually printed: `fountabowl` is recognised as
"fountain bowl", `electricrch` as "an electric torch", and a refused command that is close to
something in the room is told the game's own name for it. `tools/measure-objects.py` reports what the
correlation recovers, because "it feels better" is not a measurement.
