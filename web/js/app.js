import { Game } from './zm.js';
import { Agent, DEFAULT_GOAL } from './agent.js';
import { PROVIDERS, providerConfig, listModels, normalizeBase, blockedReason } from './providers.js';
import { GAMES, gameById, fetchGameBytes, looksLikeStory } from './games.js';
import { filterModels, stepIndex } from './modellist.js';
import { applyLayout, QUERIES } from './layout.js';
import { mountSplitter } from './splitter.js';
import {
  WASM_MODELS, WASM_DEFAULT, wasmModel, preferredDevice, deviceKnown,
  loadModel, dropModel, storageInfo, requestPersistence, cachedModels, clearModelCache,
} from './wasm.js';
import {
  ASR_MODELS, ASR_DEFAULT, asrModel, transcribe, micSupported, startRecording, decodeToMono16k,
} from './asr.js';

const $ = (id) => document.getElementById(id);

// The model picker's state. `modelChoices` is what the provider last sent; `modelCursor` is where
// ↑/↓ has landed (-1 = nothing picked).
let modelChoices = [];
let modelCursor = -1;

function closeModelMenu() {
  const menu = $('modelMenu');
  if (!menu) return;
  menu.hidden = true;
  menu.innerHTML = '';
  modelCursor = -1;
  const input = $('modelInput');
  if (input) input.setAttribute('aria-expanded', 'false');
}

function chooseModel(id) {
  $('modelInput').value = id;
  closeModelMenu();
}

function renderModelMenu({ reveal = false, all = false } = {}) {
  const menu = $('modelMenu');
  const input = $('modelInput');
  // `all` is for the list button: you pressed list to see the list, not a filter of the id already
  // in the box. Typing anything switches back to filtering.
  const items = all ? [...modelChoices] : filterModels(modelChoices, input.value);
  menu.innerHTML = '';
  if (!modelChoices.length) { closeModelMenu(); return; }
  if (!items.length) {
    const empty = document.createElement('div');
    empty.className = 'model-item';
    empty.style.cursor = 'default';
    empty.textContent = 'no model id matches that';
    menu.appendChild(empty);
  }
  items.forEach((m, i) => {
    const item = document.createElement('button');
    item.type = 'button';
    item.className = 'model-item' + (i === modelCursor ? ' on' : '');
    item.setAttribute('role', 'option');
    item.setAttribute('aria-selected', i === modelCursor ? 'true' : 'false');
    item.dataset.model = m;
    item.textContent = m;
    menu.appendChild(item);
  });
  menu.hidden = false;
  input.setAttribute('aria-expanded', 'true');
  const chosen = menu.querySelector('.model-item.on');
  if (chosen) chosen.scrollIntoView({ block: 'nearest' });
  else if (reveal) menu.scrollIntoView({ block: 'nearest' });
}

const store = {
  get(k, d) {
    try { const v = localStorage.getItem('lpif.' + k); return v === null ? d : JSON.parse(v); }
    catch { return d; }
  },
  set(k, v) { try { localStorage.setItem('lpif.' + k, JSON.stringify(v)); } catch { /* quota */ } },
};

const defaultSettings = {
  provider: 'openai',
  model: '',
  baseUrl: '',
  temperature: 0.7,
  maxMoves: 200,
  cooldown: 1.5,
  stallMoves: 40,
  mode: 'auto',
  goal: '',
  noThinking: true,
  wasm: false,
  wasmModel: WASM_DEFAULT,
  voice: false,
  voiceModel: ASR_DEFAULT,
};

let settings = { ...defaultSettings, ...store.get('settings', {}) };
let keys = store.get('keys', {});           // per-provider, so switching never clobbers
let game = null;
let agent = null;
let currentMeta = null;                     // { id, title, author, ... } or { id:'upload', title, author }
let uploadBytes = null;

// ---------------------------------------------------------------- helpers
function toast(text, kind = '') {
  const el = document.createElement('div');
  el.className = 'toast ' + kind;
  el.textContent = text;
  $('toasts').appendChild(el);
  requestAnimationFrame(() => el.classList.add('show'));
  setTimeout(() => {
    el.classList.remove('show');
    setTimeout(() => el.remove(), 250);
  }, 2600);
}

function fmtTokens(n) { return n >= 1000 ? (n / 1000).toFixed(1) + 'k' : String(n); }

function currentModelLabel() {
  const p = PROVIDERS[settings.provider];
  if (!p) return 'Set up a model';
  if (settings.provider === 'wasm') {
    return `Browser · ${wasmModel(settings.model || settings.wasmModel).label}`;
  }
  if (!settings.model) return `${p.label} — pick a model`;
  return `${p.label.split(' ')[0]} · ${settings.model}`;
}

// ---------------------------------------------------------------- settings UI
function renderProviderOptions() {
  const sel = $('providerSel');
  sel.innerHTML = '';
  for (const [id, p] of Object.entries(PROVIDERS)) {
    // The in-browser provider only appears once the player has opted in.
    if (id === 'wasm' && !settings.wasm) continue;
    const opt = document.createElement('option');
    opt.value = id;
    opt.textContent = p.label;
    sel.appendChild(opt);
  }
  sel.value = settings.provider;
}

