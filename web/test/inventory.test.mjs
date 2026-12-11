import test from 'node:test';
import assert from 'node:assert/strict';
import { objectOf, parseInventory, trackInventory } from '../js/inventory.js';

const take = (cmd, text, list = []) => trackInventory(list, cmd, text);

test('taking an item adds it', () => {
  assert.deepEqual(take('take purse', 'Taken.'), { list: ['purse'], stale: false });
});

test('dropping removes it', () => {
  assert.deepEqual(take('drop purse', 'Dropped.', ['purse']), { list: [], stale: false });
});

test('a refusal changes nothing and is not stale', () => {
  assert.deepEqual(take('take house', "That's hardly portable.", []), { list: [], stale: false });
});

test('a change the game did not confirm is flagged, not guessed', () => {
  const r = take('put key in box', 'The key slides out of sight.', ['key']);
  assert.deepEqual(r.list, ['key']);
  assert.equal(r.stale, true);
});

test('asking the game settles it', () => {
  const r = trackInventory(['key'], 'inventory', 'You are carrying a lamp.');
  assert.deepEqual(r.list, ['a lamp'], 'the game names the item; keep its wording');
  assert.equal(r.stale, false);
});

test('an empty-hands reply clears the list', () => {
  assert.deepEqual(take('inventory', 'You are empty-handed.', ['lamp']), { list: [], stale: false });
});

test('the object is read out of the command, past prepositions and articles', () => {
  assert.equal(objectOf('take the brass key from the purse'), 'brass key');
  assert.equal(objectOf('pick up lamp'), 'lamp');
  assert.equal(objectOf('look'), null);
});

test('eating something you carry removes it; eating nothing changes nothing', () => {
  assert.deepEqual(take('eat the apple', 'Delicious.', ['apple', 'lamp']).list, ['lamp']);
  assert.deepEqual(take('eat the apple', 'Delicious.', ['lamp']).list, ['lamp']);
});

test('a bulleted list is parsed from the game reply', () => {
  assert.deepEqual(parseInventory('You are carrying:\n  a lamp\n  a sword'), ['a lamp', 'a sword']);
});
