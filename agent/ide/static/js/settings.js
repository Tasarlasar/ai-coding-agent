// Settings editor (VS Code style): search, scope tabs, grouped sections, JSON view. Secrets are write-only.
import { api } from './api.js';
import { $, clear, confirmBox, h, toast } from './dom.js';
import { icon } from './services/icons.js';
import { createPersist } from './services/persist.js';
import { applyTheme, currentTheme, onThemeChange } from './services/themes.js';
import { GROUPS, buildSchema, checkpointRequest, currentValue, editorOptions, filterSettings, groupSettings, highlightRuns,
  isModified, mergePrefs, scopeName, toRequest, validationMessage } from './lib/settings-model.js';
import { store } from './store.js';

const USER_PREFS = 'agentide:user-prefs';
let scope = 'global';
let query = '';
let mode = 'form';          // 'form' | 'json'
let data = null;
let side = null;
let wsPersist = createPersist(localStorage, '');
let editor = null;
const schema = buildSchema();
const errors = new Map();   // key -> message

// ---- UI preferences (browser side): user scope in localStorage, workspace scope per workspace ----
const readUser = () => { try { return JSON.parse(localStorage.getItem(USER_PREFS) || '{}') || {}; } catch (e) { return {}; } };
const readWs = () => wsPersist.get('prefs', {}) || {};
const prefsFor = (sc) => (sc === 'global' ? readUser() : readWs());
function writePrefs(sc, prefs) {
  if (sc === 'global') { try { localStorage.setItem(USER_PREFS, JSON.stringify(prefs)); } catch (e) { /* ignore */ } } else wsPersist.set('prefs', prefs);
}
export function effectivePrefs() { return { ...mergePrefs(readUser(), readWs()), 'workbench.colorTheme': currentTheme() }; }
export function applyEditorPrefs() { if (editor) editor.setOptions(editorOptions(effectivePrefs())); }
function applyUiPref(key, value) {
  if (key === 'workbench.colorTheme') { if (value) applyTheme(value); return; }
  applyEditorPrefs();
}

export function initSettings(deps) {
  wsPersist = deps.persist;
  editor = deps.editor;
  const prefs = mergePrefs(readUser(), readWs());
  if (prefs['workbench.colorTheme']) applyTheme(prefs['workbench.colorTheme']);
  applyEditorPrefs();
  onThemeChange(() => { if (open()) render(); });
}

const open = () => store.get().view === 'settings' && Boolean(data);

// ---- saving ----
async function saveServer(key, value, okMessage) {
  try {
    const res = value === null ? await api.clearSetting(scope, key) : await api.saveSetting(scope, key, value);
    data = res.settings;
    errors.delete(key);
    if (okMessage) toast(okMessage, 'ok', 1800);
  } catch (e) {
    errors.set(key, e.message);
    toast(e.message, 'error');
    try { data = await api.settings(); } catch (e2) { /* keep the old view */ }
  }
  render();
}
function saveUi(entry, value) {
  const prefs = { ...prefsFor(scope) };
  if (value === null || value === undefined) delete prefs[entry.key]; else prefs[entry.key] = value;
  writePrefs(scope, prefs);
  errors.delete(entry.key);
  applyUiPref(entry.key, value === null ? mergePrefs(readUser(), readWs())[entry.key] ?? entry.default : value);
  render();
}
function commit(entry, raw) {
  const req = toRequest(entry, raw);
  if (!req) { errors.set(entry.key, validationMessage(entry) || 'Invalid value'); render(); return; }
  if (entry.kind === 'ui') { saveUi(entry, req.value); return; }
  const cleared = req.value === null;
  saveServer(entry.key, req.value, cleared ? `${entry.label} reset (default applies)` : `${entry.label} saved`);
}
async function resetEntry(entry) {
  if (entry.kind === 'ui') { saveUi(entry, null); return; }
  await saveServer(entry.key, null, `${entry.label} reset (default applies)`);
}

