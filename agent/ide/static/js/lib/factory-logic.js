// Pure helpers for the Factory view (no DOM, unit tested with node).
export const MAX_IDEA = 4000;
export function runStatus(state, live) { return live ? 'running' : state; }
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
  return { start: false, pause: live && !f.paused, resume: live && Boolean(f.paused), stop: live };
}
