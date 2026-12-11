// Which frame the app is in, and how much of it the game gets.
//
// CSS owns the pixels (the breakpoints live in styles.css and a test keeps the two in step); this
// module owns the *decision* — because the separator needs to know its axis, and the ratio has to
// survive a rotation — plus the storage that makes the default a default rather than a constant.

export const QUERIES = {
  segH: '(horizontal-viewport-segments: 2)',   // a vertical hinge: two screens side by side
  segV: '(vertical-viewport-segments: 2)',     // a horizontal hinge: one screen above the other
  three: '(min-width: 1200px)',
  two: '(min-width: 1000px)',
  cols: '(min-width: 640px)',
};

// Game share of the stage. A phone in portrait gives the game a little more; anything wide enough
// for two columns is roughly half and half, because the AI log needs the lines.
export const DEFAULT_SPLIT = { rows: 0.58, cols: 0.55 };
export const MIN_SPLIT = 0.15;
export const MAX_SPLIT = 0.85;
const SNAPS = [0.25, 0.35, 0.5, 0.58, 0.65, 0.75];

export function frameFor({ segH = false, segV = false, width = 0 } = {}) {
  if (segH) return { layout: 'stage', axis: 'cols', hinge: 'vertical' };
  if (segV) return { layout: 'stage', axis: 'rows', hinge: 'horizontal' };
  if (width >= 1200) return { layout: 'desktop' };
  if (width >= 1000) return { layout: 'desktop-two' };
  if (width >= 640) return { layout: 'stage', axis: 'cols' };
  return { layout: 'stage', axis: 'rows' };
}

export const clampSplit = (v) => Math.min(MAX_SPLIT, Math.max(MIN_SPLIT, Number(v) || 0));

export function snapSplit(v) {
  return SNAPS.reduce((best, s) => (Math.abs(s - v) < Math.abs(best - v) ? s : best), SNAPS[0]);
}

const key = (axis) => `lpif.split.${axis}`;

export function readSplit(axis) {
  try {
    const raw = sessionStorage.getItem(key(axis));
    const v = raw === null ? NaN : Number(raw);
    return Number.isFinite(v) ? clampSplit(v) : (DEFAULT_SPLIT[axis] ?? DEFAULT_SPLIT.rows);
  } catch {
    return DEFAULT_SPLIT[axis] ?? DEFAULT_SPLIT.rows;
  }
}

export function writeSplit(axis, v) {
  try { sessionStorage.setItem(key(axis), String(clampSplit(v))); } catch { /* private mode */ }
}

/** The frame right now, from the live media queries. */
export function currentFrame(width = window.innerWidth) {
  const mq = (q) => window.matchMedia(q).matches;
  return frameFor({ segH: mq(QUERIES.segH), segV: mq(QUERIES.segV), width });
}

/**
 * Write the frame's axis and split onto #layout. Called on boot, on resize, on rotation and when a
 * fold opens or closes — never on a timer, and never touching the game.
 */
export function applyLayout(el = document.getElementById('layout')) {
  if (!el) return null;
  const frame = currentFrame();
  if (frame.axis) {
    el.dataset.axis = frame.axis;
    el.dataset.hinge = frame.hinge || '';
    el.style.setProperty('--split', String(readSplit(frame.axis)));
  } else {
    delete el.dataset.axis;
    delete el.dataset.hinge;
    el.style.removeProperty('--split');
  }
  el.dispatchEvent(new CustomEvent('layoutchange', { detail: frame, bubbles: true }));
  return frame;
}
