// File explorer: lazy tree, file-type icons, context menu, inline create/rename, drag-and-drop move, delete confirmation, polling refresh.
import { api } from './api.js';
import { clear, h, showModal, toast } from './dom.js';
import { closePathsUnder, openFile, openPaths, retargetPaths } from './editor.js';
import { baseName, dropTarget, isProtected, join, parentOf, renameSelection, retarget, retargetSet, sanitizeExpanded, validateName, visibleRows } from './lib/explorer-logic.js';
import { showMenu } from './shell/menu.js';
import { createFsWatch } from './services/fswatch.js';
import { fileIcon, folderIcon, icon } from './services/icons.js';
import { app, store } from './store.js';

const expanded = new Set(['.']);
const cache = new Map();  // dir -> entries
let selected = '.';
let selectedType = 'dir';
let showHidden = false;
let host = null;
let taskBadges = new Map(); // path -> TASK id
let persist = null;
let restored = false;
let inline = null;          // {mode: 'new'|'rename', kind, base|path, value, fresh}
let dropHover = null;
let hoverTimer = null;
let watch = null;

function save() { if (persist) persist.set('explorer', { expanded: [...expanded] }); }
export function setPersist(p) { persist = p; restored = false; }

async function load(dir) {
  try {
    const res = await api.tree(dir, showHidden);
    cache.set(dir, res.entries);
    return true;
  } catch (e) {
    cache.delete(dir);
    if (dir !== '.' && (e.status === 404 || e.status === 400)) { expanded.delete(dir); save(); return false; }   // folder vanished
    cache.set(dir, []);
    toast(e.message, 'error');
    return false;
  }
}

export async function refresh(dirs) {
  const targets = (dirs || [...expanded]).filter((d) => expanded.has(d) || d === '.');
  await Promise.all(targets.map(load));
  render();
}

const entryOf = (path) => (cache.get(parentOf(path)) || []).find((e) => e.name === baseName(path));
const isReadonly = (path) => path === '.' ? false : (entryOf(path)?.readonly || isProtected(path));
const siblingsOf = (dir) => (cache.get(dir) || []).map((e) => e.name);

function select(path, type) { selected = path; selectedType = type; }

function inlineRow(depth, kind) {
  const input = h('input', { type: 'text', class: 'inline-input', value: inline.value, 'aria-label': inline.mode === 'new' ? 'New name' : 'Rename', spellcheck: false });
  const err = h('div', { class: 'inline-error hidden', role: 'alert' });
  const row = h('div', { class: 'node inline', style: `padding-left:${8 + depth * 14}px` },
    h('span', { class: 'twist' }), kind === 'dir' ? folderIcon('', false) : fileIcon(inline.mode === 'rename' ? baseName(inline.path) : ''), input);
  const wrap = h('div', { class: 'inline-wrap' }, row, err);
  const siblings = () => {
    const dir = inline.mode === 'new' ? inline.base : parentOf(inline.path);
    return siblingsOf(dir).filter((n) => !(inline.mode === 'rename' && n === baseName(inline.path)));
  };
  const check = () => {
    const msg = inline.value.trim() ? validateName(inline.value, siblings()) : null;
    err.textContent = msg || ''; err.classList.toggle('hidden', !msg);
    input.classList.toggle('invalid', !!msg);
    return msg;
  };
  input.addEventListener('input', () => { inline.value = input.value; check(); });
  input.addEventListener('keydown', (e) => {
    e.stopPropagation();
    if (e.key === 'Enter') { e.preventDefault(); commitInline(); }
    else if (e.key === 'Escape') { e.preventDefault(); cancelInline(); }
  });
  input.addEventListener('blur', () => { setTimeout(() => { if (inline && document.activeElement !== input && input.isConnected) { if (inline.value.trim() && !check()) commitInline(); else cancelInline(); } }, 0); });
  setTimeout(() => {
    input.focus();
    if (inline && inline.fresh) {
      inline.fresh = false;
      const [a, b] = inline.mode === 'rename' ? renameSelection(inline.value) : [0, 0];
      input.setSelectionRange(a, b);
    } else input.setSelectionRange(input.value.length, input.value.length);
    check();
  }, 0);
  return wrap;
}

