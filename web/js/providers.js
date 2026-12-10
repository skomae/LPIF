// Provider-neutral chat layer. Every call goes straight from the browser to the
// provider the player configured; nothing is proxied, nothing is logged anywhere
// but this page.

import { wasmChat, wasmModel, WASM_MODELS } from './wasm.js';

export const PROVIDERS = {
  openai: {
    label: 'OpenAI',
    kind: 'openai',
    base: 'https://api.openai.com/v1',
    keyUrl: 'https://platform.openai.com/api-keys',
    models: ['gpt-5.1', 'gpt-5.1-mini', 'gpt-4.1', 'o4-mini'],
  },
  anthropic: {
    label: 'Anthropic (Claude)',
    kind: 'anthropic',
    base: 'https://api.anthropic.com/v1',
    keyUrl: 'https://console.anthropic.com/settings/keys',
    models: ['claude-sonnet-5-5', 'claude-opus-5-5', 'claude-haiku-5-5'],
  },
  google: {
    label: 'Google Gemini',
    kind: 'google',
    base: 'https://generativelanguage.googleapis.com/v1beta',
    keyUrl: 'https://aistudio.google.com/apikey',
    models: ['gemini-3.0-pro', 'gemini-3.0-flash'],
  },
  openrouter: {
    label: 'OpenRouter',
    kind: 'openai',
    base: 'https://openrouter.ai/api/v1',
    keyUrl: 'https://openrouter.ai/keys',
    models: [],
    extraHeaders: { 'HTTP-Referer': 'https://lpif.fr1.x0t.cc', 'X-Title': 'LPIF' },
  },
  groq: { label: 'Groq', kind: 'openai', base: 'https://api.groq.com/openai/v1', keyUrl: 'https://console.groq.com/keys', models: [] },
  deepseek: { label: 'DeepSeek', kind: 'openai', base: 'https://api.deepseek.com/v1', keyUrl: 'https://platform.deepseek.com/api_keys', models: ['deepseek-chat', 'deepseek-reasoner'] },
  mistral: { label: 'Mistral', kind: 'openai', base: 'https://api.mistral.ai/v1', keyUrl: 'https://console.mistral.ai/api-keys', models: ['mistral-large-latest'] },
  xai: { label: 'xAI (Grok)', kind: 'openai', base: 'https://api.x.ai/v1', keyUrl: 'https://console.x.ai', models: ['grok-4', 'grok-3-mini'] },
  together: { label: 'Together', kind: 'openai', base: 'https://api.together.xyz/v1', keyUrl: 'https://api.together.ai/settings/api-keys', models: [] },
  ollama: {
    label: 'Ollama / local server',
    kind: 'openai',
    base: 'http://localhost:11434/v1',
    keyUrl: '',
    models: [],
    keyOptional: true,
    hint: 'Run with OLLAMA_ORIGINS=* so this page may call it.',
  },
  custom: {
    label: 'Custom (OpenAI-compatible)',
    kind: 'openai',
    base: '',
    keyUrl: '',
    models: [],
    keyOptional: true,
    needsBase: true,
  },

  // Weights run in a worker in this tab. No key, no network after the first download.
  wasm: {
    label: 'Browser (WebAssembly)',
    kind: 'wasm',
    base: '',
    keyUrl: '',
    models: WASM_MODELS.map((m) => m.id),
    keyOptional: true,
    local: true,
  },
};

export function providerConfig(settings) {
  const p = PROVIDERS[settings.provider] || PROVIDERS.openai;
  const base = normalizeBase(settings.baseUrl || p.base || '', p.kind);
  return { ...p, id: settings.provider, base, key: settings.apiKey || '', model: settings.model || '',
    temperature: settings.temperature ?? 0.7, noThinking: settings.noThinking !== false };
}

const LOCAL_HOSTS = new Set(['localhost', '127.0.0.1', '::1', '[::1]']);

/** Repair what people actually type: no scheme, odd capitalisation, a missing /v1. */
export function normalizeBase(raw, kind) {
  let s = String(raw || '').trim();
  if (!s) return '';
  if (!/^[a-z][a-z0-9+.-]*:\/\//i.test(s)) {
    const host = s.split('/')[0].split(':')[0];
    const localish = LOCAL_HOSTS.has(host) || /^\d{1,3}(\.\d{1,3}){3}$/.test(host);
    s = (localish ? 'http://' : 'https://') + s;
  }
  try {
    const u = new URL(s);
    // Only when no path was given: some servers do not use /v1 and must not be "helped".
    if (kind === 'openai' && (u.pathname === '' || u.pathname === '/')) u.pathname = '/v1';
    return u.toString().replace(/\/+$/, '');
  } catch {
    return s.replace(/\/+$/, '');
  }
}

