// Z-machine session: an I/O adapter whose readLine() promise is what turns the
// VM into something an agent can drive a turn at a time.
//
// The engine is `zmachine` (MIT, zero deps) — a prebuilt self-contained ESM
// bundle, so there is no build step in this app.

import { ZMachine } from '../vendor/zmachine/zmachine.esm.min.js';

const SAVE_PREFIX = 'lpif.save.';

/** Three slots, as in the terminal app. A slot is a memory image plus what it looked like. */
export const SAVE_SLOTS = ['a', 'b', 'c'];

const saveKey = (gameId, slot) => `${SAVE_PREFIX}${gameId}.${slot}`;

function b64FromBytes(bytes) {
  let s = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    s += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(s);
}

function bytesFromB64(b64) {
  const raw = atob(b64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
  return out;
}

/**
 * The adapter. Everything the Z-machine asks for lands here; the session below
 * decides when to feed it and reads the text it produced.
 */
class BrowserIO {
  constructor(session) {
    this.s = session;
    this.buffer = '';
    this.upper = '';
    this.currentWindow = 0;
    this.version = 3;
    this.quitFlag = false;
    this.status = null;
    this.bufferMode = true;
    this.style = 0;
    this.cursor = { line: 1, column: 1 };
  }

  initialize(version) { this.version = version; this.currentWindow = 0; }

  print(text) {
    if (this.currentWindow === 0) {
      this.buffer += text;
      this.s.onOutput(text);
    } else {
      this.upper += text;
      this.s.onUpper?.(this.upper);
    }
  }
  printLine(text) { this.print(text + '\n'); }
  newLine() { this.print('\n'); }

  /** Called by the VM when it wants a command: this is a turn boundary. */
  readLine(maxLength) {
    this._charsSinceCommand = 0;
    return new Promise((resolve) => {
      this.s._onTurnEnd();                    // hand over the finished turn's text
      this.s._lineResolve = (value) => {
        const text = String(value ?? '');
        resolve({ text: text.slice(0, Math.max(0, maxLength || 255)), terminator: 13 });
      };
    });
  }

  /**
   * Single-key prompts ("press SPACE", menus).
   *
   * Always yields to the event loop: a menu that reads keys in a loop answered instantly and without
   * yielding freezes the page (the Inform help screen paged through its subjects for ever, and the
   * tab stopped responding — a live reproduction). After a dozen keys with no command prompt, answer
   * with 'q', which every Inform menu treats as "resume the game", so a stuck menu cannot hold the
   * interpreter hostage.
   */
  async readChar(timeout) {
    await new Promise((r) => setTimeout(r, timeout && timeout > 0 ? 15 : 0));
    this._charsSinceCommand = (this._charsSinceCommand || 0) + 1;
    if (this._charsSinceCommand === 12) return 113;      // 'q' — resume
    return 13;                                           // RETURN
  }

  setWindow(n) { this.currentWindow = n; }
  splitWindow(lines) { if (lines > 0) this.upper = ''; }
  eraseWindow(n) {
    if (n === -1) { this.buffer = ''; this.upper = ''; this.currentWindow = 0; }
    else if (n === -2) { this.buffer = ''; this.upper = ''; }
    else if (n === 0) this.buffer = '';
    else if (n === 1) this.upper = '';
  }
  eraseLine() { /* cosmetic only */ }
  setCursor(line, column) { this.cursor = { line, column }; }
  getCursor() { return { ...this.cursor }; }
  setTextStyle(style) { this.style = style; }
  setBufferMode(mode) { this.bufferMode = mode; }
  getBufferMode() { return this.bufferMode; }
  setForegroundColor() {}
  setBackgroundColor() {}
  setOutputStream() {}
  setInputStream() {}
  soundEffect() {}
  verify() { return true; }

  showStatusLine(location, score, turns, isTime) {
    this.status = { location, score, turns, isTime };
    this.s.onStatus?.(this.status);
  }

  quit() { this.quitFlag = true; this.s.onQuit?.(); }
  restart() { this.s.onRestart?.(); }

  async save(bytes) {
    const slot = this.s._slot || 'a';
    try {
      localStorage.setItem(saveKey(this.s.gameId, slot), b64FromBytes(bytes));
      // What the slot looked like, so the list can say more than "A". The game's status line
      // is authoritative when there is one; V5+ has none, so the agent's tracked state fills in.
      const st = this.status || {};
      const ctx = this.s._saveContext || {};
      // Everything the caller passed in is kept: this was written field by field, so `name` and
      // `gameOver` — the two the UI and the restore warning actually read — were silently dropped.
      localStorage.setItem(`${saveKey(this.s.gameId, slot)}.meta`, JSON.stringify({
        ...ctx,
        at: Date.now(),
        name: String(ctx.name || '').slice(0, 60) || undefined,
        gameOver: !!ctx.gameOver,
        room: st.location || ctx.room || null,
        moves: Number.isFinite(st.turns) ? st.turns : (Number.isFinite(ctx.moves) ? ctx.moves : null),
        score: Number.isFinite(st.score) ? st.score : (Number.isFinite(ctx.score) ? ctx.score : null),
        bytes: bytes.length,
      }));
      return true;
    } catch { return false; }
  }

  async restore() {
    const raw = localStorage.getItem(saveKey(this.s.gameId, this.s._slot || 'a'));
    return raw ? bytesFromB64(raw) : null;
  }
}

export class Game {
  constructor({ onOutput, onStatus, onQuit, onRestart, onError } = {}) {
    this.onOutput = onOutput || (() => {});
    this.onStatus = onStatus || (() => {});
    this.onQuit = onQuit || (() => {});
    this.onRestart = onRestart || (() => {});
    this.onError = onError || (() => {});

    this.bytes = null;
    this.gameId = null;
    this.zm = null;
    this.io = null;

    this.turns = [];      // finished turns nobody has consumed yet
    this.waiters = [];    // resolvers waiting for the next finished turn
    this._lineResolve = null;
    this.waiting = false; // true when the VM is blocked asking for a command
    this.finished = false;
  }

  get version() { return this.zm?.version ?? null; }

  async load(bytes, { id, name }) {
    this.bytes = bytes;
    this.gameId = id || 'adhoc';
    this.gameName = name || id || 'game';
    this.turns = [];
    this.waiters = [];
    this._lineResolve = null;
    this.waiting = false;
    this.finished = false;

    this.io = new BrowserIO(this);
    this.zm = ZMachine.load(bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes), this.io);
    this.io.initialize(this.zm.version);

    // run() only returns when the game quits or halts; it blocks on readLine.
    this.zm.run().then(() => {
      this.finished = true;
      this._flushWaiters('');
    }).catch((err) => {
      this.finished = true;
      this.onError(err);
      this._flushWaiters('');
    });

    return this.takeTurn();   // the opening screen is the first turn's output
  }

  _flushWaiters(text) {
    const w = this.waiters; this.waiters = [];
    for (const r of w) r(text);
  }

  /** Called by the adapter at every input request: the turn is complete. */
  _onTurnEnd() {
    const text = this.io.buffer;
    this.io.buffer = '';
    this.waiting = true;
    const waiter = this.waiters.shift();
    if (waiter) waiter(text);
    else this.turns.push(text);
  }

  /** Resolve when a turn finishes; returns its text. */
  takeTurn() {
    if (this.turns.length) return Promise.resolve(this.turns.shift());
    if (this.finished) return Promise.resolve('');
    return new Promise((resolve) => this.waiters.push(resolve));
  }

  /** Feed one command to the game and return the text it produced. */
  async send(command) {
    if (this.finished) throw new Error('The game has ended. Restart it to keep playing.');
    if (!this._lineResolve) {
      // VM is between turns (rare); give it a moment to ask for input.
      const started = Date.now();
      while (!this._lineResolve && !this.finished && Date.now() - started < 4000) {
        await new Promise((r) => setTimeout(r, 20));
      }
      if (!this._lineResolve) throw new Error('The game is not accepting input right now.');
    }
    const resolve = this._lineResolve;
    this._lineResolve = null;
    this.waiting = false;
    resolve(command);
    return this.takeTurn();
  }

  async restart() {
    if (!this.bytes) throw new Error('No game loaded');
    return this.load(this.bytes, { id: this.gameId, name: this.gameName });
  }

  // ---------------------------------------------------------------- saves
  //
  // The Z-machine's own SAVE and RESTORE opcodes are the only route to a memory image, so
  // these send the verb and let BrowserIO answer. No filename prompt: the VM calls save()
  // with its own bytes and reads them back from the slot when told to restore.

  async saveToSlot(slot, context = {}) {
    this._slot = slot;
    this._saveContext = context;
    try { return await this.send('save'); } finally { this._slot = null; this._saveContext = null; }
  }

  async restoreSlot(slot) {
    this._slot = slot;
    try { return await this.send('restore'); } finally { this._slot = null; }
  }

  slotInfo(slot) {
    try {
      const raw = localStorage.getItem(`${saveKey(this.gameId, slot)}.meta`);
      return raw ? JSON.parse(raw) : null;
    } catch { return null; }
  }

  slotList() {
    return SAVE_SLOTS.map((slot) => ({
      slot,
      meta: this.slotInfo(slot),
      filled: !!localStorage.getItem(saveKey(this.gameId, slot)),
    }));
  }

  clearSlot(slot) {
    localStorage.removeItem(saveKey(this.gameId, slot));
    localStorage.removeItem(`${saveKey(this.gameId, slot)}.meta`);
  }

  get canRestore() {
    return this.slotList().some((s) => s.filled);
  }
}
