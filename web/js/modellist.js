// The model menu.
//
// This used to be a <datalist>, which is invisible on Firefox for Android: the attribute is accepted,
// the list is never shown, and the only way to pick a model was to type its id exactly. A provider
// that returns forty models was a provider you could not use on a phone. So the list is ours now: a
// real scrollable list under the field, filtered as you type.
//
// The two functions here are the parts worth testing; the DOM wiring lives in app.js.

/** Models whose id contains every word typed, in the order the provider sent them. */
export function filterModels(models, query) {
  const q = String(query || '').trim().toLowerCase();
  if (!q) return [...models];
  const words = q.split(/\s+/);
  return models.filter((m) => {
    const id = String(m).toLowerCase();
    return words.every((w) => id.includes(w));
  });
}

/** Where ↑/↓ lands from `index`, wrapping at both ends. -1 means "nothing picked yet". */
export function stepIndex(index, delta, length) {
  if (!length) return -1;
  if (index < 0) return delta > 0 ? 0 : length - 1;
  return (index + delta + length) % length;
}
