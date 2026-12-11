import test from 'node:test';
import assert from 'node:assert/strict';
import { filterModels, stepIndex } from '../js/modellist.js';

const MODELS = ['gpt-5', 'claude-sonnet-4', 'Qwen3-35B-A3B', 'deepseek-v4-flash', 'llama-3.3-70b'];

test('an empty query lists every model in the order the provider sent them', () => {
  assert.deepEqual(filterModels(MODELS, ''), MODELS);
  assert.deepEqual(filterModels(MODELS, '   '), MODELS);
});

test('typing filters by substring, ignoring case', () => {
  assert.deepEqual(filterModels(MODELS, 'claude'), ['claude-sonnet-4']);
  assert.deepEqual(filterModels(MODELS, 'QWEN'), ['Qwen3-35B-A3B']);
  assert.deepEqual(filterModels(MODELS, '3'), ['Qwen3-35B-A3B', 'llama-3.3-70b']);
});

test('several words all have to match, in any order', () => {
  assert.deepEqual(filterModels(MODELS, 'deep v4'), ['deepseek-v4-flash']);
  assert.deepEqual(filterModels(MODELS, 'v4 deep'), ['deepseek-v4-flash']);
  assert.deepEqual(filterModels(MODELS, 'deep qwen'), []);
});

test('a model id with nothing matching gives an empty list, not everything', () => {
  assert.deepEqual(filterModels(MODELS, 'nope'), []);
});

test('arrow keys walk the list and wrap at both ends', () => {
  assert.equal(stepIndex(-1, 1, 3), 0);    // nothing picked, down -> first
  assert.equal(stepIndex(-1, -1, 3), 2);   // nothing picked, up -> last
  assert.equal(stepIndex(0, -1, 3), 2);    // wrap backwards
  assert.equal(stepIndex(2, 1, 3), 0);     // wrap forwards
  assert.equal(stepIndex(1, 1, 3), 2);
});

test('an empty list has no cursor to move', () => {
  assert.equal(stepIndex(-1, 1, 0), -1);
  assert.equal(stepIndex(4, -1, 0), -1);
});
