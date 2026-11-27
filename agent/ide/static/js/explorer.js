// File explorer: lazy tree with create, rename, delete and a "show hidden" toggle.
import { api } from './api.js';
import { askText, clear, confirmBox, h, toast } from './dom.js';
import { openFile, openPaths } from './editor.js';
import { app } from './store.js';

const expanded = new Set(['.']);
const cache = new Map();  // dir -> entries
let selected = '.';
let selectedType = 'dir';
let showHidden = false;
let host = null;
let taskBadges = new Map(); // path -> TASK id

const join = (dir, name) => (dir === '.' ? name : `${dir}/${name}`);
const parent = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '.');

async function load(dir) {
  try {
    const res = await api.tree(dir, showHidden);
    cache.set(dir, res.entries);
  } catch (e) {
    cache.set(dir, []);
    toast(e.message, 'error');
  }
}

export async function refresh(dirs) {
  const targets = dirs || [...expanded];
  await Promise.all(targets.filter((d) => expanded.has(d) || d === '.').map(load));
  render();
}

function nodeRow(entry, dir, depth) {
  const path = join(dir, entry.name);
  const isDir = entry.type === 'dir';
  const row = h('div', { class: `node${selected === path ? ' selected' : ''}`, style: `padding-left:${8 + depth * 14}px`, title: path,
    onclick: async () => {
      selected = path; selectedType = entry.type;
      if (isDir) {
        if (expanded.has(path)) expanded.delete(path); else { expanded.add(path); await load(path); }
        syncWatch();
      } else if (entry.type === 'file') openFile(path);
      render();
    } },
  h('span', { class: 'twist', text: isDir ? (expanded.has(path) ? '▾' : '▸') : '' }),
  h('span', { text: entry.name + (entry.type === 'symlink' ? ' ↗' : '') }),
  entry.readonly ? h('span', { class: 'lock', text: 'locked' }) : null,
  taskBadges.has(path) ? h('span', { class: 'task', text: taskBadges.get(path) }) : null);
  return row;
}

function listDir(dir, depth, out) {
  for (const entry of cache.get(dir) || []) {
    out.push(nodeRow(entry, dir, depth));
    if (entry.type === 'dir' && expanded.has(join(dir, entry.name))) listDir(join(dir, entry.name), depth + 1, out);
  }
}

function render() {
  if (!host) return;
  const tree = host.querySelector('.tree');
  if (!tree) return;  // the side panel switched to another view
  clear(tree);
  const rows = [];
  listDir('.', 0, rows);
  if (!rows.length) {
    tree.append(h('div', { class: 'empty' }, h('div', { text: 'This folder is empty.' }),
      h('button', { class: 'primary', text: 'Create a file', onclick: () => createNode('file') })));
  } else tree.append(...rows);
}

async function createNode(kind) {
  const base = selectedType === 'dir' ? selected : parent(selected);
  const name = await askText(kind === 'file' ? 'New file name' : 'New folder name', '', 'name or path/name');
  if (!name) return;
  const path = join(base, name);
  try {
    await api.create(path, kind);
    expanded.add(base);
    await refresh([base, parent(path)]);
    if (kind === 'file') openFile(path);
  } catch (e) { toast(e.message, 'error'); }
}

async function renameNode() {
  if (selected === '.') return;
  const to = await askText('Rename to (path in workspace)', selected);
  if (!to || to === selected) return;
  try {
    await api.rename(selected, to);
    selected = to;
    await refresh([...expanded]);
  } catch (e) { toast(e.message, 'error'); }
}

async function deleteNode() {
  if (selected === '.') return;
  if (!(await confirmBox('Delete', `Delete ${selected}? This cannot be undone.`, 'Delete', true))) return;
  try {
    await api.remove(selected);
    selected = parent(selected); selectedType = 'dir';
    await refresh([...expanded]);
  } catch (e) { toast(e.message, 'error'); }
}

export function syncWatch() {
  if (!app.ws) return;
  app.ws.send('fs.watch', { paths: [...expanded].slice(0, 25).concat(openPaths().slice(0, 25)) }).catch(() => {});
}

export function setTaskBadges(map) { taskBadges = map; render(); }

export function mountExplorer(el) {
  host = el;
  clear(el);
  el.append(h('div', { class: 'side-head' }, h('span', { text: 'Explorer' })),
    h('div', { class: 'tools' },
      h('button', { class: 'small', text: 'New file', onclick: () => createNode('file') }),
      h('button', { class: 'small', text: 'New folder', onclick: () => createNode('dir') }),
      h('button', { class: 'small', text: 'Rename', onclick: renameNode }),
      h('button', { class: 'small', text: 'Delete', onclick: deleteNode }),
      h('button', { class: 'small', text: 'Refresh', onclick: () => refresh() }),
      h('label', { class: 'muted' }, h('input', { type: 'checkbox', checked: showHidden, onchange: (e) => { showHidden = e.target.checked; refresh(); } }), ' hidden')),
    h('div', { class: 'tree' }));
  refresh();
  syncWatch();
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

export const explorerApi = { refresh, syncWatch, mount: mountExplorer, listFiles, createNode, setTaskBadges };
