// Pure helpers for the Factory view (no DOM, unit tested with node).
export const STACKS = ['auto', 'python-cli', 'python-api', 'static-web', 'node'];
export const MAX_IDEA = 4000;
export const STATUS_ICON = { pending: 'clock', running: 'sync', done: 'check', failed: 'error', skipped: 'minus', cancelled: 'minus', waiting: 'bell' };
const RANK = ['failed', 'waiting', 'running', 'pending', 'cancelled', 'skipped', 'done'];
/** Status shown for one node: a gate whose checkpoint is open shows "waiting for you". */
export function nodeStatus(node, awaiting) {
  if (awaiting && awaiting.has(node.id) && node.status !== 'done') return 'waiting';
  return node.status || 'pending';
}
export function stageStatus(statuses) {
  if (!statuses.length) return 'pending';
  if (statuses.every((s) => s === 'done')) return 'done';
  if (statuses.every((s) => s === 'done' || s === 'skipped')) return 'done';
  for (const s of RANK) {
    if (!statuses.includes(s)) continue;
    return s === 'pending' && statuses.includes('done') ? 'running' : s;
  }
  return 'pending';
}
/** Run > stage > node tree. Stages follow `stages`; nodes keep their `order`. activeOnly hides settled stages. */
export function buildTree(nodes, stages, awaiting, activeOnly = false) {
  const names = stages && stages.length ? stages : [...new Set(nodes.map((n) => n.stage))];
  const out = names.map((stage) => {
    const list = nodes.filter((n) => n.stage === stage).sort((a, b) => (a.order ?? 0) - (b.order ?? 0))
      .map((n) => ({ ...n, status: nodeStatus(n, awaiting) }));
    return { stage, status: stageStatus(list.map((n) => n.status)), nodes: list };
  });
  return activeOnly ? out.filter((s) => ['running', 'waiting', 'failed'].includes(s.status)) : out;
}
export function runStatus(state, live) {
  if (live) return state === 'waiting_checkpoint' ? 'waiting' : 'running';
  return state === 'passed' ? 'done' : state === 'unknown' || state === 'idle' ? 'pending' : 'failed';
}
export function formatSeconds(s) {
  if (s == null || Number.isNaN(Number(s))) return 'n/a';
  const n = Number(s);
  if (n < 60) return `${Math.round(n * 10) / 10}s`;
  return `${Math.floor(n / 60)}m ${Math.round(n % 60)}s`;
}
/** Pill for the debug loop. Red once the limit is reached. */
export function debugPill(debug, state) {
  const d = debug || { round: 0, max: 5 };
  const hit = state === 'debug_limit' || (d.max > 0 && d.round >= d.max && state !== 'passed');
  return { text: `Debug round ${d.round}/${d.max}`, level: hit ? 'err' : d.round > 0 ? 'warn' : 'ok' };
}
const tot = (v) => (v && typeof v === 'object' ? v.total : v);
/** Metrics rows from a live totals object ({calls,tokens,retries}) or summary.json. n/a stays n/a. */
export function metricsView(m, prices) {
  const x = m || {};
  const perRole = {};
  const calls = x.calls && x.calls.per_role ? x.calls.per_role : {};
  const toks = x.tokens && x.tokens.per_role ? x.tokens.per_role : {};
  for (const r of new Set([...Object.keys(calls), ...Object.keys(toks)])) perRole[r] = { calls: calls[r] ?? 0, tokens: toks[r] ?? null };
  const tokens = tot(x.tokens) ?? null;
  const price = prices && typeof prices.default === 'number' ? prices.default : null;
  const rate = x.tests && x.tests.pass_rate != null ? `${Math.round(x.tests.pass_rate * 100)}%` : 'n/a';
  const stages = Object.entries(x.stage_seconds || {}).map(([stage, s]) => ({ stage, seconds: Number(s) || 0 }));
  const max = Math.max(1, ...stages.map((s) => s.seconds));
  return {
    wall: formatSeconds(x.wall_seconds), calls: tot(x.calls) ?? 'n/a', tokens, retries: tot(x.retries) ?? 'n/a', passRate: rate,
    cost: price != null && tokens != null ? `$${((tokens / 1000) * price).toFixed(4)}` : 'n/a',
    perRole, stages: stages.map((s) => ({ ...s, pct: Math.round((s.seconds / max) * 100) })),
  };
}
const ID = /\b(REQ|DES|TASK|TEST|DOC)-\d+\b/g;
const HOME = { REQ: 'spec.md', DES: 'design.md', TASK: 'tasks.md', TEST: 'tests.md', DOC: 'docs.md' };
/** Where an ID like REQ-3 lives. */
export function artifactForId(id) { const m = /^(REQ|DES|TASK|TEST|DOC)-\d+$/.exec(id); return m ? HOME[m[1]] : null; }
/** Split text into [{text}|{id, file}] so the renderer can turn IDs into links. */
export function splitIds(text) {
  const out = [];
  let last = 0;
  for (const m of String(text).matchAll(ID)) {
    if (m.index > last) out.push({ text: text.slice(last, m.index) });
    out.push({ id: m[0], file: HOME[m[1]] });
    last = m.index + m[0].length;
  }
  if (last < text.length) out.push({ text: text.slice(last) });
  return out;
}
/** Editor path of a run artifact. Run ids and names are checked so nothing escapes .factory/runs. */
export function artifactPath(runId, name) {
  if (!/^[\w.-]+$/.test(String(runId)) || String(runId).includes('..')) return null;
  if (!/^[\w./-]+\.md$/.test(String(name)) || String(name).includes('..') || String(name).startsWith('/')) return null;
  return `.factory/runs/${runId}/${name}`;
}
export function canStart(idea, live) { const t = String(idea || '').trim(); return !live && t.length > 0 && t.length <= MAX_IDEA; }
export function controls(f) {
  const live = Boolean(f.live);
  return { start: false, pause: live && !f.paused && f.state !== 'waiting_checkpoint', resume: live && Boolean(f.paused), stop: live };
}
/** Plain-text banner for a checkpoint. */
export function checkpointText(c) { return `Approval needed after ${c.stage}: ${c.summary || 'review the artifacts'}`; }
export function artifactsForNode(node) {
  const by = { requirements: ['spec.md'], design: ['design.md', 'tasks.md'], testing: ['tests.md'], documentation: ['docs.md'] };
  if (node.kind === 'gate') return [`reviews/${node.stage}.md`];
  return by[node.stage] || [];
}
