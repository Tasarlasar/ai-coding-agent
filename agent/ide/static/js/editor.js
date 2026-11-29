// Editor adapter around Monaco (open, getValue, onDidChange, setReadOnly, diff) and the tab strip.
import { api } from './api.js';
import { $, clear, confirmBox, h, toast } from './dom.js';
import { renderInto } from './markdown.js';
import { defineMonacoThemes, themeById } from './services/themes.js';
import { app, store } from './store.js';

let monaco = null;
let monacoPromise = null;
let instance = null;
let diffEditor = null;
const models = new Map();   // path -> monaco model
const views = new Map();    // path -> view state
let suppress = false;
let previewOn = false;

function loadMonaco() {
  if (monacoPromise) return monacoPromise;
  monacoPromise = new Promise((resolve, reject) => {
    if (!window.require || !window.require.config) { reject(new Error('Monaco loader is missing')); return; }
    window.MonacoEnvironment = { getWorkerUrl: () => '/static/vendor/monaco/vs/base/worker/workerMain.js' };
    window.require.config({ paths: { vs: '/static/vendor/monaco/vs' } });
    window.require(['vs/editor/editor.main'], () => { monaco = window.monaco; resolve(monaco); }, reject);
  });
  return monacoPromise;
}

function monacoTheme(theme) { return themeById(theme).monaco; }
let cursorCb = null;

export const editorApi = {
  async init(theme) {
    await loadMonaco();
    defineMonacoThemes(monaco);
    instance = monaco.editor.create($('#editor-host'), {
      automaticLayout: true, minimap: { enabled: false }, fontSize: 13, fontFamily: 'Menlo, Monaco, "Cascadia Code", "SF Mono", Consolas, "DejaVu Sans Mono", "Courier New", monospace', theme: monacoTheme(theme),
      scrollBeyondLastLine: false, renderWhitespace: 'selection', tabSize: 4,
    });
    instance.onDidChangeCursorPosition((e) => { if (cursorCb) cursorCb(e.position); });
    instance.onDidChangeModelContent(() => {
      if (suppress) return;
      const t = activeTab();
      if (t && !t.readonly) { t.dirty = true; renderTabs(); }
    });
    return instance;
  },
  onCursor(fn) { cursorCb = fn; },
  setTheme(theme) { if (monaco) monaco.editor.setTheme(monacoTheme(theme)); },
  getValue() { return instance ? instance.getValue() : ''; },
  setReadOnly(flag) { if (instance) instance.updateOptions({ readOnly: flag }); },
  layout() { if (instance) instance.layout(); },
  focus() { if (instance) instance.focus(); },
  // Show a read-only before/after comparison in the given element. Returns a dispose function.
  diff(el, before, after, language) {
    if (!monaco) return () => {};
    if (diffEditor) { diffEditor.dispose(); diffEditor = null; }
    const original = monaco.editor.createModel(before, language);
    const modified = monaco.editor.createModel(after, language);
    diffEditor = monaco.editor.createDiffEditor(el, { readOnly: true, automaticLayout: true, renderSideBySide: false, minimap: { enabled: false } });
    diffEditor.setModel({ original, modified });
    return () => { if (diffEditor) { diffEditor.dispose(); diffEditor = null; } original.dispose(); modified.dispose(); };
  },
  revealLine(line) { if (instance) instance.revealLineInCenter(line); },
};

export function activeTab() {
  const { tabs, active } = store.get();
  return tabs.find((t) => t.path === active) || null;
}

function showEditor(show) {
  $('#editor-host').classList.toggle('hidden', !show);
  $('#empty-editor').classList.toggle('hidden', show);
}

export function renderTabs() {
  const { tabs, active } = store.get();
  const strip = clear($('#tabs'));
  for (const t of tabs) {
    const name = t.path.split('/').pop();
    strip.append(h('div', { class: `tab${t.path === active ? ' active' : ''}`, title: t.path, onclick: () => activate(t.path) },
      h('span', { text: name + (t.readonly ? ' (read-only)' : '') }), t.dirty ? h('span', { class: 'dirty', text: '●' }) : null,
      h('button', { class: 'x', title: 'Close', text: '×', onclick: (e) => { e.stopPropagation(); closeTab(t.path); } })));
  }
  if (activeTab() && /\.md$/.test(active || '')) {
    strip.append(h('button', { class: 'small', style: 'margin:4px 8px;align-self:center', text: previewOn ? 'Edit' : 'Preview',
      onclick: () => togglePreview() }));
  }
}

function togglePreview() {
  previewOn = !previewOn;
  syncPreview();
  renderTabs();
}

function syncPreview() {
  const box = $('#md-preview');
  const t = activeTab();
  if (previewOn && t && /\.md$/.test(t.path)) {
    renderInto(clear(box), app.editor.getValue());
    box.classList.remove('hidden');
  } else {
    box.classList.add('hidden');
  }
}

function modelFor(tab) {
  let model = models.get(tab.path);
  if (!model) {
    model = monaco.editor.createModel(tab.text, tab.language, monaco.Uri.file('/' + tab.path));
    models.set(tab.path, model);
  }
  return model;
}

