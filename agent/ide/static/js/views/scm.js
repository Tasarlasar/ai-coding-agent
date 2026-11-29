// Source Control view: staged and unstaged groups, commit box, diff editor against HEAD. Local git only (no push, pull or fetch).
import { api } from '../api.js';
import { $, clear, confirmBox, h, toast } from '../dom.js';
import { openFile } from '../editor.js';
import { canCommit, discardPrompt, groups, splitPath, titleOf } from '../lib/scm-logic.js';
import { fileIcon, icon } from '../services/icons.js';
import { act, getStatus, onStatus, refresh } from '../services/git.js';
import { progress } from '../shell/progress.js';
import { showPanel } from '../shell/panel.js';
import { app, store } from '../store.js';
let message = '';
let side = null;
let off = null;
let busy = false;
let disposeDiff = null;
const closed = new Set();
const btn = (name, label, fn, cls = '') => h('button', { class: `icon-btn ${cls}`, type: 'button', title: label, 'aria-label': label,
  onclick: (e) => { e.stopPropagation(); fn(); } }, icon(name, 16));
async function run(fn, okText) {
  if (busy) return false;
  busy = true;
  progress.start('git');
  try { await act(fn); if (okText) toast(okText, 'ok', 2000); return true; }
  catch (e) { toast(e.message, 'error', 6000); return false; }
  finally { busy = false; progress.stop('git'); }
}
export async function commit() {
  const staged = groups(getStatus().files).staged;
  if (!canCommit(message, staged.length)) { toast(staged.length ? 'Enter a commit message.' : 'Stage changes before committing.', 'info', 3000); return false; }
  const ok = await run(() => api.gitCommit(message.trim()), 'Committed');
  if (ok) { message = ''; draw(); }
  return ok;
}
export const stageAll = () => run(() => api.gitStage(groups(getStatus().files).changes.map((f) => f.path)));
export const unstageAll = () => run(() => api.gitUnstage(groups(getStatus().files).staged.map((f) => f.path)));
async function discard(file) {
  const q = discardPrompt(file);
  if (!(await confirmBox(q.title, q.body, q.ok, true))) return;
  await run(() => api.gitDiscard([file.path]), file.untracked ? 'File deleted' : 'Changes discarded');
}
export async function openGitDiff(file) {
  let d;
  try { d = await api.gitDiff(file.path, file.staged); } catch (e) { toast(e.message, 'error', 5000); return; }
  app.setView('gitdiff');
  disposeGitDiff();
  const view = clear($('#view'));
  const title = `${file.path} (${file.staged ? 'Index' : 'Working Tree'} vs HEAD)`;
  const wrap = h('div', { class: 'diff-wrap', 'data-testid': 'git-diff' }, h('div', { class: 'row' }, h('strong', { text: title }), h('span', { class: 'spacer' }),
    d.deleted ? null : h('button', { class: 'small', text: 'Open File', onclick: () => { app.setView('scm'); openFile(file.path); } })));
  view.append(wrap);
  if (d.binary) { wrap.append(h('div', { class: 'empty', text: 'This is a binary file. No text diff is shown.' })); return; }
  const holder = h('div', { class: 'diff-editor' });
  wrap.append(holder);
  disposeDiff = app.editor.diff(holder, d.original, d.modified, d.language || 'plaintext');
}
export function disposeGitDiff() { if (disposeDiff) { disposeDiff(); disposeDiff = null; } }
function fileRow(f) {
  const [name, dir] = splitPath(f.path);
  const actions = f.staged ? [btn('go-to-file', 'Open File', () => openFile(f.path)), btn('minus', 'Unstage Changes', () => run(() => api.gitUnstage([f.path])))]
    : [btn('go-to-file', 'Open File', () => openFile(f.path)), btn('discard', f.untracked ? 'Delete File' : 'Discard Changes', () => discard(f)), btn('plus', 'Stage Changes', () => run(() => api.gitStage([f.path])))];
  return h('div', { class: `scm-row ${f.staged ? 'staged' : 'unstaged'}`, role: 'listitem', tabindex: 0, title: `${f.path} - ${titleOf(f.letter)}`, dataset: { path: f.path, status: f.letter },
    onclick: () => openGitDiff(f), onkeydown: (e) => { if (e.key === 'Enter') openGitDiff(f); } },
  fileIcon(name, 16), h('span', { class: 'scm-name', text: name }), h('span', { class: 'scm-dir', text: dir }),
  h('span', { class: 'scm-actions' }, actions), h('span', { class: `scm-letter st-${f.letter}`, text: f.letter }));
}
function section(title, files, id, actions) {
  const shut = closed.has(id);
  const head = h('div', { class: 'scm-group', dataset: { group: id }, onclick: () => { if (shut) closed.delete(id); else closed.add(id); draw(); } },
    icon(shut ? 'chevron-right' : 'chevron-down', 12), h('span', { class: 'scm-gtitle', text: title }), h('span', { class: 'spacer' }), h('span', { class: 'scm-actions always' }, actions), h('span', { class: 'sr-count', text: String(files.length) }));
  return [head, ...(shut ? [] : files.map(fileRow))];
}
function draw() {
  if (!side) return;
  const st = getStatus();
  const keep = side.querySelector('.scm-msg');
  const focused = keep && document.activeElement === keep;
  clear(side);
  side.append(h('div', { class: 'side-head' }, h('span', { text: 'Source Control' }), st.repo ? h('span', { class: 'scm-branch', 'data-testid': 'scm-branch', title: 'Current branch', text: st.branch || '' }) : null,
    h('span', { class: 'grow' }), btn('refresh', 'Refresh', () => refresh())));
  if (!st.loaded) side.append(h('div', { class: 'muted scm-note', text: 'Loading...' }));
  else if (!st.git) side.append(h('div', { class: 'muted scm-note', text: 'Git is not installed or not on PATH.' }));
  else if (!st.repo) side.append(h('div', { class: 'muted scm-note', 'data-testid': 'scm-norepo', text: 'The folder is not a git repository. Run "git init" in the terminal to start one.' }));
  else {
    const g = groups(st.files);
    const box = h('textarea', { class: 'scm-msg', rows: 3, placeholder: 'Message (Ctrl+Enter to commit)', 'aria-label': 'Commit message', value: message,
      oninput: (e) => { message = e.target.value; ok(); }, onkeydown: (e) => { if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); commit(); } } });
    const go = h('button', { class: 'primary scm-commit', type: 'button', text: 'Commit', onclick: () => commit() });
    const ok = () => { go.disabled = !canCommit(message, g.staged.length) || busy; };
    ok();
    side.append(h('div', { class: 'scm-commitbox' }, box, go));
    if (!st.files.length) side.append(h('div', { class: 'muted scm-note', text: 'No changes. The working tree matches HEAD.' }));
    const list = h('div', { class: 'scm-list', role: 'list' });
    if (g.staged.length) list.append(...section('Staged Changes', g.staged, 'staged', [btn('minus', 'Unstage All Changes', unstageAll)]));
    if (g.changes.length) list.append(...section('Changes', g.changes, 'changes', [btn('plus', 'Stage All Changes', stageAll)]));
    side.append(list);
    if (st.truncated) side.append(h('div', { class: 'muted scm-note', text: 'Only the first changes are listed.' }));
    if (focused) box.focus();
  }
  side.append(h('div', { class: 'scm-agent' }, h('div', { class: 'muted', text: `${store.get().changes.length} file(s) changed by agents.` }),
    h('button', { class: 'small', text: 'Open Changes panel', onclick: () => showPanel('changes') }),
    h('button', { class: 'small', text: 'Show agent activity', onclick: () => app.setView('activity') })));
}
export function mountScm(el) {
  side = el;
  if (off) off();
  off = onStatus(draw);
  draw();
  refresh();
}
export function unmountScm() { if (off) off(); off = null; side = null; }
export function focusCommitBox() { const t = side && side.querySelector('.scm-msg'); if (t) t.focus(); }