async function commitInline() {
  if (!inline || inline.busy) return;
  const cur = inline;
  const name = cur.value.trim();
  const dir = cur.mode === 'new' ? cur.base : parentOf(cur.path);
  if (cur.mode === 'rename' && name === baseName(cur.path)) { cancelInline(); return; }
  const msg = validateName(name, siblingsOf(dir).filter((n) => !(cur.mode === 'rename' && n === baseName(cur.path))));
  if (msg) { toast(msg, 'error'); return; }
  cur.busy = true;
  try {
    if (cur.mode === 'new') {
      const path = join(cur.base, name);
      await api.create(path, cur.kind);
      inline = null;
      expanded.add(cur.base); save();
      select(path, cur.kind === 'dir' ? 'dir' : 'file');
      await refresh([cur.base]);
      if (cur.kind === 'file') openFile(path);
    } else {
      await moveNode(cur.path, join(dir, name));
      inline = null;
    }
  } catch (e) { cur.busy = false; toast(e.message, 'error'); return; }
  render();
  focusTree();
}

function cancelInline() { inline = null; render(); focusTree(); }
function focusTree() { const t = host && host.querySelector('.tree'); if (t) t.focus({ preventScroll: true }); }

async function moveNode(from, to) {
  await api.rename(from, to);
  retargetPaths(from, to);
  const wasExpanded = new Set(expanded);
  const next = retargetSet(wasExpanded, from, to);
  expanded.clear(); next.forEach((p) => expanded.add(p));
  if (selected === from || selected.startsWith(`${from}/`)) selected = retarget(selected, from, to);
  save();
  await refresh([...new Set([parentOf(from), parentOf(to), ...expanded])]);
}

function startNew(kind) {
  if (!host || !host.querySelector('.tree')) { app.setView('explorer'); }
  const base = selectedType === 'dir' ? selected : parentOf(selected);
  if (isReadonly(base) && base !== '.') { toast('This folder is reserved for the agent runtime and cannot be edited.', 'error'); return; }
  const go = async () => {
    expanded.add(base); save();
    if (!cache.has(base)) await load(base);
    inline = { mode: 'new', kind, base, value: '', fresh: true };
    render();
  };
  go();
}

function startRename(path = selected) {
  if (path === '.') return;
  if (isReadonly(path)) { toast('This item is reserved for the agent runtime and cannot be renamed.', 'error'); return; }
  const e = entryOf(path);
  inline = { mode: 'rename', path, kind: e && e.type === 'dir' ? 'dir' : 'file', value: baseName(path), fresh: true };
  render();
}

async function confirmDelete(path, type) {
  let detail = '';
  if (type === 'dir') {
    try { const n = (await api.tree(path, true)).entries.length; detail = n ? ` It contains ${n} item${n === 1 ? '' : 's'}.` : ' It is empty.'; } catch (e) { detail = ''; }
  }
  return new Promise((resolve) => {
    showModal((close) => {
      const ok = h('button', { class: 'danger', text: 'Delete', 'data-testid': 'confirm-delete', onclick: () => close(true) });
      const dlg = h('div', { class: 'dialog', role: 'alertdialog', 'aria-label': 'Delete' }, h('h3', { text: 'Delete' }),
        h('div', { text: `Are you sure you want to delete "${baseName(path)}"? This cannot be undone.${detail}` }),
        h('div', { class: 'actions' }, h('button', { class: 'ghost', text: 'Cancel', onclick: () => close(false) }), ok));
      dlg.addEventListener('keydown', (e) => { if (e.key === 'Escape') close(false); });
      setTimeout(() => ok.focus(), 0);
      return dlg;
    }, { onClose: (v) => resolve(v === true) });
  });
}

