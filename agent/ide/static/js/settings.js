// Settings UI: the same files and validation as the CLI /config menu. Key values are never shown.
import { api } from './api.js';
import { $, clear, confirmBox, h, toast } from './dom.js';
import { limitSave, roleFieldSave } from './settings-logic.js';
import { store } from './store.js';

let scope = 'global';
let data = null;
const MODES = ['allow', 'ask', 'deny'];
const ROLES = ['Analyst', 'Architect', 'Developer', 'Tester', 'Debugger', 'Writer', 'Reviewer'];
const STAGES = ['requirements', 'design', 'coding', 'testing', 'debugging', 'documentation'];

async function save(key, value, okMessage) {
  try {
    const res = await api.saveSetting(scope, key, value);
    data = res.settings;
    if (okMessage) toast(okMessage, 'ok', 1800);
    render();
  } catch (e) {
    toast(e.message, 'error');
    await load();
  }
}

async function load() {
  try { data = await api.settings(); } catch (e) { toast(e.message, 'error'); return; }
  render();
}

function numberRow(label, key, value, lo, hi, factory = false) {
  const input = h('input', { type: 'number', min: lo, max: hi, value: value ?? '', style: 'width:120px',
    title: 'Empty the field to go back to the default', placeholder: 'default',
    onchange: () => { const req = limitSave(key, input.value, factory); if (!req) { toast('Enter a number', 'error'); return; } save(req.key, req.value, req.message); } });
  return [h('label', { text: label }), input];
}

function permissionsCard() {
  const rows = data.categories.map((cat) => {
    const current = data.settings.permissions[cat];
    const src = data.sources[`permissions.${cat}`];
    return h('tr', {}, h('td', { text: cat }),
      ...MODES.map((m) => h('td', {}, h('input', { type: 'radio', name: `perm-${cat}`, checked: current === m, 'aria-label': `${cat} ${m}`,
        onchange: async () => {
          if (scope === 'workspace' && m === 'allow' && !(await confirmBox('Loosen permission?', `A workspace file setting ${cat}=allow lets agents run ${cat} actions without asking. You will be asked to honor it per session.`, 'Save'))) { render(); return; }
          save(`permissions.${cat}`, m, `${cat} = ${m} (${scope})`);
        } }))),
      h('td', {}, scope === 'workspace' ? h('button', { class: 'small', text: 'unset', onclick: () => save(`permissions.${cat}`, null, 'Removed workspace override') }) : null),
      h('td', { class: 'muted', text: src }));
  });
  return h('div', { class: 'card' }, h('h3', { text: 'Permissions' }),
    h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['tool', 'allow', 'ask', 'deny', '', 'source'].map((t) => h('th', { text: t })))), h('tbody', {}, rows)),
    h('div', { class: 'muted', text: 'ask = the agent pauses and the IDE shows a dialog. deny = the tool never runs.' }));
}

function modelCard() {
  const globalOnly = scope === 'workspace';
  const model = h('input', { type: 'text', value: data.settings.model || '', disabled: globalOnly, placeholder: 'e.g. gpt-4o or openai/my-model',
    title: globalOnly ? 'Model and endpoint can only be saved globally' : '', onchange: () => save('model', model.value.trim() || null, model.value.trim() ? 'Model saved' : 'Model cleared') });
  const base = h('input', { type: 'text', value: data.settings.api_base || '', disabled: globalOnly, placeholder: 'localhost:8000/v1 (OpenAI-compatible)',
    onchange: () => save('api_base', base.value.trim() || null, 'Endpoint saved') });
  const key = h('input', { type: 'password', autocomplete: 'off', placeholder: data.key_set ? 'a key is stored (hidden)' : 'paste an API key', disabled: globalOnly, id: 'api-key' });
  return h('div', { class: 'card' }, h('h3', { text: 'Model and credentials (global only)' }),
    h('div', { class: 'grid2' }, h('label', { text: 'Default model' }), model, h('label', { text: 'API base URL' }), base,
      h('label', { text: 'API key' }), h('div', { class: 'row' }, key, h('button', { class: 'small', text: 'Save key', disabled: globalOnly, onclick: async () => {
        if (!key.value.trim()) return;
        try { await api.saveKey(key.value); key.value = ''; toast('Key saved (hidden)', 'ok'); await load(); } catch (e) { key.value = ''; toast(e.message, 'error'); }
      } }))),
    h('div', { class: 'muted', text: data.key_set ? 'A key is available (environment variable or credentials file). Its value is never shown.' : 'No key found. A local endpoint may not need one.' }));
}

