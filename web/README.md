# LPIF web app

An installable PWA that plays the same games as the terminal app: the story runs in the
browser on a Z-machine interpreter, and a model you choose plays it while you watch.

Live at **https://lpif.fr1.x0t.cc**.

## What is different from the TUI

- **No server.** It is a static site. Your API key is stored in this browser's
  `localStorage` and sent directly to the provider you picked; nothing is proxied.
- **Z-machine only.** `.z3`, `.z5`, `.z8` run in-browser on
  [`zmachine`](https://github.com/daniellockard/zmachine) (MIT, zero deps, V1–V5/V7/V8).
  Glulx (`.ulx`, `.gblorb`) is not supported here — the TUI can do it through remglk.
- **Saves** use the game's own SAVE/RESTORE, routed to `localStorage`. The TUI's
  earned-save economy is not ported.
- **Room tracking** comes from the game's status line when it has one (V3), and otherwise
  from a heuristic over the first line of output, since there is no jericho to ask.

## Layout

    index.html          shell
    styles.css          the stage: game + AI + a movable rule, columns when there is width
    js/zm.js            Z-machine session: an async I/O adapter + turn plumbing
    js/agent.js         prompt, JSON protocol, loop, cool-down, loop/stall detection
    js/providers.js     OpenAI-compatible / Anthropic / Google, all with streaming SSE
    js/games.js         bundled freeware library
    js/app.js           UI wiring, settings, PWA install
    js/layout.js        which frame the app is in, and how much of it the game gets
    js/splitter.js      the rule between the panes: drag, arrows, tap to focus one pane
    vendor/zmachine/    prebuilt ESM bundle of the interpreter (no build step)
    games/              the freeware story files, from the IF Archive
    sw.js               shell precache, cache-first stories, network-first navigations

There is **no build step**: plain ES modules, copied files, `rsync` to deploy.

## The stage

Both panes are always on screen. Below 640 px the rule between them is horizontal (game on top);
from 640 px it turns vertical; from 1000 px the two panes become the familiar desktop pair and from
1200 px the state column is back. There are no tabs — on a phone the AI is the thing worth watching,
and swapping it out to read one more room description was the wrong trade.

- **The rule is the control.** Drag it, use the arrow keys, or tap it: both panes → game → AI →
  both. The split is remembered per axis, so rotating a phone does not carry its portrait ratio into
  landscape.
- **A hinge beats a rule.** Where the browser reports viewport segments (`horizontal-viewport-segments`
  / `vertical-viewport-segments`) the panes are laid on the two halves of a foldable and the rule is
  hidden — the crease is the separator. Half-folded, the AI and its composer take the lower half.
- **The state pane is a drawer** below 1200 px, on a **State** button; the aside and its render path
  are unchanged.
- The composer is sized in `dvh`, with a `visualViewport` fallback and `interactive-widget=resizes-content`,
  so a phone keyboard shrinks the stage instead of covering the input.

## The repeat guard

A run mostly dies by repetition: the same command, the same answer, every turn reasonable on its
own. `js/loops.js` watches the agent's own turns (never the player's) and puts a note in the next
observation:

- **3 turns** — suggests: quotes the answer, offers a different approach.
- **6 turns** — insists: waiting will not change it; here is what to look at.
- **10 turns** — instructs: *stop typing that command* and do something else, naming the alternatives.