function syncSettingsForm() {
  const p = PROVIDERS[settings.provider];
  $('providerSel').value = settings.provider;
  $('keyInput').value = keys[settings.provider] || '';
  $('keyInput').placeholder = p?.keyOptional ? 'not needed for local servers' : 'paste your key';
  $('modelInput').value = settings.model || '';
  $('baseUrlInput').value = settings.baseUrl || p?.base || '';
  const local = settings.provider === 'wasm';
  $('keyInput').closest('label').hidden = local;
  $('modelInput').closest('label').hidden = local;
  $('baseUrlField').hidden = local || !(settings.provider === 'custom' || settings.provider === 'ollama');
  syncWasmPanel();
  syncVoicePanel();
  refreshStorage();
  $('tempInput').value = settings.temperature;
  $('maxMovesInput').value = settings.maxMoves;
  $('cooldownInput').value = settings.cooldown;
  $('savesSel').value = settings.saves || 'earned';
  $('endingsSel').value = settings.endings || 'single';
  $('noThinkingToggle').checked = settings.noThinking !== false;
  $('settingsMsg').textContent = p?.keyUrl ? `Get a key: ${p.keyUrl}` : (p?.hint || '');
  $('settingsMsg').className = 'msg';

  // The provider's own suggestions seed the menu, so it has something to offer before "list" has
  // asked the server for the full catalogue.
  modelChoices = [...(p?.models || [])];
  closeModelMenu();
}

function openSettings() {
  syncSettingsForm();
  $('settingsDlg').showModal();
}

// ---------------------------------------------------------------- in-browser panels
function sizeOf(spec) {
  return spec.size?.[preferredDevice()] ?? spec.size?.wasm ?? spec.size ?? '?';
}

function syncWasmPanel() {
  const on = !!settings.wasm;
  $('wasmToggle').checked = on;
  $('wasmBox').hidden = !on;

  const sel = $('wasmModelSel');
  if (!sel.options.length) {
    for (const m of WASM_MODELS) {
      const o = document.createElement('option');
      o.value = m.id;
      o.textContent = `${m.label} · ${sizeOf(m)} MB`;
      sel.appendChild(o);
    }
    sel.value = settings.wasmModel || WASM_DEFAULT;
  }
  const spec = wasmModel(sel.value);
  $('wasmNote').textContent = `${spec.note} Runs on ${preferredDevice() === 'webgpu' ? 'WebGPU' : 'WebAssembly'} in this tab.`;
}

function syncVoicePanel() {
  const on = !!settings.voice && micSupported();
  $('voiceToggle').checked = !!settings.voice;
  $('voiceToggle').disabled = !micSupported();
  $('voiceBox').hidden = !on;
  $('micBtn').hidden = !on;

  const sel = $('voiceModelSel');
  if (!sel.options.length) {
    for (const m of ASR_MODELS) {
      const o = document.createElement('option');
      o.value = m.id;
      o.textContent = `${m.label} · ${m.size} MB`;
      sel.appendChild(o);
    }
    sel.value = settings.voiceModel || ASR_DEFAULT;
  }
  $('voiceNote').textContent = asrModel(sel.value).note;
  if (!micSupported()) {
    $('voiceStatus').textContent = 'This browser has no microphone recording support.';
    $('voiceStatus').className = 'msg err';
  }
}

async function refreshStorage() {
  const el = $('storageStatus');
  if (!el) return;
  try {
    const info = await storageInfo();
    const repos = [...WASM_MODELS.map((m) => m.repo), ...ASR_MODELS.map((m) => m.repo)];
    const cached = await cachedModels(repos);
    const mb = (n) => (n / 1048576).toFixed(n > 10485760 ? 0 : 1);
    el.textContent = `${info.persisted ? 'Persistent storage: on' : 'Persistent storage: off'} · `
      + `${mb(info.usage)} MB used of ${info.quota ? mb(info.quota) : '?'} MB · `
      + `${cached.size} model${cached.size === 1 ? '' : 's'} cached`;
    $('persistBtn').disabled = info.persisted;
    $('persistBtn').textContent = info.persisted ? 'downloads are kept' : 'keep downloads';
  } catch (err) {
    el.textContent = `Storage info unavailable: ${err.message}`;
  }
}

// ---------------------------------------------------------------- voice input
let recorder = null;

async function toggleMic() {
  const btn = $('micBtn');
  const hint = $('micHint');
  hint.hidden = false;

  if (recorder && recorder.recording) {
    btn.classList.remove('live');
    const blob = await recorder.stop();
    recorder = null;
    hint.textContent = 'Transcribing on this device…';
    try {
      const audio = await decodeToMono16k(blob);
      const spec = asrModel(settings.voiceModel || ASR_DEFAULT);
      let lastPct = -1;
      const text = await transcribe(audio, spec, (p) => {
        if (p.pct != null && p.pct !== lastPct) {
          lastPct = p.pct;
          hint.textContent = `Loading ${spec.label}: ${p.pct}%`;
        }
      });
      if (text) {
        const input = $('typeInput');
        input.value = text;
        input.focus();
        input.setSelectionRange(text.length, text.length);
        hint.textContent = `Heard: “${text}” — Enter sends it, or edit first.`;
      } else {
        hint.textContent = 'Nothing recognised. Try again, a little closer to the mic.';
      }
      await refreshStorage();
    } catch (err) {
      hint.textContent = `Speech model failed: ${err.message}`;
    }
    return;
  }

  try {
    recorder = await startRecording();
    btn.classList.add('live');
    hint.textContent = 'Listening… tap the microphone again to stop.';
  } catch (err) {
    hint.textContent = `Microphone unavailable: ${err.message}`;
  }
}