export function activate(path) {
  const cur = activeTab();
  if (cur && instance) views.set(cur.path, instance.saveViewState());
  store.set({ active: path });
  const tab = activeTab();
  if (!tab) { showEditor(false); renderTabs(); return; }
  if (['factory', 'settings', 'activity', 'diff'].includes(store.get().view)) app.setView('explorer');
  previewOn = false;
  suppress = true;
  instance.setModel(modelFor(tab));
  suppress = false;
  instance.updateOptions({ readOnly: tab.readonly });
  if (views.get(path)) instance.restoreViewState(views.get(path));
  showEditor(true);
  syncPreview();
  renderTabs();
  $('#conflict').classList.add('hidden');
  app.ws && app.explorer && app.explorer.syncWatch();
}

export async function openFile(path, line) {
  const existing = store.get().tabs.find((t) => t.path === path);
  if (existing) { activate(path); if (line) editorApi.revealLine(line); return; }
  let file;
  try { file = await api.readFile(path); } catch (e) { toast(e.message, 'error'); return; }
  const tab = { path: file.path, language: file.language, readonly: file.readonly, etag: file.etag, dirty: false, text: file.content };
  store.set({ tabs: [...store.get().tabs, tab] });
  activate(tab.path);
  if (line) editorApi.revealLine(line);
}

export async function closeTab(path, force = false) {
  const tab = store.get().tabs.find((t) => t.path === path);
  if (!tab) return;
  if (tab.dirty && !force && !(await confirmBox('Discard changes?', `${path} has unsaved changes.`, 'Discard', true))) return;
  const tabs = store.get().tabs.filter((t) => t.path !== path);
  const model = models.get(path);
  if (model) { if (instance && instance.getModel() === model) instance.setModel(null); model.dispose(); models.delete(path); }
  views.delete(path);
  const wasActive = store.get().active === path;
  store.set({ tabs, active: wasActive ? null : store.get().active });
  if (wasActive) { if (tabs.length) activate(tabs[tabs.length - 1].path); else { showEditor(false); renderTabs(); syncPreview(); } }
  else renderTabs();
}

export async function saveActive(force = false) {
  const tab = activeTab();
  if (!tab || tab.readonly) return;
  const text = editorApi.getValue();
  try {
    const res = await api.saveFile(tab.path, text, force ? undefined : tab.etag);
    tab.etag = res.etag; tab.dirty = false; tab.text = text;
    $('#conflict').classList.add('hidden');
    renderTabs();
    toast(`Saved ${tab.path}`, 'ok', 1800);
  } catch (e) {
    if (e.status === 409 && e.code === 'conflict') showConflict(tab);
    else toast(e.message, 'error');
  }
}

export function showConflict(tab) {
  const box = clear($('#conflict'));
  box.classList.remove('hidden');
  box.append(h('span', { text: `${tab.path} changed on disk.` }),
    h('button', { class: 'small', text: 'Reload from disk', onclick: () => reloadTab(tab.path) }),
    h('button', { class: 'small', text: 'Keep mine and overwrite', onclick: () => saveActive(true) }));
}

export async function reloadTab(path) {
  const tab = store.get().tabs.find((t) => t.path === path);
  if (!tab) return;
  try {
    const file = await api.readFile(path);
    tab.etag = file.etag; tab.text = file.content; tab.dirty = false;
    const model = models.get(path);
    if (model) { suppress = true; model.setValue(file.content); suppress = false; }
    $('#conflict').classList.add('hidden');
    renderTabs();
  } catch (e) { toast(e.message, 'error'); }
}

// Called for fs_changed events: reload clean tabs, flag dirty ones.
export async function onFsChanged(paths) {
  for (const tab of store.get().tabs) {
    if (!paths.includes(tab.path)) continue;
    try {
      const file = await api.readFile(tab.path);
      if (file.etag === tab.etag) continue;
      if (!tab.dirty) await reloadTab(tab.path);
      else if (store.get().active === tab.path) showConflict(tab);
    } catch (e) { /* the file may have been deleted; keep the tab */ }
  }
}

export function openPaths() { return store.get().tabs.map((t) => t.path); }

const under = (p, root) => p === root || p.startsWith(`${root}/`);
// After an explorer rename or move: keep open tabs, models and view state on the new path.
export function retargetPaths(from, to) {
  const { tabs, active } = store.get();
  if (!tabs.some((t) => under(t.path, from))) return;
  const next = tabs.map((t) => {
    if (!under(t.path, from)) return t;
    const np = to + t.path.slice(from.length);
    const model = models.get(t.path);
    const text = model ? model.getValue() : t.text;
    if (model) { if (instance && instance.getModel() === model) { suppress = true; instance.setModel(null); suppress = false; } model.dispose(); models.delete(t.path); }
    views.delete(t.path);
    return { ...t, path: np, text };
  });
  const newActive = active && under(active, from) ? to + active.slice(from.length) : active;
  store.set({ tabs: next, active: null });
  if (newActive) activate(newActive); else renderTabs();
}
// After an explorer delete: close tabs below the path without asking.
export async function closePathsUnder(root) {
  for (const t of store.get().tabs.filter((x) => under(x.path, root))) await closeTab(t.path, true);
}
