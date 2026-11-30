// Factory view: idea, stack, run controls, live pipeline graph, stage/task tree, checkpoints, debug counter, metrics, artifacts.
// Pure helpers are in lib/factory-logic.js; the bottom Factory/Output panels subscribe through onFactoryChange.
import { api } from './api.js';
import { $, clear, confirmBox, fmtTokens, h, toast } from './dom.js';
import { openArtifactTab } from './editor.js';
import { drawGraph } from './graph.js';
import { MAX_IDEA, STACKS, STATUS_ICON, artifactPath, artifactsForNode, buildTree, canStart, checkpointText, controls, debugPill, metricsView, runStatus } from './lib/factory-logic.js';
import { normalizeMode } from './review.js';
import { appendOutput } from './services/output.js';
import { icon } from './services/icons.js';
import { app, store } from './store.js';
let idea = '';
let opts = { concurrency: 3, debug_rounds: 5, yes: false, stack: 'auto', activeOnly: false };
let artifacts = [];
let scheduled = false;
let resumable = [];
const listeners = new Set();
const BORING = new Set(['tool_call', 'tool_result', 'context_usage', 'agent_message', 'step', 'usage']);
const fstate = () => store.get().factory;
function patch(p) { store.set({ factory: { ...fstate(), ...p } }); notify(); }
function notify() { listeners.forEach((fn) => fn(fstate())); }
export function onFactoryChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }
export const factoryOptions = () => opts;
function log(line) {
  patch({ log: [...fstate().log, line].slice(-200) });
  appendOutput('Factory', line);
}
export async function refreshArtifacts() {
  const id = fstate().runId;
  if (!id) return;
  try { artifacts = (await api.run(id)).artifacts || []; } catch (e) { /* run directory may not exist yet */ }
  scheduleRender();
}
export function applySnapshot(snap) {
  if (!snap) return;
  patch({ runId: snap.run_id, state: snap.state, stages: snap.stages || fstate().stages, nodes: snap.nodes || [],
    checkpoints: snap.pending_checkpoints || [], debug: snap.debug || fstate().debug, metrics: snap.summary || snap.metrics || null,
    live: Boolean(snap.live), paused: Boolean(snap.paused) });
  refreshArtifacts();
}
export function onFactoryEvent(ev) {
  const d = ev.data || {};
  const stamp = (ev.ts || '').slice(11, 19);
  switch (ev.type) {
    case 'run_started': patch({ runId: ev.run_id, state: 'running', live: true, paused: false, nodes: [], checkpoints: [], log: [], stages: d.stages || [], metrics: null, debug: { round: 0, max: fstate().debug.max } }); artifacts = []; log(`${stamp} run started`); break;
    case 'graph_updated': patch({ nodes: d.nodes || [] }); break;
    case 'stage_started': log(`${stamp} stage ${ev.stage} started`); break;
    case 'stage_finished': log(`${stamp} stage ${ev.stage} ${d.status || 'finished'}`); refreshArtifacts(); break;
    case 'agent_started': log(`${stamp} ${ev.role} started ${ev.task_id}`); break;
    case 'agent_finished': log(`${stamp} ${ev.task_id} ${d.ok ? 'done' : 'failed'}`); break;
    case 'validation': if (!d.ok) log(`${stamp} validation ${ev.stage}: ${(d.problems || []).length} problem(s), correction requested`); break;
    case 'review': log(`${stamp} review ${ev.stage}: ${d.verdict}`); break;
    case 'debug_round': patch({ debug: { round: d.round, max: d.max } }); if (!d.retested) log(`${stamp} debug round ${d.round}/${d.max}`); break;
    case 'test_run': log(`${stamp} tests ${d.passed ? 'passed' : 'failed'}`); break;
    case 'run_paused': patch({ paused: true }); log(`${stamp} paused: running steps finish, no new ones start`); break;
    case 'run_resumed': patch({ paused: false }); log(`${stamp} continued`); break;
    case 'checkpoint_requested':
      if (!d.auto) { patch({ checkpoints: [...fstate().checkpoints.filter((c) => c.checkpoint_id !== d.checkpoint_id), { checkpoint_id: d.checkpoint_id, stage: ev.stage, artifacts: d.artifacts, summary: d.summary, can_reject: d.can_reject }], state: 'waiting_checkpoint' }); log(`${stamp} waiting for your approval: ${ev.stage}`); refreshArtifacts(); }
      break;
    case 'checkpoint_resolved': patch({ checkpoints: fstate().checkpoints.filter((c) => c.checkpoint_id !== d.checkpoint_id), state: 'running' }); log(`${stamp} checkpoint ${ev.stage}: ${d.action}`); break;
    case 'metrics': patch({ metrics: { ...(fstate().metrics || {}), ...d.totals } }); store.set({ usage: { ...store.get().usage, run_tokens: d.totals && d.totals.tokens } }); break;
    case 'backoff': log(`${stamp} rate limited, retry ${d.attempt} in ${d.delay_s}s`); break;
    case 'scope_violation': log(`${stamp} scope violation: ${d.path} (${d.via})`); break;
    case 'warning': case 'error': log(`${stamp} ${ev.type}: ${d.message}`); break;
    case 'run_finished': patch({ state: d.outcome || d.state, live: false, paused: false, checkpoints: [] }); log(`${stamp} run finished: ${d.outcome}`); refreshArtifacts(); loadFinalMetrics(); break;
    case 'factory_idle': patch({ live: false, paused: false }); loadFinalMetrics(); break;
    default: break;
  }
  if (!BORING.has(ev.type)) scheduleRender();
}
async function loadFinalMetrics() {
  const id = fstate().runId;
  if (!id) return;
  try {
    const snap = await api.run(id);
    patch({ metrics: snap.metrics || fstate().metrics, debug: snap.debug || fstate().debug, nodes: snap.nodes.length ? snap.nodes : fstate().nodes });
  } catch (e) { /* keep the live values */ }
}
function scheduleRender() {
  if (scheduled) return;
  scheduled = true;
  requestAnimationFrame(() => { scheduled = false; if (store.get().view === 'factory') renderFactoryView(); renderRuns(); });
}
// ---- commands ----
const wsCall = (type, data) => app.ws.send(type, data).catch((e) => { toast(e.code === 'busy' ? 'Another task is running. Stop it first.' : e.message, 'error'); });
export async function startRun() {
  if (!canStart(idea, fstate().live)) return;
  await wsCall('factory.start', { idea: idea.trim(), concurrency: opts.concurrency, debug_rounds: opts.debug_rounds, yes_checkpoints: opts.yes, stack: opts.stack, review_mode: store.get().reviewMode });
}
// Iterate: the text box holds a change request for the project in this workspace (latest finished run).
export async function iterateRun() {
  if (!canStart(idea, fstate().live)) return;
  await wsCall('factory.start', { change_request: idea.trim(), concurrency: opts.concurrency, debug_rounds: opts.debug_rounds, yes_checkpoints: opts.yes, review_mode: store.get().reviewMode });
}
export const stopRun = () => wsCall('factory.stop', {});
export const pauseRun = () => wsCall('factory.pause', { paused: true });
export const continueRun = () => wsCall('factory.pause', { paused: false });
export async function resumeRun(id) { await wsCall('factory.resume', { run_id: id, review_mode: store.get().reviewMode }); }
export async function resolveCheckpoint(c, action, note = '') {
  try { await app.ws.send('checkpoint.resolve', { checkpoint_id: c.checkpoint_id, action, note }); }
  catch (e) { toast(e.message, 'error'); }
}
export function openArtifact(name, scrollId) {
  const id = fstate().runId;
  const path = id && artifactPath(id, name);
  if (path) openArtifactTab(path, scrollId);
}
// ---- pieces ----
function statusIcon(status, size = 14) {
  const el = icon(STATUS_ICON[status] || 'clock', size);
  el.classList.add('st', `st-${status}`);
  el.setAttribute('aria-label', status);
  return el;
}
function checkpointCard(c) {
  const note = h('input', { type: 'text', class: 'cp-note', placeholder: 'Why reject? (required)', style: 'flex:1' });
  return h('div', { class: 'card amber', 'data-testid': 'checkpoint' },
    h('strong', { text: `Approval needed after ${c.stage}` }), h('div', { text: c.summary }),
    h('div', { style: 'margin:6px 0' }, ...(c.artifacts || []).map((a) => h('button', { class: 'small', style: 'margin-right:6px', text: a, onclick: () => openArtifact(a) }))),
    h('div', { class: 'row' }, h('button', { class: 'primary cp-approve', text: 'Approve', onclick: () => resolveCheckpoint(c, 'approve') }),
      c.can_reject ? [note, h('button', { class: 'ghost cp-reject', text: 'Reject with note', onclick: () => { if (!note.value.trim()) { toast('Write a note so the agent knows what to change.', 'info', 3000); note.focus(); return; } resolveCheckpoint(c, 'reject', note.value); } })] : h('span', { class: 'muted', text: 'revision limit reached' }),
      h('button', { class: 'danger', text: 'Abort run', onclick: async () => { if (await confirmBox('Abort the run?', 'The run stops and keeps its files.', 'Abort', true)) resolveCheckpoint(c, 'abort'); } })));
}
export function debugPillEl(f) {
  const p = debugPill(f.debug, f.state);
  return h('span', { class: `dbg dbg-${p.level}`, 'data-testid': 'debug-counter', title: 'Debug loop rounds used / limit', text: p.text });
}
function metricsPanel(f) {
  const v = metricsView(f.metrics, store.get().settings && store.get().settings.price_per_1k_tokens);
  const box = h('div', { class: 'metrics', 'data-testid': 'metrics' },
    h('div', { class: 'kv' }, h('div', { text: `time: ${v.wall}` }), h('div', { text: `calls: ${v.calls}` }), h('div', { text: `tokens: ${fmtTokens(v.tokens)}` }),
      h('div', { text: `retries: ${v.retries}` }), h('div', { text: `test pass rate: ${v.passRate}` }), h('div', { text: `cost: ${v.cost}` })));
  const roles = Object.entries(v.perRole);
  if (roles.length) box.append(h('table', { class: 't' }, h('thead', {}, h('tr', {}, ...['role', 'calls', 'tokens'].map((t) => h('th', { text: t })))),
    h('tbody', {}, roles.map(([r, x]) => h('tr', {}, h('td', { text: r }), h('td', { text: x.calls }), h('td', { text: fmtTokens(x.tokens) }))))));
  if (v.stages.length) box.append(h('div', { class: 'bars' }, ...v.stages.map((s) => h('div', { class: 'bar-row' }, h('span', { class: 'bar-name', text: s.stage }),
    h('span', { class: 'bar-track' }, h('span', { class: 'bar-fill', style: `width:${s.pct}%` })), h('span', { class: 'muted', text: `${s.seconds}s` })))));
  return box;
}
// ---- center view ----
export function renderFactoryView() {
  const view = $('#view');
  if (store.get().view !== 'factory') return;
  const f = fstate();
  const ctl = controls(f);
  const active = document.activeElement;
  const keepFocus = active && view.contains(active) && active.id ? active.id : null;
  const caret = keepFocus === 'idea' ? active.selectionStart : null;
  clear(view);
  view.classList.add('view');
  const counter = h('span', { class: 'muted', id: 'idea-count', text: `${idea.length}/${MAX_IDEA}` });
  const ideaBox = h('textarea', { id: 'idea', rows: 3, maxLength: MAX_IDEA, style: 'width:100%', 'aria-label': 'Project idea', placeholder: 'What should the factory build? e.g. a command line tool that counts words in a text file', value: idea,
    oninput: (e) => { idea = e.target.value; counter.textContent = `${idea.length}/${MAX_IDEA}`; const b = $('#factory-start'); if (b) b.disabled = !canStart(idea, fstate().live); const it = $('#factory-iterate'); if (it) it.disabled = !canStart(idea, fstate().live); } });
  const num = (key, min, max, label) => h('label', { text: `${label} ` }, h('input', { type: 'number', min, max, value: opts[key], style: 'width:60px', onchange: (e) => { opts[key] = Math.min(max, Math.max(min, Number(e.target.value) || min)); e.target.value = opts[key]; } }));
  view.append(h('h2', { text: 'Software factory' }),
    h('div', { class: 'card' }, ideaBox, h('div', { class: 'row' }, h('span', { class: 'spacer' }), counter),
      h('div', { class: 'row', style: 'margin-top:8px;flex-wrap:wrap' },
        h('label', { text: 'stack ' }, h('select', { id: 'factory-stack', title: 'Technology the Architect should target. auto lets the Architect choose.', onchange: (e) => { opts.stack = e.target.value; } },
          ...STACKS.map((s) => h('option', { value: s, text: s, selected: opts.stack === s })))),
        num('concurrency', 1, 8, 'parallel agents'), num('debug_rounds', 1, 20, 'debug rounds'),
        h('label', { text: 'review ', title: 'Supervised: file changes wait in the Changes panel for accept/reject (reject reverts the file). Auto: applied and listed.' },
          h('select', { id: 'factory-review', onchange: (e) => store.set({ reviewMode: normalizeMode(e.target.value) }) },
            h('option', { value: 'supervised', text: 'Supervised', selected: store.get().reviewMode === 'supervised' }),
            h('option', { value: 'auto', text: 'Auto', selected: store.get().reviewMode === 'auto' }))),
        h('label', {}, h('input', { type: 'checkbox', id: 'factory-yes', checked: opts.yes, onchange: (e) => { opts.yes = e.target.checked; } }), ' auto-approve checkpoints')),
      h('div', { class: 'row', style: 'margin-top:8px;flex-wrap:wrap' },
        h('button', { class: 'primary', id: 'factory-start', type: 'button', disabled: !canStart(idea, f.live), onclick: startRun }, icon('play', 12), ' Start run'),
        h('button', { class: 'ghost', id: 'factory-iterate', type: 'button', title: 'Treat the text as a change request for the project already built here: only the affected tasks, tests and docs are redone.', disabled: !canStart(idea, f.live), onclick: iterateRun }, icon('play', 12), ' Iterate'),
        h('button', { class: 'ghost', id: 'factory-pause', type: 'button', disabled: !ctl.pause, onclick: pauseRun }, icon('pause', 12), ' Pause'),
        h('button', { class: 'ghost', id: 'factory-continue', type: 'button', disabled: !ctl.resume, onclick: continueRun }, icon('play', 12), ' Continue'),
        h('button', { class: 'danger', id: 'factory-stop', type: 'button', disabled: !ctl.stop, onclick: stopRun }, icon('stop', 12), ' Stop'),
        h('span', { class: 'spacer' }),
        resumeControl(f))));
  if (!f.runId) {
    view.append(h('div', { class: 'empty' }, h('h2', { text: 'No run yet' }), h('div', { text: 'Describe a project above and start a run, or open an earlier run from the list on the left.' })));
  } else {
    view.append(h('div', { class: 'run-head' }, statusIcon(runStatus(f.state, f.live)), h('strong', { text: `run ${f.runId}` }), h('span', { 'data-testid': 'run-state', text: `state: ${f.paused ? 'paused' : f.state}` }), debugPillEl(f)));
    f.checkpoints.forEach((c) => view.append(checkpointCard(c)));
    const awaiting = new Set(f.checkpoints.map((c) => `${c.stage}:gate`));
    view.append(h('h3', { text: 'Pipeline' }), f.nodes.length ? drawGraph(f.nodes, f.stages, awaiting, (n) => { const a = artifactsForNode(n)[0]; if (a) openArtifact(a); }) : h('div', { class: 'muted', text: 'Waiting for the pipeline graph...' }),
      h('div', { class: 'legend muted' }, ...['pending', 'running', 'done', 'failed', 'skipped', 'awaiting'].map((s) => [h('span', { class: `s-${s}` }), s])));
    view.append(h('h3', { text: 'Metrics' }), metricsPanel(f));
    if (artifacts.length) view.append(h('h3', { text: 'Artifacts (read-only)' }), h('div', { class: 'artifacts' }, ...artifacts.map((a) => h('button', { class: 'small', style: 'margin:2px 6px 2px 0', text: a, onclick: () => openArtifact(a) }))));
  }
  if (keepFocus) { const el = document.getElementById(keepFocus); if (el) { el.focus(); if (caret != null && el.setSelectionRange) el.setSelectionRange(caret, caret); } }
}
function resumeControl(f) {
  const list = resumable.filter((r) => r.run_id !== f.runId || !f.live);
  if (!list.length) return h('span', { class: 'muted', text: 'no unfinished runs to resume' });
  const sel = h('select', { id: 'factory-resume-run', 'aria-label': 'Run to resume' }, ...list.map((r) => h('option', { value: r.run_id, text: `${r.run_id} (${r.state})` })));
  return h('span', { class: 'row' }, sel, h('button', { class: 'ghost', id: 'factory-resume', type: 'button', disabled: f.live, text: 'Resume run', onclick: () => resumeRun(sel.value) }));
}
// ---- side bar: runs and the stage/task tree ----
let sideHost = null;
let runsBox = null;
let treeBox = null;
let unsub = null;
function renderTree() {
  if (!treeBox) return;
  const f = fstate();
  clear(treeBox);
  treeBox.append(h('div', { class: 'side-head' }, h('span', { text: 'Pipeline' }), h('span', { class: 'spacer' }),
    h('button', { class: 'small', id: 'factory-dashboard', type: 'button', text: 'Dashboard', title: 'Show the factory dashboard in the editor area', onclick: () => { $('#view').classList.remove('hidden'); renderFactoryView(); } }),
    h('label', { class: 'muted tree-filter', title: 'Show only stages that are running, waiting or failed' }, h('input', { type: 'checkbox', id: 'tree-active', checked: opts.activeOnly, onchange: (e) => { opts.activeOnly = e.target.checked; renderTree(); } }), ' Active only')));
  if (!f.runId) { treeBox.append(h('div', { class: 'muted', style: 'padding:0 14px', text: 'Start or open a run to see its stages and tasks.' })); return; }
  const awaiting = new Set(f.checkpoints.map((c) => `${c.stage}:gate`));
  const tree = buildTree(f.nodes, f.stages, awaiting, opts.activeOnly);
  treeBox.append(h('div', { class: 'tr-run', 'data-testid': 'tree-run' }, statusIcon(runStatus(f.state, f.live)), h('strong', { text: f.runId })));
  if (!tree.length) treeBox.append(h('div', { class: 'muted', style: 'padding:0 14px', text: opts.activeOnly ? 'Nothing active right now.' : 'Waiting for the pipeline...' }));
  for (const st of tree) {
    const open = !['done', 'skipped'].includes(st.status) || !opts.activeOnly;
    const rows = h('div', { class: 'tr-nodes' }, ...st.nodes.map((n) => nodeRow(n)));
    const head = h('div', { class: 'tr-stage', 'data-stage': st.stage, 'data-status': st.status, role: 'button', tabindex: 0, 'aria-expanded': String(open),
      onclick: () => { const hide = rows.classList.toggle('hidden'); head.setAttribute('aria-expanded', String(!hide)); } }, statusIcon(st.status), h('span', { text: st.stage }), h('span', { class: 'spacer' }), h('span', { class: 'muted', text: `${st.nodes.filter((n) => n.status === 'done').length}/${st.nodes.length}` }));
    if (!open) rows.classList.add('hidden');
    treeBox.append(head, rows);
  }
}
function nodeRow(n) {
  const row = h('div', { class: 'tr-node', 'data-node': n.id, 'data-status': n.status, tabindex: 0, title: n.owns && n.owns.length ? `owns: ${n.owns.join(', ')}` : n.id,
    onclick: () => { const a = artifactsForNode(n)[0]; if (a) openArtifact(a); },
    oncontextmenu: (e) => { e.preventDefault(); nodeMenu(e, n); } },
  statusIcon(n.status, 12), h('span', { class: 'tr-id', text: n.id }), h('span', { class: 'role-badge', text: n.role || 'runtime' }),
  n.model ? h('span', { class: 'muted', text: n.model }) : null,
  n.seconds != null ? h('span', { class: 'muted', text: `${n.seconds}s` }) : null);
  if (n.id.startsWith('TASK') && n.owns && n.owns.length) row.append(h('div', { class: 'tr-owns muted', text: n.owns.join(', ') }));
  return row;
}
async function nodeMenu(e, n) {
  const m = await import('./shell/menu.js');
  const items = [
    { label: 'Open artifact', onClick: () => { const a = artifactsForNode(n)[0]; if (a) openArtifact(a); else toast('This node has no artifact.', 'info', 2500); } },
    { label: 'Open agent activity', onClick: () => app.setView('activity') },
    { label: 'Copy ID', onClick: () => navigator.clipboard && navigator.clipboard.writeText(n.id) },
  ];
  m.showMenu(e.clientX, e.clientY, items);
}
export async function renderRuns() {
  if (!runsBox || store.get().view !== 'factory') return;
  let runs = [];
  try { runs = (await api.runs()).runs; } catch (e) { return; }
  resumable = runs.filter((r) => !['passed', 'running', 'idle', 'unknown'].includes(r.state));
  if (!runsBox) return;
  clear(runsBox);
  runsBox.append(h('div', { class: 'side-head', text: 'Runs' }));
  if (!runs.length) runsBox.append(h('div', { class: 'empty', text: 'No runs yet.' }));
  for (const r of runs) {
    runsBox.append(h('div', { class: 'list-item run-item', 'data-run': r.run_id, onclick: async () => {
      try { const snap = await api.run(r.run_id); applySnapshot({ ...snap, live: store.get().factory.live && snap.run_id === store.get().factory.runId }); store.set({}); renderFactoryView(); }
      catch (e) { toast(e.message, 'error'); }
    } }, h('div', { class: 'row' }, statusIcon(runStatus(r.state, false)), h('strong', { text: r.run_id }), h('span', { class: `outcome outcome-${r.state}`, text: r.state })),
    h('div', { class: 'muted', text: r.idea ? r.idea.slice(0, 50) : '' })));
  }
}
export function mountFactorySide(el) {
  sideHost = el;
  runsBox = h('div', { class: 'runs-box' });
  treeBox = h('div', { class: 'tree-box' });
  el.append(treeBox, runsBox);
  renderTree();
  renderRuns();
  let queued = false;
  unsub = onFactoryChange(() => { if (queued) return; queued = true; requestAnimationFrame(() => { queued = false; if (sideHost) renderTree(); }); });
}
export function unmountFactorySide() {
  sideHost = null; runsBox = null; treeBox = null;
  if (unsub) { unsub(); unsub = null; }
}