// ---- controls ----
function control(entry, value, disabled) {
  const label = entry.label;
  if (entry.type === 'readonly') return h('div', { class: 'si-readonly', text: String(value) });
  if (entry.type === 'boolean') {
    return h('input', { type: 'checkbox', checked: Boolean(value), disabled, 'aria-label': label, onchange: (e) => {
      if (entry.key.startsWith('factory.checkpoints.')) saveServer('factory.checkpoints', checkpointRequest(data, entry.key.split('.')[2], e.target.checked).value, 'Checkpoint setting saved');
      else if (entry.kind === 'ui') saveUi(entry, e.target.checked); else saveServer(entry.key, e.target.checked, `${label} saved`);
    } });
  }
  if (entry.type === 'enum') {
    const modeSelect = entry.key.startsWith('permissions.');
    return h('select', { disabled, 'aria-label': label, onchange: async (e) => {
      if (modeSelect && scope === 'workspace' && e.target.value === 'allow'
        && !(await confirmBox('Loosen permission?', `A workspace file setting ${entry.key}=allow lets agents run these actions without asking. You will be asked to honor it per session.`, 'Save'))) { render(); return; }
      commit(entry, e.target.value);
    } }, ...entry.enum.map((v) => h('option', { value: v, text: (entry.labels && entry.labels[v]) || v, selected: v === value })));
  }
  if (entry.type === 'secret') {
    const input = h('input', { type: 'password', autocomplete: 'off', id: 'api-key', disabled, 'aria-label': label,
      placeholder: data && data.key_set ? 'a key is stored (hidden)' : 'paste an API key' });
    return h('div', { class: 'row' }, input, h('button', { class: 'small', text: 'Save key', disabled, onclick: async () => {
      const v = input.value;
      input.value = '';
      if (!v.trim()) return;
      try { await api.saveKey(v); toast('Key saved (hidden)', 'ok'); data = await api.settings(); } catch (e) { toast(e.message, 'error'); }
      render();
    } }));
  }
  const input = h('input', { type: entry.type === 'number' ? 'number' : 'text', value: value ?? '', disabled, 'aria-label': label,
    placeholder: entry.placeholder || (entry.type === 'number' ? (entry.default == null ? 'default' : String(entry.default)) : 'default'),
    min: entry.min, max: entry.max, class: entry.type === 'number' ? 'si-num' : 'si-text', onchange: () => commit(entry, input.value) });
  return input;
}

function markText(text) {
  return highlightRuns(text, query).map((r) => (r.hit ? h('mark', { text: r.text }) : r.text));
}

function item(entry, prefs) {
  const value = currentValue(entry, data, prefs);
  const modified = isModified(entry, value);
  const scoped = entry.scopes.length === 0 || entry.scopes.includes(scope);
  const disabled = !scoped;
  const err = errors.get(entry.key);
  const cat = entry.group;
  return h('div', { class: `si${modified ? ' modified' : ''}`, dataset: { key: entry.key }, role: 'group', 'aria-label': `${cat}: ${entry.label}` },
    h('div', { class: 'si-head' },
      h('span', { class: 'si-dot', title: 'This setting has been modified' }),
      h('span', { class: 'si-cat', text: `${cat}: ` }), h('span', { class: 'si-title' }, markText(entry.label)),
      modified && scoped ? h('button', { class: 'si-gear ghost', title: 'Reset Setting', 'aria-label': `Reset ${entry.label}`, onclick: () => resetEntry(entry) }, icon('discard', 14)) : null),
    h('div', { class: 'si-desc' }, markText(entry.description), entry.type !== 'readonly' ? h('span', { class: 'si-key', text: ` ${entry.key}` }) : null),
    control(entry, value, disabled),
    disabled ? h('div', { class: 'si-note', text: `Not available in ${scopeName(scope)} settings: ${scopeName(entry.scopes[0] || 'global')} only.` }) : null,
    err ? h('div', { class: 'si-error', role: 'alert', text: err }) : null);
}

function section(g, prefs) {
  const nodes = [h('h3', { class: 'sg', id: `sg-${g.group}`, text: g.group })];
  let lastSub = '';
  for (const e of g.items) {
    const sub = e.section === 'checkpoints' ? 'Approval checkpoints' : e.role ? 'Per-role models' : '';
    if (sub && sub !== lastSub) nodes.push(h('h4', { class: 'sg-sub', text: sub }));
    lastSub = sub;
    nodes.push(item(e, prefs));
  }
  return h('section', { class: 'sg-section', dataset: { group: g.group } }, nodes);
}

