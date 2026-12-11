// Repetition is how a run dies: the model offers the same command, the game answers the same thing,
// and every turn looks reasonable on its own. The terminal app has warned about this since early on;
// this is the same idea with three changes the old key could not make:
//
//   * containment, not equality — a game that appends a random sentence ("A red minivan roars
//     past.") to the same answer still counts as the same answer;
//   * cycles count — A, B, A, B is the commonest stuck pattern (pacing between two rooms), and no
//     single command ever repeats three times in it;
//   * it escalates — suggest at three, insist at six, instruct at ten.
//
// Python mirrors this in ifagent/loops.py. The tables of cases in web/test/loops.test.mjs and
// tests/test_loops.py are the same on purpose: keep them that way.

const norm = (s) => String(s || '').toLowerCase().replace(/\s+/g, ' ').trim();

function trigrams(s) {
  const set = new Set();
  for (let i = 0; i + 3 <= s.length; i += 1) set.add(s.slice(i, i + 3));
  return set;
}

/** Character-trigram containment: "the same answer, one sentence longer" scores ~0.9 (Jaccard: 0.4). */
export function similarity(a, b) {
  const A = trigrams(norm(a));
  const B = trigrams(norm(b));
  if (!A.size || !B.size) return 0;
  let hit = 0;
  for (const t of A) if (B.has(t)) hit += 1;
  return hit / Math.min(A.size, B.size);
}

const firstLine = (text) => String(text || '').split('\n').map((l) => l.trim()).find(Boolean) || '';

/** How many turns the end of the history repeats, allowing a period of 1 (straight) or 2 (A,B,A,B). */
function runLength(turns, period, similar) {
  let pairs = 0;
  for (let i = turns.length - 1; i >= period; i -= 1) {
    const a = turns[i];
    const b = turns[i - period];
    if (norm(a.cmd) !== norm(b.cmd)) break;
    if (similarity(a.text, b.text) < similar) break;
    pairs += 1;
    if (pairs + period >= 12) break;          // ten is the instruction; no need to count further
  }
  return pairs ? pairs + period : 0;
}

export const LEVEL_AT = { warn: 3, insist: 6, instruct: 10 };

export function noteText(level, { cmd, count, quote, cycle }) {
  const what = cycle ? `You have gone back and forth between '${cmd}' for ${count} turns`
    : `You have typed '${cmd}' ${count} turns running`;
  if (level >= 3) {
    return `${count} turns of '${cmd}' and the same answer every time. Stop typing '${cmd}'. ` +
      'Do something else now: examine something in the room, try an exit you have not used, read ' +
      `your notebook, or answer whatever the game is asking (COMMANDS lists what it knows). The next ` +
      `'${cmd}' is a wasted turn.`;
  }
  if (level === 2) {
    return `That is ${count} turns of '${cmd}' with the same answer. Waiting again will not change ` +
      'it: look at what is in front of you — objects you have not examined, exits you have not ' +
      'taken, a prompt you have not answered.';
  }
  return `${what} and the game answered the same thing each time: "${quote}". Try something ` +
    'different — re-read the room, check your notebook, or take an exit you have not tried.';
}

/**
 * The note to put in the model's observation, or null. `turns` is the agent's own turns, oldest
 * first: [{ cmd, text }]. Player-typed turns must not be in it — this is about the model's choices.
 */
export function repeatNote(turns, { similar = 0.85 } = {}) {
  if (!Array.isArray(turns) || turns.length < 3) return null;
  const last = turns[turns.length - 1];
  const prev = turns[turns.length - 2];
  const straight = runLength(turns, 1, similar);
  const cycleRun = norm(last.cmd) !== norm(prev.cmd) ? runLength(turns, 2, similar) : 0;
  const count = Math.max(straight, cycleRun);
  if (count < 3) return null;
  const level = count >= LEVEL_AT.instruct ? 3 : count >= LEVEL_AT.insist ? 2 : 1;
  const note = {
    level, count, cycle: cycleRun > straight,
    cmd: cycleRun > straight ? `${prev.cmd} / ${last.cmd}` : last.cmd,
    quote: firstLine(last.text).slice(0, 120),
  };
  return { ...note, text: noteText(level, note) };
}

/**
 * Three *different* commands, the same answer: the game is asking a question the model is not
 * answering (a death menu, y/n, "press SPACE"). Repeating a guess cannot help; the old web build had
 * no equivalent of this at all.
 */
export function answerLockNote(turns, { similar = 0.9 } = {}) {
  if (!Array.isArray(turns) || turns.length < 3) return null;
  const last3 = turns.slice(-3);
  if (new Set(last3.map((t) => norm(t.cmd))).size < 3) return null;
  const [a, b, c] = last3.map((t) => t.text);
  if (similarity(a, b) < similar || similarity(b, c) < similar) return null;
  return { level: 2, text: 'The game gives the same answer whatever you type: "' +
    `${firstLine(c).slice(0, 120)}". Typing another guess will not help — answer the question it is ` +
    'showing, or type RESTART.' };
}
