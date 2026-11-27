// Activity viewer: change-log entries and run history, filtered by role and run.
import { api } from './api.js';
import { $, clear, h, toast } from './dom.js';
import { store } from './store.js';

const ROLES = ['Analyst', 'Architect', 'Developer', 'Tester', 'Debugger', 'Writer', 'Reviewer'];
let role = '';
let run = '';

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
}

export function showActivity() { render(); }