function renderTocSide() {
  if (!side) return;
  clear(side);
  side.append(h('div', { class: 'view-title', text: 'Settings' }),
    h('nav', { class: 'toc', 'aria-label': 'Settings sections' }, GROUPS.map((g) => h('button', { class: 'toc-item', dataset: { group: g }, text: g, onclick: () => {
      query = ''; mode = 'form'; render();
      const el = document.getElementById(`sg-${g}`);
      if (el) el.scrollIntoView({ block: 'start' });
    } }))));
}

function warningsCard() {
  if (!data.warnings.length) return null;
  return h('div', { class: 'card amber' }, ...data.warnings.map((w) => h('div', { text: w })),
    Object.keys(data.loosened).length ? h('div', { class: 'row', style: 'margin-top:6px' },
      h('span', { text: data.honor_loosening ? 'Workspace loosening is honored for this session.' : 'Workspace loosening is ignored until you honor it.' }),
      h('button', { class: 'small', text: 'Honor', onclick: async () => { await api.honor(true); load(); } }),
      h('button', { class: 'small', text: 'Ignore', onclick: async () => { await api.honor(false); load(); } })) : null);
}

async function jsonView(box) {
  box.append(h('div', { class: 'muted', text: 'Read-only view of the settings files for this scope. Secret values are masked. Change values in the settings list.' }));
  try {
    const raw = await api.settingsRaw(scope);
    for (const f of raw.files) box.append(h('div', { class: 'jf' }, h('div', { class: 'jf-name', text: f.exists ? f.name : `${f.name} (not created yet)` }), h('pre', { class: 'jf-text', text: f.text })));
  } catch (e) { box.append(h('div', { class: 'si-error', text: e.message })); }
  const prefs = prefsFor(scope);
  box.append(h('div', { class: 'jf' }, h('div', { class: 'jf-name', text: `Editor and workbench preferences (${scopeName(scope)}, stored in this browser)` }), h('pre', { class: 'jf-text', text: `${JSON.stringify(prefs, null, 2)}\n` })));
}

function render() {
  const view = $('#view');
  if (!open() || !view) return;
  const keepScroll = view.scrollTop;
  clear(view);
  view.classList.add('view');
  const prefs = effectivePrefs();
  const search = h('input', { type: 'search', id: 'settings-search', class: 'si-search', placeholder: 'Search settings', 'aria-label': 'Search settings', value: query,
    oninput: (e) => { query = e.target.value; mode = 'form'; renderBody(); } });
  const tabs = h('div', { class: 'scope-tabs', role: 'tablist', 'aria-label': 'Settings scope' }, ['global', 'workspace'].map((sc) => h('button', { role: 'tab', class: `scope-tab${scope === sc ? ' active' : ''}`,
    dataset: { scope: sc }, 'aria-selected': String(scope === sc), text: scopeName(sc), title: sc === 'global' ? 'Applies to all workspaces' : 'Applies to this workspace only',
    onclick: () => { scope = sc; errors.clear(); render(); } })));
  const jsonBtn = h('button', { class: 'small', id: 'settings-json-btn', text: mode === 'json' ? 'Back to Settings' : 'Open Settings (JSON)', onclick: () => { mode = mode === 'json' ? 'form' : 'json'; render(); } });
  view.append(h('div', { class: 'settings-head' }, h('h2', { text: 'Settings' }), search, h('div', { class: 'row' }, tabs, jsonBtn)));
  const body = h('div', { id: 'settings-body', class: 'settings-body' });
  view.append(body);
  function renderBody() {
    clear(body);
    if (mode === 'json') { jsonView(body); return; }
    const w = warningsCard();
    if (w) body.append(w);
    const fresh = groupSettings(filterSettings(schema, query));
    if (!fresh.length) { body.append(h('div', { class: 'muted', id: 'settings-none', text: `No settings found for "${query}".` })); return; }
    if (query) body.append(h('div', { class: 'muted', id: 'settings-count', text: `${filterSettings(schema, query).length} settings found` }));
    for (const g of fresh) body.append(section(g, prefs));
  }
  renderBody();
  view.scrollTop = keepScroll;
}

async function load() {
  try { data = await api.settings(); } catch (e) { toast(e.message, 'error'); return; }
  render();
}

export function showSettings(sideEl) {
  side = sideEl || side;
  renderTocSide();
  load();
}