function saveSettingsFromForm() {
  const provider = $('providerSel').value;
  const key = $('keyInput').value.trim();
  if (key) keys[provider] = key; else delete keys[provider];
  store.set('keys', keys);

  settings = {
    ...settings,
    provider,
    model: provider === 'wasm' ? $('wasmModelSel').value : $('modelInput').value.trim(),
    baseUrl: provider === 'wasm' ? '' : $('baseUrlInput').value.trim(),
    wasm: $('wasmToggle').checked,
    wasmModel: $('wasmModelSel').value,
    noThinking: $('noThinkingToggle').checked,
    voice: $('voiceToggle').checked,
    voiceModel: $('voiceModelSel').value,
    temperature: Math.max(0, Math.min(2, Number($('tempInput').value) || 0)),
    maxMoves: Math.max(1, Math.min(5000, Number($('maxMovesInput').value) || 200)),
    cooldown: Math.max(0, Math.min(120, Number($('cooldownInput').value) || 0)),
    saves: $('savesSel').value,
    endings: $('endingsSel').value,
  };
  store.set('settings', settings);
  $('modelName').textContent = currentModelLabel();
  $('modelBtn').classList.toggle('unset', !settings.model);

  if (agent) {
    agent.settings = { ...settings, apiKey: keys[provider] || '' };
    // A change of save policy applies to the run in progress, not just the next one.
    if (['earned', 'unlimited', 'off'].includes(settings.saves)) agent.savesMode = settings.saves;
    if (['single', 'all'].includes(settings.endings)) agent.endingsMode = settings.endings;
  }
  return providerReady();
}

function providerReady() {
  const p = PROVIDERS[settings.provider];
  if (!p) return false;
  if (!settings.model) return false;
  if (!keys[settings.provider] && !p.keyOptional) return false;
  return true;
}

function effectiveSettings() {
  return {
    ...settings,
    apiKey: keys[settings.provider] || '',
    baseUrl: settings.baseUrl || (PROVIDERS[settings.provider]?.base ?? ''),
  };
}

// ---------------------------------------------------------------- game picker
function renderGameList() {
  const list = $('gameList');
  list.innerHTML = '';
  for (const g of GAMES) {
    const btn = document.createElement('button');
    btn.className = 'game-item';
    btn.type = 'button';
    btn.innerHTML = `
      <div class="gi-main">
        <div class="gi-title">${g.title}</div>
        <div class="gi-meta">${g.author} · ${g.year}</div>
        <div class="gi-meta" style="font-family:inherit;color:#7c8497">${g.blurb}</div>
      </div>`;
    btn.addEventListener('click', () => { $('gameDlg').close(); startGameFromLibrary(g); });
    list.appendChild(btn);
  }
}

// ---------------------------------------------------------------- game setup
function clearGamePane() {
  $('gameOut').textContent = '';
  $('statusline').querySelectorAll('#stScore,#stMoves').forEach((e) => (e.textContent = ''));
  $('stRoom').textContent = '—';
}

function echoGame(text, kind = '') {
  const out = $('gameOut');
  const span = document.createElement('span');
  if (kind) span.className = kind;
  span.textContent = text;
  out.appendChild(span);
  out.scrollTop = out.scrollHeight;
}

function showIntroText(text) {
  if (!text) return;
  const div = document.createElement('div');
  div.className = 'banner';
  div.textContent = text;
  $('gameOut').appendChild(div);
  $('gameOut').scrollTop = $('gameOut').scrollHeight;
}

