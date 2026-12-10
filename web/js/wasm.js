/**
 * Models that run inside this tab: a worker loads the ONNX weights through
 * transformers.js and generates locally, so there is no key and no server.
 *
 * Sizes are the real file sizes from the Hub, not guesses, because the point of
 * this panel is to tell you what you are about to download.
 */

export const WASM_MODELS = [
  {
    id: 'smollm2-135m',
    label: 'SmolLM2 135M',
    repo: 'onnx-community/SmolLM2-135M-Instruct-ONNX',
    size: { wasm: 181, webgpu: 117 },
    note: 'loads in seconds; enough to prove the pipeline works, too small to play well',
  },
  {
    id: 'smollm2-360m',
    label: 'SmolLM2 360M',
    repo: 'onnx-community/SmolLM2-360M-Instruct-ONNX',
    size: { wasm: 387, webgpu: 272 },
    note: 'the practical minimum if you want usable moves, not just output',
  },
  {
    id: 'lfm2-350m',
    label: 'Liquid LFM2 350M',
    repo: 'onnx-community/LFM2-350M-ONNX',
    size: { wasm: 294, webgpu: 255 },
    note: 'Liquid AI; similar class to 360M in a smaller download',
  },
  {
    id: 'lfm2-700m',
    label: 'Liquid LFM2 700M',
    repo: 'onnx-community/LFM2-700M-ONNX',
    size: { wasm: 559, webgpu: 496 },
    note: 'best quality here, and needs desktop-class memory; a phone will struggle',
  },
];

export const WASM_DEFAULT = WASM_MODELS[0].id;

export function wasmModel(id) {
  return WASM_MODELS.find((m) => m.id === id) || WASM_MODELS[0];
}

/** Which backend is really in use. The worker is the judge: a main-thread adapter probe
 *  can succeed while the worker that runs ONNX still cannot get one, and believing the
 *  probe just moves the failure into the middle of a download. */
let resolvedDevice = null;

export function preferredDevice() {
  return resolvedDevice || 'wasm';
}

export function dtypeFor(device) {
  // fp16 kernels only exist on WebGPU; the CPU path needs the int4 build.
  return device === 'webgpu' ? 'q4f16' : 'q4';
}

/** True once a load has told us which backend it settled on. */
export function deviceKnown() {
  return resolvedDevice !== null;
}

// ------------------------------------------------------------------ worker plumbing

let worker = null;
const pending = new Map();
let seq = 0;

function spawn() {
  if (worker) return worker;
  worker = new Worker('js/workers/llm.worker.js', { type: 'module' });
  worker.addEventListener('message', (ev) => {
    const msg = ev.data || {};
    // The worker is the authority on which backend it managed to start.
    if (msg.type === 'device') { resolvedDevice = msg.device; return; }
    if (msg.id == null) return;
    const entry = pending.get(msg.id);
    if (!entry) return;
    if (msg.type === 'note') entry.onNote?.(msg.text);
    else if (msg.type === 'progress') entry.onProgress?.(msg);
    else if (msg.type === 'delta') entry.onDelta?.(msg.text);
    else if (msg.type === 'done') { pending.delete(msg.id); entry.resolve({ text: msg.text, usage: msg.usage || { in: 0, out: 0 } }); }
    else if (msg.type === 'error') { pending.delete(msg.id); entry.reject(new Error(msg.message)); }
  });

  // A worker that dies (out of memory mid-download, a syntax error, an import that fails) sends
  // nothing at all, so without this every pending promise waits forever and the panel sits at
  // "Downloading tokenizer.json — 100%" as if it were working. Fail them loudly instead.
  const failAll = (why) => {
    worker = null;
    for (const [id, entry] of pending) {
      pending.delete(id);
      entry.reject(new Error(why));
    }
  };
  worker.addEventListener('error', (ev) => {
    failAll(ev.message || 'the model worker crashed (out of memory is the usual reason)');
  });
  worker.addEventListener('messageerror', () => failAll('the model worker sent an unreadable message'));
  return worker;
}

function call(payload, handlers = {}) {
  const w = spawn();
  const id = ++seq;
  return new Promise((resolve, reject) => {
    pending.set(id, { ...handlers, resolve, reject });
    w.postMessage({ ...payload, id });
  });
}

/**
 * Load (or re-use) a model. Progress callbacks fire as files land, so the UI can
 * show megabytes rather than a spinner that might mean anything.
 */
export async function loadModel(spec, onProgress) {
  return call({ type: 'load', repo: spec.repo, prefer: preferredDevice() }, { onProgress });
}

/** One turn of generation. Resolves with {text, usage}. */
export async function wasmChat(spec, { system, messages, onDelta, maxTokens = 120, temperature = 0.7 }) {
  return call({
    type: 'generate', repo: spec.repo, prefer: preferredDevice(),
    system, messages, maxTokens, temperature,
  }, { onDelta });
}

export function cancelGeneration() {
  if (worker) worker.postMessage({ type: 'cancel' });
}

export function dropModel(spec) {
  return call({ type: 'delete', repo: spec.repo }).catch(() => {});
}

// ------------------------------------------------------------------ storage

export async function storageInfo() {
  const out = { persisted: false, usage: 0, quota: 0 };
  if (navigator.storage?.persisted) out.persisted = await navigator.storage.persisted();
  if (navigator.storage?.estimate) {
    const est = await navigator.storage.estimate();
    out.usage = est.usage || 0;
    out.quota = est.quota || 0;
  }
  return out;
}

/**
 * Ask the browser not to evict us. Without this, a 300MB model download can vanish
 * under storage pressure and the next launch silently re-downloads it.
 */
export async function requestPersistence() {
  if (!navigator.storage?.persist) return false;
  if (await navigator.storage.persisted()) return true;
  return navigator.storage.persist();
}

/** Which model files are already in the cache, so the UI need not re-download blindly. */
export async function cachedModels(repos) {
  const found = new Set();
  if (!('caches' in window)) return found;
  try {
    const names = await caches.keys();
    for (const name of names) {
      const cache = await caches.open(name);
      const keys = await cache.keys();
      for (const req of keys) {
        const url = req.url;
        for (const repo of repos) {
          if (url.includes(repo.split('/')[1])) found.add(repo);
        }
      }
    }
  } catch { /* storage blocked */ }
  return found;
}

export async function clearModelCache(repos) {
  if (!('caches' in window)) return;
  const names = await caches.keys();
  for (const name of names) {
    const cache = await caches.open(name);
    const keys = await cache.keys();
    for (const req of keys) {
      if (repos.some((r) => req.url.includes(r.split('/')[1]))) await cache.delete(req);
    }
  }
}