/** Why the browser will refuse this URL before it sends anything. */
export function blockedReason(base) {
  if (!base) return null;
  let u;
  try {
    u = new URL(base, location.href);
  } catch {
    return null;
  }
  const local = LOCAL_HOSTS.has(u.hostname) || u.hostname.endsWith('.local');
  if (location.protocol === 'https:' && u.protocol === 'http:' && !local) {
    return `This page is served over HTTPS and ${u.origin} is plain HTTP, so the browser blocks the call as mixed content — nothing is sent and the server never sees it. Serve the model over HTTPS (a proxy on this domain works), or open this app over http on a network you trust.`;
  }
  return null;
}

/** Every network call goes through here so a blocked or unreachable endpoint says why. */
async function request(url, opts) {
  const blocked = blockedReason(url);
  if (blocked) throw new Error(blocked);
  let origin = url;
  try {
    origin = new URL(url, location.href).origin;
  } catch { /* keep the raw string */ }
  try {
    return await fetch(url, opts);
  } catch (err) {
    if (err && err.name === 'AbortError') throw err;
    const why = err && err.message && err.message !== 'Load failed' && err.message !== 'Failed to fetch'
      ? err.message
      : 'no response (offline, wrong address, or the server refused the connection)';
    throw new Error(`Could not reach ${origin}: ${why}`);
  }
}

function authHeaders(p) {
  const h = { 'Content-Type': 'application/json' };
  if (p.kind === 'anthropic') {
    h['x-api-key'] = p.key;
    h['anthropic-version'] = '2023-06-01';
    // Anthropic allows browser calls only when this is set explicitly.
    h['anthropic-dangerous-direct-browser-access'] = 'true';
  } else if (p.kind !== 'google') {
    if (p.key) h['Authorization'] = `Bearer ${p.key}`;
  }
  if (p.extraHeaders) Object.assign(h, p.extraHeaders);
  return h;
}

function fail(res, body) {
  let msg = body;
  try {
    const j = JSON.parse(body);
    msg = j.error?.message || j.message || j.error || body;
    if (typeof msg === 'object') msg = JSON.stringify(msg);
  } catch { /* keep raw */ }
  const e = new Error(`${res.status} ${res.statusText}: ${String(msg).slice(0, 300)}`);
  e.status = res.status;
  return e;
}

/** Read an SSE stream, calling onData(jsonObject) for each `data:` payload. */
async function readSSE(res, onData) {
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buf = '';
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += decoder.decode(value, { stream: true });
    let idx;
    while ((idx = buf.indexOf('\n')) >= 0) {
      const line = buf.slice(0, idx).replace(/\r$/, '');
      buf = buf.slice(idx + 1);
      if (!line.startsWith('data:')) continue;
      const payload = line.slice(5).trim();
      if (!payload || payload === '[DONE]') continue;
      try { onData(JSON.parse(payload)); } catch { /* ignore keep-alives */ }
    }
  }
}