async function startGameFromLibrary(meta) {
  try {
    toast(`Loading ${meta.title}…`);
    const bytes = await fetchGameBytes(meta);
    await beginSession(bytes, meta);
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function startGameFromFile(file) {
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    if (!looksLikeStory(bytes)) throw new Error('That does not look like a Z-machine story (.z3/.z5/.z8).');
    const meta = { id: 'upload:' + file.name, title: file.name.replace(/\.[^.]+$/, ''), author: 'your file', upload: true };
    uploadBytes = bytes;
    await beginSession(bytes, meta);
  } catch (err) {
    toast(err.message, 'err');
  }
}

async function beginSession(bytes, meta) {
  if (agent) { agent.stop('switched games'); agent = null; }
  currentMeta = meta;
  $('gameName').textContent = meta.title;
  $('gameBtn').classList.remove('unset');
  store.set('lastGame', meta.id);

  clearGamePane();
  $('agentLog').innerHTML = '';

  game = new Game({
    onOutput: (t) => echoGame(t),
    onStatus: (st) => {
      if (st?.location) $('stRoom').textContent = st.location;
      if (Number.isFinite(st?.score)) $('stScore').textContent = `Score ${st.score}`;
      if (Number.isFinite(st?.turns)) $('stMoves').textContent = `Moves ${st.turns}`;
    },
    onQuit: () => addEntry('info', 'The game has ended.'),
    onError: (e) => addEntry('err', `Interpreter error: ${e.message}`),
  });

  const intro = await game.load(bytes, { id: meta.id, name: meta.title });
  showIntroText(intro);

  startAgent(intro);
}

function startAgent(introText) {
  if (agent) agent.stop('restart');
  const cfg = effectiveSettings();

  agent = new Agent({ game, gameName: currentMeta.title, settings: cfg, hooks: {
    onTurn: (n) => { $('turnBadge').textContent = `turn ${n}`; },
    onThinkingStart: () => {
      const el = document.createElement('div');
      el.className = 'entry think';
      el.innerHTML = '<div class="why"></div>';
      $('agentLog').appendChild(el);
      agent._thinkEl = el.querySelector('.why');
      scrollLog();
    },
    onThinkingDelta: (piece) => {
      if (!agent._thinkEl) return;
      agent._thinkEl.textContent += piece;
      scrollLog();
    },
    onAction: ({ command, why, turn }) => {
      // What streamed in was raw JSON; replace it with the one-line rationale.
      if (agent && agent._thinkEl) {
        agent._thinkEl.textContent = why || '(no rationale given)';
        agent._thinkEl = null;
      }
      addEntry('action', `<span class="turn">turn ${turn}</span><div class="cmd">&gt; ${escapeHtml(command)}</div>` +
        (why ? `<div class="why dim">${escapeHtml(why)}</div>` : ''), true);
    },
    onProposal: (p) => showProposal(p),
    onInfo: ({ level, text }) => addEntry(level === 'error' ? 'err' : level === 'warn' ? 'info' : level === 'good' ? 'good' : 'info', escapeHtml(text), true),
    onEcho: (cmd, by) => echoGame(`\n> ${cmd}\n`, by === 'player' ? 'echo player' : 'echo'),
    onState: (state) => renderState(state),
    onMode: (mode) => renderMode(mode),
    onUsage: (usage) => {
      $('usage').textContent = `${fmtTokens(usage.in)} in / ${fmtTokens(usage.out)} out · ${usage.calls} calls`;
    },
    onCooldown: ({ secondsLeft }) => {
      $('cooldownPill').hidden = !(secondsLeft > 0);
      $('cooldownPill').textContent = secondsLeft > 0 ? `cool-down ${secondsLeft.toFixed(1)}s` : '';
    },
    onFinished: (summary) => {
      addEntry('info', escapeHtml(`Run finished — ${summary.finish}`), true);
      $('turnBadge').textContent = '';
      $('cooldownPill').hidden = true;
      // The move limit is not the game ending, and it is no reason to throw the run away. The
      // session is still loaded and its memory is intact, so one tap buys another budget.
      if (String(summary.finish || '').startsWith('move limit') && agent) {
        const el = addEntry('good',
          'The move limit stopped it, not the game. Nothing is lost — same game, same map, same notes. ', true);
        const more = document.createElement('button');
        more.className = 'mini';
        more.textContent = `play another ${agent.moveStep} moves`;
        more.addEventListener('click', () => {
          more.disabled = true;
          if (agent) agent.extendMoves(agent.moveStep);
        });
        el.append(more);
      }
    },
  }});

  // Seed it with the opening screen so its first observation is complete.
  agent.pendingText.push(introText || '');
  agent.mode = settings.mode || 'auto';
  renderMode(agent.mode);
  renderState(agent.stateView());

  if (!providerReady()) {
    addEntry('info', 'Pick a model and paste an API key to start the AI.', true);
    openSettings();
    return;
  }
  addEntry('good', `Watching ${currentModelLabel()}.`, true);
  agent.run();
}

// ---------------------------------------------------------------- agent UI
function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function addEntry(kind, html, isHtml = false) {
  const el = document.createElement('div');
  el.className = 'entry ' + kind;
  if (isHtml) el.innerHTML = html; else el.textContent = html;
  $('agentLog').appendChild(el);
  scrollLog();
  return el;
}

function scrollLog() {
  const log = $('agentLog');
  log.scrollTop = log.scrollHeight;
}

function showProposal(p) {
  const box = $('proposal');
  if (!p) { box.hidden = true; return; }
  // A step-mode proposal is a question, and a question behind a collapsed AI pane is a stuck run.
  const stage = $('layout');
  if (stage.dataset.squeeze === 'game') delete stage.dataset.squeeze;
  $('proposalCmd').textContent = p.command;
  box.hidden = false;
  box.dataset.command = p.command;
}

function renderMode(mode) {
  document.querySelectorAll('.mode').forEach((b) => b.setAttribute('aria-pressed', String(b.dataset.mode === mode)));
}

function renderState(s) {
  $('goalInput').value = s.goal || '';
  $('subgoal').textContent = s.subgoal || '—';
  const inv = $('inventory');
  if (inv) {
    inv.textContent = (s.inventory || []).length
      ? `${s.inventory.join(', ')}${s.inventoryStale ? ' · may have changed' : ''}`
      : 'unknown — the AI has not looked';
  }
  const nb = $('notebook');
  nb.replaceChildren(...(s.notebook || []).map((item) => {
    const li = document.createElement('li');
    li.textContent = item;
    return li;
  }));
  $('notebookCount').textContent = (s.notebook || []).length
    ? `${s.notebook.length}/8`
    : '';
  $('notes').textContent = s.notes || 'nothing yet';
  $('rooms').innerHTML = s.rooms.map((r) => `<span class="room-pill">${escapeHtml(r)}</span>`).join('');
  $('roomCount').textContent = s.rooms.length ? `· ${s.rooms.length}` : '';
  renderSlots(s);
  // How much of this session is no longer sent verbatim.
  const folded = s.digest ? s.digest.turns : 0;
  $('memory').textContent = folded
    ? `memory: ${folded} earlier turn${folded === 1 ? '' : 's'} compressed`
    : '';

  // The status bar is driven from tracked state, not only from the interpreter:
  // V5+ games never call showStatusLine, so they would otherwise sit at "—".
  const room = s.rooms.length ? s.rooms[s.rooms.length - 1] : '—';
  $('stRoom').textContent = room;
  $('stScore').textContent = s.score != null ? `Score ${s.score}` : '';
  $('stMoves').textContent = s.moves ? `Moves ${s.moves}` : '';
}

/**
 * The three save slots. A slot shows where it was taken, because "A" alone tells nobody
 * anything; the buttons are the same actions the agent has, with the same token rule.
 */
function renderSlots(s) {
  const mode = s.savesMode || 'earned';
  const ended = !!s.gameEnded;
  const tokens = s.saves ? s.saves.tokens : 1;
  $('saveTokens').textContent = ended
    ? '· game over'
    : (mode === 'earned' ? `· ${tokens} token${tokens === 1 ? '' : 's'}` : `· ${mode}`);
  const host = $('slots');
  host.innerHTML = '';
  for (const entry of s.slots || []) {
    const label = entry.slot.toUpperCase();
    const meta = entry.meta || {};
    const named = entry.filled && meta.name ? ` <span class="slot-name">"${escapeHtml(meta.name)}"</span>` : '';
    const where = entry.filled
      ? `${named}${escapeHtml(meta.room || 'unknown room')}${meta.moves ? ` · move ${meta.moves}` : ''}`
      : 'empty';

    const row = document.createElement('div');
    row.className = 'slot';
    row.innerHTML = `<b>${label}</b><span class="slot-info">${where}</span>`;
    const saveBtn = document.createElement('button');
    saveBtn.className = 'mini';
    saveBtn.textContent = 'save';
    // A save taken at the death screen is worthless — it restores to the same menu.
    saveBtn.disabled = ended || mode === 'off' || (mode === 'earned' && tokens <= 0);
    saveBtn.title = ended
      ? 'The game has ended — type restart first'
      : (mode === 'off' ? 'Saving is off for this game' : '');
    saveBtn.addEventListener('click', () => {
      // Ask what the save is for: the name is the whole point of having three slots.
      const name = window.prompt(`Name slot ${label} (optional) — e.g. "before the well"`, meta.name || '');
      if (name === null) return;
      if (agent) agent.saveSlot(entry.slot, name.trim()).catch((e) => toast(e.message, 'err'));
    });
    const restoreBtn = document.createElement('button');
    restoreBtn.className = 'mini';
    restoreBtn.textContent = 'back';
    restoreBtn.disabled = !entry.filled;
    restoreBtn.addEventListener('click', () => {
      if (agent) agent.restoreSlot(entry.slot).catch((e) => toast(e.message, 'err'));
    });
    row.append(saveBtn, restoreBtn);
    host.appendChild(row);
  }
}

// ---------------------------------------------------------------- wiring
function boot() {
  renderProviderOptions();
  $('modelName').textContent = currentModelLabel();
  $('modelBtn').classList.toggle('unset', !settings.model);
  renderMode(settings.mode);

  // The backend is chosen by the worker at load time; this only re-quotes the size.
  if (deviceKnown()) syncWasmPanel();

  $('gameBtn').addEventListener('click', () => { renderGameList(); $('gameDlg').showModal(); });
  $('modelBtn').addEventListener('click', openSettings);
  $('helpBtn').addEventListener('click', () => $('helpDlg').showModal());
  $('helpClose').addEventListener('click', () => $('helpDlg').close());
  $('statsBtn').addEventListener('click', () => {
    const s = agent ? agent.summary() : { note: 'no agent running' };
    $('statsBody').textContent = JSON.stringify(s, null, 2);
    $('statsDlg').showModal();
  });
  $('statsClose').addEventListener('click', () => $('statsDlg').close());
  $('gameCancel').addEventListener('click', () => $('gameDlg').close());

  $('providerSel').addEventListener('change', () => {
    settings.provider = $('providerSel').value;
    settings.model = '';
    settings.baseUrl = '';
    syncSettingsForm();
  });

  // Clean up the address as soon as it is typed, and raise a mixed-content clash
  // before the first request: the browser's own message ("Load failed") names nothing.
  $('baseUrlInput').addEventListener('change', () => {
    const kind = (PROVIDERS[$('providerSel').value] || {}).kind;
    const cleaned = normalizeBase($('baseUrlInput').value, kind);
    $('baseUrlInput').value = cleaned;
    const msg = $('settingsMsg');
    const blocked = blockedReason(cleaned);
    if (blocked) {
      msg.textContent = blocked;
      msg.className = 'msg err';
    } else if (msg.classList.contains('err')) {
      msg.textContent = '';
      msg.className = 'msg';
    }
  });

  // ---- in-browser model panel
  $('wasmToggle').addEventListener('change', () => {
    const on = $('wasmToggle').checked;
    settings.wasm = on;
    if (on) settings.provider = 'wasm';
    else if (settings.provider === 'wasm') settings.provider = 'openai';
    store.set('settings', settings);
    renderProviderOptions();
    syncSettingsForm();
  });

  $('wasmModelSel').addEventListener('change', () => {
    settings.wasmModel = $('wasmModelSel').value;
    store.set('settings', settings);
    syncWasmPanel();
    $('modelName').textContent = currentModelLabel();
  });

  $('wasmLoadBtn').addEventListener('click', async () => {
    const spec = wasmModel($('wasmModelSel').value);
    const status = $('wasmStatus');
    const meter = $('wasmMeter');
    const fill = $('wasmMeterFill');
    const expectedMB = Number(sizeOf(spec)) || 0;
    status.className = 'msg';
    meter.hidden = false;
    fill.style.width = '0%';

    // Browsers hand out less cache than people expect — a few hundred MB on a phone. Starting a
    // 180 MB download into a smaller quota fails partway through and looks exactly like a hang.
    const st = await storageInfo().catch(() => null);
    if (st && st.quota && expectedMB && st.quota / 1048576 < expectedMB * 1.4) {
      status.className = 'msg err';
      status.textContent = `This browser offers about ${Math.round(st.quota / 1048576)} MB of storage and `
        + `${spec.label} needs ${expectedMB} MB, so the download would fail partway. Try the smallest model, `
        + 'or clear site data first.';
      meter.hidden = true;
      return;
    }
    status.textContent = `Starting ${spec.label} — about ${expectedMB} MB.`;

    // Progress arrives per file and restarts at 0 for each one, so the bar has to be built from
    // the bytes across all of them; otherwise it sits at "tokenizer.json 100%" for the whole
    // weight download, which is most of it.
    const files = new Map();
    let lastEvent = Date.now();
    const paint = () => {
      let loaded = 0, total = 0;
      for (const f of files.values()) { loaded += f.loaded; total += f.total; }
      const mb = (n) => (n / 1048576).toFixed(1);
      fill.style.width = total ? `${Math.min(99, Math.round((loaded / total) * 100))}%` : '0%';
      status.textContent = total || loaded
        ? `Downloading ${mb(loaded)} of about ${Math.max(expectedMB, Math.round(total / 1048576))} MB — ${spec.label}`
        : `Waiting for ${spec.label}…`;
    };

    const watchdog = setInterval(() => {
      const idle = Math.round((Date.now() - lastEvent) / 1000);
      if (idle >= 25) {
        status.className = 'msg warn';
        status.textContent = `Still downloading — nothing new for ${idle} s. This is normal on a slow `
          + 'connection; if the number stops moving for minutes, cancel and pick a smaller model.';
      }
    }, 5000);

    try {
      await loadModel(spec, (p) => {
        lastEvent = Date.now();
        status.className = 'msg';
        if (p.file) {
          const prev = files.get(p.file) || { loaded: 0, total: 0 };
          // Downloads only ever grow; "done" events with no size reported must not wipe what
          // earlier events already counted.
          files.set(p.file, {
            loaded: Math.max(prev.loaded, p.loaded ?? 0),
            total: Math.max(prev.total, p.total ?? 0),
          });
        }
        paint();
      });
      status.className = 'msg ok';
      status.textContent = `${spec.label} is loaded and stays cached. Switch to Auto and it plays on its own.`;
      fill.style.width = '100%';
      await refreshStorage();
    } catch (err) {
      status.className = 'msg err';
      status.textContent = `Could not load ${spec.label}: ${err.message}`;
      meter.hidden = true;
    } finally {
      clearInterval(watchdog);
    }
  });

  $('wasmDropBtn').addEventListener('click', async () => {
    const spec = wasmModel($('wasmModelSel').value);
    await dropModel(spec);
    await clearModelCache([spec.repo]);
    $('wasmStatus').className = 'msg';
    $('wasmStatus').textContent = `${spec.label} deleted from this browser.`;
    $('wasmMeter').hidden = true;
    await refreshStorage();
  });

  // ---- voice
  $('voiceToggle').addEventListener('change', () => {
    settings.voice = $('voiceToggle').checked;
    store.set('settings', settings);
    syncVoicePanel();
  });

  $('voiceModelSel').addEventListener('change', () => {
    settings.voiceModel = $('voiceModelSel').value;
    store.set('settings', settings);
    syncVoicePanel();
  });

  $('micBtn').addEventListener('click', toggleMic);

  // ---- storage
  $('persistBtn').addEventListener('click', async () => {
    const ok = await requestPersistence();
    await refreshStorage();
    // refreshStorage rewrites the line, so the explanation goes after it.
    $('storageStatus').textContent = ok
      ? 'Persistent storage granted — model downloads will not be evicted.'
      : 'The browser declined for now. It usually grants this once the app is installed to the home screen and used a few times; downloads still work meanwhile.';
  });

  $('clearModelsBtn').addEventListener('click', async () => {
    await clearModelCache([...WASM_MODELS.map((m) => m.repo), ...ASR_MODELS.map((m) => m.repo)]);
    $('storageStatus').textContent = 'Model cache cleared.';
    await refreshStorage();
  });

  $('listModelsBtn').addEventListener('click', async () => {
    const msg = $('settingsMsg');
    msg.className = 'msg';
    msg.textContent = 'Asking the provider for its model list…';
    closeModelMenu();
    try {
      const p = providerConfig({
        provider: $('providerSel').value,
        apiKey: $('keyInput').value.trim(),
        baseUrl: $('baseUrlInput').value.trim(),
        model: '',
      });
      const blocked = blockedReason(normalizeBase($('baseUrlInput').value.trim(),
        (PROVIDERS[$('providerSel').value] || {}).kind));
      if (blocked) throw new Error(blocked);
      modelChoices = await listModels(p);
      // Put the cursor on the model already in the box, so the list opens where you are.
      modelCursor = modelChoices.indexOf($('modelInput').value.trim());
      renderModelMenu({ reveal: true, all: true });
      msg.textContent = modelChoices.length
        ? `${modelChoices.length} models — tap one, or type to filter.`
        : 'The provider sent no models.';
      msg.className = modelChoices.length ? 'msg ok' : 'msg err';
      if (modelChoices.length === 1) $('modelInput').value = modelChoices[0];
    } catch (err) {
      msg.textContent = err.message;
      msg.className = 'msg err';
    }
  });

  // The model list. A <datalist> is accepted and then never shown on Firefox for Android, which left
  // a phone with no way to pick from a provider's list at all — so this is a real, scrollable list.
  // Opening the menu by hand means "show me the models": if the box already holds a model id, the
  // whole list comes up with the cursor on it rather than the single item that matches it. A partial
  // query typed by hand still filters — that is the bot typing, not the person browsing.
  const openModelMenu = () => {
    if (!modelChoices.length) return;
    const exact = modelChoices.indexOf($('modelInput').value.trim());
    modelCursor = exact;
    renderModelMenu(exact >= 0 ? { all: true, reveal: true } : {});
  };
  $('modelInput').addEventListener('focus', openModelMenu);
  // Focus alone is not enough on a phone: tapping the field you are already in fires no focus event,
  // so a list closed by picking one could not be reopened without blurring first.
  $('modelInput').addEventListener('click', () => {
    if ($('modelMenu').hidden) openModelMenu();
  });
  $('modelInput').addEventListener('input', () => {
    modelCursor = -1;
    if (modelChoices.length) renderModelMenu({});
  });
  $('modelInput').addEventListener('keydown', (e) => {
    if (!modelChoices.length) return;
    const items = filterModels(modelChoices, $('modelInput').value);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      modelCursor = stepIndex(modelCursor, e.key === 'ArrowDown' ? 1 : -1, items.length);
      renderModelMenu({});
    } else if (e.key === 'Enter' && modelCursor >= 0 && !$('modelMenu').hidden) {
      e.preventDefault();
      chooseModel(items[modelCursor]);
    } else if (e.key === 'Escape') {
      closeModelMenu();
    }
  });
  // pointerdown, not click: it fires before the input can lose focus and take the menu with it.
  $('modelMenu').addEventListener('pointerdown', (e) => {
    const item = e.target.closest('[data-model]');
    if (!item) return;
    e.preventDefault();
    chooseModel(item.dataset.model);
  });
  document.addEventListener('pointerdown', (e) => {
    if ($('modelMenu').hidden) return;
    if (e.target.closest('#modelMenu') || e.target.closest('.model-row')) return;
    closeModelMenu();
  });

  $('settingsDlg').addEventListener('close', () => {
    closeModelMenu();
    if ($('settingsDlg').returnValue === 'cancel') return;
    const ok = saveSettingsFromForm();
    if (!ok) {
      if (currentMeta) addEntry('info', 'Still missing a model or key.', true);
      return;
    }
    // Settings saved after a game was already loaded: start the loop now.
    if (agent && !agent.running) {
      addEntry('good', `Watching ${currentModelLabel()}.`, true);
      agent.run();
    }
  });

  $('typeForm').addEventListener('submit', async (e) => {
    e.preventDefault();
    const input = $('typeInput');
    const cmd = input.value.trim();
    if (!cmd) return;
    input.value = '';
    if (!game) { toast('Choose a game first'); return; }
    if (agent) await agent.playerCommand(cmd);
    else {
      echoGame(`\n> ${cmd}\n`, 'echo player');
      try { showIntroText(await game.send(cmd)); } catch (err) { toast(err.message, 'err'); }
    }
  });

  $('adviceForm').addEventListener('submit', (e) => {
    e.preventDefault();
    const input = $('adviceInput');
    if (!agent) { toast('No agent running'); return; }
    agent.advise(input.value);
    input.value = '';
  });

  document.querySelectorAll('.mode').forEach((b) => {
    b.addEventListener('click', () => {
      settings.mode = b.dataset.mode;
      store.set('settings', settings);
      renderMode(settings.mode);
      if (agent) agent.setMode(settings.mode);
    });
  });

  const goal = $('goalInput');
  goal.addEventListener('change', () => {
    settings.goal = goal.value;
    store.set('settings', settings);
    if (agent) agent.setGoal(goal.value || DEFAULT_GOAL);
  });

  $('approveBtn').addEventListener('click', () => agent && agent.approve());
  $('editBtn').addEventListener('click', () => {
    const box = $('proposal');
    const edited = prompt('Edit the command', box.dataset.command || '');
    if (edited) agent && agent.approve(edited.trim());
  });
  $('rejectBtn').addEventListener('click', () => {
    const note = prompt('Tell the agent why (optional)', '') || '';
    agent && agent.reject(note.trim());
  });

  $('uploadInput').addEventListener('change', (e) => {
    const file = e.target.files?.[0];
    if (file) startGameFromFile(file);
    e.target.value = '';
  });

  document.addEventListener('keydown', (e) => {
    const typing = /^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '');
    if (!agent || $('proposal').hidden || typing) return;
    if (e.key === 'Enter') { e.preventDefault(); agent.approve(); }
    else if (e.key === 'e') { e.preventDefault(); $('editBtn').click(); }
    else if (e.key === 'n') { e.preventDefault(); $('rejectBtn').click(); }
  });

  // Reopen the last game so a reload does not lose your place in the library.
  const last = store.get('lastGame', null);
  if (last) {
    const meta = gameById(last);
    if (meta) startGameFromLibrary(meta);
  }

  $('modelName').addEventListener('click', openSettings);

  // The stage. CSS decides the frame; this wires the rule, the squeeze and the State drawer.
  mountSplitter({ layout: $('layout'), splitter: $('splitter'), onTap: cycleFocus });
  applyLayout($('layout'));
  watchLayout();
  wireStateDrawer();
  wireKeyboardFit();
}