async function deleteNode(path = selected) {
  if (path === '.') return;
  if (isReadonly(path)) { toast('This item is reserved for the agent runtime and cannot be deleted.', 'error'); return; }
  const type = entryOf(path)?.type === 'dir' ? 'dir' : 'file';
  if (!(await confirmDelete(path, type))) { focusTree(); return; }
  try {
    await api.remove(path);
    await closePathsUnder(path);
    const next = retargetSet(expanded, path, null);
    expanded.clear(); next.forEach((p) => expanded.add(p));
    if (selected === path || selected.startsWith(`${path}/`)) select(parentOf(path), 'dir');
    save();
    await refresh([parentOf(path), ...expanded]);
    focusTree();
  } catch (e) { toast(e.message, 'error'); }
}

function absPath(path) {
  const root = store.get().workspace.root || '';
  return path === '.' ? root : `${root}/${path}`;
}
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); toast('Copied', 'ok', 1500); return; } catch (e) { /* fall through */ }
  const ta = h('textarea', { value: text, style: 'position:fixed;opacity:0' });
  document.body.append(ta); ta.select();
  let ok = false;
  try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
  ta.remove();
  toast(ok ? 'Copied' : 'Copy failed', ok ? 'ok' : 'error', 1500);
}

function menuFor(path, type, x, y) {
  select(path, type); render();
  const ro = isReadonly(path);
  const isRoot = path === '.';
  const items = [];
  if (type === 'file') items.push({ label: 'Open', onClick: () => openFile(path) }, { separator: true });
  if (type === 'dir') items.push({ label: 'New File...', disabled: ro, onClick: () => startNew('file') }, { label: 'New Folder...', disabled: ro, onClick: () => startNew('dir') }, { separator: true });
  if (!isRoot) items.push({ label: 'Rename...', shortcut: 'F2', disabled: ro, onClick: () => startRename(path) },
    { label: 'Delete', shortcut: '\u2318\u232b', disabled: ro, onClick: () => deleteNode(path) }, { separator: true });
  items.push({ label: 'Copy Path', onClick: () => copyText(absPath(path)) }, { label: 'Copy Relative Path', disabled: isRoot, onClick: () => copyText(path) });
  if (type === 'dir') items.push({ separator: true }, { label: 'Refresh', onClick: () => refresh() });
  showMenu(x, y, items);
}

function clearDropHover() { if (dropHover) dropHover.classList.remove('drop-target'); dropHover = null; clearTimeout(hoverTimer); }

function wireDrop(el, target, highlight = el) {
  el.addEventListener('dragover', (e) => {
    const src = app.dragPath;
    if (!src || !dropTarget(src, target, isReadonly(target))) return;
    e.preventDefault(); e.stopPropagation(); e.dataTransfer.dropEffect = 'move';
    if (dropHover !== highlight) {
      clearDropHover(); dropHover = highlight; if (highlight) highlight.classList.add('drop-target');
      if (target !== '.' && !expanded.has(target)) hoverTimer = setTimeout(async () => { expanded.add(target); save(); await load(target); render(); }, 700);
    }
  });
  el.addEventListener('dragleave', (e) => { if (!el.contains(e.relatedTarget)) { if (dropHover === highlight) clearDropHover(); } });
  el.addEventListener('drop', async (e) => {
    e.preventDefault(); e.stopPropagation();
    const src = app.dragPath;
    clearDropHover();
    const to = src && dropTarget(src, target, isReadonly(target));
    if (!to) return;
    if (siblingsOf(target).includes(baseName(src)) && cache.has(target)) { toast(`"${baseName(src)}" already exists in the destination.`, 'error'); return; }
    try { expanded.add(target); await moveNode(src, to); } catch (err) { toast(err.message, 'error'); }
  });
}