It counts **containment** of character trigrams, not equality, so a game that appends a random
sentence to the same answer still counts (Lost Pig's minivan is the test case), and it detects
**A, B, A, B** — pacing between two rooms — as one pattern repeated. History clears on a new room or a
point. A second check catches the opposite failure: three *different* commands getting one answer is a
prompt nobody is answering, not a loop.

Drive it with `tools/mock-llm.py --always look --log-prompt`; the mock prints the `NOTE:` lines it
receives, which is how the tests prove the model is actually being told.

## The trick that makes it agent-playable

`zmachine` calls `io.readLine()` and **awaits** it. The adapter returns a promise that the
session resolves when it has a command, which turns the interpreter into something that can
be stepped:

```js
readLine(maxLength) {
  this.s.onTurnEnd();                       // hand over the finished turn's text
  return new Promise((resolve) => {
    this.s._lineResolve = (value) => resolve({ text: value, terminator: 13 });
  });
}
```

So `game.send('open mailbox')` resolves the pending promise and returns the text of the turn
that follows. `readChar()` auto-answers with Enter so "press SPACE" screens do not hang.

## Cool-down

`cooldown` (seconds, in the model sheet) is a floor on how fast the agent may act, in every
mode — not just auto — so it cannot run ahead of the person watching. The agent shows the
countdown in its pane header. The same setting exists in the terminal app as `--cooldown`.

## The move limit

`maxMoves` (the **Max moves** field in settings) is one budget, not a death sentence. When the agent
has spent it the run stops with `Run finished — move limit (N)` and the log offers **play another N
moves**: the same game, map, notes, notebook, slots and transcript carry on from where it stopped.
The grant is kept out of `settings`, so the configured budget is not rewritten by using it.

It is a budget the person watching grants, so `extendMoves()` refuses while a run is in flight; the
button appears only on the finished notice, and it works because `run()` is restartable.

## Updates and the installed app

The shell is versioned in `sw.js` (`CACHE`), and nginx serves `sw.js` with `Cache-Control: no-cache`,
so a launch revalidates the worker and the app picks up a deploy on the next open. Two rules keep
that from costing the player anything:

- **A live session is never reloaded underneath the player.** A run holds the interpreter, the map,
  the notes and the whole turn history in memory — an hour's worth of moves. On `controllerchange`
  the page reloads only when no game is loaded; with a game on screen it shows **Update ready** in
  the header and an entry in the log, and reloads when that button is pressed. The first worker
  claiming an uncontrolled page is not an update and does nothing.
- **Story files live in their own cache** (`lpif-games`), which `activate` leaves alone. The shell
  cache is replaced on every deploy; without this the whole offline library would be re-downloaded
  after each one.

## Deploy

    rsync -az --delete -e "ssh -p 51821" web/ skomae@fr1.x0t.cc:/var/www/lpif/

Caddy serves `/var/www/lpif` for `lpif.fr1.x0t.cc` (block in `/etc/caddy/Caddyfile`). Bump
`CACHE` in `sw.js` when shipping, or the old worker serves the previous shell for one load.

## Testing without an API key

`tools/harness.py` serves this directory and a mock OpenAI-compatible provider that streams
a scripted reply, echoing the prompt it received. Point the app at it with the *Custom*
provider (`http://127.0.0.1:8392/v1`, any key, model `mock-1`) and the whole loop — parser,
interpreter, cooldown, UI — runs with no spend.

## Models that run in the browser

The settings sheet has an **in-browser** section: opt in, pick a model, download it once.
Weights are ONNX, executed in a worker by transformers.js (vendored, MIT) — first WebGPU,
falling back to WebAssembly. Nothing leaves the device and no key is involved.

| Model | WebAssembly | WebGPU |
|---|---|---|
| SmolLM2 135M | 181 MB | 117 MB |
| SmolLM2 360M | 387 MB | 272 MB |
| Liquid LFM2 350M | 294 MB | 255 MB |
| Liquid LFM2 700M | 559 MB | 496 MB |

Two things worth knowing, both learned the hard way:

- **The worker decides the backend, not the page.** `navigator.gpu` can be present while the
  worker that actually runs ONNX cannot get an adapter; probing on the main thread just moves
  the failure into the middle of a download. The worker tries WebGPU, catches the error, and
  falls back to wasm, reporting which one it used.
- **Small is small.** 135M reliably produces output and reliably ignores the JSON protocol, so
  the parser now salvages a verb from prose as a last resort and the agent stops after three
  unusable replies instead of looping. Below ~350M, expect flailing rather than play. In this
  environment LFM2 350M also stalled and took the tab with it (294 MB plus a model already in
  memory), which is the memory ceiling talking, not the network.

Persistent storage is requested on demand (`keep downloads`); until the browser grants it,
a large download can be evicted under pressure. The panel shows usage, quota and which models
are cached.

The download meter counts **bytes across every file**, because progress arrives per file and
restarts at zero for each one — the old bar tracked a single file, so it sat at
"tokenizer.json — 100%" for the entire weight download and looked hung. It also says how many
megabytes are in, warns after 25 s without a new byte, checks the browser's quota before starting
(a phone can offer less than the model needs), and the worker itself now reports its own death:
a worker that crashes used to leave the promise pending forever, showing a frozen 100%.

## Long sessions

A game can run for hundreds of turns. Neither front end sends the whole transcript, and neither
should — but they used to lose it *silently*, which is worse than not sending it: the model was
told what happened recently and left to assume nothing came before.

The browser app sends the last six turns verbatim and a digest of everything older:

    EARLIER IN THIS GAME (compressed):
    - n → Old Winery
    - s → Attic
    - inventory → You are carrying: a chocolate biscuit, …

`digest.js` builds those lines at the moment each turn happens (an observation arrives *before*
the command it will produce, so pairing messages after the fact labels every move with the
previous move's result). The echo the game prints back, a bare `>` prompt and the command itself
are skipped, headings like "You are carrying:" take their list with them, and the list is capped
at 28 lines — past that it says how many turns it is not showing instead of pretending.

It is deliberately deterministic: no extra model call, no latency, and no chance of a summary
inventing a room that does not exist. The model's own notes and the STATE block carry the meaning;
this carries the events. `node --test web/test/*.test.mjs` covers it.

The terminal app is stateless per turn — it never sends a transcript — so its growth was in the
STATE block: the map is already capped at 40 rooms, and notes are now capped at 1800 characters
with a line telling the model to rewrite them shorter.

## Saves

Three slots (A, B, C), and a policy you choose in settings: **earned** (the default, same as the
terminal), **unlimited**, or **off** — the same three the terminal has as `--saves`.

When saves are earned you start with one save token
and hold three at most; a point scored earns one, and so does every five new rooms. A save spends a
token, a restore is free. The agent asks for them in JSON — `{"action":"save","slot":"a"}` — and you
can type `save a` / `restore b`, or use the buttons in the State panel.

**The inventory line is a reminder, not a fact.** `js/inventory.js` follows the game's own wording
("Taken.", "Dropped.", "You are empty-handed") to keep a list of what the AI is carrying, and flags
it stale when a command might have changed it without saying so. The prompt tells the model plainly
that `INVENTORY` is the answer and the line is only its memory — a wrong inventory is worse than an
acknowledged unknown, and asking costs one move.

**The AI keeps a notebook.** Up to eight short numbered lines in `js/notebook.js`: facts, dangers,
locked doors, items left behind. Three edits, all optional per turn — `notebook` replaces the list,
`notebookAdd` appends without re-sending it, `notebookDrop` removes by the number shown in the
block or by a word from the line. A full page refuses the new line rather than overwriting an old
one, and unmatched drops are reported back. It is the player's memory, not the game's, so RESTART
and RESTORE leave it alone.

**When the game ends, saving is refused.** A slot written at a death or victory prompt is a
photograph of that prompt: restoring it puts you back at "Would you like to RESTART, RESTORE a
saved game or QUIT?" and nothing you type is accepted, because the game is waiting for one of those
words. A live terminal session spent ninety turns and eleven restores on exactly that. So:
`gameEnded` is detected from the output (`isEnding`/`endPromptOf` in `digest.js`), the save buttons
go dead until the game is restarted, the model is told which question it is failing to answer on
every turn, and `GAME OVER: yes` appears in the STATE block. A slot recorded before that guard
existed carries `gameOver` in its metadata, and restoring it says so plainly.

The Z-machine's own SAVE and RESTORE opcodes are the only route to a memory image, so a save sends
the verb and lets the interpreter hand its bytes to `BrowserIO.save()`; the slot comes from the
caller, not from a filename prompt. Each slot also stores what it looked like — room, move, score —
because a V5+ game never calls `showStatusLine`, so the game alone cannot say where you were. On
restore that metadata is what the state pane and the agent see; without it a slot would leave the
agent believing it is somewhere it is not.

Typing the bare `save`, `restore` or `undo` is refused: those are app actions, and letting the verb
through would save without spending a token.

## Voice input

Turn on **Dictate commands** and a microphone button appears next to the command box: record,
tap again, and the transcript lands in the box ready to send or edit. Transcription runs
locally through the same transformers.js worker — Whisper Tiny/Base or Moonshine Tiny, 28–77 MB,
English.

    mic → MediaRecorder → decodeAudioData → 16 kHz mono Float32 → whisper → text

`decodeAudioData` on a 16 kHz `AudioContext` does the resampling, which is why no resampler is
needed. Multi-channel phone input is mixed down. Recording stops at 30 s so a forgotten tab
cannot hold the microphone.

**Not verified:** the microphone itself — headless Chrome has no input device. The decode and
transcribe halves are verified (JFK's "ask not what your country can do for you" came back
correctly), and the button/state wiring was checked, but `getUserMedia` needs a real device
and a permission prompt.

## "Thinking" models

Qwen3- and DeepSeek-class models stream a chain of thought and only then answer. For one game
move that is seconds of latency and hundreds of tokens spent deciding to type "look". The model
setting **Skip the model's thinking step** (on by default, self-hosted providers only) sends
`chat_template_kwargs: {"enable_thinking": false}`. Measured against the same 9B model on oMLX:
9.4 s and no answer at all, versus 3.0 s and a complete JSON command.

Servers that do not know the setting reject the request; the body is then rebuilt without it and
retried once, exactly like the `stream_options` fallback. The reasoning is still captured when a
model insists on thinking — it feeds the live trace, and if the reply is empty because the budget
ran out mid-thought, a command is salvaged from the reasoning rather than failing the turn.

## "Load failed" with a local model server

The site is served over **HTTPS**. A browser will not let an HTTPS page call a plain-HTTP
endpoint: the request is blocked as *mixed content* before it is sent, and WebKit reports it
as the useless string "Load failed" — the server never sees the request, so its logs prove
nothing. Check it with `curl` and be misled, because curl has no such rule.

The app now says this outright instead of passing the browser message through, and it also
repairs what is typed (`Http://host:8000` becomes `http://host:8000/v1`).

Two ways out:

- **Terminate TLS in front of the model server.** On a Tailscale host,
  `tailscale serve --bg 8000` gives `https://<host>.<tailnet>.ts.net/` with a real
  certificate and no public exposure — the right answer for a laptop or Mac that runs oMLX.
- **Open this app over HTTP** instead. Works, but no service worker, so no offline mode and
  no install; only worth it for a quick test.

`localhost` is exempt from the mixed-content rule, which is why the mock harness keeps
working while a tailnet IP does not.


## Licences

The interpreter is MIT. The bundled stories are freeware from the IF Archive and remain the
property of their authors; see `games/INDEX.md` for each title, author and year.
