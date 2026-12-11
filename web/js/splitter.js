// The rule between the panes: drag it, or tap it to hand the frame to one pane.
//
// The frame itself is CSS. This knows only the axis (from layout.js) and the value, which it keeps
// on #layout as --split so the grid can use it without a second source of truth.

import { DEFAULT_SPLIT, readSplit, writeSplit, clampSplit, snapSplit } from './layout.js';

export function mountSplitter({ layout, splitter, onTap }) {
  const axis = () => (layout.dataset.axis === 'cols' ? 'cols' : 'rows');
  const split = () => {
    const v = parseFloat(layout.style.getPropertyValue('--split'));
    return Number.isFinite(v) ? v : (DEFAULT_SPLIT[axis()] ?? DEFAULT_SPLIT.rows);
  };
  const paint = (v) => {
    layout.style.setProperty('--split', String(v));
    splitter.setAttribute('aria-valuenow', String(Math.round(v * 100)));
  };
  const set = (v, snap = false) => {
    const value = snap ? snapSplit(clampSplit(v)) : clampSplit(v);
    paint(value);
    return value;
  };
  const pointToSplit = (e) => {
    const box = layout.getBoundingClientRect();
    if (axis() === 'cols') return box.width ? (e.clientX - box.left) / box.width : 0.5;
    return box.height ? (e.clientY - box.top) / box.height : 0.5;
  };

  let drag = null;

  splitter.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    drag = { id: e.pointerId, x: e.clientX, y: e.clientY, moved: false, value: split() };
    splitter.setPointerCapture(e.pointerId);
    splitter.dataset.dragging = '';
    e.preventDefault();
  });

  splitter.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) > 4) drag.moved = true;
    if (!drag.moved) return;
    drag.value = set(pointToSplit(e));
  });

  splitter.addEventListener('pointerup', (e) => {
    if (!drag || e.pointerId !== drag.id) return;
    const { moved, value } = drag;
    drag = null;
    delete splitter.dataset.dragging;
    try { splitter.releasePointerCapture(e.pointerId); } catch { /* already gone */ }
    if (moved) {
      writeSplit(axis(), set(value, true));
    } else {
      onTap?.();                       // a tap is not a drag: it hands the frame over
    }
  });

  splitter.addEventListener('pointercancel', () => {
    drag = null;
    delete splitter.dataset.dragging;
  });

  splitter.addEventListener('keydown', (e) => {
    const a = axis();
    const step = e.shiftKey ? 0.1 : 0.02;
    const down = a === 'cols' ? 'ArrowLeft' : 'ArrowUp';
    const up = a === 'cols' ? 'ArrowRight' : 'ArrowDown';
    if (e.key === down || e.key === up) {
      e.preventDefault();
      writeSplit(a, set(split() + (e.key === up ? step : -step)));
    } else if (e.key === 'Home' || e.key === 'End') {
      e.preventDefault();
      writeSplit(a, set(e.key === 'Home' ? 0.25 : 0.75, true));
    } else if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      onTap?.();
    }
  });

  // Rotation and a fold opening both change the axis under the rule; the ratio is per axis.
  layout.addEventListener('layoutchange', () => {
    const a = axis();
    splitter.setAttribute('aria-orientation', a === 'cols' ? 'vertical' : 'horizontal');
    paint(readSplit(a));
  });

  const a = axis();
  splitter.setAttribute('aria-orientation', a === 'cols' ? 'vertical' : 'horizontal');
  splitter.setAttribute('aria-valuemin', '15');
  splitter.setAttribute('aria-valuemax', '85');
  paint(split());
}