function nodeRow(entry, dir, depth) {
  const path = join(dir, entry.name);
  const isDir = entry.type === 'dir';
  if (inline && inline.mode === 'rename' && inline.path === path) return inlineRow(depth, isDir ? 'dir' : 'file');
  const open = isDir && expanded.has(path);
  const row = h('div', { class: `node${selected === path ? ' selected' : ''}${entry.readonly ? ' readonly' : ''}`, style: `padding-left:${8 + depth * 14}px`, title: path,
    role: 'treeitem', 'aria-selected': selected === path ? 'true' : 'false', 'aria-expanded': isDir ? String(open) : null, dataset: { path, type: entry.type },
    draggable: !entry.readonly,
    onclick: async (e) => {
      select(path, entry.type);
      if (isDir) {
        if (expanded.has(path)) expanded.delete(path); else { expanded.add(path); save(); await load(path); }
        save(); syncWatch();
      } else if (entry.type === 'file') openFile(path, undefined, { preview: e.detail < 2, focus: e.detail >= 2 });
      render();
    },
    oncontextmenu: (e) => { e.preventDefault(); e.stopPropagation(); menuFor(path, isDir ? 'dir' : 'file', e.clientX, e.clientY); } },
  h('span', { class: 'twist' }, isDir ? icon(open ? 'chevron-down' : 'chevron-right', 12) : null),
  isDir ? folderIcon(entry.name, open) : fileIcon(entry.name),
  h('span', { class: 'label', text: entry.name + (entry.type === 'symlink' ? ' \u2197' : '') }),
  entry.readonly ? icon('lock', 12) : null,
  taskBadges.has(path) ? h('span', { class: 'task', text: taskBadges.get(path) }) : null);
  row.addEventListener('dragstart', (e) => {
    app.dragPath = path;
    e.dataTransfer.setData('text/plain', path);
    e.dataTransfer.setData('application/x-agentide-path', path);
    e.dataTransfer.effectAllowed = 'move';
  });
  row.addEventListener('dragend', () => { app.dragPath = null; clearDropHover(); });
  if (isDir) wireDrop(row, path);
  else wireDrop(row, dir, null);
  return row;
}

function listDir(dir, depth, out) {
  if (inline && inline.mode === 'new' && inline.base === dir) out.push(inlineRow(depth, inline.kind));
  for (const entry of cache.get(dir) || []) {
    out.push(nodeRow(entry, dir, depth));
    if (entry.type === 'dir' && expanded.has(join(dir, entry.name))) listDir(join(dir, entry.name), depth + 1, out);
  }
}

function render() {
  if (!host) return;
  const tree = host.querySelector('.tree');
  if (!tree) return;  // the side panel switched to another view
  const hadFocus = tree.contains(document.activeElement) && document.activeElement.tagName !== 'INPUT';
  const scroll = tree.scrollTop;
  clear(tree);
  const rows = [];
  listDir('.', 0, rows);
  if (!rows.length) {
    tree.append(h('div', { class: 'empty' }, h('div', { text: 'This folder is empty.' }),
      h('button', { class: 'primary', text: 'Create a file', onclick: () => startNew('file') })));
  } else tree.append(...rows);
  tree.scrollTop = scroll;
  if (hadFocus) tree.focus({ preventScroll: true });
  const sel = tree.querySelector('.node.selected');
  if (sel && sel.scrollIntoView) sel.scrollIntoView({ block: 'nearest' });
}

function onTreeKey(e) {
  if (e.target !== e.currentTarget) return;
  const rows = visibleRows(cache, expanded);
  const i = rows.findIndex((r) => r.path === selected);
  const pick = (r) => { if (r) { select(r.path, r.type === 'dir' ? 'dir' : 'file'); render(); } };
  if (e.key === 'ArrowDown') { e.preventDefault(); pick(rows[Math.min(rows.length - 1, i + 1)]); }
  else if (e.key === 'ArrowUp') { e.preventDefault(); pick(rows[Math.max(0, i - 1)]); }
  else if (e.key === 'ArrowRight' && i >= 0 && rows[i].type === 'dir') {
    e.preventDefault();
    if (!expanded.has(selected)) { expanded.add(selected); save(); load(selected).then(render); } else pick(rows[i + 1]);
  } else if (e.key === 'ArrowLeft' && i >= 0) {
    e.preventDefault();
    if (rows[i].type === 'dir' && expanded.has(selected)) { expanded.delete(selected); save(); render(); }
    else if (selected.includes('/')) pick(rows.find((r) => r.path === parentOf(selected)));
  } else if (e.key === 'Enter' && i >= 0) {
    e.preventDefault();
    if (rows[i].type === 'dir') { if (expanded.has(selected)) expanded.delete(selected); else { expanded.add(selected); load(selected).then(render); } save(); render(); }
    else if (rows[i].type === 'file') openFile(selected);
  } else if (e.key === 'F2') { e.preventDefault(); startRename(); }
  else if (e.key === 'Delete' || (e.key === 'Backspace' && e.metaKey)) { e.preventDefault(); deleteNode(); }
}

