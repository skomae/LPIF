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
    styles.css          three-pane layout, dark, collapses to one pane on mobile
    js/zm.js            Z-machine session: an async I/O adapter + turn plumbing
    js/agent.js         prompt, JSON protocol, loop, cool-down, loop/stall detection
    js/providers.js     OpenAI-compatible / Anthropic / Google, all with streaming SSE
    js/games.js         bundled freeware library
    js/app.js           UI wiring, settings, PWA install
    vendor/zmachine/    prebuilt ESM bundle of the interpreter (no build step)
    games/              the freeware story files, from the IF Archive
    sw.js               shell precache, cache-first stories, network-first navigations

There is **no build step**: plain ES modules, copied files, `rsync` to deploy.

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

## Deploy

    rsync -az --delete -e "ssh -p 51821" web/ skomae@fr1.x0t.cc:/var/www/lpif/

Caddy serves `/var/www/lpif` for `lpif.fr1.x0t.cc` (block in `/etc/caddy/Caddyfile`). Bump
`CACHE` in `sw.js` when shipping, or the old worker serves the previous shell for one load.

## Testing without an API key

`tools/harness.py` serves this directory and a mock OpenAI-compatible provider that streams
a scripted reply, echoing the prompt it received. Point the app at it with the *Custom*
provider (`http://127.0.0.1:8392/v1`, any key, model `mock-1`) and the whole loop — parser,
interpreter, cooldown, UI — runs with no spend.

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
