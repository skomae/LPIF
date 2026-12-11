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

// Real replies from the bundled games, typed INVENTORY in each. Comma-splitting gets 19% of these
// items; the boundary rule gets all of them, so they stay as the regression corpus.
const REPLIES = [
  ['You are carrying:\n  some soiled clothing (being worn)\n  a gold watch (being worn)\n\nThe phone rings.',
    ['some soiled clothing (being worn)', 'a gold watch (being worn)']],
  ['You are carrying:\n  a spell book\n  a silver coin\n  a magic burin',
    ['a spell book', 'a silver coin', 'a magic burin']],
  ['You are carrying:\n  a chocolate biscuit\n  an electric torch (providing light and closed)\n  a crumpled piece of paper',
    ['a chocolate biscuit', 'an electric torch (providing light and closed)', 'a crumpled piece of paper']],
  ['Grunk have:\n  torch (on fire)\n  pants (Grunk wearing them)',
    ['torch (on fire)', 'pants (Grunk wearing them)']],
  ['You are wearing your wedding ring, your trenchcoat and your clothes; in addition, you have in your hand your umbrella.\n\nThe pockets of your trenchcoat are empty.',
    ['your wedding ring', 'your trenchcoat', 'your clothes', 'your umbrella']],
  ['You are carrying a quill pen.', ['a quill pen']],
  ["You're carrying nothing. You're wearing your T-shirt and a pair of cut-offs.", []],
];

test('real inventory replies are read item by item', () => {
  for (const [text, want] of REPLIES) assert.deepEqual(parseInventory(text), want, text);
});

test('a comma inside an item is not a separator', () => {
  assert.deepEqual(parseInventory('You are carrying a torch (off, and battered), a rope and a knife.'),
    ['a torch (off, and battered)', 'a rope', 'a knife']);
});
