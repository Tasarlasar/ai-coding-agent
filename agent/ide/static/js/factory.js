// Local goal sessions. Only display actions the model actually took.
import { api } from './api.js';
import { $, clear, h, toast } from './dom.js';
import { canStart, controls, MAX_IDEA } from './lib/factory-logic.js';
import { appendOutput } from './services/output.js';
import { app, store } from './store.js';

const listeners = new Set();
const state = () => store.get().factory;
let side = null;
let goal = '';
let mode = 'autonomous';
export function onFactoryChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }
function patch(data) {
  store.set({ factory: { ...state(), ...data } });
  listeners.forEach(fn => fn(state()));
  if (store.get().view === 'factory') renderFactoryView();
}
function log(line) {
  patch({ log: [...state().log, line].slice(-200) });
  appendOutput('Factory', line);
}
export function applySnapshot(snap) {
  if (!snap) return;
  patch({ runId: snap.run_id, state: snap.state, live: Boolean(snap.live), paused: Boolean(snap.paused),
    metrics: snap.metrics, log: snap.trace || [], answer: snap.answer || '', title: snap.metrics?.idea || snap.idea || '' });
}
export function onFactoryEvent(ev) {
  const d = ev.data || {};
  if (ev.type === 'run_started') {
    patch({ runId: ev.run_id, title: d.idea, live: true, paused: false, state: 'running', log: [], answer: '', metrics: null });
    log('Run started · ' + d.mode + ' · ' + d.idea);
    return;
  }
  if (state().runId !== ev.run_id) return;
  switch (ev.type) {
    case 'agent_started': log(ev.role + ' started'); break;
    case 'agent_finished': log(ev.role + ' · ' + d.outcome); break;
    case 'observation': log(d.line); break;
    case 'answer': patch({ answer: d.text }); break;
    case 'warning': case 'error': log(d.message); break;
    case 'metrics': patch({ metrics: d }); break;
    case 'run_paused': patch({ paused: true }); break;
    case 'run_resumed': patch({ paused: false }); break;
    case 'run_finished':
      patch({ state: d.outcome, live: false, paused: false });
      log('Run finished · ' + d.outcome + (d.last_exit ? ' · ' + d.last_exit : ''));
      refreshRuns();
      break;
    case 'factory_idle': patch({ live: false }); break;
  }
}

const send = (type, data) => app.ws.send(type, data).catch(e => toast(e.message, 'error'));
export function startRun() {
  if (canStart(goal, state().live)) return send('factory.start', { idea: goal.trim(), mode, review_mode: store.get().reviewMode });
}
export const stopRun = () => send('factory.stop', {});
export const pauseRun = () => send('factory.pause', { paused: true });
export const continueRun = () => send('factory.pause', { paused: false });

export function renderFactoryView() {
  const view = $('#view');
  const f = state();
  const ctl = controls(f);
  const box = h('textarea', { id: 'idea', rows: 3, maxLength: MAX_IDEA, style: 'width:100%',
    value: goal, disabled: f.live, placeholder: 'Describe the outcome you want and how to check it.',
    'aria-label': 'Goal', oninput: e => { goal = e.target.value; $('#factory-start').disabled = !canStart(goal, f.live); } });
  const choices = (label, values, current, onChange) => h('label', { text: label + ' ' },
    h('select', { disabled: f.live, 'aria-label': label, onchange: e => onChange(e.target.value) },
      ...values.map(v => h('option', { text: v, value: v, selected: current === v }))));
  const button = (id, text, onclick, enabled) => h('button', { id: 'factory-' + id, text, onclick,
    class: id === 'start' ? 'primary' : 'ghost', disabled: !enabled });
  clear(view);
  view.classList.add('view');
  view.append(h('h2', { text: 'Local coding agent' }),
    h('div', { class: 'card' }, h('p', { class: 'muted', text: store.get().workspace.stub ? 'Scripted demo' : 'Qwen3 4B Instruct · Local · One model shared by all agents' }),
      box, h('div', { class: 'row', style: 'flex-wrap:wrap;margin-top:10px' },
        choices('Mode', ['interactive', 'autonomous'], mode, v => { mode = v; }),
        choices('Change review', ['supervised', 'auto'], store.get().reviewMode, v => store.set({ reviewMode: v })),
        !f.live ? button('start', 'Start goal', startRun, canStart(goal, false)) : [
          f.paused ? button('continue', 'Continue', continueRun, ctl.resume) : button('pause', 'Pause', pauseRun, ctl.pause),
          button('stop', 'Stop', stopRun, ctl.stop)]),
      h('p', { class: 'muted', text: 'Autonomous mode can revisit failed checks. Tool permissions always apply. Pause takes effect before the next model call.' })));
  if (!f.runId) return;
  view.append(h('h3', { text: (f.paused ? 'Paused' : f.state) + (f.title ? ' · ' + f.title : '') }),
    h('div', { class: 'muted', 'data-testid': 'metrics', text: (f.metrics?.calls || 0) + ' calls · ' + (f.metrics?.tokens || 0) + ' tokens' }),
    h('div', { class: 'card', style: 'white-space:pre-wrap;overflow-wrap:anywhere',
      text: f.answer || f.log.at(-1) || 'Waiting for local inference…' }),
    h('details', { open: f.live }, h('summary', { text: 'Action history' }),
      h('pre', { style: 'white-space:pre-wrap;overflow-wrap:anywhere', text: f.log.join('\n') })));
}

async function refreshRuns() {
  if (!side) return;
  try {
    const runs = (await api.runs()).runs;
    if (!side) return;
    clear(side);
    side.append(h('div', { class: 'side-head', text: 'Goal history' }));
    for (const r of runs) side.append(h('button', { class: 'list-item', text: r.state + ' · ' + (r.idea || r.run_id),
      onclick: async () => {
        if (state().live) return;
        try {
          const snap = await api.run(r.run_id);
          if (!state().live) applySnapshot(snap);
        } catch (e) { toast(e.message, 'error'); }
      } }));
  } catch (e) { toast(e.message, 'error'); }
}
export function mountFactorySide(el) { side = el; refreshRuns(); }
export function unmountFactorySide() { side = null; }
