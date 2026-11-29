// Problems panel: list grouped by file, filter box, error/warning toggles. A click opens the file at the problem.
import { clear, h } from '../dom.js';
import { openFile } from '../editor.js';
import { count, filter, group, summary } from '../lib/problems-logic.js';
import { fileIcon, icon } from '../services/icons.js';
import { getProblems, onProblems } from '../services/problems.js';
import { setStatus } from '../shell/statusbar.js';
const state = { errors: true, warnings: true, text: '', closed: new Set() };
let host = null;
let list = null;
let head = null;
function row(p) {
  return h('button', { class: `pb-row ${p.severity}`, type: 'button', title: `${p.path}:${p.line}:${p.col}`, dataset: { path: p.path, line: String(p.line) },
    onclick: () => openFile(p.path, p.line, { col: p.col }) },
  icon(p.severity === 'error' ? 'error' : p.severity === 'warning' ? 'warning' : 'info', 14),
  h('span', { class: 'pb-msg', text: p.message }), h('span', { class: 'pb-src', text: p.source ? `${p.source}` : '' }), h('span', { class: 'pb-pos', text: `[Ln ${p.line}, Col ${p.col}]` }));
}
function draw() {
  if (!list) return;
  const all = getProblems();
  const shown = filter(all, state);
  const c = count(all);
  head.textContent = summary(c);
  clear(list);
  if (!all.length) { list.append(h('div', { class: 'pb-empty', text: 'No problems have been detected in the workspace.' })); return; }
  if (!shown.length) { list.append(h('div', { class: 'pb-empty', text: 'No problems match the current filter.' })); return; }
  group(shown).forEach((g) => {
    const closed = state.closed.has(g.path);
    list.append(h('button', { class: 'pb-file', type: 'button', 'aria-expanded': String(!closed), onclick: () => { if (closed) state.closed.delete(g.path); else state.closed.add(g.path); draw(); } },
      icon(closed ? 'chevron-right' : 'chevron-down', 12), fileIcon(g.path.split('/').pop(), 14), h('span', { class: 'pb-name', text: g.path.split('/').pop() }),
      h('span', { class: 'pb-dir', text: g.path.includes('/') ? g.path.slice(0, g.path.lastIndexOf('/')) : '' }), h('span', { class: 'pb-count', text: String(g.problems.length) })));
    if (!closed) g.problems.forEach((p) => list.append(row(p)));
  });
}
export function updateStatusItem(c) {
  setStatus('problems', { icon: c.errors ? 'error' : c.warnings ? 'warning' : 'check', text: `${c.errors}  ⚠ ${c.warnings}`, title: summary(c) });
}
export function mountProblems(el) {
  host = clear(el);
  head = h('span', { class: 'pb-summary', 'data-testid': 'problems-summary' });
  const toggle = (key, label) => h('label', { class: 'pb-toggle' }, h('input', { type: 'checkbox', checked: state[key], onchange: (e) => { state[key] = e.target.checked; draw(); } }), ` ${label}`);
  const input = h('input', { class: 'pb-filter', type: 'text', placeholder: 'Filter (e.g. text, path)', 'aria-label': 'Filter problems', oninput: (e) => { state.text = e.target.value; draw(); } });
  list = h('div', { class: 'pb-list', role: 'list' });
  host.append(h('div', { class: 'pb-bar' }, head, h('span', { class: 'spacer' }), toggle('errors', 'Errors'), toggle('warnings', 'Warnings'), input), list);
  onProblems((all, c) => { updateStatusItem(c); draw(); });
  updateStatusItem(count(getProblems()));
  draw();
}