// ---------------------------------------------------------------- the stage
const SQUEEZE = ['', 'game', 'agent'];

/** Tap the rule: both panes → game → AI → both. */
function cycleFocus() {
  const el = $('layout');
  if (!el.dataset.axis) return;                  // desktop: there is nothing to hand over
  const next = SQUEEZE[(SQUEEZE.indexOf(el.dataset.squeeze || '') + 1) % SQUEEZE.length];
  if (next) el.dataset.squeeze = next; else delete el.dataset.squeeze;
  $('splitter').setAttribute('aria-valuetext',
    next === 'game' ? 'game focused' : next === 'agent' ? 'AI focused' : 'both panes');
}

function watchLayout() {
  const relayout = () => applyLayout($('layout'));
  addEventListener('resize', relayout);
  addEventListener('orientationchange', () => setTimeout(relayout, 150));
  for (const q of [QUERIES.segH, QUERIES.segV]) {
    const mq = matchMedia(q);
    if (mq.addEventListener) mq.addEventListener('change', relayout); else mq.addListener(relayout);
  }
  $('layout').addEventListener('layoutchange', () => {
    // Leaving the stage drops the focus mode; a desktop grid has no squeeze.
    if (!$('layout').dataset.axis) delete $('layout').dataset.squeeze;
  });
}