export async function listModels(p, signal) {
  if (p.kind === 'anthropic') {
    const res = await request(`${p.base}/models?limit=100`, { headers: authHeaders(p), signal });
    if (!res.ok) throw fail(res, await res.text());
    const j = await res.json();
    return (j.data || []).map((m) => m.id);
  }
  if (p.kind === 'google') {
    const res = await request(`${p.base}/models?key=${encodeURIComponent(p.key)}`, { signal });
    if (!res.ok) throw fail(res, await res.text());
    const j = await res.json();
    return (j.models || [])
      .filter((m) => (m.supportedGenerationMethods || []).includes('generateContent'))
      .map((m) => m.name.replace(/^models\//, ''));
  }
  const res = await request(`${p.base}/models`, { headers: authHeaders(p), signal });
  if (!res.ok) throw fail(res, await res.text());
  const j = await res.json();
  return (j.data || j.models || []).map((m) => m.id || m.name).filter(Boolean);
}

/**
 * One completion. Streams text through onDelta when the provider supports it.
 * Returns { text, usage }.
 */
export async function chat(p, { system, messages, onDelta, onThought, signal, maxTokens = 2000 }) {
  if (p.kind === 'wasm') {
    const out = await wasmChat(p.wasmSpec || wasmModel(p.model), {
      system, messages, onDelta, maxTokens: Math.min(maxTokens, 160), temperature: p.temperature,
    });
    return out;
  }
  if (!p.model) throw new Error('No model id set — open the model settings and pick one.');
  if (p.kind === 'anthropic') return chatAnthropic(p, { system, messages, onDelta, onThought, signal, maxTokens });
  if (p.kind === 'google') return chatGoogle(p, { system, messages, onDelta, signal, maxTokens });
  return chatOpenAI(p, { system, messages, onDelta, onThought, signal, maxTokens });
}

async function chatOpenAI(p, { system, messages, onDelta, onThought, signal, maxTokens }) {
  // Reasoning models on self-hosted servers think before answering; for a single game move
  // that is seconds of latency and hundreds of tokens of nothing. The knob is not universal,
  // so it is dropped and the request retried if the server objects.
  const canKnob = p.kind === 'openai' && p.id !== 'openai';
  const build = (withUsage, withThink) => ({
    model: p.model,
    temperature: p.temperature,
    max_tokens: maxTokens,
    stream: true,
    ...(withUsage ? { stream_options: { include_usage: true } } : {}),
    ...(withThink ? { chat_template_kwargs: { enable_thinking: false } } : {}),
    messages: [{ role: 'system', content: system }, ...messages],
  });

  const post = (body) => request(`${p.base}/chat/completions`, {
    method: 'POST', headers: authHeaders(p), body: JSON.stringify(body), signal,
  });

  let withUsage = true;
  let withThink = canKnob && p.noThinking !== false;
  let res = await post(build(withUsage, withThink));
  // stream_options and the thinking knob are both optional; drop whichever the server
  // complains about, once each, instead of failing the turn.
  for (let attempt = 0; attempt < 2 && res.status === 400; attempt += 1) {
    const text = await res.text();
    if (withUsage && /stream_options/i.test(text)) {
      withUsage = false;
      res = await post(build(withUsage, withThink));
      continue;
    }
    if (withThink && /chat_template|enable_thinking|unrecognized|unknown/i.test(text)) {
      withThink = false;
      res = await post(build(withUsage, withThink));
      continue;
    }
    throw fail({ status: 400, statusText: 'Bad Request' }, text);
  }
  if (!res.ok) throw fail(res, await res.text());

  let text = '';
  let reasoning = '';
  const usage = { in: 0, out: 0 };
  await readSSE(res, (j) => {
    const d = j.choices?.[0]?.delta;
    const piece = typeof d?.content === 'string' ? d.content : '';
    // Thinking models (Qwen3.5 on MLX via oMLX, DeepSeek, ...) stream the chain of thought
    // in reasoning_content and only then the answer in content. Keep them apart: the
    // reasoning must never be parsed as a command, but it is the only thing that arrived
    // when the model runs out of tokens before it answers.
    const think = typeof d?.reasoning_content === 'string' ? d.reasoning_content
      : typeof d?.reasoning === 'string' ? d.reasoning : '';
    if (think) { reasoning += think; onThought?.(think); }
    if (piece) { text += piece; onDelta?.(piece); }
    if (j.usage) { usage.in = j.usage.prompt_tokens || usage.in; usage.out = j.usage.completion_tokens || usage.out; }
  });
  return { text, usage, reasoning };
}

async function chatAnthropic(p, { system, messages, onDelta, onThought, signal, maxTokens }) {
  const body = {
    model: p.model,
    max_tokens: maxTokens,
    temperature: Math.min(p.temperature, 1),
    system,
    stream: true,
    messages,
  };
  const res = await request(`${p.base}/messages`, {
    method: 'POST', headers: authHeaders(p), body: JSON.stringify(body), signal,
  });
  if (!res.ok) throw fail(res, await res.text());

  let text = '';
  let reasoning = '';
  const usage = { in: 0, out: 0 };
  await readSSE(res, (j) => {
    if (j.type === 'content_block_delta' && j.delta?.type === 'text_delta') {
      text += j.delta.text; onDelta?.(j.delta.text);
    }
    if (j.type === 'content_block_delta' && j.delta?.type === 'thinking_delta') {
      reasoning += j.delta.thinking; onThought?.(j.delta.thinking);
    }
    if (j.type === 'message_start' && j.message?.usage) usage.in = j.message.usage.input_tokens || 0;
    if (j.type === 'message_delta' && j.usage) usage.out = j.usage.output_tokens || 0;
  });
  return { text, usage, reasoning };
}

async function chatGoogle(p, { system, messages, onDelta, signal, maxTokens }) {
  const contents = messages.map((m) => ({
    role: m.role === 'assistant' ? 'model' : 'user',
    parts: [{ text: m.content }],
  }));
  const body = {
    systemInstruction: { parts: [{ text: system }] },
    contents,
    generationConfig: { temperature: p.temperature, maxOutputTokens: maxTokens },
  };
  const url = `${p.base}/models/${encodeURIComponent(p.model)}:streamGenerateContent?alt=sse&key=${encodeURIComponent(p.key)}`;
  const res = await request(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), signal });
  if (!res.ok) throw fail(res, await res.text());

  let text = '';
  const usage = { in: 0, out: 0 };
  await readSSE(res, (j) => {
    const parts = j.candidates?.[0]?.content?.parts || [];
    for (const part of parts) {
      if (part.text) { text += part.text; onDelta?.(part.text); }
    }
    if (j.usageMetadata) {
      usage.in = j.usageMetadata.promptTokenCount || usage.in;
      usage.out = j.usageMetadata.candidatesTokenCount || usage.out;
    }
  });
  return { text, usage };
}
