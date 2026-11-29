// Search view (find in files). Read-only: results come from GET /api/search; a click opens the file at the match.
import { api } from './api.js';
import { clear, h } from './dom.js';
import { openFile } from './editor.js';
import { icon } from './services/icons.js';
import { progress } from './shell/progress.js';
export const DEBOUNCE_MS = 250;
const state = { q: '', regex: false, case: false, word: false, include: '', exclude: '', result: null, error: '', closed: new Set(), seq: 0 };
let ctl = null;
let timer = null;
let ui = null;
function params() {
  const p = { q: state.q, max: '500' };
  if (state.regex) p.regex = '1';
  if (state.case) p.case = '1';
  if (state.word) p.word = '1';
  if (state.include.trim()) p.include = state.include.trim();
  if (state.exclude.trim()) p.exclude = state.exclude.trim();
  return p;
}
export async function runSearch() {
  clearTimeout(timer);
  if (ctl) ctl.abort();
  const mine = ++state.seq;
  if (!state.q) { state.result = null; state.error = ''; if (ui) renderResults(); return; }
  ctl = new AbortController();
  progress.start('search');
  try {
    const r = await api.search(params(), ctl.signal);
    if (mine !== state.seq) return;
    state.result = r; state.error = '';
  } catch (e) {
    if (e && e.name === 'AbortError') return;
    if (mine !== state.seq) return;
    state.result = null; state.error = e.message;
  } finally {
    progress.stop('search');
  }
  if (ui) renderResults();
}
const later = () => { clearTimeout(timer); timer = setTimeout(runSearch, DEBOUNCE_MS); };
function open(path, m) {
  openFile(path, m.line, { preview: true, col: m.col + 1, len: m.len });
}
function matchRow(path, m) {
  const at = m.col - m.ts;
  const pre = m.text.slice(0, at).trimStart();
  return h('button', { class: 'sr-match', title: `${path}:${m.line}`, dataset: { line: String(m.line) }, onclick: () => open(path, m) },
    h('span', { class: 'sr-pre', text: pre }), h('mark', { text: m.text.slice(at, at + m.len) }), h('span', { text: m.text.slice(at + m.len) }));
}
function renderResults() {
  const box = clear(ui.results);
  ui.summary.textContent = '';
  if (state.error) { box.append(h('div', { class: 'sr-error', role: 'alert', text: state.error })); return; }
  const r = state.result;
  if (!r) return;
  if (!r.results.length) { box.append(h('div', { class: 'sr-empty', text: 'No results found.' })); return; }
  ui.summary.textContent = `${r.total} result${r.total === 1 ? '' : 's'} in ${r.results.length} file${r.results.length === 1 ? '' : 's'}${r.truncated ? ' (limited, refine the search)' : ''}`;
  r.results.forEach((f) => {
    const closed = state.closed.has(f.path);
    const name = f.path.split('/').pop();
    const dir = f.path.slice(0, f.path.length - name.length - (f.path.includes('/') ? 1 : 0));
    box.append(h('button', { class: 'sr-file', 'aria-expanded': String(!closed), onclick: () => { if (closed) state.closed.delete(f.path); else state.closed.add(f.path); renderResults(); } },
      icon(closed ? 'chevron-right' : 'chevron-down', 12), h('span', { class: 'sr-name', text: name }), h('span', { class: 'sr-dir', text: dir }), h('span', { class: 'sr-count', text: String(f.matches.length) })));
    if (!closed) f.matches.forEach((m) => box.append(matchRow(f.path, m)));
  });
}
export function focusSearch() {
  if (!ui) return;
  ui.query.focus();
  ui.query.select();
}
export function mountSearch(side) {
  const toggle = (key, label, title, keys) => {
    const b = h('button', { class: `sr-toggle${state[key] ? ' on' : ''}`, text: label, title: `${title} (${keys})`, 'aria-label': title, 'aria-pressed': String(state[key]), dataset: { opt: key } });
    const flip = () => { state[key] = !state[key]; b.classList.toggle('on', state[key]); b.setAttribute('aria-pressed', String(state[key])); runSearch(); };
    b.addEventListener('click', flip);
    b.flip = flip;
    return b;
  };
  const tCase = toggle('case', 'Aa', 'Match Case', 'Alt+C');
  const tWord = toggle('word', 'ab', 'Match Whole Word', 'Alt+W');
  const tRegex = toggle('regex', '.*', 'Use Regular Expression', 'Alt+R');
  const query = h('input', { type: 'text', class: 'sr-input', placeholder: 'Search', value: state.q, 'aria-label': 'Search query', spellcheck: false, autocomplete: 'off' });
  const include = h('input', { type: 'text', class: 'sr-input', placeholder: 'files to include (e.g. *.py, src)', value: state.include, 'aria-label': 'Files to include' });
  const exclude = h('input', { type: 'text', class: 'sr-input', placeholder: 'files to exclude', value: state.exclude, 'aria-label': 'Files to exclude' });
  query.addEventListener('input', () => { state.q = query.value; later(); });
  include.addEventListener('input', () => { state.include = include.value; later(); });
  exclude.addEventListener('input', () => { state.exclude = exclude.value; later(); });
  const keys = (e) => {
    if (e.key === 'Enter') { e.preventDefault(); runSearch(); return; }
    if (!e.altKey || e.ctrlKey || e.metaKey) return;
    const t = { c: tCase, w: tWord, r: tRegex }[e.key.toLowerCase()] || { c: tCase, w: tWord, r: tRegex }[(e.code || '').slice(3).toLowerCase()];
    if (t) { e.preventDefault(); t.flip(); }
  };
  [query, include, exclude].forEach((i) => i.addEventListener('keydown', keys));
  const summary = h('div', { class: 'sr-summary', role: 'status' });
  const results = h('div', { class: 'sr-results', 'aria-label': 'Search results' });
  ui = { query, results, summary };
  side.append(h('div', { class: 'view-title', text: 'Search' }),
    h('div', { class: 'sr-form' }, h('div', { class: 'sr-row' }, query, tCase, tWord, tRegex), include, exclude), summary, results);
  renderResults();
  if (state.q && !state.result && !state.error) runSearch();
}
export function unmountSearch() { ui = null; }
