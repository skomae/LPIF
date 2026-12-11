// The digest is what stops a long session from becoming amnesia.
// Run with: node --test web/test/*.test.mjs
import assert from 'node:assert/strict';
import test from 'node:test';

import { Digest, DIGEST_MAX, endPromptOf, isEnding, outcomeOf, turnLine } from '../js/digest.js';

test('a turn becomes one line: the command, then what it produced', () => {
  const line = turnLine({ command: 'north' }, 'GAME OUTPUT:\n\nOld Winery\nThe attic, north end.');
  assert.equal(line, 'north → Old Winery');
});

test('the section headings we add are not mistaken for game output', () => {
  const text = 'GAME OUTPUT:\n\nSTATE:\nROOM: Attic\nNOTE: something';
  assert.equal(outcomeOf(text), '');
  assert.equal(turnLine({ command: 'look' }, text), 'look');
});

test('the command echoed by the game is not mistaken for the outcome', () => {
  const text = 'GAME OUTPUT:\n> north\n\nOld Winery\nA small cavity at the north end.';
  assert.equal(turnLine({ command: 'north' }, text), 'north → Old Winery');
  assert.equal(outcomeOf('GAME OUTPUT:\n> look\n>', 'look'), '');
});

test('a list under a heading is what gets remembered', () => {
  const text = 'GAME OUTPUT:\n> inventory\n\nYou are carrying:\n  a chocolate biscuit\n  an electric torch\n  a crumpled piece of paper\n\n>';
  const line = turnLine({ command: 'inventory' }, text);
  assert.ok(line.startsWith('inventory → You are carrying: a chocolate biscuit'), line);
  assert.ok(line.endsWith('…'), `a cut list should say so: ${line}`);
  assert.ok(line.length <= 82, `line was ${line.length} chars`);
});

test('a long line is shortened rather than dropped', () => {
  const long = 'x'.repeat(200);
  const line = turnLine({ command: 'examine painting' }, `GAME OUTPUT:\n${long}`);
  assert.ok(line.length < 110, `line was ${line.length} chars`);
  assert.ok(line.startsWith('examine painting → '), line);
  assert.ok(line.endsWith('…'), line);
});

test('saves and restores are recorded as actions, not commands', () => {
  assert.equal(turnLine({ kind: 'save', slot: 'b' }, 'GAME OUTPUT:\nOk.'), 'SAVE B');
  assert.equal(turnLine({ kind: 'restore', slot: 'a' }, ''), 'RESTORE A');
});

test('a turn with no usable reply contributes nothing', () => {
  assert.equal(turnLine(null, 'GAME OUTPUT:\nAnything'), null);
  assert.equal(turnLine({ error: 'no command in reply' }, 'GAME OUTPUT:\nAnything'), null);
});

test('the digest is bounded and counts what it dropped', () => {
  const d = new Digest({ max: 3 });
  for (let i = 0; i < 10; i++) d.add(`move ${i} → Room ${i}`);
  assert.equal(d.lines.length, 3);
  assert.equal(d.folded, 7);
  assert.equal(d.turns, 10, 'turns counts everything ever folded, not just what is shown');
  assert.match(d.text(), /^\(7 earlier turns not listed/);
  assert.match(d.text(), /- move 9 → Room 9$/);
});

test('nothing is announced while the whole session still fits', () => {
  const d = new Digest({ max: DIGEST_MAX });
  d.add('north → Attic');
  assert.equal(d.text(), '- north → Attic');
});

test('the digest survives a round trip through JSON', () => {
  const d = new Digest({ max: 2 });
  d.add('a → 1'); d.add('b → 2'); d.add('c → 3');
  const back = Digest.from(JSON.parse(JSON.stringify(d.toJSON())));
  assert.equal(back.text(), d.text());
  assert.equal(back.folded, d.folded);
  assert.equal(back.turns, d.turns);
});

test('a death and its menu are recognised as the end of the game', () => {
  const death = 'You dash across the street.\n\n    *** You have died ***\n\n' +
    'Would you like to RESTART, RESTORE a saved game or QUIT?';
  assert.equal(isEnding(death), true);
  assert.equal(endPromptOf(death), 'Would you like to RESTART, RESTORE a saved game or QUIT?');
});

test('ordinary play is not an ending', () => {
  assert.equal(isEnding('Old Winery\nA small cavity at the north end.'), false);
  assert.equal(isEnding('You can\'t go that way.'), false);
  assert.equal(endPromptOf('You can\'t go that way.'), null);
});

test('a victory counts too', () => {
  assert.equal(isEnding('*** You have won ***\n\nIn that game you scored 100 out of a possible 100.'), true);
});