export function syncWatch() {
  if (!app.ws) return;
  app.ws.send('fs.watch', { paths: [...expanded].slice(0, 25).concat(openPaths().slice(0, 25)) }).catch(() => {});
}
export function setTaskBadges(map) { taskBadges = map; render(); }

// Expand every parent of `path`, select it and scroll to it.
export async function reveal(path) {
  const parts = path.split('/');
  let dir = '.';
  for (const part of parts.slice(0, -1)) {
    dir = join(dir, part);
    expanded.add(dir);
    if (!cache.has(dir)) await load(dir);
  }
  select(path, 'file'); save();
  render();
}

function startWatch() {
  if (watch) return;
  watch = createFsWatch({
    poll: (since, dirs) => api.fsChanged(since, dirs),
    getDirs: () => [...expanded].slice(0, 50),
    onChanged: (dirs) => { if (!inline) refresh(dirs); },
    visible: () => !document.hidden,
    online: () => navigator.onLine,
  });
  watch.start();
}

export function mountExplorer(el) {
  host = el;
  clear(el);
  if (!restored) {
    restored = true;
    const saved = persist ? persist.get('explorer', null) : null;
    if (saved) { expanded.clear(); sanitizeExpanded(saved.expanded).forEach((p) => expanded.add(p)); }
  }
  const btn = (name, label, fn) => h('button', { class: 'icon-btn', title: label, 'aria-label': label, onclick: fn }, icon(name, 16));
  el.append(h('div', { class: 'side-head' }, h('span', { text: 'Explorer' }), h('span', { class: 'grow' }),
    btn('new-file', 'New File...', () => startNew('file')), btn('new-folder', 'New Folder...', () => startNew('dir')),
    btn('refresh', 'Refresh Explorer', () => refresh()), btn('collapse', 'Collapse Folders in Explorer', () => { expanded.clear(); expanded.add('.'); save(); render(); }),
    h('label', { class: 'muted', title: 'Show .git, .venv, node_modules and __pycache__' }, h('input', { type: 'checkbox', checked: showHidden, onchange: (e) => { showHidden = e.target.checked; refresh(); } }), ' hidden')),
  h('div', { class: 'tree', tabIndex: 0, role: 'tree', 'aria-label': 'Files Explorer', onkeydown: onTreeKey,
    oncontextmenu: (e) => { e.preventDefault(); menuFor('.', 'dir', e.clientX, e.clientY); } }));
  const tree = el.querySelector('.tree');
  wireDrop(tree, '.');
  refresh();
  syncWatch();
  startWatch();
}

// Flat list of file paths for quick open (bounded breadth-first walk).
export async function listFiles(limit = 3000) {
  const out = [];
  const queue = ['.'];
  while (queue.length && out.length < limit) {
    const dir = queue.shift();
    let entries;
    try { entries = (await api.tree(dir, false)).entries; } catch (e) { continue; }
    for (const e of entries) {
      const p = join(dir, e.name);
      if (e.type === 'dir') { if (e.name !== '.factory') queue.push(p); } else if (e.type === 'file') out.push(p);
    }
  }
  return out;
}
export const explorerApi = { refresh, syncWatch, mount: mountExplorer, listFiles, createNode: startNew, setTaskBadges, setPersist, reveal, rename: startRename, remove: deleteNode };