/** Goal, notebook, saves and the model's memory: a drawer where there is no third column. */
function wireStateDrawer() {
  const pane = $('statePane'), scrim = $('stateScrim'), btn = $('stateBtn');
  const setOpen = (open) => {
    pane.classList.toggle('open', open);
    scrim.hidden = !open;
    btn.setAttribute('aria-expanded', String(open));
    (open ? $('goalInput') : btn).focus({ preventScroll: true });
  };
  btn.addEventListener('click', () => setOpen(!pane.classList.contains('open')));
  scrim.addEventListener('click', () => setOpen(false));
  addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && pane.classList.contains('open')) setOpen(false);
  });
}

/** Keep the composer above an on-screen keyboard on the browsers that do not resize the page. */
function wireKeyboardFit() {
  const vv = window.visualViewport;
  if (vv) {
    const fit = () => {
      const gap = innerHeight - vv.height;
      const root = document.documentElement;
      if (gap > 60) root.style.setProperty('--vvh', `${Math.round(vv.height)}px`);
      else root.style.removeProperty('--vvh');
    };
    vv.addEventListener('resize', fit);
    vv.addEventListener('scroll', fit);
    fit();
  }
  for (const id of ['typeInput', 'adviceInput']) {
    $(id).addEventListener('focus', () => setTimeout(() => $(id).scrollIntoView({ block: 'nearest' }), 250));
  }
}

