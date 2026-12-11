import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { frameFor, clampSplit, snapSplit, DEFAULT_SPLIT, QUERIES } from '../js/layout.js';

test('the layout decision follows width, hinge and nothing else', () => {
  const cases = [
    [{ width: 320 }, 'stage', 'rows'],
    [{ width: 390 }, 'stage', 'rows'],
    [{ width: 619 }, 'stage', 'rows'],
    [{ width: 640 }, 'stage', 'cols'],
    [{ width: 840 }, 'stage', 'cols'],     // an unfolded fold: the whole point
    [{ width: 999 }, 'stage', 'cols'],
    [{ width: 1000 }, 'desktop-two', undefined],
    [{ width: 1280 }, 'desktop', undefined],
    [{ width: 900, segH: true }, 'stage', 'cols'],   // book posture beats width
    [{ width: 900, segV: true }, 'stage', 'rows'],   // half-folded beats width
  ];
  for (const [input, layout, axis] of cases) {
    const got = frameFor(input);
    assert.equal(got.layout, layout, `layout for ${JSON.stringify(input)}`);
    assert.equal(got.axis, axis, `axis for ${JSON.stringify(input)}`);
  }
});

test('a hinge reports which way it folds', () => {
  assert.equal(frameFor({ width: 900, segH: true }).hinge, 'vertical');
  assert.equal(frameFor({ width: 900, segV: true }).hinge, 'horizontal');
});

test('the split cannot be dragged into nothing, and snaps to thumb-sized stops', () => {
  assert.equal(clampSplit(0), 0.15);
  assert.equal(clampSplit(1), 0.85);
  assert.equal(clampSplit('nonsense'), 0.15);
  assert.equal(snapSplit(0.57), 0.58);
  assert.equal(snapSplit(0.2), 0.25);
  assert.equal(snapSplit(0.9), 0.75);
  assert.deepEqual(DEFAULT_SPLIT, { rows: 0.58, cols: 0.55 });
});

test('the breakpoints in this module are the ones in the stylesheet', () => {
  // Two files, one decision: if a query changes in one and not the other, the separator and the
  // frame disagree about which way they run.
  const css = readFileSync(new URL('../styles.css', import.meta.url), 'utf8');
  for (const q of Object.values(QUERIES)) {
    assert.ok(css.includes(q), `styles.css no longer contains ${q}`);
  }
});
