// The agent: builds the prompt, asks the model for one move, parses it, and
// enforces the cool-down between actions. Mirrors ifagent/prompts.py and
// session.py so behaviour matches the terminal app.

import { chat, providerConfig } from './providers.js';
import { wasmModel } from './wasm.js';
import { Digest, endingKind, endPromptOf, isEnding, modalScreen, turnLine } from './digest.js';
import { NOTEBOOK_MAX, applyNotebook, asItems, echoesState, renderNotebook } from './notebook.js';
import { trackInventory } from './inventory.js';
import { repeatNote, answerLockNote } from './loops.js';

export const DEFAULT_GOAL =
  'Play the game well: explore, solve its puzzles, raise the score and reach the ending.';

export const MODES = ['auto', 'step', 'manual', 'pause'];

// Meta-commands the player should use the UI for. SAVE/RESTORE/UNDO are handled by the app
// (slots, and a token for a save), so the verb must not reach the game either — typing it
// would otherwise save for free, bypassing the token rule the agent has to obey.
const BLOCKED = new Set(['quit', 'q', 'script', 'unscript', 'transcript', 'noscript',
  'save', 'restore', 'undo',
  // HELP opens the interpreter's own menu, not the game's: a modal screen that takes single keys,
  // swallows the next commands and (before readChar yielded) froze the page. Nothing lost by
  // refusing it — it never says anything about *this* game.
  'help']);

/**
 * Small in-browser models (135M–700M) drown in the full prompt's JSON schema and
 * state block. This one is short enough to survive a 135M context.
 */
export function compactSystemPrompt({ game }) {
  return [
    `You are playing the text adventure "${game}".`,
    'Answer with one JSON object and nothing else, like {"command":"TAKE LAMP"}.',
    'Use only simple commands: LOOK, INVENTORY, NORTH, SOUTH, EAST, WEST, UP, DOWN, '
      + 'TAKE <thing>, OPEN <thing>, WAIT.',
  ].join('\n');
}

export function systemPrompt({ game, goal, savesMode = 'earned', huntEndings = false }) {
  const saveRules = savesMode === 'off'
    ? `- Saving is turned off for this game. Play it out; a save will be refused. Restoring from an
  older slot is still allowed if one exists.`
    : savesMode === 'unlimited'
      ? `- Saving is unlimited here: {"action": "save", "slot": "a"} whenever you like, and
  {"action": "restore", "slot": "a"} to go back. Neither costs anything.`
      : `- Saves are earned, not free. You hold save tokens — one at birth, three at most. Scoring a point
  earns one, and so does every five rooms you map. A save spends one; a restore costs nothing.
- To save: {"action": "save", "slot": "a", "name": "before the well"} and nothing else. Slots are a, b and c. To go back:
  {"action": "restore", "slot": "a"}. Use them when the game turns dangerous: a slot remembers the
  room, score and move it was taken at, and everything after it is undone.`;
  const hunt = huntEndings ? `

# This run is hunting endings
This game may end in more than one way — different wins, different deaths, different final scenes.
Reaching one is not the end of the run: note what you learned and RESTART to look for another. The
ENDINGS SEEN line lists what you have already found; a new ending is one that is not in that list.` : '';
  return `You are playing a classic interactive fiction (text adventure) game called "${game}". You type
commands, the game answers in text. A person is watching you play and may send you advice or a new
goal; their messages are marked "Player says". Treat them as helpful suggestions from a friend.

# Your goal
${goal || DEFAULT_GOAL}

# What you get each turn
The game's latest output, then a STATE block that the watcher also sees: room, score, moves, your
save tokens and slots, the rooms you have mapped, your notes, and your subgoal. Facts in STATE come
from the game itself.

# How to play well
- Use short, standard commands: n/s/e/w/ne/nw/se/sw/u/d, in/out, look, examine X, take X, drop X,
  open X, read X, put X in Y, unlock X with Y, inventory, wait. One command per turn.
- Read descriptions closely and examine anything unusual; puzzles are usually hinted in the text.
- Try exits the room description mentions; keep track of where they lead.
- When the game says it doesn't understand, rephrase with simpler words instead of repeating.
- Don't repeat an action that didn't work unless something has changed.
- Keep NOTES short and useful: unsolved puzzles, locked doors and what might open them, items
  seen but left behind, dangers. Update them when you learn something; they are your long-term
  memory, because older turns may drop out of what you can see.
- Set a SUBGOAL when you start working toward something specific.
- The INVENTORY line is your memory of what you carry, not the game's answer: games take things
  away, break them, or hand you something without a word. When what you carry actually matters — a
  door to unlock, a light to burn, something to give — type INVENTORY and let the game answer. That
  costs one move and settles it, which beats walking back for an item you may no longer have.
- Name your saves. The name is how you will choose between slots later; a slot with no name is a
  letter, a named slot is a decision ("before the well", "with the lamp lit", "after the bridge").
- Keep a NOTEBOOK of up to 8 short numbered lines — a fact, a danger, a locked door, an item you
  left somewhere, someone who wants something, your guess at the puzzle. Write to it *whenever* you
  learn something worth keeping, not at the end: older turns drop out of what you can see, and this
  is what you will still have. Change it three ways, all optional on any turn:
  {"notebook": ["...", "..."]} replaces the list; {"notebookAdd": ["..."]} appends without
  re-sending the rest; {"notebookDrop": ["2"]} or {"notebookDrop": ["well"]} removes the line
  numbered 2, or the line containing a word. Prefer add/drop — they cannot lose the lines you did
  not mention. A full page refuses the new line rather than overwriting an old one.
  Your notes and notebook are yours, not the game's: RESTART and RESTORE keep them. Only the world
  rewinds.
${saveRules}
If the game ends it will ask you a question — usually "Would you like to RESTART, RESTORE a saved
game or QUIT?". Answer it with one of the words it offers: RESTART plays again from the beginning.
Guessing at that prompt ("no", "1", "options") only gets you the same rejection every time, and a
save taken at that prompt is worthless because it restores to the same dead screen.

# How to answer
Reply with ONE JSON object and nothing else:
{"command": "<the command to type>", "why": "<one or two sentences of reasoning>",
 "notes": "<your updated notes>", "subgoal": "<current subgoal or empty>",
 "notebookAdd": ["<line to append>"], "notebookDrop": ["<number or word>"]}
No code fences, no prose around it.${hunt}`;
}

