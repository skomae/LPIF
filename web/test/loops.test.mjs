import test from 'node:test';
import assert from 'node:assert/strict';
import { repeatNote, answerLockNote, similarity, LEVEL_AT } from '../js/loops.js';

const turns = (cmd, text, n) => Array.from({ length: n }, () => ({ cmd, text }));
const A = 'You are standing in a field. A red minivan roars past.';
const A2 = 'You are standing in a field.';

test('containment sees through a game that adds a sentence to the same answer', () => {
  // The old web key compared the first 120 characters exactly, so this never matched.
  assert.ok(similarity(A, A2) > 0.85, `containment was ${similarity(A, A2)}`);
  assert.ok(similarity(A, A2) > similarity(A, 'It is too dark to see.'));
  assert.equal(similarity('', 'anything'), 0);
});

test('three turns of the same command and answer is a warning', () => {
  const note = repeatNote(turns('wait', 'Time passes.', 3));
  assert.equal(note.level, 1);
  assert.equal(note.count, 3);
  assert.match(note.text, /'wait' 3 turns/);
  assert.match(note.text, /Time passes/);
});

test('the answer may grow a random sentence between turns', () => {
  const recent = [{ cmd: 'look', text: A2 }, { cmd: 'look', text: A }, { cmd: 'look', text: A2 }];
  const note = repeatNote(recent);
  assert.ok(note, 'similar answers must still count');
  assert.equal(note.level, 1);
});

test('A, B, A, B is a loop too, even though no single command repeats three times', () => {
  const recent = [
    { cmd: 'north', text: 'A clearing. A path leads south.' },
    { cmd: 'south', text: 'A field. A path leads north.' },
    { cmd: 'north', text: 'A clearing. A path leads south.' },
    { cmd: 'south', text: 'A field. A path leads north.' },
  ];
  const note = repeatNote(recent);
  assert.ok(note);
  assert.equal(note.cycle, true);
  assert.equal(note.count, 4);
  assert.match(note.text, /back and forth/);
});

test('six insists, ten instructs, and the instruction names the command', () => {
  assert.equal(repeatNote(turns('wait', 'Time passes.', 5)).level, 1);
  assert.equal(LEVEL_AT.insist, 6, 'the insist threshold is a turn count');
  assert.equal(repeatNote(turns('wait', 'Time passes.', 6)).level, 2);
  const ten = repeatNote(turns('wait', 'Time passes.', 10));
  assert.equal(ten.level, 3);
  assert.equal(ten.count, 10);
  assert.match(ten.text, /Stop typing 'wait'/);
  assert.match(ten.text, /wasted turn/);
});

test('a cycle held for ten turns instructs as well', () => {
  const recent = Array.from({ length: 10 }, (_, i) => i % 2
    ? { cmd: 'south', text: 'A field. A path leads north.' }
    : { cmd: 'north', text: 'A clearing. A path leads south.' });
  const note = repeatNote(recent);
  assert.equal(note.level, 3);
  assert.equal(note.count, 10);
});

test('a real change is not a loop', () => {
  const recent = [
    { cmd: 'look', text: 'A field.' },
    { cmd: 'look', text: 'You see a stone wall and a gate.' },
    { cmd: 'look', text: 'The gate is locked.' },
  ];
  assert.equal(repeatNote(recent), null);
});

test('two turns is never enough', () => {
  assert.equal(repeatNote(turns('wait', 'Time passes.', 2)), null);
});

test('three different commands with one answer is an answer-lock, not a repeat', () => {
  const recent = [
    { cmd: 'yes', text: 'Please answer the question.' },
    { cmd: 'no', text: 'Please answer the question.' },
    { cmd: 'maybe', text: 'Please answer the question.' },
  ];
  const note = answerLockNote(recent);
  assert.ok(note);
  assert.match(note.text, /same answer whatever you type/);
  assert.equal(answerLockNote([
    { cmd: 'yes', text: 'You are in a field.' },
    { cmd: 'no', text: 'The gate is locked.' },
    { cmd: 'maybe', text: 'A bird sings.' },
  ]), null);
  assert.equal(answerLockNote(turns('wait', 'Time passes.', 3)), null,
    'the same command three times is the repeat guard\'s job, not this one');
});
