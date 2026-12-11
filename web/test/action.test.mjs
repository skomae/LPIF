import test from 'node:test';
import assert from 'node:assert/strict';
import { parseAction } from '../js/agent.js';

test('a save carries the slot letter and the name the model gave it', () => {
  const a = parseAction(JSON.stringify({ action: 'save', slot: 'a', name: 'before the well', why: 'x' }));
  assert.equal(a.kind, 'save');
  assert.equal(a.slot, 'a');
  assert.equal(a.name, 'before the well');
});

test('quotes around the name are stripped, and it is capped', () => {
  assert.equal(parseAction(JSON.stringify({ action: 'save', slot: 'b', name: '"with the key"' })).name,
    'with the key');
  assert.equal(parseAction(JSON.stringify({ action: 'save', slot: 'b', name: 'x'.repeat(200) })).name.length, 60);
});

test('a restore needs no name', () => {
  const r = parseAction(JSON.stringify({ action: 'restore', slot: 'c' }));
  assert.equal(r.kind, 'restore');
  assert.equal(r.name, '');
});
