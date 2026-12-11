// Compression for a long session.
//
// The agent sends a chat history to the model. It cannot grow forever, so turns fall out of the
// window — and until now they fell out silently, which is worse than no history at all: the model
// is told what happened recently and left to assume nothing came before.
//
// This module is the other half: everything that leaves the window is folded into a few compact
// lines ("north → Old Winery") that keep the spine of the game without the prose. It is
// deliberately deterministic — no extra model call, no latency, no chance of a summary inventing
// a room that does not exist. The model's own notes and the STATE block already carry the meaning;
// this carries the events.

/** Longest single line we keep. Enough to identify a place or an action, not enough to bloat. */
const MAX_LINE = 78;

/** Lines kept before the oldest are dropped. Older than this and the count stands in. */
export const DIGEST_MAX = 28;

const stripTags = (s) => String(s || '').replace(/<[^>]+>/g, '');

/**
 * First line of the game's output that says something, shortened.
 *
 * Most games echo what was typed ("  > north") before answering, so the echo, a bare ">"
 * prompt and the command itself are skipped — otherwise every digest line reads "n → > n".
 */
export function outcomeOf(gameText, command = '') {
  let text = stripTags(gameText).replace(/^\s*GAME OUTPUT:\s*/i, '');
  // The observation is several sections joined by blank lines; only the first is the game.
  const cut = text.search(/(?:^|\n)\s*(?:STATE:|EARLIER IN THIS GAME|Player says:|NOTE:)/);
  if (cut >= 0) text = text.slice(0, cut);
  const typed = String(command || '').trim().toLowerCase();
  const lines = text.split('\n').map((l) => l.trim()).filter(Boolean);
  for (let i = 0; i < lines.length; i++) {
    const raw = lines[i];
    const line = raw.replace(/^>+\s*/, '').trim();
    if (!line) continue;                                  // a bare prompt
    if (line.toLowerCase() === typed) continue;            // the command echoed back
    if (/^please give one of the answers above\.?$/i.test(line)) continue;
    // "You are carrying:" is a heading, not an answer — the list under it is the answer.
    if (/:$/.test(line)) {
      const items = lines.slice(i + 1, i + 5)
        .map((l) => l.replace(/^[•\-*>]+\s*/, '').trim())
        .filter((l) => l && l !== '>' && !/:$/.test(l));
      if (items.length) {
        // Add items only while the line still fits, rather than cutting one in half.
        const head = `${line} `;
        let out = head;
        let taken = 0;
        for (const item of items) {
          const candidate = taken ? `${out}, ${item}` : `${out}${item}`;
          if (candidate.length > MAX_LINE - 2) break;
          out = candidate;
          taken += 1;
        }
        if (taken) return taken < items.length ? `${out}, …` : out;
      }
    }
    return line.length < MAX_LINE ? line : `${line.slice(0, MAX_LINE - 1)}…`;
  }
  return '';
}

const END_MENU = /(would you like to (restart|restore)|do you want to (restart|restore)|in that game you scored)/i;
const END_MARK = /\*\*\*+\s*(you have died|you are dead|you died|you have won|you win|the end)[^*]*\*\*\*+/i;

/** The end-of-game question, if the output contains one. */
export function endPromptOf(text) {
  const lines = stripTags(text || '').split('\n').map((l) => l.trim()).filter(Boolean);
  for (let i = lines.length - 1; i >= 0; i--) {
    const line = lines[i];
    if (line.endsWith('?') && /(restart|restore|quit|score)/i.test(line)) return line.slice(0, 200);
  }
  return null;
}

/**
 * Has the game finished? A death or victory banner, or the menu that follows it.
 *
 * The terminal app hit a live failure here: an agent that died, saved the death screen, and then
 * restored into it could not move — every command came back "Please give one of the answers
 * above." Knowing the game has ended is what makes it possible to refuse that save, and to tell
 * the model which words the prompt actually accepts.
 */
const MODALS = [
  // The Inform help menu: N next / P previous / Q resume. It takes one key and eats commands.
  { re: /(N\s*=\s*next subject|Q\s*=\s*resume game|information is available on the following subjects)/i,
    key: 'q', why: "the interpreter's help screen (N next / P previous / Q resume)" },
  { re: /(--\s*more\s*--|\[MORE\]|press (?:any key|space|return) to continue|\(type q to (?:quit|continue)\))/i,
    key: 'q', why: 'a pager' },
];

/** A screen that is not the game and swallows commands, with the key that dismisses it. */
export function modalScreen(text) {
  const body = String(text || '').slice(0, 4000);
  for (const m of MODALS) if (m.re.test(body)) return { key: m.key, why: m.why };
  return null;
}

export function endingKind(text) {
  const body = String(text || '');
  if (/\*\*\*+\s*(you (?:have )?won|you win|you have completed|the end)[^*]*\*\*\*+/i.test(body)) return 'win';
  if (/\b(you (?:have )?(?:died|been killed|are dead)|you are dead|death|you lose|game over)\b/i.test(body)) return 'loss';
  return 'unknown';
}

export function isEnding(text) {
  const body = stripTags(text || '');
  if (!body.trim()) return false;
  return END_MENU.test(body) || END_MARK.test(body) || endPromptOf(body) !== null;
}

/** What the turn did, in one line. `action` is the parsed reply when it is available. */
export function turnLine(action, gameText) {
  if (!action) return null;
  if (action.kind === 'save' || action.kind === 'restore') {
    return `${action.kind.toUpperCase()} ${String(action.slot || 'a').toUpperCase()}`;
  }
  const cmd = String(action.command || '').trim();
  if (!cmd) return null;
  const outcome = outcomeOf(gameText, cmd);
  return outcome ? `${cmd} → ${outcome}` : cmd;
}

/**
 * A bounded list of past turns. Old lines fall off the front and are counted, so the model is
 * told how much it is not seeing instead of being quietly misled about the length of the game.
 */
export class Digest {
  constructor({ max = DIGEST_MAX } = {}) {
    this.max = max;
    this.lines = [];
    this.folded = 0;     // lines that have fallen off the front
    this.turns = 0;      // turns folded in total
  }

  add(line) {
    if (!line) return;
    this.turns += 1;
    this.lines.push(line);
    while (this.lines.length > this.max) {
      this.lines.shift();
      this.folded += 1;
    }
  }

  /** Replace the whole digest with the turns that are now outside the window. */
  set(lines) {
    this.lines = [];
    this.folded = 0;
    this.turns = 0;
    for (const line of lines) this.add(line);
  }

  get size() { return this.turns; }

  text() {
    if (!this.lines.length) return '';
    const head = this.folded
      ? `(${this.folded} earlier turn${this.folded === 1 ? '' : 's'} not listed — ` +
        `ROOM, MAP and NOTES above are current)\n`
      : '';
    return `${head}${this.lines.map((l) => `- ${l}`).join('\n')}`;
  }

  /** What the agent showed the user: no leading count, just the events. */
  toJSON() {
    return { lines: [...this.lines], folded: this.folded, turns: this.turns };
  }

  static from(data) {
    const d = new Digest();
    if (!data) return d;
    d.lines = [...(data.lines || [])];
    d.folded = data.folded || 0;
    d.turns = data.turns || 0;
    return d;
  }
}
