/**
 * Voice input: record a clip, transcribe it locally, drop the text in the command box.
 * The audio never leaves the device — the model runs in a worker in this tab.
 */

export const ASR_MODELS = [
  {
    id: 'moonshine-tiny',
    label: 'Moonshine Tiny',
    repo: 'onnx-community/moonshine-tiny-ONNX',
    size: 28,
    note: 'built for short spoken commands; the quickest here',
  },
  {
    id: 'whisper-tiny.en',
    label: 'Whisper Tiny (English)',
    repo: 'onnx-community/whisper-tiny.en',
    size: 41,
    note: 'good all-rounder, English only',
  },
  {
    id: 'whisper-base',
    label: 'Whisper Base',
    repo: 'onnx-community/whisper-base',
    size: 77,
    note: 'more accurate, ~2x slower to load',
  },
];

export const ASR_DEFAULT = 'whisper-tiny.en';

export function asrModel(id) {
  return ASR_MODELS.find((m) => m.id === id) || ASR_MODELS[0];
}

let worker = null;
const pending = new Map();
let seq = 0;

function spawn() {
  if (worker) return worker;
  worker = new Worker('js/workers/asr.worker.js', { type: 'module' });
  worker.addEventListener('message', (ev) => {
    const msg = ev.data || {};
    const entry = pending.get(msg.id);
    if (!entry) return;
    if (msg.type === 'progress') entry.onProgress?.(msg);
    else if (msg.type === 'done') { pending.delete(msg.id); entry.resolve(msg.text || ''); }
    else if (msg.type === 'error') { pending.delete(msg.id); entry.reject(new Error(msg.message)); }
  });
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

export function loadAsr(spec, onProgress) {
  return call({ type: 'load', repo: spec.repo }, { onProgress });
}

/** Transcribe a 16kHz mono Float32Array. Resolves with the text. */
export function transcribe(audio, spec, onProgress) {
  return call({ type: 'transcribe', repo: spec.repo, audio }, { onProgress });
}

export function micSupported() {
  return !!(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
}

/**
 * Start recording. Call stop() to finish; you get a Blob back.
 * Recording is capped so a forgotten tab cannot hold the microphone forever.
 */
export async function startRecording({ maxMs = 30000 } = {}) {
  const stream = await navigator.mediaDevices.getUserMedia({
    audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true },
  });
  const candidates = ['audio/webm;codecs=opus', 'audio/webm', 'audio/mp4', 'audio/ogg'];
  const mimeType = candidates.find((t) => window.MediaRecorder.isTypeSupported?.(t)) || '';
  const rec = new MediaRecorder(stream, mimeType ? { mimeType } : undefined);
  const chunks = [];
  rec.addEventListener('dataavailable', (e) => { if (e.data.size) chunks.push(e.data); });

  const done = new Promise((resolve) => {
    rec.addEventListener('stop', () => {
      stream.getTracks().forEach((t) => t.stop());
      resolve(new Blob(chunks, { type: rec.mimeType || 'audio/webm' }));
    });
  });

  rec.start();
  const timer = setTimeout(() => { if (rec.state === 'recording') rec.stop(); }, maxMs);

  return {
    stop: () => {
      clearTimeout(timer);
      if (rec.state === 'recording') rec.stop();
      return done;
    },
    get recording() { return rec.state === 'recording'; },
  };
}

/** Decode any recorded blob to the 16 kHz mono the models expect. */
export async function decodeToMono16k(blob) {
  const bytes = await blob.arrayBuffer();
  const Ctx = window.AudioContext || window.webkitAudioContext;
  const ctx = new Ctx({ sampleRate: 16000 });
  try {
    const audio = await ctx.decodeAudioData(bytes);
    const ch = audio.getChannelData(0);
    if (audio.numberOfChannels === 1) return ch;
    // Mix down; a phone rarely gives us a single canonical channel.
    const mixed = new Float32Array(audio.length);
    for (let c = 0; c < audio.numberOfChannels; c++) {
      const data = audio.getChannelData(c);
      for (let i = 0; i < data.length; i++) mixed[i] += data[i] / audio.numberOfChannels;
    }
    return mixed;
  } finally {
    ctx.close?.();
  }
}
