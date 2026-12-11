import test from 'node:test';
import assert from 'node:assert/strict';
import { modalScreen } from '../js/digest.js';
import { echoesState } from '../js/notebook.js';

test('the interpreter help menu is recognised, with its resume key', () => {
  const menu = 'Curses   N = next subjectP = previous  Q = resume gameInformation is available on the following subjects:';
  assert.deepEqual(modalScreen(menu), { key: 'q', why: "the interpreter's help screen (N next / P previous / Q resume)" });
});

test('a pager is recognised too, and ordinary text is not', () => {
  assert.equal(modalScreen('[MORE]')?.key, 'q');
  assert.equal(modalScreen('You are in a maze of twisty passages.'), null);
});

test('notebook lines that only repeat STATE are spotted', () => {
  const echoes = echoesState(['map: a-north-b', 'Garden: north to shed', 'torch'], { room: 'Garden', inventory: ['torch'] });
  assert.equal(echoes.length, 3);
  assert.deepEqual(echoesState(['Grunk wants the pig', 'key is in the shed'], { room: 'Garden', inventory: ['torch'] }), []);
});
