/**
 * LLM worker: loads an ONNX build of a small instruct model and streams tokens.
 *
 * The main thread never touches the model — generation on a 135M–700M model will
 * block whatever calls it for seconds per reply, and that would freeze the game.
 */

import { env, pipeline, TextStreamer, InterruptableStoppingCriteria } from '../../vendor/transformers/transformers.min.js';

// Weights and the ORT runtime come from the Hub/CDN on first use, then live in the
// browser cache. Nothing here talks to our own origin.
env.allowLocalModels = false;
env.useBrowserCache = true;

let current = { repo: null, device: null, generator: null, tokenizer: null };
let stopFlag = false;

const dtypeFor = (device) => (device === 'webgpu' ? 'q4f16' : 'q4');

/**
 * Build the pipeline, trying WebGPU first when asked and falling back to WebAssembly.
 * The main thread cannot decide this: it can hold an adapter while this worker cannot
 * get one, which is exactly how a load dies after the download.
 */
async function build(repo, prefer, notify) {
  const order = prefer === 'webgpu' ? ['webgpu', 'wasm'] : ['wasm'];
  let lastErr = null;
  for (const device of order) {
    try {
      const generator = await pipeline('text-generation', repo, {
        device,
        dtype: dtypeFor(device),
        progress_callback: (p) => {
          if (!p) return;
          if (p.status === 'progress' && p.total) {
            notify({ type: 'progress', file: p.file, loaded: p.loaded, total: p.total,
                     pct: Math.round((p.loaded / p.total) * 100) });
          } else if (p.status === 'done' && p.file) {
            notify({ type: 'progress', file: p.file, loaded: p.total || 0, total: p.total || 0, pct: 100 });
          } else if (p.status === 'initiate' && p.file) {
            notify({ type: 'progress', file: p.file, loaded: 0, total: 0, pct: 0 });
          }
        },
      });
      notify({ type: 'device', device });
      return { repo, device, generator, tokenizer: generator.tokenizer };
    } catch (err) {
      lastErr = err;
      notify({ type: 'note', text: `${device} could not start (${err.message}); trying the next backend.` });
    }
  }
  throw lastErr || new Error('no backend available');
}

async function load(repo, prefer, notify) {
  if (current.repo === repo && current.generator) {
    notify({ type: 'device', device: current.device });
    return;
  }
  if (current.generator) {
    try { await current.generator.dispose?.(); } catch { /* older builds */ }
    current = { repo: null, device: null, generator: null, tokenizer: null };
  }
  current = await build(repo, prefer, notify);
}

async function generate({ repo, prefer, system, messages, maxTokens, temperature }, notify) {
  await load(repo, prefer, notify);

  const chat = [
    { role: 'system', content: system || '' },
    ...(messages || []).map((m) => ({ role: m.role, content: m.content })),
  ];

  stopFlag = false;
  const stopping = new InterruptableStoppingCriteria();
  let text = '';
  const streamer = new TextStreamer(current.tokenizer, {
    skip_prompt: true,
    skip_special_tokens: true,
    callback_function: (piece) => {
      if (stopFlag) { stopping.interrupt(); return; }
      text += piece;
      notify({ type: 'delta', text: piece });
    },
  });

  const out = await current.generator(chat, {
    max_new_tokens: maxTokens,
    do_sample: temperature > 0,
    temperature: Math.max(0.01, temperature),
    repetition_penalty: 1.15,
    streamer,
    stopping_criteria: stopping,
  });

  // The streamer normally supplies the text; fall back to the returned value if a
  // build decides not to stream (it happens with some dtypes).
  if (!text) {
    const reply = out?.[0]?.generated_text;
    if (Array.isArray(reply)) text = reply[reply.length - 1]?.content || '';
    else if (typeof reply === 'string') text = reply;
    if (text) notify({ type: 'delta', text });
  }
  return { text, usage: { in: 0, out: 0 } };
}

async function drop(repo) {
  if (current.repo !== repo) return;
  try { await current.generator?.dispose?.(); } catch { /* ignore */ }
  current = { repo: null, device: null, dtype: null, generator: null, tokenizer: null };
}

self.addEventListener('message', async (ev) => {
  const msg = ev.data || {};
  const { id, type } = msg;
  const notify = (payload) => self.postMessage({ ...payload, id });

  if (type === 'cancel') { stopFlag = true; return; }

  try {
    if (type === 'load') {
      await load(msg.repo, msg.prefer, notify);
      notify({ type: 'done', text: '' });
      return;
    }
    if (type === 'generate') {
      const result = await generate(msg, notify);
      notify({ type: 'done', ...result });
      return;
    }
    if (type === 'delete') {
      await drop(msg.repo);
      notify({ type: 'done', text: '' });
      return;
    }
    notify({ type: 'error', message: `unknown message ${type}` });
  } catch (err) {
    notify({ type: 'error', message: String(err && err.message || err) });
  }
});
