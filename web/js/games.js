// The bundled library. Every one of these is freeware, redistributable from the
// IF Archive (https://ifarchive.org), which is where the files came from. They
// are Z-machine stories, so they run on the in-browser interpreter.

export const GAMES = [
  { id: 'lostpig', file: 'lostpig.z8', title: 'Lost Pig', author: 'Admiral Jota', year: 2007,
    blurb: 'You are Grunk, an orc who has lost a pig. Comic, gentle, and the best first game to watch.' },
  { id: '905', file: '905.z5', title: '9:05', author: 'Adam Cadre', year: 2000,
    blurb: 'Five minutes long. Best played cold, and worth not spoiling.' },
  { id: 'dreamhold', file: 'dreamhold.z8', title: 'The Dreamhold', author: 'Andrew Plotkin', year: 2004,
    blurb: 'Written as a tutorial for interactive fiction itself; a good measure of a model.' },
  { id: 'weather', file: 'weather.z5', title: 'A Change in the Weather', author: 'Andrew Plotkin', year: 1995,
    blurb: 'Short and puzzle-dense, with a sharp little twist.' },
  { id: 'balances', file: 'balances.z5', title: 'Balances', author: 'Graham Nelson', year: 1998,
    blurb: 'A tight chain of puzzles in a single sitting.' },
  { id: 'suvehnux', file: 'suvehnux.z5', title: 'Suveh Nux', author: 'David Fisher', year: 2007,
    blurb: 'One room, a handful of magic words, and a satisfying system to crack.' },
  { id: 'shade', file: 'shade.z5', title: 'Shade', author: 'Andrew Plotkin', year: 2000,
    blurb: 'A single room and a slow, queasy dread. Superb atmosphere.' },
  { id: 'edifice', file: 'edifice.z5', title: 'Edifice', author: 'Lucian Smith', year: 2003,
    blurb: 'Turns the parser itself against you. Brutal and clever.' },
  { id: 'curses', file: 'curses.z5', title: 'Curses', author: 'Graham Nelson', year: 1993,
    blurb: 'The first great Inform game: attic, museum, mazes, a family curse.' },
  { id: 'photopia', file: 'photopia.z5', title: 'Photopia', author: 'Adam Cadre', year: 1998,
    blurb: 'The story-first landmark of the form. Little puzzle, much feeling.' },
  { id: 'metamorphoses', file: 'metamorphoses.z5', title: 'Metamorphoses', author: 'Emily Short', year: 2000,
    blurb: 'A machine world with a physical-logic puzzle system.' },
  { id: 'jigsaw', file: 'jigsaw.z8', title: 'Jigsaw', author: 'Graham Nelson', year: 1995,
    blurb: 'A long time-travel romance; several hours of play.' },
  { id: 'sofar', file: 'sofar.z8', title: 'So Far', author: 'Andrew Plotkin', year: 1996,
    blurb: 'Dreamlike and moody, with an unorthodox structure.' },
  { id: 'vespers', file: 'vespers.z8', title: 'Vespers', author: 'Jason Devlin', year: 2005,
    blurb: 'A plague-struck monastery and a choice with no good answer.' },
  { id: 'gostak', file: 'gostak.z5', title: 'The Gostak', author: 'Carl Muckenhoupt', year: 2001,
    blurb: 'The entire game is in an invented language. A glorious brute of a puzzle.' },
  { id: 'advent', file: 'advent.z5', title: 'Colossal Cave Adventure', author: 'Crowther & Woods', year: 1977,
    blurb: 'The original cave crawl, reconstructed by Graham Nelson.' },
  { id: 'anchorhead', file: 'anchorhead.z8', title: 'Anchorhead', author: 'Michael Gentry', year: 1998,
    blurb: 'Lovecraftian and enormous — the big one, many hours long.' },
];

export function gameById(id) {
  return GAMES.find((g) => g.id === id) || null;
}

export async function fetchGameBytes(game) {
  const res = await fetch(`games/${game.file}`, { cache: 'force-cache' });
  if (!res.ok) throw new Error(`Could not load ${game.file} (${res.status})`);
  return new Uint8Array(await res.arrayBuffer());
}

/** Story files carry their release/serial in the header; cheap sanity check. */
export function looksLikeStory(bytes) {
  if (!bytes || bytes.length < 64) return false;
  const version = bytes[0];
  return version >= 1 && version <= 8;
}