export function observation({ gameText, stateText, playerMessages, warnings, earlier }) {
  const parts = [`GAME OUTPUT:\n${(gameText || '').trim() || '(no output)'}`];
  if (earlier) parts.push(`EARLIER IN THIS GAME (compressed):\n${earlier}`);
  for (const m of playerMessages) parts.push(`Player says: ${m}`);
  for (const w of warnings) parts.push(`NOTE: ${w}`);
  parts.push(`STATE:\n${stateText}`);
  return parts.join('\n\n');
}

/**
 * Every top-level {...} span in a string. Models that think out loud wrap the object in
 * prose, and some emit a stray trailing brace (`{...} }`) that defeats first-{-to-last-}
 * slicing. Scanning for balanced braces survives both.
 */
function jsonCandidates(text) {
  const out = [];
  let depth = 0, start = -1, inStr = false, esc = false;
  for (let i = 0; i < text.length; i += 1) {
    const ch = text[i];
    if (inStr) {
      if (esc) esc = false;
      else if (ch === '\\') esc = true;
      else if (ch === '"') inStr = false;
      continue;
    }
    if (ch === '"') inStr = true;
    else if (ch === '{') {
      if (depth === 0) start = i;
      depth += 1;
    } else if (ch === '}') {
      if (depth > 0) {
        depth -= 1;
        if (depth === 0 && start >= 0) { out.push(text.slice(start, i + 1)); start = -1; }
      }
    }
  }
  return out;
}

