/**
 * Speech worker: a small Whisper/Moonshine model turns a recorded clip into text
 * for the command box. Weights are tens of megabytes, not hundreds.
 */

import { env, pipeline } from '../../vendor/transformers/transformers.min.js';

env.allowLocalModels = false;
env.useBrowserCache = true;

let current = { repo: null, pipe: null };

async function load(repo, notify) {
  if (current.repo === repo && current.pipe) return current.pipe;
  if (current.pipe) {
    try { await current.pipe.dispose?.(); } catch { /* older builds */ }
    current = { repo: null, pipe: null };
  }
  const p = await pipeline('automatic-speech-recognition', repo, {
    dtype: { encoder_model: 'q8', decoder_model_merged: 'q8' },
    progress_callback: (ev) => {
      if (ev?.status === 'progress' && ev.total) {
        notify({ type: 'progress', file: ev.file, pct: Math.round((ev.loaded / ev.total) * 100) });
      }
    },
  });
  current = { repo, pipe: p };
  return p;
}

self.addEventListener('message', async (ev) => {
  const msg = ev.data || {};
  const { id, type } = msg;
  const notify = (payload) => self.postMessage({ ...payload, id });
  try {
    if (type === 'load') {
      await load(msg.repo, notify);
      notify({ type: 'done', text: '' });
      return;
    }
    if (type === 'transcribe') {
      const p = await load(msg.repo, notify);
      // Moonshine has no language option; Whisper defaults to English here anyway.
      const opts = { chunk_length_s: 30, stride_length_s: 5 };
      const out = await p(msg.audio, opts);
      const text = String((Array.isArray(out) ? out[0]?.text : out?.text) || '').trim();
      notify({ type: 'done', text });
      return;
    }
    notify({ type: 'error', message: `unknown message ${type}` });
  } catch (err) {
    notify({ type: 'error', message: String(err && err.message || err) });
  }
});
