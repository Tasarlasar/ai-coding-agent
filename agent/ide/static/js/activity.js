// Activity viewer: change-log entries and run history, filtered by role and run.
import { api } from './api.js';
import { $, clear, h, toast } from './dom.js';
import { store } from './store.js';

const ROLES = ['Analyst', 'Architect', 'Developer', 'Tester', 'Debugger', 'Writer', 'Reviewer'];
let role = '';
let run = '';

// Live hook invocations (allow/block/error badges), newest last, capped.
const hookLog = [];
export function onHookInvoked(d) {
  hookLog.push({ ...d, ts: new Date().toISOString().slice(11, 19) });
  if (hookLog.length > 100) hookLog.shift();
  if (store.get().view === 'activity') render();
}

const HOOK_BADGE = { allow: 'ok', block: 'err', error: 'err', snippet: 'info', skipped: 'warn' };

async function render() {
  const view = $('#view');
  if (store.get().view !== 'activity') return;
  let res;
  try { res = await api.activity({ role, run, limit: 200 }); } catch (e) { toast(e.message, 'error'); return; }
  clear(view);
  view.classList.add('view');
  const roleSel = h('select', { id: 'f-role', onchange: (e) => { role = e.target.value; render(); } }, h('option', { value: '', text: 'all roles' }),
    ...ROLES.map((r) => h('option', { value: r, text: r, selected: r === role })));
  const runSel = h('select', { id: 'f-run', onchange: (e) => { run = e.target.value; render(); } }, h('option', { value: '', text: 'all runs' }),
    ...res.runs.map((r) => h('option', { value: r.run_id, text: r.run_id, selected: r.run_id === run })));
  view.append(h('h2', { text: 'Activity' }), h('div', { class: 'row', style: 'margin-bottom:10px' }, roleSel, runSel, h('button', { class: 'small', text: 'Refresh', onclick: render })));
  if (!res.entries.length) {
    view.append(h('div', { class: 'empty' }, h('h2', { text: 'No changes recorded' }), h('div', { text: 'When agents write or edit files, each change is listed here with its role and reason.' })));
  } else {
    view.append(h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['time', 'role', 'task', 'action', 'path', 'reason'].map((t) => h('th', { text: t })))),
      h('tbody', {}, res.entries.map((e) => h('tr', {}, h('td', { text: e.ts }), h('td', { text: e.role || 'agent' }), h('td', { text: e.task_id || '' }), h('td', { text: e.action }), h('td', { text: e.path }), h('td', { text: e.reason }))))));
  }
  view.append(h('h3', { text: 'Runs' }));
  if (!res.runs.length) view.append(h('div', { class: 'muted', text: 'No factory runs yet.' }));
  else view.append(h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['run', 'outcome', 'time (s)', 'debug rounds'].map((t) => h('th', { text: t })))),
    h('tbody', {}, res.runs.map((r) => h('tr', {}, h('td', { text: r.run_id }), h('td', { text: r.state }), h('td', { text: r.wall_seconds ?? '' }), h('td', { text: r.debug_rounds ?? '' }))))));
  renderHooks(view);
}

function renderHooks(view) {
  view.append(h('h3', { text: 'Hooks' }));
  api.hooks().then((r) => {
    if (!r.hooks.length) { view.append(h('div', { class: 'muted', text: 'No hooks configured (.agent/hooks.json).' })); return; }
    view.append(h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['id', 'event', 'match', 'action', 'source', 'priority'].map((t) => h('th', { text: t })))),
      h('tbody', {}, r.hooks.map((hk) => h('tr', { 'data-testid': 'hook-row' }, h('td', { text: hk.id }), h('td', { text: hk.event }), h('td', { text: hk.match || '(all)' }), h('td', { text: hk.action }), h('td', { text: hk.source }), h('td', { text: String(hk.priority) }))))));
  }).catch(() => {});
  view.append(h('h4', { text: 'Recent invocations' }));
  if (!hookLog.length) view.append(h('div', { class: 'muted', text: 'No hook has fired this session.' }));
  else view.append(h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['time', 'event', 'hook', 'target', 'decision', 'ms'].map((t) => h('th', { text: t })))),
    h('tbody', {}, hookLog.slice(-30).reverse().map((d) => h('tr', { 'data-testid': 'hook-invoked' }, h('td', { text: d.ts }), h('td', { text: d.event }), h('td', { text: d.hook_id }), h('td', { text: d.target || '' }),
      h('td', {}, h('span', { class: `mcp-state ${HOOK_BADGE[d.decision] || 'muted'}`, text: d.decision })), h('td', { text: String(d.duration_ms ?? '') }))))));
}

export function showActivity() { render(); }