function limitsCard() {
  const s = data.settings;
  return h('div', { class: 'card' }, h('h3', { text: 'Agent limits' }),
    h('div', { class: 'grid2' }, ...numberRow('Max steps per task', 'max_steps', s.max_steps, 1, 200), ...numberRow('Shell timeout (s)', 'shell_timeout_s', s.shell_timeout_s, 1, 600),
      ...numberRow('Output limit (chars)', 'output_limit_chars', s.output_limit_chars, 500, 100000), ...numberRow('Context budget (tokens)', 'context_budget_tokens', s.context_budget_tokens, 2000, 2000000)));
}

function factoryCard() {
  const f = data.factory;
  const cps = STAGES.map((st) => h('label', { style: 'margin-right:12px' }, h('input', { type: 'checkbox', checked: Boolean(f.checkpoints[st]),
    onchange: (e) => save('factory.checkpoints', { ...f.checkpoints, [st]: e.target.checked }, 'Checkpoint setting saved') }), ` ${st}`));
  const roleRows = ROLES.map((r) => {
    const v = data.roles[r];
    const field = (key, placeholder, disabled) => h('input', { type: 'text', value: v[key] || '', placeholder, disabled, style: 'width:100%',
      onchange: (e) => { const req = roleFieldSave(r, key, e.target.value); if (req) save(req.key, req.value, req.message); } });
    const steps = h('input', { type: 'number', min: 1, max: 200, value: v.max_steps ?? '', placeholder: String(v.default_max_steps), style: 'width:70px',
      onchange: (e) => { const req = roleFieldSave(r, 'max_steps', e.target.value); if (!req) { toast('Enter a number', 'error'); return; } save(req.key, req.value, req.message); } });
    const g = scope === 'workspace';
    return h('tr', {}, h('td', { text: r }), h('td', {}, field('model', v.effective_model || 'default model', g)), h('td', {}, field('api_base', 'default endpoint', g)),
      h('td', {}, field('api_key_env', 'ENV_VAR_NAME', g)), h('td', {}, steps));
  });
  return h('div', { class: 'card' }, h('h3', { text: 'Software factory' }),
    h('div', { class: 'grid2' }, ...numberRow('Parallel agents (1-8)', 'concurrency', f.concurrency, 1, 8, true),
      ...numberRow('Debug rounds (1-20, default 5)', 'debug_max_rounds', f.debug_max_rounds, 1, 20, true),
      h('label', { text: 'Commit each task with git' }), h('input', { type: 'checkbox', checked: f.git_commits, onchange: (e) => save('factory.git_commits', e.target.checked, 'Saved') }),
      h('label', { text: 'Ask for approval after' }), h('div', {}, cps)),
    h('h3', { text: 'Per-role models' }),
    h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['role', 'model', 'API base', 'key env var', 'steps'].map((t) => h('th', { text: t })))), h('tbody', {}, roleRows)),
    h('div', { class: 'muted', text: 'Empty a field to clear it: the role then uses the default model, endpoint and step limit. The key env var holds only the variable name; the key itself stays in your environment. Models and endpoints are saved globally.' }));
}

function render() {
  const view = $('#view');
  if (store.get().view !== 'settings' || !data) return;
  clear(view);
  view.classList.add('view');
  view.append(h('h2', { text: 'Settings' }));
  if (data.warnings.length) {
    view.append(h('div', { class: 'card amber' }, ...data.warnings.map((w) => h('div', { text: w })),
      Object.keys(data.loosened).length ? h('div', { class: 'row', style: 'margin-top:6px' },
        h('span', { text: data.honor_loosening ? 'Workspace loosening is honored for this session.' : 'Workspace loosening is ignored until you honor it.' }),
        h('button', { class: 'small', text: 'Honor', onclick: async () => { await api.honor(true); load(); } }),
        h('button', { class: 'small', text: 'Ignore', onclick: async () => { await api.honor(false); load(); } })) : null));
  }
  view.append(h('div', { class: 'row', style: 'margin-bottom:10px' }, h('label', { text: 'Save to' }),
    h('select', { id: 'scope', onchange: (e) => { scope = e.target.value; render(); } },
      h('option', { value: 'global', text: 'Global (all workspaces)', selected: scope === 'global' }),
      h('option', { value: 'workspace', text: 'This workspace only', selected: scope === 'workspace' }))),
  permissionsCard(), modelCard(), limitsCard(), factoryCard());
}

export function showSettings() { load(); }
