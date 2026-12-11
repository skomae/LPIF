// The notebook: the agent's short numbered list of things it must not forget. Kept in its own
// module, with no imports, so it can be tested in node without a browser or a game.
//
// Mirrors ifagent/state.py: up to eight short lines, replaced whole or edited by add/drop. The
// list belongs to the player, not the game — RESTART and RESTORE leave it alone.

export const NOTEBOOK_MAX = 8;
export const NOTEBOOK_ITEM = 120;

/** One line: whitespace collapsed, truncated with an ellipsis, never empty. */
export function cleanItem(raw) {
  const text = String(raw ?? '').replace(/\s+/g, ' ').trim();
  if (!text) return '';
  return text.length > NOTEBOOK_ITEM ? `${text.slice(0, NOTEBOOK_ITEM - 1).trimEnd()}…` : text;
}

/** A model may send an array, a pipe/newline-separated string, or a single value. */
export function asItems(value) {
  if (value === undefined || value === null || typeof value === 'object' && !Array.isArray(value)) return null;
  const parts = Array.isArray(value) ? value : String(value).split(/\s*\|\s*|\n/);
  const out = parts.map((p) => String(p ?? '')).filter((p) => p.trim());
  return out.length ? out : null;
}

/**
 * Apply one turn's notebook edit.
 *
 * A replacement wins over add/drop in the same turn, so there is one authoritative answer. Adding
 * to a full page is refused rather than evicting an old line: the oldest line is usually the reason
 * any of them were written, and losing it silently is how a notebook stops being worth reading.
 *
 * Returns the new list plus what was ignored, so the caller can tell the model.
 */
export function applyNotebook(current, { replace, add, drop } = {}) {
  let list = [...(current || [])];
  const dropped = [];
  const refused = [];
  const unmatched = [];

  if (replace) {
    list = [];
    for (const raw of replace) {
      const item = cleanItem(raw);
      if (!item || list.includes(item)) continue;
      if (list.length >= NOTEBOOK_MAX) { refused.push(item); continue; }
      list.push(item);
    }
    return { list, dropped, refused, unmatched, replaced: true };
  }

  for (const ref of drop || []) {
    const text = String(ref ?? '').trim();
    if (!text) continue;
    let index = -1;
    if (/^\d+$/.test(text)) {
      const n = Number(text) - 1;         // numbers are 1-based, as shown in the block
      if (n >= 0 && n < list.length) index = n;
    }
    if (index < 0) index = list.findIndex((item) => item.toLowerCase().includes(text.toLowerCase()));
    if (index < 0) { unmatched.push(ref); continue; }
    dropped.push(...list.splice(index, 1));
  }

  for (const raw of add || []) {
    const item = cleanItem(raw);
    if (!item || list.includes(item)) continue;
    if (list.length >= NOTEBOOK_MAX) { refused.push(item); continue; }
    list.push(item);
  }

  return { list, dropped, refused, unmatched, replaced: false };
}

/**
 * Notebook lines that only repeat what STATE already prints every turn — the map, the room, the
 * inventory. A live run filled its notebook with exactly those, which are re-sent anyway and go
 * stale as soon as the player moves.
 */
export function echoesState(items, { room, inventory } = {}) {
  const out = [];
  for (const item of items || []) {
    const low = String(item).toLowerCase();
    if (low.includes('→') || low.includes('->') || /\b(map|exits?)\b/.test(low)) { out.push(item); continue; }
    const bare = low.replace(/^(?:(?:the|a|an)\s+)?(?:map|room|here|you are)\s*[:\-]\s*/, '').trim();
    if (room && bare.startsWith(String(room).toLowerCase())) { out.push(item); continue; }
    if (inventory && inventory.some((i) => String(i).toLowerCase() === low)) out.push(item);
  }
  return out;
}

/** The numbered block the model sees, or '' when the page is still empty. */
export function renderNotebook(items) {
  if (!items || !items.length) return '';
  const lines = items.map((item, i) => `${i + 1}. ${item}`);
  return `NOTEBOOK (${items.length}/${NOTEBOOK_MAX}, numbered — use notebookAdd / notebookDrop, ` +
         `or notebook to rewrite the list): ${lines.join(' ')}`;
}