/** Pull the first JSON object out of a model reply, tolerating fencing and prose. */
export function parseAction(reply) {
  if (!reply || !reply.trim()) return { error: 'empty reply' };
  let text = reply.trim().replace(/^```(?:json)?/i, '').replace(/```$/, '').trim();

  const tryParse = (s) => {
    try { return JSON.parse(s); } catch { return null; }
  };

  let obj = tryParse(text);
  if (!obj) {
    const candidates = jsonCandidates(text);
    // Prefer the object that actually carries a command; fall back to any object.
    for (const c of candidates) {
      const parsed = tryParse(c);
      if (parsed && typeof parsed === 'object' && (parsed.command ?? parsed.cmd ?? parsed.action)) { obj = parsed; break; }
    }
    if (!obj) {
      for (const c of candidates) {
        const parsed = tryParse(c);
        if (parsed && typeof parsed === 'object') { obj = parsed; break; }
      }
    }
  }

  if (obj && typeof obj === 'object') {
    // Save and restore are actions, not commands: the app handles them, the game never sees
    // the verb. Anything else falls through to the command path.
    const verb = String(obj.action ?? obj.do ?? '').toLowerCase().trim();
    if (verb === 'save' || verb === 'restore') {
      const slot = String(obj.slot ?? 'a').toLowerCase().replace(/[^abc]/g, '').slice(0, 1) || 'a';
      const name = String(obj.name ?? obj.label ?? '').trim().replace(/^["'`]|["'`]$/g, '');
      return { kind: verb, slot, name: name.slice(0, 60), why: String(obj.why ?? obj.reason ?? '').trim() };
    }
    const command = String(obj.command ?? obj.cmd ?? obj.action ?? '').trim();
    const notebookEdit = {
      notebook: asItems(obj.notebook),
      notebookAdd: asItems(obj.notebookAdd),
      notebookDrop: asItems(obj.notebookDrop),
    };
    if (!command) {
      return { error: 'no command in reply', notes: obj.notes, subgoal: obj.subgoal, ...notebookEdit };
    }
    return {
      command,
      why: String(obj.why ?? obj.reason ?? '').trim(),
      notes: obj.notes === undefined || obj.notes === null ? null : String(obj.notes),
      subgoal: obj.subgoal === undefined || obj.subgoal === null ? null : String(obj.subgoal),
      ...notebookEdit,
    };
  }

  // Fallback: a bare command line, e.g. the model just wrote "take lamp".
  const line = text.split('\n').map((l) => l.trim()).filter(Boolean).pop() || '';
  const cleaned = line.replace(/^[>*\-\s]+/, '').replace(/^["'`]|["'`]$/g, '').trim();
  // A line that still contains JSON punctuation is the tail of a broken object, not a command.
  if (cleaned && cleaned.length <= 80 && /^[a-z0-9]/.test(cleaned) && !/[{}"`:]/.test(cleaned)) {
    return { command: cleaned, why: '', notes: null, subgoal: null, fallback: true };
  }
  // Last resort: dig a command out of prose. A small model rambles, but if it says
  // "I take out my knife" anywhere, "take out" is still a legal move. A regex literal,
  // because an escaped string here is one layer too many and silently stops matching.
  const salvage = text.match(
    /\b(look|examine|take|grab|get|drop|put|open|close|read|eat|drink|inventory|wait|north|south|east|west|up|down|enter|exit|push|pull|climb|unlock|lock|listen|smell|search|give|ask|say|jump|throw|wear|remove)\b(?:\s+(?:the|a|an|my|out)\s+([a-z][a-z'-]{1,16}))?/i,
  );
  if (salvage) {
    const cmd = `${salvage[1]}${salvage[2] ? ' ' + salvage[2] : ''}`.toLowerCase();
    return { command: cmd, why: '', notes: null, subgoal: null, fallback: true, salvaged: true };
  }
  return { error: 'could not parse a command' };
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * V5+ games never call showStatusLine, so the room has to come from the text.
 * Inform prints the room name as the first line, followed by its description:
 * short, no sentence punctuation. "Taken." or a full sentence is not a room.
 */
export function guessRoom(text) {
  const lines = String(text || '').split('\n').map((l) => l.trim()).filter(Boolean);
  for (const line of lines.slice(0, 3)) {
    if (line.length < 2 || line.length > 48) continue;
    if (/[.!?:]$/.test(line)) continue;      // a sentence, a list header, or a prompt
    if (!/[a-z]/i.test(line)) continue;
    if (/^[>\-*]/.test(line)) continue;
    return line;
  }
  return null;
}

export class Agent {
  constructor({ game, gameName, settings, hooks }) {
    this.game = game;
    this.gameName = gameName;
    this.settings = settings;
    this.h = hooks || {};

    this.mode = settings.mode || 'auto';
    this.goal = settings.goal || DEFAULT_GOAL;
    this.notes = '';
    this.notebook = [];
    this.inventory = [];          // remembered, not authoritative — see js/inventory.js
    this.inventoryStale = false;
    this.inventoryConfirmed = false;   // the last word on it came from the game, not from us
    this.endings = [];                 // every distinct ending this run has reached
    this.endingsMode = 'single';       // 'single' stops at a win; 'all' restarts and hunts
    this.subgoal = '';
    this.rooms = [];
    this.score = null;
    this.maxScore = null;
    this.moves = 0;
    this.turns = 0;
    this.agentMoves = 0;
    this.playerMoves = 0;
    this.deaths = 0;

    // The move budget. It is the Max moves setting, but a run that reaches it is not over: the
    // player may grant another budget of the same size and the same game carries on (see
    // extendMoves). Kept apart from settings so one grant never rewrites what was configured.
    this.moveBudget = Math.max(1, Number(settings.maxMoves) || 200);
    this.moveStep = this.moveBudget;

    // Earned saves, same rules as the terminal app: one token at the start, three at most, a
    // token per point scored and per five new rooms. Restoring is free. The terminal's
    // --saves off|earned|unlimited exists here too.
    this.savesMode = ['earned', 'unlimited', 'off'].includes(settings.saves) ? settings.saves : 'earned';
    this.saves = { tokens: 1, max: 3, made: 0, restores: 0, roomsAwarded: 0 };

    // Long sessions: the last few turns go to the model verbatim, everything older becomes a
    // digest (see digest.js). 12 messages is six turns — enough for "I just tried that".
    this.historyKeep = Number(settings.historyKeep) > 3 ? Number(settings.historyKeep) : 12;
    this.digest = new Digest();
    this.turnLines = [];        // one line per agent turn, whether or not it is still in the window
    // The game can end. Saving at that point stores the death screen, and restoring it strands
    // the agent on a prompt that only accepts RESTART — the terminal app lost a session to this.
    this.gameEnded = false;
    this.endPrompt = null;

    this.history = [];
    this.pendingText = [];
    this.playerMessages = [];
    this.warnings = [];
    // The last few agent turns, for the repetition guard (js/loops.js). Player turns are not in it:
    // this is about what the model chose to do again.
    this.loopTurns = [];
    this.loopLevel = 0;
    this.loopRoom = null;
    this.loopScore = null;
    this.answerLock = '';
    this.lastProgressMove = 0;
    this.protocolFailures = 0;
    this.consecutiveFailures = 0;

    this.running = false;
    this.finished = false;
    this.abort = null;
    this.decision = null;     // { resolve } while awaiting approval in step mode
    this.wake = null;
    this.lastActionAt = 0;
    this.finishReason = null;
    this.startedAt = Date.now();
    this.usage = { in: 0, out: 0, calls: 0 };
  }

  // ---------------------------------------------------------------- controls
  setMode(mode) {
    if (!MODES.includes(mode)) return;
    this.mode = mode;
    this.h.onMode?.(mode);
    if (mode !== 'step' && this.decision) {
      const d = this.decision; this.decision = null;
      d.resolve({ approve: true });
    }
    this.kick();
  }

  setGoal(goal) {
    this.goal = goal.trim();
    this.h.onInfo?.({ level: 'info', text: `New goal: ${this.goal}` });
    this.h.onState?.(this.stateView());
    this.kick();
  }

  advise(text) {
    const t = text.trim();
    if (!t) return;
    this.playerMessages.push(t);
    this.h.onInfo?.({ level: 'info', text: `You → agent: ${t}` });
    this.kick();
  }

  approve(command) {
    if (!this.decision) return;
    const d = this.decision; this.decision = null;
    d.resolve({ approve: true, command: command || null });
    this.h.onProposal?.(null);
  }

  reject(note = '') {
    if (!this.decision) return;
    const d = this.decision; this.decision = null;
    d.resolve({ approve: false, note });
    this.h.onProposal?.(null);
  }

  stop(reason = 'stopped') {
    this.finishReason = reason;
    this.running = false;
    if (this.abort) this.abort.abort();
    if (this.decision) {
      const d = this.decision; this.decision = null;
      d.resolve({ approve: false, note: 'stopping' });
      this.h.onProposal?.(null);
    }
    this.kick();
  }

  kick() { if (this.wake) this.wake(); }

  /**
   * Grant another budget after the move limit. Not a restart: the game, the map, the notes, the
   * notebook, the slots and the transcript all carry on from where the run stopped.
   */
  extendMoves(moves) {
    if (this.running) return this.moveBudget;
    const step = Math.max(1, Number(moves) || this.moveStep);
    this.moveBudget += step;
    this.finishReason = null;
    this.h.onInfo?.({ level: 'good', text: `Move limit raised to ${this.moveBudget} — ${step} more moves to play.` });
    this.run();
    return this.moveBudget;
  }

  // ---------------------------------------------------------------- state
  stateView() {
    return {
      goal: this.goal, notes: this.notes, subgoal: this.subgoal, notebook: [...this.notebook],
      inventory: [...this.inventory], inventoryStale: this.inventoryStale,
      rooms: [...this.rooms], score: this.score, moves: this.moves,
      turns: this.turns, agentMoves: this.agentMoves, playerMoves: this.playerMoves,
      moveBudget: this.moveBudget,
      saves: { ...this.saves }, savesMode: this.savesMode, slots: this.game.slotList(), digest: this.digest.toJSON(),
      gameEnded: this.gameEnded, endings: this.endings.map((e) => ({ ...e })),
      endingsMode: this.endingsMode,
    };
  }

  /**
   * Record an ending, deduplicated by what the game actually said.
   *
   * Two wins that share "*** You have won ***" but close differently are different endings, so the
   * key is the tail of the text with the restart menu removed — not the marked line.
   */
  noteEnding(text) {
    const body = String(text || '');
    const cut = body.search(/(would you like to|do you want to|\(?type restart|restart, restore)/i);
    const tail = (cut >= 0 ? body.slice(0, cut) : body).replace(/\s+/g, ' ').trim().toLowerCase();
    const key = `${endingKind(text)}|${tail.slice(-400)}`;
    if (this.endings.some((e) => e.key === key)) return null;
    const lines = body.split('\n').map((l) => l.trim()).filter(Boolean);
    const markedAt = lines.map((l, i) => (l.includes('***') ? i : -1)).filter((i) => i >= 0);
    let line;
    if (markedAt.length) {
      const i = markedAt[markedAt.length - 1];
      const head = lines[i].replace(/\*/g, '').trim();
      // The marked line is usually boilerplate ("You have won"); the scene after it is the ending.
      const extra = lines.slice(i + 1).find((l) => !l.includes('***') &&
        !/(would you like to|do you want to|type restart|restart, restore)/i.test(l));
      line = (extra ? `${head} — ${extra}` : head).slice(0, 120);
    } else {
      line = (lines[lines.length - 1] || 'the game ended').slice(0, 120);
    }
    const ending = { n: this.endings.length + 1, won: endingKind(text) === 'win', line, key,
      room: this.room, moves: this.moves };
    this.endings.push(ending);
    return ending;
  }

  /** One line telling the model, every turn, which prompt it is failing to answer. */
  endWarnings() {
    if (!this.gameEnded) return [];
    const ask = this.endPrompt ? ` It is asking: "${this.endPrompt}"` : '';
    return [`The game has ended.${ask} Answer that prompt — RESTART plays again, RESTORE goes back ` +
            `to a save. Nothing else will be accepted until you do, and a save taken here would ` +
            `only remember the death screen.`];
  }

  stateText() {
    const shown = this.rooms.slice(-40);
    const hidden = this.rooms.length - shown.length;
    const map = shown.length
      ? `${hidden ? `(${hidden} earlier rooms not listed) ` : ''}${shown.join(', ')}`
      : '(nothing mapped yet)';
    const slots = this.game.slotList()
      .map((s) => `${s.slot.toUpperCase()}${s.filled && s.meta?.name ? ` "${s.meta.name}"` : ''}: ${s.filled
        ? `${s.meta?.room || 'unknown room'}${s.meta?.moves ? ` (move ${s.meta.moves})` : ''}`
        : 'empty'}`)
      .join(', ');
    const budget = this.savesMode === 'earned'
      ? `${this.saves.tokens} token${this.saves.tokens === 1 ? '' : 's'}`
      : this.savesMode;
    return [
      `ROOM: ${this.room || 'unknown'}`,
      `SCORE: ${this.score ?? '?'}${this.maxScore ? ` / ${this.maxScore}` : ''}   MOVES: ${this.moves}`,
      `SAVES (${this.savesMode}): ${budget} · ${slots}`,
      ...(this.gameEnded ? [`GAME OVER: yes — this game has ended. It only accepts RESTART `
        + `(or RESTORE/QUIT) until you answer its question.`] : []),
      `MAP (${this.rooms.length} rooms): ${map}`,
      `SUBGOAL: ${this.subgoal || '(none)'}`,
      ...(this.endings.length ? [`ENDINGS SEEN: ${this.endings.length} distinct — ` +
        this.endings.slice(-3).map((e) => `E${e.n} ${e.won ? 'win' : 'loss'}: "${e.line}"`).join('; ')] : []),
      this.inventory.length
        ? (this.inventoryConfirmed
            ? `INVENTORY (the game's answer): ${this.inventory.join(', ')}` +
              `${this.inventoryStale ? ' — something may have changed since' : ''}`
            : `INVENTORY (your reminder, not the game's answer — type INVENTORY to confirm` +
              `${this.inventoryStale ? '; something may have changed it since' : ''}): ${this.inventory.join(', ')}`)
        : (this.inventoryConfirmed
            ? 'INVENTORY: empty (the game said so)'
            : 'INVENTORY: (unknown — type INVENTORY to confirm)'),
      ...(this.notebook.length ? [renderNotebook(this.notebook)] : []),
      `NOTES: ${this.notes || '(empty)'}`,
    ].join('\n');
  }

  // ---------------------------------------------------------------- main loop
  async run() {
    if (this.running) return;
    this.running = true;
    this.finished = false;
    this.system = this.settings?.provider === 'wasm'
      ? compactSystemPrompt({ game: this.gameName })
      : systemPrompt({ game: this.gameName, goal: this.goal, savesMode: this.savesMode,
                       huntEndings: this.endingsMode === 'all' });

    try {
      while (this.running) {
        if (this.mode === 'pause' || this.mode === 'manual') {
          await new Promise((resolve) => { this.wake = resolve; });
          this.wake = null;
          continue;
        }
        if (this.agentMoves >= this.moveBudget) {
          this.finishReason = `move limit (${this.moveBudget})`;
          break;
        }
        await this.agentTurn();
      }
    } catch (err) {
      this.finishReason = `error: ${err.message}`;
      this.h.onInfo?.({ level: 'error', text: `Stopped: ${err.message}` });
    } finally {
      this.running = false;
      this.finished = true;
      this.h.onFinished?.(this.summary());
    }
  }

  summary() {
    return {
      game: this.gameName, finish: this.finishReason || 'stopped',
      score: this.score, max: this.maxScore, rooms: this.rooms.length,
      agentMoves: this.agentMoves, playerMoves: this.playerMoves, turns: this.turns,
      moveBudget: this.moveBudget, modelCalls: this.usage.calls, tokensIn: this.usage.in, tokensOut: this.usage.out,
      protocolFailures: this.protocolFailures,
      seconds: Math.round((Date.now() - this.startedAt) / 1000),
    };
  }

  async agentTurn() {
    const obs = observation({
      gameText: this.pendingText.join('\n\n'),
      stateText: this.stateText(),
      playerMessages: this.playerMessages,
      warnings: [...this.warnings, ...this.endWarnings()],
      earlier: this.digest.text(),
    });
    this.pendingText = [];
    this.playerMessages = [];
    this.warnings = [];

    this.turns++;
    this.h.onTurn?.(this.turns);

    const action = await this.askModel(obs);
    if (!this.running) return;

    if (action.error) {
      this.consecutiveFailures++;
      this.protocolFailures++;
      this.h.onInfo?.({ level: 'error', text: `Could not use that reply: ${action.error}` });
      this.pendingText.push(`(Your previous turn could not be used: ${action.error}. Please continue.)`);
      if (this.consecutiveFailures >= 3) {
        const small = this.settings?.provider === 'wasm';
        this.finishReason = small
          ? `error: ${wasmModel(this.settings?.model).label} could not produce a usable command three times — it is too small for this. Try SmolLM2 360M or LFM2 350M.`
          : `error: ${action.error}`;
        this.stop(this.finishReason);
      }
      return;
    }
    this.consecutiveFailures = 0;

    if (action.notes !== null && action.notes !== undefined) this.notes = action.notes;
    if (action.subgoal !== null && action.subgoal !== undefined) this.subgoal = action.subgoal;
    if (action.notebook || action.notebookAdd || action.notebookDrop) {
      const edit = applyNotebook(this.notebook, {
        replace: action.notebook, add: action.notebookAdd, drop: action.notebookDrop,
      });
      this.notebook = edit.list;
      if (edit.refused.length) {
        this.warnings.push(`The notebook is full (${NOTEBOOK_MAX} items), so these were not ` +
          `written: ${edit.refused.join('; ')}. Drop one you have finished with, then add.`);
      }
      if (!this.notebookEchoWarned) {
        const echoes = echoesState(this.notebook, { room: this.room, inventory: this.inventory });
        if (echoes.length >= 2) {
          this.notebookEchoWarned = true;
          this.warnings.push('Your notebook is restating what STATE already prints every turn — the ' +
            'map, the room, the object list. Spend those lines on what STATE cannot say: who someone ' +
            'is, what you tried and what it did, a place to return to and why.');
        }
      }
      if (edit.unmatched.length) {
        this.warnings.push(`Nothing in the notebook matched ${edit.unmatched.join(', ')} — items ` +
          `are numbered as shown in the NOTEBOOK block, or name a word from the line.`);
      }
    }
    this.h.onState?.(this.stateView());

    // Save and restore are app actions: they cost a turn of reasoning but no game move.
    if (action.kind === 'save' || action.kind === 'restore') {
      this.h.onAction?.({ command: `${action.kind.toUpperCase()} ${action.slot.toUpperCase()}`, why: action.why, turn: this.turns });
      if (action.kind === 'save') await this.saveSlot(action.slot, action.name);
      else await this.restoreSlot(action.slot);
      return;
    }

    this.h.onAction?.({ command: action.command, why: action.why, turn: this.turns });

    let command = action.command;
    if (this.mode === 'step') {
      const decision = await new Promise((resolve) => {
        this.decision = { resolve };
        this.h.onProposal?.({ command, why: action.why });
      });
      if (!this.running) return;
      if (!decision.approve) {
        const msg = `The player did not let you do '${command}'.` +
          (decision.note ? ` They said: ${decision.note}` : '');
        this.pendingText.push(msg);
        this.h.onInfo?.({ level: 'warn', text: 'Move rejected.' });
        return;
      }
      if (decision.command && decision.command !== command) {
        this.pendingText.push(`(The player changed your command '${command}' to '${decision.command}'.)`);
        command = decision.command;
      }
    }

    await this.execute(command);
  }

  /** Fold whatever is falling out of the window into the digest. */
  compressHistory() {
    if (this.history.length > this.historyKeep) {
      let start = this.history.length - this.historyKeep;
      if (this.history[start]?.role === 'assistant') start += 1;   // never open on a reply
      this.history = this.history.slice(start);
    }
    // The turns still inside the window are sent verbatim; everything before them is the digest.
    const keepTurns = Math.floor(this.historyKeep / 2);
    const older = this.turnLines.slice(0, Math.max(0, this.turnLines.length - keepTurns));
    this.digest.set(older);
    if (!this._announcedDigest && this.digest.turns > 0) {
      this._announcedDigest = true;
      this.h.onInfo?.({
        level: 'info',
        text: 'Long session: earlier turns are being compressed into a summary so the model keeps the thread without the whole transcript.',
      });
    }
  }

  async askModel(obs) {
    this.history.push({ role: 'user', content: obs });
    // Bounded, but not silently: whatever leaves the window is folded into the digest first.
    this.compressHistory();
    const trimmed = this.history.slice(-this.historyKeep);

    this.h.onThinkingStart?.();
    let reply = '';
    let thought = '';
    this.abort = new AbortController();
    try {
      const out = await chat(providerConfig(this.settings), {
        system: this.system,
        messages: trimmed,
        signal: this.abort.signal,
        onDelta: (piece) => {
          reply += piece;
          this.h.onThinkingDelta?.(piece);
        },
        // Chain of thought goes to the live trace, never into `reply`.
        onThought: (piece) => {
          thought += piece;
          this.h.onThinkingDelta?.(piece);
        },
      });
      this.usage.calls++;
      this.usage.in += out.usage.in || 0;
      this.usage.out += out.usage.out || 0;
      this.h.onUsage?.(this.usage);
      if (!reply) reply = out.text || '';
      if (!reply) {
        // A thinking model that spent the whole budget reasoning answered nothing. Its
        // reasoning often already contains the command, so look there before failing.
        const seen = out.reasoning || thought;
        if (seen) {
          this.h.onInfo?.({ level: 'warn', text: 'The model spent its reply thinking and never answered; looking for a command in its reasoning.' });
          reply = seen;
        }
      }
      if (!reply) return { error: 'the model returned nothing' };
      this.history.push({ role: 'assistant', content: reply });
      return parseAction(reply);
    } catch (err) {
      if (err.name === 'AbortError') return { error: 'aborted' };
      return { error: err.message };
    } finally {
      this.abort = null;
    }
  }

  async execute(command) {
    const cmd = String(command || '').trim();
    if (!cmd) return;
    const word = cmd.toLowerCase().split(/\s+/)[0];
    if (BLOCKED.has(word)) {
      this.pendingText.push(`> ${cmd}\n[Your command was not sent] ${this.blockedHint(word)}`);
      this.h.onInfo?.({ level: 'warn', text: `Blocked meta-command: ${cmd}` });
      return;
    }

    await this.cooldown();

    this.agentMoves++;
    this.h.onEcho?.(cmd, 'agent');
    let text;
    try {
      text = await this.game.send(cmd);
    } catch (err) {
      this.pendingText.push(`> ${cmd}\n[error] ${err.message}`);
      this.h.onInfo?.({ level: 'error', text: err.message });
      return;
    }
    ({ text } = await this.unstick(text));
    this.afterTurn(cmd, text, 'agent');
    // One line per agent turn, recorded against the output that turn produced, so the digest
    // and the chat window stay in step (see compressHistory).
    this.turnLines.push(turnLine({ command: cmd }, text));
  }

  /**
   * Get out of the interpreter's help menu or a pager, which is not the game and eats commands.
   *
   * Typing HELP in an Inform game opens a menu that wants one key; every command typed at it
   * vanishes, which reads as a frozen game. Pressing its own resume key turns that into a note.
   */
  async unstick(text) {
    const modal = modalScreen(text);
    if (!modal) return { text };
    this.modalEscapes = (this.modalEscapes || 0) + 1;
    const note = `That command opened ${modal.why}, which is not the game: it takes one key and ` +
      `swallows any command typed at it. Do not use HELP or COMMANDS again — read the game's replies.`;
    if (this.modalEscapes > 3) return { text, note };
    let resumed = '';
    try { resumed = await this.game.send(modal.key); } catch { /* the menu is gone either way */ }
    this.pendingText.push(`[${modal.why} — closed with '${modal.key}']`);
    this.warnings.push(note);
    return { text: `${text}\n\n[${modal.why} — closed with '${modal.key}']\n${resumed}` };
  }

  /** Why a meta-verb the app intercepts was not sent, in words the model can use. */
  blockedHint(word) {
    if (word === 'help') {
      return `HELP opens the interpreter's own menu, not this game's: it takes single keys and ` +
        `swallows commands typed at it. Read the room description instead, or try "commands"/"info".`;
    }
    if (word === 'save') return 'Saving is an action: reply {"action":"save","slot":"a","name":"..."} and it spends one token.';
    if (word === 'restore') return 'Restoring is an action: reply {"action":"restore","slot":"a"}. It is free.';
    return `'${word}' is handled by the app, not the game.`;
  }

  /** A command typed by the person, straight into the game. */
  async playerCommand(command) {
    const cmd = String(command || '').trim();
    if (!cmd) return;

    // "save a" / "restore a" are the player's equivalents of the agent's actions, and obey
    // the same token rule; the bare verb is ambiguous and used to slip straight past.
    const slotCmd = cmd.match(/^(save|restore)\s+([abc])\b\s*(.*)$/i);
    if (slotCmd) {
      this.playerMoves++;
      this.h.onEcho?.(cmd, 'player');
      const name = String(slotCmd[3] || '').trim().replace(/^["'`\u2018\u201c]|["'`\u2019\u201d]$/g, '').trim();
      if (slotCmd[1].toLowerCase() === 'save') await this.saveSlot(slotCmd[2].toLowerCase(), name);
      else await this.restoreSlot(slotCmd[2].toLowerCase());
      return;
    }
    const word = cmd.toLowerCase().split(/\s+/)[0];
    if (BLOCKED.has(word)) {
      const hint = this.blockedHint(word);
      this.pendingText.push(`> ${cmd}   (typed by the player)\n[Not sent] ${hint}`);
      this.h.onInfo?.({ level: 'warn', text: hint });
      return;
    }

    this.playerMoves++;
    this.h.onEcho?.(cmd, 'player');
    let text;
    try {
      text = await this.game.send(cmd);
    } catch (err) {
      this.h.onInfo?.({ level: 'error', text: err.message });
      return;
    }
    ({ text } = await this.unstick(text));
    this.afterTurn(cmd, text, 'player');
  }

  afterTurn(cmd, text, by) {
    const prevScore = this.score;
    const before = this.rooms.length;
    this.applyStatus(text);

    // Sticky until RESTART: a later turn that does not re-detect the ending must not convince us
    // the game is playable again. The restart must clear it whoever typed it — and it has to be
    // cleared explicitly, or the flag announces a finished game for the rest of the session.
    const restarting = /^restart( game)?$/i.test(cmd.trim());
    if (restarting) {
      this.gameEnded = false;
      this.endPrompt = null;
      this.inventory = [];
      this.inventoryStale = true;
      this.inventoryConfirmed = false;
    } else if (isEnding(text)) {
      this.gameEnded = true;
      this.endPrompt = endPromptOf(text) || this.endPrompt;
      const ending = this.noteEnding(text);
      if (ending) {
        const kind = ending.won ? 'win' : 'loss';
        this.h.onInfo?.({ level: ending.won ? 'good' : 'error',
          text: `Ending E${ending.n} recorded (${kind}): ${ending.line}` });
        if (this.endingsMode === 'all') {
          this.pendingText.push(`That was ending E${ending.n} (${kind}) and it is now recorded. ` +
            `This run is hunting endings: RESTART and take a different path — a game that ends one ` +
            `way usually ends several. You have found ${this.endings.length} so far.`);
        } else if (ending.won) {
          this.stop(`ending E${ending.n} (win): ${ending.line}`);
          return;
        }
      } else {
        this.h.onInfo?.({ level: 'error', text: 'The game has ended (a death or a victory).' });
      }
    }

    const inv = trackInventory(this.inventory, cmd, text);
    this.inventory = inv.list;
    this.inventoryStale = inv.stale;
    if (/^(i|inv|inventory|take inventory)$/i.test(cmd.trim())) this.inventoryConfirmed = true;
    else if (inv.stale) this.inventoryConfirmed = false;

    const prefix = by === 'player' ? `> ${cmd}   (typed by the player)\n` : `> ${cmd}\n`;
    this.pendingText.push(prefix + text);
    this.h.onState?.(this.stateView());

    const scoreDelta = (this.score ?? 0) - (prevScore ?? 0);
    const newRoom = this.rooms.length > before;
    if (scoreDelta > 0 || newRoom) this.lastProgressMove = this.agentMoves;
    if (scoreDelta > 0) {
      // A point buys a save token when saves are earned, same as the terminal app.
      const had = this.saves.tokens;
      if (this.savesMode === 'earned') this.saves.tokens = Math.min(this.saves.max, this.saves.tokens + 1);
      this.h.onInfo?.({ level: 'good', text: `Score +${scoreDelta} → ${this.score}${this.saves.tokens > had ? ' · save token earned' : ''}` });
    }
    // Every five rooms mapped earns one too.
    const earned = Math.floor(this.rooms.length / 5);
    while (this.saves.roomsAwarded < earned) {
      this.saves.roomsAwarded += 1;
      const had = this.saves.tokens;
      if (this.savesMode === 'earned') this.saves.tokens = Math.min(this.saves.max, this.saves.tokens + 1);
      if (this.saves.tokens > had) this.h.onInfo?.({ level: 'good', text: `Five rooms mapped · save token earned` });
    }

    if (by === 'agent') this.checkLoops(cmd, text);
    this.lastActionAt = Date.now();
  }

  applyStatus(text) {
    const st = this.game.io?.status;
    if (st?.location && st.location !== 'Unknown') {
      this.setRoom(st.location);
    } else if (text) {
      const guessed = guessRoom(text);
      if (guessed) this.setRoom(guessed);
    }
    if (Number.isFinite(st?.score)) this.score = st.score;
    // V3 gives a real move count; otherwise count what has been played here.
    this.moves = Number.isFinite(st?.turns) ? st.turns : this.agentMoves + this.playerMoves;
  }

  setRoom(name) {
    this.room = name;
    if (!this.rooms.includes(name)) this.rooms.push(name);
  }

  checkLoops(cmd, text) {
    // A new room or a point is the game saying something changed; a loop is only a loop while it
    // does not.
    if (this.room !== this.loopRoom || this.score !== this.loopScore) {
      this.loopTurns = [];
      this.loopLevel = 0;
    }
    this.loopRoom = this.room;
    this.loopScore = this.score;
    this.loopTurns = [...this.loopTurns, { cmd: String(cmd), text: String(text || '') }].slice(-12);

    const note = repeatNote(this.loopTurns);
    if (note) {
      this.warnings.push(note.text);
      if (note.level > this.loopLevel) {
        this.loopLevel = note.level;
        this.h.onInfo?.({
          level: note.level >= 3 ? 'error' : 'warn',
          text: note.level >= 3
            ? `${note.count} turns of '${note.cmd}' — the AI has been told to do something else.`
            : `The AI is repeating itself: ${note.count} turns of '${note.cmd}', same answer.`,
        });
      }
    }

    const lock = answerLockNote(this.loopTurns);
    if (lock && lock.text !== this.answerLock) {
      this.answerLock = lock.text;
      this.warnings.push(lock.text);
      this.h.onInfo?.({ level: 'warn', text: 'The game gives the same answer whatever the AI types.' });
    }

    const stall = this.settings.stallMoves || 40;
    if (this.agentMoves - this.lastProgressMove >= stall) {
      this.lastProgressMove = this.agentMoves;
      this.warnings.push(
        `No new rooms or points in the last ${stall} moves. Review your notes and map, ` +
        `and try unexplored exits or unsolved puzzles.`);
    }
  }

  /** Save into one of the three slots; costs a token when saves are earned. */
  async saveSlot(slot, name = '') {
    const label = slot.toUpperCase();
    const named = String(name || '').trim().slice(0, 60);
    // A save taken at the end-of-game prompt is a photograph of the death screen: restoring it
    // lands you back at the menu with no way out. Refuse it before it costs a token.
    if (this.gameEnded) {
      const why = 'the game has ended — a save now would only remember the death screen. Type RESTART to play again.';
      this.pendingText.push(`[Could not save: ${why}]`);
      this.h.onInfo?.({ level: 'warn', text: `Save refused: ${why}` });
      return;
    }
    if (this.savesMode === 'off') {
      this.pendingText.push('Saving is turned off for this game. Play it out.');
      this.h.onInfo?.({ level: 'warn', text: 'Saving is off for this game.' });
      return;
    }
    if (this.savesMode === 'earned' && this.saves.tokens <= 0) {
      this.pendingText.push(`You have no save tokens left. Scoring a point or finding five new rooms earns one; there is no other way to save.`);
      this.h.onInfo?.({ level: 'warn', text: `No save tokens — slot ${label} not written.` });
      return;
    }
    await this.game.saveToSlot(slot, { room: this.room, moves: this.moves, score: this.score,
      gameOver: this.gameEnded, name: named });
    // Charge only for a slot that actually contains an image: an interpreter that refused the
    // save (a prompt, a broken game) used to cost a token and leave the slot empty.
    const written = this.game.slotList().find((s) => s.slot === slot)?.filled;
    if (!written) {
      this.pendingText.push(`[The game did not write slot ${label} — nothing was saved, and no token was spent.]`);
      this.h.onInfo?.({ level: 'warn', text: `Slot ${label} was not written (the game refused the save).` });
      return;
    }
    if (this.savesMode === 'earned') this.saves.tokens -= 1;
    this.saves.made += 1;
    const meta = this.game.slotInfo(slot);
    const left = this.savesMode === 'earned' ? ` ${this.saves.tokens} token${this.saves.tokens === 1 ? '' : 's'} left.` : '';
    this.h.onInfo?.({
      level: 'good',
      text: `Saved to ${label}${named ? ` "${named}"` : ''}${meta?.room ? ` — ${meta.room}` : ''}.${left}`,
    });
    this.pendingText.push(`[You saved to slot ${label}${named ? ` ("${named}")` : ''}` +
      `${meta?.room ? ` in ${meta.room}` : ''}.${left}]`);
    this.turnLines.push(`SAVE ${label}${named ? ` "${named}"` : ''}${meta?.room ? ` — ${meta.room}` : ''}`);
    this.h.onState?.(this.stateView());
  }

  /** Come back to a slot. Free, and the state we remembered is replaced by the slot's. */
  async restoreSlot(slot) {
    const label = slot.toUpperCase();
    const info = this.game.slotList().find((s) => s.slot === slot);
    if (!info || !info.filled) {
      this.pendingText.push(`Slot ${label} is empty. Save into it first.`);
      this.h.onInfo?.({ level: 'warn', text: `Slot ${label} is empty.` });
      return;
    }
    await this.game.restoreSlot(slot);
    this.saves.restores += 1;

    // The world moved backwards; everything we inferred afterwards is now wrong. The slot
    // carries what the room and score were, which is the web equivalent of the terminal's
    // state snapshot.
    const meta = info.meta || {};
    if (meta.room) this.setRoom(meta.room);
    if (Number.isFinite(meta.score)) this.score = meta.score;
    if (Number.isFinite(meta.moves)) this.moves = meta.moves;
    // Slots written before this build could be a death screen; say so rather than letting the
    // agent discover it by watching every command get rejected.
    this.gameEnded = !!meta.gameOver;
    this.inventoryStale = true;      // the world rewound; what we were carrying may differ
    this.inventoryConfirmed = false;
    if (this.gameEnded) {
      const why = `Slot ${label} was saved after the game had ended, so you are back at the ` +
        `end-of-game prompt and cannot play from here. Type RESTART to start again.`;
      this.warnings.push(why);
      this.pendingText.push(`[${why}]`);
    }
    this.warnings.push(`You restored slot ${label}. Everything after that save did not happen; ` +
      `your notes and map may describe things you have not done yet, and your INVENTORY line may ` +
      `be wrong — type INVENTORY if it matters.`);
    this.h.onInfo?.({
      level: 'good',
      text: `Restored ${label}${meta.room ? ` — back in ${meta.room}` : ''}.`,
    });
    this.pendingText.push(`[You restored slot ${label}${meta.room ? ` (${meta.room})` : ''}. Restoring is free; ${this.saves.tokens} save token(s) still held.]`);
    this.turnLines.push(`RESTORE ${label}${meta.room ? ` — ${meta.room}` : ''}`);
    this.h.onState?.(this.stateView());
  }

  /** Cool-down: the slowest part of the promise that the agent won't run away. */
  async cooldown() {
    const seconds = Number(this.settings.cooldown || 0);
    if (!(seconds > 0)) return;
    const waitMs = seconds * 1000 - (Date.now() - this.lastActionAt);
    if (waitMs <= 0) return;
    const until = Date.now() + waitMs;
    while (this.running) {
      const left = until - Date.now();
      if (left <= 0) break;
      this.h.onCooldown?.({ secondsLeft: left / 1000, total: seconds });
      await sleep(Math.min(200, left));
    }
    this.h.onCooldown?.({ secondsLeft: 0, total: seconds });
  }
}
