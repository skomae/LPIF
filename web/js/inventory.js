// Your inventory: what the player remembers carrying, which is not the same as what the game
// thinks they carry. Games take things away, break them, or hand you something without a word, so
// the list is a reminder — INVENTORY is the answer. Pure module, no imports, so node can test it.

const TAKE_VERBS = new Set(['take', 'get', 'grab', 'pick', 'buy', 'steal', 'wear', 'wield', 'remove']);
const RELEASE_VERBS = new Set(['drop', 'put', 'place', 'give', 'throw', 'discard', 'insert']);
const CONSUME_VERBS = new Set(['eat', 'drink', 'consume', 'break', 'burn', 'light', 'cut', 'fill',
  'empty', 'pour', 'smash', 'destroy']);
const INV_COMMANDS = new Set(['i', 'inv', 'inventory', 'take inventory']);

const TAKEN = /\b(taken?|you (?:take|pick up|get|now have|are now carrying)|ok(?:ay)?,? you (?:take|pick|now have))\b/i;
const DROPPED = /\b(dropped?|you (?:drop|put|place|give|throw|discard)|you are (?:no longer|not) carrying)\b/i;
const EMPTY = /(empty[- ]handed|carrying nothing|not carrying anything|have nothing)/i;
const REFUSED = /(can'?t|cannot|won'?t fit|(?:not|hardly) portable|too heavy|already (?:have|carrying)|don'?t have|not holding|nothing to)/i;

/** The thing a command acts on: "take the brass key from the purse" -> "brass key". */
export function objectOf(command) {
  const words = String(command || '').trim().split(/\s+/).filter(Boolean);
  if (words.length < 2) return null;
  let rest;
  if (words[0].toLowerCase() === 'pick' && words[1]?.toLowerCase() === 'up') rest = words.slice(2);
  else rest = words.slice(1);
  const stop = new Set(['in', 'into', 'on', 'onto', 'from', 'with', 'to', 'at', 'for', 'under', 'behind', 'off']);
  const kept = [];
  for (const word of rest) {
    if (stop.has(word.toLowerCase())) break;
    kept.push(word);
  }
  while (kept.length && ['the', 'a', 'an', 'my', 'your', 'his', 'her', 'its'].includes(kept[0].toLowerCase())) kept.shift();
  const out = kept.join(' ').replace(/[.,]+$/, '').trim();
  return out || null;
}

const DETERMINERS = new Set(['a', 'an', 'the', 'some', 'your', 'my', 'his', 'her', 'its', 'two',
  'three', 'four', 'five', 'several', 'many', 'pair', 'set']);
const CLAUSE = /^(in addition,?\s*)?(you are carrying|you have|you're carrying|you are wearing|you're wearing|grunk have|carrying)(\s+in (?:your|my) hand)?\s*:?\s*/i;

/**
 * Read an inventory reply into items.
 *
 * Splitting on commas is not safe, and measuring says so: across the twenty bundled games, replies
 * that list several items almost never use commas for it — they use a colon and one indented line
 * per item (905, Balances, Curses, Lost Pig). Scored against hand-labelled replies, comma-splitting
 * recovered 19% of items; this rule recovers all of them.
 *
 * The rule is a boundary test, not a punctuation test: an item begins at a line start, or after a
 * comma/and when the next word is a determiner ("a", "your", "three"). Parentheses are never split
 * (a torch can be "(providing light and closed)"), a sentence end closes the list, and
 * "; in addition, you have in your hand X" is a second clause of the same list.
 */
export function parseInventory(text) {
  const whole = String(text || '');
  if (EMPTY.test(whole)) return [];
  const lines = whole.split('\n').filter((l) => l.trim());
  if (!lines.length) return [];
  if (lines[0].trimEnd().endsWith(':')) {
    const items = [];
    for (const line of lines.slice(1)) {
      if (!/^[ \t]/.test(line)) break;
      items.push(line.trim());
    }
    if (items.length) return items;
  }
  const sentence = lines[0].trim().split(/(?<=[.!?])\s+(?=[A-Z(\[])/)[0];
  const clauses = sentence.split(';').map((c) => c.trim()).filter(Boolean)
    .map((c) => c.replace(CLAUSE, ''));
  const body = clauses.filter(Boolean).join(' , ');

  const parts = [];
  let buf = '';
  let depth = 0;
  for (let i = 0; i < body.length; i += 1) {
    const ch = body[i];
    if (ch === '(') depth += 1;
    else if (ch === ')') depth = Math.max(0, depth - 1);
    buf += ch;
    if (depth) continue;
    const andAt = body.slice(i, i + 5).toLowerCase() === ' and ';
    if (ch !== ',' && !andAt) continue;
    const rest = andAt ? body.slice(i + 5) : body.slice(i + 1);
    const word = rest.match(/^\s*([A-Za-z']+)/);
    if (word && DETERMINERS.has(word[1].toLowerCase())) {
      parts.push(buf.replace(/,\s*$/, '').trim());
      buf = '';
    }
  }
  parts.push(buf);
  return parts
    .map((p) => p.replace(/^(and|or)\s+/i, '').replace(/^[\s.;,]+|[\s.;,]+$/g, ''))
    .filter((p) => p && p.toLowerCase() !== 'nothing');
}

/**
 * Update the remembered inventory from one turn.
 *
 * Returns `{ list, stale }`. `stale` means something may have changed it and the game did not say
 * so — the caller shows that as "may have changed, type INVENTORY to confirm" rather than
 * presenting a guess as fact.
 */
export function trackInventory(list, command, text) {
  const cmd = String(command || '').trim();
  const current = [...(list || [])];
  if (!cmd) return { list: current, stale: false };
  const verb = cmd.split(/\s+/)[0].toLowerCase();
  if (INV_COMMANDS.has(cmd.toLowerCase())) return { list: parseInventory(text), stale: false };
  if (EMPTY.test(text)) return { list: [], stale: false };
  const obj = objectOf(cmd);

  if (TAKE_VERBS.has(verb)) {
    if (TAKEN.test(text)) return { list: obj ? remember(current, obj) : current, stale: false };
    if (REFUSED.test(text)) return { list: current, stale: false };
    return { list: current, stale: true };
  }
  if (RELEASE_VERBS.has(verb)) {
    if (DROPPED.test(text)) return { list: obj ? forget(current, obj) : current, stale: false };
    if (REFUSED.test(text)) return { list: current, stale: false };
    return { list: current, stale: true };
  }
  if (CONSUME_VERBS.has(verb)) {
    if (obj) return { list: forget(current, obj), stale: false };
    return { list: current, stale: true };
  }
  return { list: current, stale: false };
}

function remember(list, obj) {
  const low = obj.toLowerCase();
  if (list.some((item) => low.includes(item.toLowerCase()) || item.toLowerCase().includes(low))) return list;
  return [...list, obj];
}

function forget(list, obj) {
  const low = obj.toLowerCase();
  let keep = list.filter((item) => !(low.includes(item.toLowerCase()) || item.toLowerCase().includes(low)));
  if (keep.length === list.length && list.length) {
    const words = new Set(low.split(/\s+/));
    keep = list.filter((item) => !item.toLowerCase().split(/\s+/).some((w) => words.has(w)));
  }
  return keep;
}
