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

/** What the game said, when the player asked it directly. */
export function parseInventory(text) {
  const body = String(text || '');
  if (EMPTY.test(body)) return [];
  const items = [];
  for (const raw of body.split(/\n/)) {
    const line = raw.trim().replace(/\.$/, '');
    if (!line) continue;
    if (/^(you are carrying|you have|you'?re carrying)/i.test(line)) continue;
    if (/^[-•*]/.test(line) || /^\s{2,}\S/.test(raw)) items.push(line.replace(/^[-•*]\s*/, '').trim());
  }
  if (!items.length) {
    const m = body.match(/(?:carrying|you have)\s*:?\s*(.+)/i);
    if (m) {
      return m[1].split(/,|\band\b/).map((p) => p.trim().replace(/[.\s]+$/, '')).filter(Boolean);
    }
  }
  return items;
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
