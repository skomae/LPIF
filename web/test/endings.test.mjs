import test from 'node:test';
import assert from 'node:assert/strict';
import { Agent } from '../js/agent.js';

// noteEnding only needs the fields it touches; the constructor wants a live game.
const bare = () => ({ endings: [], room: 'Well', moves: 12 });
const note = (self, text) => Agent.prototype.noteEnding.call(self, text);

const MENU = '\n\nWould you like to RESTART, RESTORE a saved game or QUIT?';

test('the same ending twice is recorded once', () => {
  const s = bare();
  assert.ok(note(s, `*** You have won ***\nYou escape with the map.${MENU}`));
  assert.equal(note(s, `*** You have won ***\nYou escape with the map.${MENU}`), null);
  assert.equal(s.endings.length, 1);
});

test('two wins that close differently are two endings', () => {
  const s = bare();
  note(s, `*** You have won ***\nYou escape with the map.${MENU}`);
  const second = note(s, `*** You have won ***\nYou drift away in the balloon.${MENU}`);
  assert.equal(second.n, 2);
  assert.equal(second.won, true);
});

test('a death is an ending too, and is not a win', () => {
  const s = bare();
  const e = note(s, `*** You have died ***\nThe well swallows you.${MENU}`);
  assert.equal(e.won, false);
  assert.match(e.line, /died/i);
});

test('the restart menu is not part of the ending', () => {
  const s = bare();
  note(s, `*** You have won ***\nYou escape.${MENU}`);
  assert.ok(!s.endings[0].key.includes('restart'));
});
