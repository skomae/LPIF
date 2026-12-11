import test from 'node:test';
import assert from 'node:assert/strict';
import { NOTEBOOK_MAX, applyNotebook, asItems, cleanItem, renderNotebook } from '../js/notebook.js';

test('adding a line leaves the rest alone', () => {
  const r = applyNotebook(['brass key in the shed'], { add: ['well kills you'] });
  assert.deepEqual(r.list, ['brass key in the shed', 'well kills you']);
  assert.deepEqual(r.refused, []);
});

test('a full page refuses rather than overwriting an old line', () => {
  const full = Array.from({ length: NOTEBOOK_MAX }, (_, i) => `item ${i + 1}`);
  const r = applyNotebook(full, { add: ['one more'] });
  assert.deepEqual(r.list, full);
  assert.deepEqual(r.refused, ['one more']);
});

test('dropping by number uses the 1-based numbering shown in the block', () => {
  const r = applyNotebook(['one', 'two', 'three'], { drop: ['2'] });
  assert.deepEqual(r.dropped, ['two']);
  assert.deepEqual(r.list, ['one', 'three']);
});

test('dropping by a word removes the matching line', () => {
  const r = applyNotebook(['brass key in the shed', 'well kills you'], { drop: ['WELL'] });
  assert.deepEqual(r.list, ['brass key in the shed']);
  assert.deepEqual(r.unmatched, []);
});

test('an unmatched reference is reported, and nothing is removed', () => {
  const r = applyNotebook(['one'], { drop: ['9', 'elephant'] });
  assert.deepEqual(r.list, ['one']);
  assert.deepEqual(r.unmatched, ['9', 'elephant']);
});

test('a replacement wins over add and drop in the same turn', () => {
  const r = applyNotebook(['old'], { replace: ['new'], add: ['ignored'], drop: ['1'] });
  assert.equal(r.replaced, true);
  assert.deepEqual(r.list, ['new']);
});

test('an empty replacement clears the page', () => {
  const r = applyNotebook(['one', 'two'], { replace: [] });
  assert.equal(r.replaced, true);
  assert.deepEqual(r.list, []);
});

test('items are one line and capped', () => {
  assert.equal(cleanItem('  two\n lines  '), 'two lines');
  assert.equal(cleanItem('x'.repeat(200)).length, 120);
});

test('a model may send a pipe-separated string instead of an array', () => {
  assert.deepEqual(asItems('one | two'), ['one', 'two']);
  assert.equal(asItems(''), null);
  assert.equal(asItems(), null);
});

test('the block the model sees is numbered and says how full it is', () => {
  const text = renderNotebook(['a', 'b']);
  assert.match(text, /NOTEBOOK \(2\/8/);
  assert.match(text, /1\. a/);
  assert.equal(renderNotebook([]), '');
});
