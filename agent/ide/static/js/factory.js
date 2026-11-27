// Factory panel: start/stop/resume, live pipeline graph, checkpoint approval, artifacts and metrics.
import { api } from './api.js';
import { $, clear, confirmBox, fmtTokens, h, toast } from './dom.js';
import { openFile } from './editor.js';
import { drawGraph } from './graph.js';
import { normalizeMode } from './review.js';
import { app, store } from './store.js';

const STAGE_FILES = { requirements: ['spec.md'], design: ['design.md', 'tasks.md'], testing: ['tests.md'], documentation: ['docs.md'] };
let idea = '';
let opts = { concurrency: 3, debug_rounds: 5, yes: false };
let artifacts = [];
let scheduled = false;
const BORING = new Set(['tool_call', 'tool_result', 'context_usage', 'agent_message', 'step', 'usage']);

const fstate = () => store.get().factory;
function patch(p) { store.set({ factory: { ...fstate(), ...p } }); }

function log(line) {
  const l = [...fstate().log, line].slice(-200);
  patch({ log: l });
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
    live: Boolean(snap.live) });
  refreshArtifacts();
}

export function onFactoryEvent(ev) {
  const d = ev.data || {};
  const stamp = (ev.ts || '').slice(11, 19);
  switch (ev.type) {
    case 'run_started': patch({ runId: ev.run_id, state: 'running', live: true, nodes: [], checkpoints: [], log: [], stages: d.stages || [], metrics: null }); artifacts = []; log(`${stamp} run started`); break;
    case 'graph_updated': patch({ nodes: d.nodes || [] }); break;
    case 'stage_started': log(`${stamp} stage ${ev.stage} started`); break;
    case 'stage_finished': log(`${stamp} stage ${ev.stage} ${d.status || 'finished'}`); refreshArtifacts(); break;
    case 'agent_started': log(`${stamp} ${ev.role} started ${ev.task_id}`); break;
    case 'agent_finished': log(`${stamp} ${ev.task_id} ${d.ok ? 'done' : 'failed'}`); break;
    case 'validation': if (!d.ok) log(`${stamp} validation ${ev.stage}: ${(d.problems || []).length} problem(s), correction requested`); break;
    case 'review': log(`${stamp} review ${ev.stage}: ${d.verdict}`); break;
    case 'debug_round': patch({ debug: { round: d.round, max: d.max } }); if (!d.retested) log(`${stamp} debug round ${d.round}/${d.max}`); break;
    case 'test_run': log(`${stamp} tests ${d.passed ? 'passed' : 'failed'}`); break;
    case 'checkpoint_requested':
      if (!d.auto) { patch({ checkpoints: [...fstate().checkpoints.filter((c) => c.checkpoint_id !== d.checkpoint_id), { checkpoint_id: d.checkpoint_id, stage: ev.stage, artifacts: d.artifacts, summary: d.summary, can_reject: d.can_reject }], state: 'waiting_checkpoint' }); log(`${stamp} waiting for your approval: ${ev.stage}`); refreshArtifacts(); }
      break;
    case 'checkpoint_resolved': patch({ checkpoints: fstate().checkpoints.filter((c) => c.checkpoint_id !== d.checkpoint_id), state: 'running' }); log(`${stamp} checkpoint ${ev.stage}: ${d.action}`); break;
    case 'metrics': patch({ metrics: { ...(fstate().metrics || {}), ...d.totals } }); store.set({ usage: { ...store.get().usage, run_tokens: d.totals && d.totals.tokens } }); break;
    case 'backoff': log(`${stamp} rate limited, retry ${d.attempt} in ${d.delay_s}s`); break;
    case 'scope_violation': log(`${stamp} scope violation: ${d.path} (${d.via})`); break;
    case 'warning': case 'error': log(`${stamp} ${ev.type}: ${d.message}`); break;
    case 'run_finished': patch({ state: d.outcome || d.state, live: false, checkpoints: [] }); log(`${stamp} run finished: ${d.outcome}`); refreshArtifacts(); loadFinalMetrics(); break;
    case 'factory_idle': patch({ live: false }); loadFinalMetrics(); break;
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

async function start() {
  try {
    await app.ws.send('factory.start', { idea, concurrency: opts.concurrency, debug_rounds: opts.debug_rounds, yes_checkpoints: opts.yes, review_mode: store.get().reviewMode });
  } catch (e) { toast(e.code === 'busy' ? 'Another task is running. Stop it first.' : e.message, 'error'); }
}

async function openArtifact(name) {
  const id = fstate().runId;
  if (id) openFile(`.factory/runs/${id}/${name}`);
}

function artifactsFor(node) {
  if (node.kind === 'gate') return [`reviews/${node.stage}.md`];
  return STAGE_FILES[node.stage] || [];
}

function checkpointCard(c) {
  const note = h('input', { type: 'text', placeholder: 'Why reject? (required)', style: 'flex:1' });
  const resolve = async (action) => {
    try { await app.ws.send('checkpoint.resolve', { checkpoint_id: c.checkpoint_id, action, note: note.value }); }
    catch (e) { toast(e.message, 'error'); }
  };
  return h('div', { class: 'card amber', 'data-testid': 'checkpoint' },
    h('strong', { text: `Approval needed after ${c.stage}` }), h('div', { text: c.summary }),
    h('div', { style: 'margin:6px 0' }, ...(c.artifacts || []).map((a) => h('button', { class: 'small', style: 'margin-right:6px', text: a, onclick: () => openArtifact(a) }))),
    h('div', { class: 'row' }, h('button', { class: 'primary', text: 'Approve', onclick: () => resolve('approve') }),
      c.can_reject ? [note, h('button', { class: 'ghost', text: 'Reject with note', onclick: () => resolve('reject') })] : h('span', { class: 'muted', text: 'revision limit reached' }),
      h('button', { class: 'danger', text: 'Abort run', onclick: async () => { if (await confirmBox('Abort the run?', 'The run stops and keeps its files.', 'Abort', true)) resolve('abort'); } })));
}

export function renderFactoryView() {
  const view = $('#view');
  if (store.get().view !== 'factory') return;
  const f = fstate();
  const active = document.activeElement;
  const keepFocus = active && view.contains(active) && active.id ? active.id : null;
  clear(view);
  view.classList.add('view');
  const ideaBox = h('textarea', { id: 'idea', rows: 3, style: 'width:100%', placeholder: 'What should the factory build? e.g. a command line tool that counts words in a text file', value: idea,
    oninput: (e) => { idea = e.target.value; const b = $('#factory-start'); if (b) b.disabled = fstate().live || !idea.trim(); } });
  const busy = f.live;
  view.append(h('h2', { text: 'Software factory' }),
    h('div', { class: 'card' }, ideaBox,
      h('div', { class: 'row', style: 'margin-top:8px;flex-wrap:wrap' },
        h('label', { text: 'parallel agents ' }, h('input', { type: 'number', min: 1, max: 8, value: opts.concurrency, style: 'width:60px', onchange: (e) => { opts.concurrency = Number(e.target.value); } })),
        h('label', { text: 'debug rounds ' }, h('input', { type: 'number', min: 1, max: 20, value: opts.debug_rounds, style: 'width:60px', onchange: (e) => { opts.debug_rounds = Number(e.target.value); } })),
        h('label', { text: 'review ', title: 'Supervised: file changes wait in the Changes panel for accept/reject. Auto: applied and listed.' },
          h('select', { id: 'factory-review', onchange: (e) => store.set({ reviewMode: normalizeMode(e.target.value) }) },
            h('option', { value: 'supervised', text: 'Supervised', selected: store.get().reviewMode === 'supervised' }),
            h('option', { value: 'auto', text: 'Auto', selected: store.get().reviewMode === 'auto' }))),
        h('label', {}, h('input', { type: 'checkbox', checked: opts.yes, onchange: (e) => { opts.yes = e.target.checked; } }), ' auto-approve checkpoints'),
        h('span', { class: 'spacer' }),
        h('button', { class: 'primary', id: 'factory-start', text: 'Start run', disabled: busy || !idea.trim(), onclick: start }),
        h('button', { class: 'danger', text: 'Stop', disabled: !busy, onclick: () => app.ws.send('factory.stop', {}).catch((e) => toast(e.message, 'error')) }))));
  if (!f.runId) {
    view.append(h('div', { class: 'empty' }, h('h2', { text: 'No run yet' }), h('div', { text: 'Describe a project above and start a run, or open an earlier run from the list on the left.' })));
  } else {
    const m = f.metrics || {};
    const calls = m.calls && typeof m.calls === 'object' ? m.calls.total : m.calls;
    const tokens = m.tokens && typeof m.tokens === 'object' ? m.tokens.total : m.tokens;
    const rate = m.tests && m.tests.pass_rate != null ? `${Math.round(m.tests.pass_rate * 100)}%` : 'n/a';
    view.append(h('div', { class: 'kv' },
      h('div', { text: `run ${f.runId}` }), h('div', { 'data-testid': 'run-state', text: `state: ${f.state}` }),
      h('div', { 'data-testid': 'debug-counter', text: `debug round ${f.debug.round}/${f.debug.max}` }),
      h('div', { text: `calls: ${calls ?? 'n/a'}` }), h('div', { text: `tokens: ${fmtTokens(tokens ?? null)}` }),
      h('div', { text: `test pass rate: ${rate}` })));
    f.checkpoints.forEach((c) => view.append(checkpointCard(c)));
    const awaiting = new Set(f.checkpoints.map((c) => `${c.stage}:gate`));
    view.append(h('h3', { text: 'Pipeline' }), f.nodes.length ? drawGraph(f.nodes, f.stages, awaiting, (n) => { const a = artifactsFor(n)[0]; if (a) openArtifact(a); }) : h('div', { class: 'muted', text: 'Waiting for the pipeline graph...' }),
      h('div', { class: 'legend muted' }, ...['pending', 'running', 'done', 'failed', 'skipped', 'awaiting'].map((s) => [h('span', { class: `s-${s}` }), s])));
    if (artifacts.length) view.append(h('h3', { text: 'Artifacts (read-only)' }), h('div', {}, ...artifacts.map((a) => h('button', { class: 'small', style: 'margin:2px 6px 2px 0', text: a, onclick: () => openArtifact(a) }))));
    view.append(h('h3', { text: 'Log' }), h('div', { class: 'log', 'data-testid': 'factory-log' }, f.log.join('\n') || 'No events yet'));
  }
  if (keepFocus) { const el = document.getElementById(keepFocus); if (el) { el.focus(); } }
}

let runsHost = null;

export async function renderRuns() {
  if (!runsHost || store.get().view !== 'factory') return;
  let runs = [];
  try { runs = (await api.runs()).runs; } catch (e) { return; }
  clear(runsHost);
  runsHost.append(h('div', { class: 'side-head', text: 'Runs' }));
  if (!runs.length) runsHost.append(h('div', { class: 'empty', text: 'No runs yet.' }));
  for (const r of runs) {
    runsHost.append(h('div', { class: 'list-item', onclick: async () => {
      try { const snap = await api.run(r.run_id); applySnapshot({ ...snap, live: store.get().factory.live && snap.run_id === store.get().factory.runId }); store.set({}); renderFactoryView(); }
      catch (e) { toast(e.message, 'error'); }
    } }, h('strong', { text: r.run_id }), h('div', { class: 'muted', text: `${r.state}${r.idea ? ' · ' + r.idea.slice(0, 40) : ''}` }),
    ['passed', 'running', 'idle'].includes(r.state) || r.state === 'unknown' ? null : h('button', { class: 'small', text: 'Resume', onclick: async (e) => {
      e.stopPropagation();
      try { await app.ws.send('factory.resume', { run_id: r.run_id }); } catch (err) { toast(err.message, 'error'); }
    } })));
  }
}

export function mountFactorySide(el) { runsHost = el; renderRuns(); }
export function unmountFactorySide() { runsHost = null; }