// ---------------------------------------------------------------- PWA
let deferredPrompt = null;
window.addEventListener('beforeinstallprompt', (e) => {
  e.preventDefault();
  deferredPrompt = e;
  $('installBtn').hidden = false;
});
$('installBtn').addEventListener('click', async () => {
  if (!deferredPrompt) return;
  deferredPrompt.prompt();
  await deferredPrompt.userChoice;
  deferredPrompt = null;
  $('installBtn').hidden = true;
});

if ('serviceWorker' in navigator) {
  // A live session is an hour of moves held in memory: the interpreter, the map, the notes, the
  // agent's whole history. A deploy must not throw that away, so a page with a game on it is never
  // reloaded underneath the player — it gets a button instead, and reloads when they say so.
  const sessionLive = () => !!(agent && (agent.running || agent.turns > 0 || agent.agentMoves > 0));
  $('updateBtn').addEventListener('click', () => window.location.reload());

  window.addEventListener('load', async () => {
    try {
      const reg = await navigator.serviceWorker.register('sw.js', { scope: './' });
      // A redeploy is otherwise invisible for one load.
      let refreshing = false;
      // The very first worker claiming an uncontrolled page is not an update: the code on screen is
      // the code it just installed. Only a claim that replaces a worker means a new build.
      let firstClaim = !navigator.serviceWorker.controller;
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (refreshing) return;
        if (firstClaim) { firstClaim = false; return; }
        if (sessionLive()) {
          $('updateBtn').hidden = false;
          addEntry('info', 'A new version is ready. The page will not reload by itself while a game '
            + 'is loaded — use Update in the header when you are done with this run.', true);
          return;
        }
        refreshing = true;
        window.location.reload();
      });
      reg.update();
    } catch (err) {
      console.warn('service worker failed', err);
    }
  });
}

boot();

// Debug handle: the app is a static page, so exposing state costs nothing and
// makes it possible to drive and inspect it without a bundler or test harness.
window.__lpif = {
  get agent() { return agent; },
  get game() { return game; },
  get settings() { return settings; },
  get meta() { return currentMeta; },
  pick: (id) => { const m = gameById(id); if (m) startGameFromLibrary(m); },
  send: (cmd) => agent && agent.playerCommand(cmd),
};
