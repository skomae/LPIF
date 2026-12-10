import { Game } from './zm.js';
import { Agent, DEFAULT_GOAL } from './agent.js';
import { PROVIDERS, providerConfig, listModels, normalizeBase, blockedReason } from './providers.js';
import { GAMES, gameById, fetchGameBytes, looksLikeStory } from './games.js';

const $ = (id) => document.getElementById(id);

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
  if (!settings.model) return `${p.label} — pick a model`;
  return `${p.label.split(' ')[0]} · ${settings.model}`;
}

// ---------------------------------------------------------------- settings UI
function renderProviderOptions() {
  const sel = $('providerSel');
  sel.innerHTML = '';
  for (const [id, p] of Object.entries(PROVIDERS)) {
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
  $('baseUrlField').hidden = !(settings.provider === 'custom' || settings.provider === 'ollama');
  $('tempInput').value = settings.temperature;
  $('maxMovesInput').value = settings.maxMoves;
  $('cooldownInput').value = settings.cooldown;
  $('settingsMsg').textContent = p?.keyUrl ? `Get a key: ${p.keyUrl}` : (p?.hint || '');
  $('settingsMsg').className = 'msg';

  const dl = $('modelList');
  dl.innerHTML = '';
  for (const m of p?.models || []) {
    const o = document.createElement('option');
    o.value = m;
    dl.appendChild(o);
  }
}

function openSettings() {
  syncSettingsForm();
  $('settingsDlg').showModal();
}

function saveSettingsFromForm() {
  const provider = $('providerSel').value;
  const key = $('keyInput').value.trim();
  if (key) keys[provider] = key; else delete keys[provider];
  store.set('keys', keys);

  settings = {
    ...settings,
    provider,
    model: $('modelInput').value.trim(),
    baseUrl: $('baseUrlInput').value.trim(),
    temperature: Math.max(0, Math.min(2, Number($('tempInput').value) || 0)),
    maxMoves: Math.max(1, Math.min(5000, Number($('maxMovesInput').value) || 200)),
    cooldown: Math.max(0, Math.min(120, Number($('cooldownInput').value) || 0)),
  };
  store.set('settings', settings);
  $('modelName').textContent = currentModelLabel();
  $('modelBtn').classList.toggle('unset', !settings.model);

  if (agent) {
    agent.settings = { ...settings, apiKey: keys[settings.provider] || '' };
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
  $('notes').textContent = s.notes || 'nothing yet';
  $('rooms').innerHTML = s.rooms.map((r) => `<span class="room-pill">${escapeHtml(r)}</span>`).join('');
  $('roomCount').textContent = s.rooms.length ? `· ${s.rooms.length}` : '';

  // The status bar is driven from tracked state, not only from the interpreter:
  // V5+ games never call showStatusLine, so they would otherwise sit at "—".
  const room = s.rooms.length ? s.rooms[s.rooms.length - 1] : '—';
  $('stRoom').textContent = room;
  $('stScore').textContent = s.score != null ? `Score ${s.score}` : '';
  $('stMoves').textContent = s.moves ? `Moves ${s.moves}` : '';
}

// ---------------------------------------------------------------- wiring
function boot() {
  renderProviderOptions();
  $('modelName').textContent = currentModelLabel();
  $('modelBtn').classList.toggle('unset', !settings.model);
  renderMode(settings.mode);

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

  $('listModelsBtn').addEventListener('click', async () => {
    const msg = $('settingsMsg');
    msg.className = 'msg';
    msg.textContent = 'Asking the provider for its model list…';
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
      const models = await listModels(p);
      const dl = $('modelList');
      dl.innerHTML = '';
      for (const m of models) {
        const o = document.createElement('option');
        o.value = m;
        dl.appendChild(o);
      }
      msg.textContent = `${models.length} models available — pick one (start typing to search).`;
      msg.className = 'msg ok';
      if (models.length === 1) $('modelInput').value = models[0];
    } catch (err) {
      msg.textContent = err.message;
      msg.className = 'msg err';
    }
  });

  $('settingsDlg').addEventListener('close', () => {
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

  // Narrow screens show one pane at a time.
  $('tabBtn').addEventListener('click', () => {
    document.body.dataset.tab = document.body.dataset.tab === 'ai' ? 'game' : 'ai';
  });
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
  window.addEventListener('load', async () => {
    try {
      const reg = await navigator.serviceWorker.register('sw.js', { scope: './' });
      // A redeploy is otherwise invisible for one load.
      let refreshing = false;
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (refreshing) return;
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
