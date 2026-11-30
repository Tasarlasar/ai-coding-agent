// Editor area: editor groups (one Monaco instance each), tabs, breadcrumbs. Models are shared per path, so a split shows live edits.
// Tab/group bookkeeping is pure and lives in lib/tabs-logic.js; this module wires it to the DOM and Monaco.
import { api } from './api.js';
import { decorateArtifact, scrollToId } from './factory-links.js';
import { $, clear, h, modalOpen, showModal, toast } from './dom.js';
import { breadcrumbs, cursorLabel, keyAction, languageLabel } from './lib/editor-logic.js';
import * as T from './lib/tabs-logic.js';
import { renderInto } from './markdown.js';
import { openPalette } from './palette.js';
import { fileIcon, icon } from './services/icons.js';
import { defineMonacoThemes, themeById } from './services/themes.js';
import { showMenu } from './shell/menu.js';
import { setStatus } from './shell/statusbar.js';
import { app, store } from './store.js';
let monaco = null;
let monacoPromise = null;
let diffEditor = null;
let persist = null;
let theme = 'dark';
let state = T.emptyState();
let suppress = 0;
let lastActive = null;
let dragTab = null;
let keysInstalled = false;
let userOptions = {};
const docs = new Map();         // path -> {path, language, readonly, etag, dirty, text, savedVersion}
const models = new Map();       // path -> monaco model
const viewStates = new Map();   // `${gid}|${path}` -> saved editor view state
const views = new Map();        // gid -> {gid, el, tabscroll, actions, crumbs, host, previewBox, editor, path, preview}
const modelWatchers = new Set();   // callbacks({type: 'open'|'change'|'close', path, language})
const markerWatchers = new Set();
const notifyModel = (type, path) => { const d = docs.get(path); modelWatchers.forEach((f) => f({ type, path, language: d ? d.language : '' })); };
const FONT = 'Menlo, Monaco, "Cascadia Code", "SF Mono", Consolas, "DejaVu Sans Mono", "Courier New", monospace';
const baseName = (p) => p.split('/').pop();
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
const activeView = () => views.get(state.activeGroup) || null;
const activeEditor = () => (activeView() && activeView().editor) || null;
export function activeTab() { const p = T.activePath(state); return (p && docs.get(p)) || null; }
export const editorApi = {
  async init(themeId) {
    await loadMonaco();
    theme = themeId;
    defineMonacoThemes(monaco);
    installGlobals();
    monaco.editor.onDidChangeMarkers(() => markerWatchers.forEach((f) => f()));
    renderAll();
  },
  // Problems support: model lifecycle, text access and markers (owner 'ast' is the Python checker).
  watchModels(fn) { modelWatchers.add(fn); return () => modelWatchers.delete(fn); },
  watchMarkers(fn) { markerWatchers.add(fn); return () => markerWatchers.delete(fn); },
  getText(path) { const m = models.get(path); return m ? m.getValue() : null; },
  setMarkers(path, owner, markers) { const m = models.get(path); if (m && monaco) monaco.editor.setModelMarkers(m, owner, markers); },
  markers() {
    if (!monaco) return [];
    return monaco.editor.getModelMarkers({}).filter((k) => k.resource.scheme === 'file').map((k) => ({
      path: decodeURIComponent(k.resource.path).replace(/^\//, ''), line: k.startLineNumber, col: k.startColumn, endLine: k.endLineNumber, endCol: k.endColumn,
      severity: k.severity, message: k.message, source: k.source || k.owner, owner: k.owner }));
  },
  setPersist(p) { persist = p; },
  setOptions(opts) { userOptions = { ...opts }; views.forEach((v) => v.editor && v.editor.updateOptions(userOptions)); },
  setTheme(id) { theme = id; if (monaco) monaco.editor.setTheme(themeById(id).monaco); },
  getValue() { const m = activeTab() && models.get(activeTab().path); return m ? m.getValue() : ''; },
  setReadOnly(flag) { const e = activeEditor(); if (e) e.updateOptions({ readOnly: flag }); },
  layout() { views.forEach((v) => v.editor && v.editor.layout()); },
  focus() { const e = activeEditor(); if (e) e.focus(); },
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
  revealLine(line, col, len) {
    const e = activeEditor();
    if (!e) return;
    e.revealLineInCenter(line);
    if (col && len) e.setSelection({ startLineNumber: line, startColumn: col, endLineNumber: line, endColumn: col + len });
    else e.setPosition({ lineNumber: line, column: col || 1 });
  },
};
// ---- documents and models ----
const makeDoc = (file) => ({ path: file.path, language: file.language, readonly: file.readonly, etag: file.etag, dirty: false, text: file.content, savedVersion: 0 });
function modelFor(doc) {
  let m = models.get(doc.path);
  if (!m) {
    m = monaco.editor.createModel(doc.text, doc.language, monaco.Uri.file(`/${doc.path}`));
    models.set(doc.path, m);
    if (doc.savedVersion !== -1) doc.savedVersion = m.getAlternativeVersionId();
    m.onDidChangeContent(() => { onModelChange(doc.path); notifyModel('change', doc.path); });
    notifyModel('open', doc.path);
  }
  return m;
}
function onModelChange(path) {
  const doc = docs.get(path);
  const m = models.get(path);
  if (!doc || !m || suppress) return;
  const dirty = !doc.readonly && m.getAlternativeVersionId() !== doc.savedVersion;
  const pinned = state.groups.some((g) => g.tabs.some((t) => t.path === path && t.preview));
  if (pinned) state = T.pinPathEverywhere(state, path);
  if (dirty !== doc.dirty || pinned) { doc.dirty = dirty; renderTabs(); }
  for (const v of views.values()) if (v.preview && v.path === path) drawPreview(v);
  updateStatus();
}
function dropDoc(path) {
  notifyModel('close', path);
  const m = models.get(path);
  if (m) {
    suppress += 1;
    views.forEach((v) => { if (v.editor && v.editor.getModel() === m) v.editor.setModel(null); });
    suppress -= 1;
    m.dispose();
    models.delete(path);
  }
  docs.delete(path);
  for (const k of [...viewStates.keys()]) if (k.endsWith(`|${path}`)) viewStates.delete(k);
}
function syncStore() { store.set({ tabs: [...docs.values()], active: T.activePath(state) }); }
// Swap in a new group state. Documents no group shows any more are discarded (unsaved edits included: callers confirm first).
function apply(next, { cleanup = true } = {}) {
  const before = T.openPaths(state);
  state = next;
  if (cleanup) {
    const now = T.openPaths(state);
    for (const p of before) if (!now.has(p)) dropDoc(p);
  }
  syncStore();
  renderAll();
  if (persist) persist.set('groups', T.serialize(state));
}
// ---- rendering ----
export function renderTabs() { renderAll(); }
function createView(gid) {
  const tabscroll = h('div', { class: 'tabscroll', role: 'tablist', 'aria-label': 'Open editors' });
  const actions = h('div', { class: 'tabactions' });
  const crumbs = h('div', { class: 'crumbs', 'aria-label': 'Breadcrumbs' });
  const host = h('div', { class: 'ehost' });
  const previewBox = h('div', { class: 'epreview md hidden' });
  const el = h('div', { class: 'egroup', dataset: { gid: String(gid) }, role: 'group', 'aria-label': `Editor group ${gid}` },
    h('div', { class: 'tabbar' }, tabscroll, actions), crumbs, h('div', { class: 'ebody' }, host, previewBox));
  const v = { gid, el, tabscroll, actions, crumbs, host, previewBox, editor: null, path: null, preview: false };
  el.addEventListener('mousedown', () => quickFocus(gid), true);
  tabscroll.addEventListener('wheel', (e) => {
    if (Math.abs(e.deltaY) > Math.abs(e.deltaX)) { tabscroll.scrollLeft += e.deltaY; e.preventDefault(); }
  }, { passive: false });
  const body = el.querySelector('.ebody');
  const over = (e) => { if (dragTab) { e.preventDefault(); e.dataTransfer.dropEffect = 'move'; } };
  tabscroll.addEventListener('dragover', (e) => { over(e); });
  tabscroll.addEventListener('drop', (e) => { if (e.target === tabscroll) dropOn(e, gid, groupOf(gid).tabs.length); });
  body.addEventListener('dragover', (e) => { over(e); if (dragTab) el.classList.add('drop'); });
  body.addEventListener('dragleave', () => el.classList.remove('drop'));
  body.addEventListener('drop', (e) => { el.classList.remove('drop'); dropOn(e, gid, groupOf(gid).tabs.length); });
  views.set(gid, v);
  return v;
}
const groupOf = (gid) => T.groupOf(state, gid) || { tabs: [] };
function dropOn(e, gid, index) {
  if (!dragTab) return;
  e.preventDefault();
  e.stopPropagation();
  const d = dragTab;
  dragTab = null;
  apply(T.moveTab(state, d.gid, d.path, gid, index));
}
function ensureEditor(v) {
  if (v.editor || !monaco) return;
  const ed = monaco.editor.create(v.host, {
    model: null, automaticLayout: true, minimap: { enabled: true, renderCharacters: false, maxColumn: 100 }, fontSize: 13, fontFamily: FONT, theme: themeById(theme).monaco,
    scrollBeyondLastLine: false, renderWhitespace: 'selection', tabSize: 4, fixedOverflowWidgets: true, accessibilitySupport: 'auto', bracketPairColorization: { enabled: true },
    ...userOptions,
  });
  ed.onDidChangeCursorPosition(() => { if (v.gid === state.activeGroup) updateStatus(); });
  ed.onDidChangeCursorSelection(() => { if (v.gid === state.activeGroup) updateStatus(); });
  ed.onDidFocusEditorText(() => quickFocus(v.gid));
  v.editor = ed;
}
// Focus a group without rebuilding the tab bars (a mousedown rebuild would swallow the click that follows).
function quickFocus(gid) {
  if (state.activeGroup === gid || !T.groupOf(state, gid)) return;
  state = T.focusGroup(state, gid);
  views.forEach((v) => v.el.classList.toggle('focused', v.gid === gid));
  syncStore();
  updateStatus();
  if (persist) persist.set('groups', T.serialize(state));
}
function renderAll() {
  const host = $('#editor-host');
  if (!host) return;
  const any = state.groups.some((g) => g.tabs.length);
  host.classList.toggle('hidden', !any);
  $('#empty-editor').classList.toggle('hidden', any);
  host.classList.toggle('gr-row', state.orientation === 'row');
  host.classList.toggle('gr-col', state.orientation === 'col');
  const ids = new Set(state.groups.map((g) => g.id));
  for (const [id, v] of [...views]) {
    if (ids.has(id)) continue;
    if (v.editor) { suppress += 1; v.editor.dispose(); suppress -= 1; }
    v.el.remove();
    views.delete(id);
  }
  state.groups.forEach((g, i) => {
    const v = views.get(g.id) || createView(g.id);
    if (host.children[i] !== v.el) host.insertBefore(v.el, host.children[i] || null);
    renderGroup(v, g);
  });
  const path = T.activePath(state);
  if (path !== lastActive) { lastActive = path; $('#conflict').classList.add('hidden'); app.ws && app.explorer && app.explorer.syncWatch(); }
  updateStatus();
}
function renderGroup(v, g) {
  v.el.classList.toggle('focused', g.id === state.activeGroup);
  ensureEditor(v);
  const doc = g.active ? docs.get(g.active) : null;
  if (v.path !== g.active) v.preview = false;
  if (v.editor) {
    const want = doc ? modelFor(doc) : null;
    const cur = v.editor.getModel();
    if (cur !== want) {
      if (cur && v.path) viewStates.set(`${v.gid}|${v.path}`, v.editor.saveViewState());
      suppress += 1;
      v.editor.setModel(want);
      suppress -= 1;
      const vs = want && viewStates.get(`${v.gid}|${g.active}`);
      if (vs) v.editor.restoreViewState(vs);
    }
    v.editor.updateOptions({ readOnly: !!(doc && doc.readonly) });
  }
  v.path = g.active;
  renderTabBar(v, g);
  renderCrumbs(v, g);
  drawPreview(v);
}
function drawPreview(v) {
  const m = v.path && models.get(v.path);
  if (v.preview && m && /\.md$/.test(v.path)) { renderInto(clear(v.previewBox), m.getValue()); decorateArtifact(v.previewBox, v.path, (target, id) => openArtifactTab(target, id)); v.previewBox.classList.remove('hidden'); } else v.previewBox.classList.add('hidden');
}
function renderTabBar(v, g) {
  const strip = clear(v.tabscroll);
  let activeEl = null;
  g.tabs.forEach((t, idx) => {
    const doc = docs.get(t.path) || { readonly: false, dirty: false };
    const isActive = t.path === g.active;
    const el = h('div', { class: `tab${isActive ? ' active' : ''}${t.preview ? ' preview' : ''}${doc.dirty ? ' dirty' : ''}`, role: 'tab', 'aria-selected': String(isActive),
      tabindex: isActive ? '0' : '-1', draggable: true, title: t.path + (doc.readonly ? ' (read-only)' : ''), dataset: { path: t.path },
      onmousedown: (e) => { if (e.button === 1) e.preventDefault(); },
      onclick: (e) => { apply(e.detail >= 2 ? T.pinTab(T.activateTab(state, g.id, t.path), g.id, t.path) : T.activateTab(state, g.id, t.path), { cleanup: false }); focusEditor(); },
      onauxclick: (e) => { if (e.button === 1) { e.preventDefault(); requestClose(g.id, t.path); } },
      oncontextmenu: (e) => { e.preventDefault(); e.stopPropagation(); tabMenu(g.id, t.path, e.clientX, e.clientY); },
      onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); apply(T.activateTab(state, g.id, t.path)); focusEditor(); } },
      ondragstart: (e) => { dragTab = { gid: g.id, path: t.path }; e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', t.path); el.classList.add('dragging'); },
      ondragend: () => { dragTab = null; el.classList.remove('dragging'); document.querySelectorAll('.drop-before,.drop-after,.egroup.drop').forEach((n) => n.classList.remove('drop-before', 'drop-after', 'drop')); },
      ondragover: (e) => {
        if (!dragTab) return;
        e.preventDefault();
        const r = el.getBoundingClientRect();
        const after = e.clientX > r.left + r.width / 2;
        el.classList.toggle('drop-after', after);
        el.classList.toggle('drop-before', !after);
      },
      ondragleave: () => el.classList.remove('drop-before', 'drop-after'),
      ondrop: (e) => {
        const r = el.getBoundingClientRect();
        el.classList.remove('drop-before', 'drop-after');
        dropOn(e, g.id, idx + (e.clientX > r.left + r.width / 2 ? 1 : 0));
      } },
    fileIcon(baseName(t.path), 14), h('span', { class: 'tname', text: baseName(t.path) }), doc.readonly ? icon('lock', 12) : null,
    h('button', { class: 'x', type: 'button', title: doc.dirty ? 'Unsaved changes. Close' : 'Close', 'aria-label': `Close ${baseName(t.path)}`, tabindex: '-1',
      onclick: (e) => { e.stopPropagation(); requestClose(g.id, t.path); } }, h('span', { class: 'dot' }), h('span', { class: 'xi' }, icon('close', 14))));
    if (isActive) activeEl = el;
    strip.append(el);
  });
  if (activeEl && activeEl.scrollIntoView) activeEl.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  const acts = clear(v.actions);
  if (g.active && /\.md$/.test(g.active)) {
    acts.append(h('button', { class: 'ibtn', type: 'button', title: v.preview ? 'Show source' : 'Open preview', 'aria-label': v.preview ? 'Show source' : 'Open preview',
      onclick: () => { v.preview = !v.preview; renderAll(); } }, icon('preview', 14)));
  }
  acts.append(h('button', { class: 'ibtn', type: 'button', title: 'Split Editor Right (Ctrl/Cmd+\\)', 'aria-label': 'Split Editor Right', dataset: { action: 'split-right' }, onclick: () => splitEditor('right', g.id) }, icon('split-right', 14)),
    h('button', { class: 'ibtn', type: 'button', title: 'Split Editor Down', 'aria-label': 'Split Editor Down', dataset: { action: 'split-down' }, onclick: () => splitEditor('down', g.id) }, icon('split-down', 14)));
}
function renderCrumbs(v, g) {
  const box = clear(v.crumbs);
  box.classList.toggle('hidden', !g.active);
  if (!g.active) return;
  breadcrumbs(g.active).forEach((part, i) => {
    if (i) box.append(icon('chevron-right', 12));
    box.append(h('button', { class: 'crumb', type: 'button', text: part.name, title: part.isFile ? 'Go to symbol' : `Files in ${part.path}`, onclick: () => crumbPick(v, part) }));
  });
}
async function crumbPick(v, part) {
  if (part.isFile) {
    if (v.editor) { v.editor.focus(); const a = v.editor.getAction('editor.action.quickOutline'); if (a) a.run(); }
    return;
  }
  let files = [];
  try { files = await app.explorer.listFiles(); } catch (e) { toast(e.message, 'error'); return; }
  const inside = files.filter((p) => p.startsWith(`${part.path}/`));
  openPalette(`Files in ${part.path}`, inside.map((p) => ({ label: p, value: p })), (p) => openFile(p));
}
function focusEditor() { const e = activeEditor(); if (e) e.focus(); }
// ---- status bar ----
export function updateStatus() {
  const path = T.activePath(state);
  const doc = path && docs.get(path);
  const model = doc && models.get(path);
  const ed = activeEditor();
  if (!doc || !model || !ed) { for (const id of ['pos', 'spaces', 'enc', 'eol', 'lang']) setStatus(id, { hidden: true }); return; }
  const pos = ed.getPosition() || { lineNumber: 1, column: 1 };
  const sels = ed.getSelections() || [];
  const chars = sels.reduce((n, s) => n + (s.isEmpty() ? 0 : model.getValueLengthInRange(s)), 0);
  const opts = model.getOptions();
  setStatus('pos', { text: cursorLabel(pos, chars, sels.length), title: 'Go to Line/Column (Ctrl+G)' });
  setStatus('spaces', { text: `${opts.insertSpaces ? 'Spaces' : 'Tab Size'}: ${opts.tabSize}`, title: 'Select Indentation' });
  setStatus('enc', { text: 'UTF-8', title: 'Encoding' });
  setStatus('eol', { text: model.getEndOfLineSequence() === monaco.editor.EndOfLineSequence.CRLF ? 'CRLF' : 'LF', title: 'End of Line Sequence' });
  setStatus('lang', { text: languageLabel(model.getLanguageId()), title: 'Select Language Mode' });
}
function runAction(id) {
  const ed = activeEditor();
  if (!ed) return;
  ed.focus();
  const a = ed.getAction(id);
  if (a) a.run();
}
export const statusActions = {
  gotoLine: () => runAction('editor.action.gotoLine'),
  toggleEol() {
    const m = activeModel();
    if (!m) return;
    const crlf = monaco.editor.EndOfLineSequence.CRLF === m.getEndOfLineSequence();
    m.setEOL(crlf ? monaco.editor.EndOfLineSequence.LF : monaco.editor.EndOfLineSequence.CRLF);
    updateStatus();
  },
  pickLanguage() {
    const m = activeModel();
    if (!m) return;
    const items = monaco.languages.getLanguages().map((l) => ({ label: (l.aliases && l.aliases[0]) || l.id, hint: l.id, value: l.id }));
    openPalette('Select Language Mode', items, (id) => { monaco.editor.setModelLanguage(m, id); const d = docs.get(T.activePath(state)); if (d) d.language = id; updateStatus(); });
  },
  pickSpaces() {
    const m = activeModel();
    if (!m) return;
    openPalette('Select Indentation', [2, 4, 8].map((n) => ({ label: `Indent Using Spaces: ${n}`, value: n })), (n) => { m.updateOptions({ tabSize: n, insertSpaces: true }); updateStatus(); });
  },
};
function activeModel() { const p = T.activePath(state); return p ? models.get(p) || null : null; }
// ---- opening, activating, closing ----
export function activate(path) {
  const g = T.activeGroup(state);
  if (g.tabs.some((t) => t.path === path)) apply(T.activateTab(state, g.id, path), { cleanup: false });
  else renderAll();
}
// opts.preview opens an italic preview tab; opts.focus moves the caret into the editor (default: yes unless preview).
export async function openFile(path, line, opts = {}) {
  if (app.revealEditor) app.revealEditor();
  const preview = !!opts.preview;
  if (!docs.has(path)) {
    let file;
    try { file = await api.readFile(path); } catch (e) { toast(e.message, 'error'); return; }
    if (!docs.has(file.path)) docs.set(file.path, makeDoc(file));
    path = file.path;
  }
  apply(T.openTab(state, state.activeGroup, path, { preview }), { cleanup: false });
  if (opts.focus ?? !preview) focusEditor();
  if (line) editorApi.revealLine(line, opts.col, opts.len);
}
// Opens a read-only factory artifact as an editor tab, rendered as a preview (the toolbar button switches to the source).
export async function openArtifactTab(path, scrollId) {
  await openFile(path, undefined, { focus: false });
  const v = views.get(state.activeGroup);
  if (!v || v.path !== path || !/\.md$/.test(path)) return;
  v.preview = true;
  renderAll();
  if (scrollId) setTimeout(() => scrollToId(v.previewBox, scrollId), 50);
}
export function pinFile(path) {
  const g = state.groups.find((x) => x.tabs.some((t) => t.path === path && t.preview));
  if (g) apply(T.pinTab(state, g.id, path), { cleanup: false });
}
function askSave(path) {
  return new Promise((resolve) => {
    showModal((close) => {
      const save = h('button', { class: 'primary', text: 'Save', 'data-testid': 'unsaved-save', onclick: () => close('save') });
      const dialog = h('div', { class: 'dialog', role: 'dialog', 'aria-modal': 'true', 'data-testid': 'unsaved-dialog', onkeydown: (e) => { if (e.key === 'Escape') close(null); } },
        h('h3', { text: `Do you want to save the changes you made to ${baseName(path)}?` }), h('div', { text: "Your changes will be lost if you don't save them." }),
        h('div', { class: 'actions' }, h('button', { class: 'ghost', text: 'Cancel', 'data-testid': 'unsaved-cancel', onclick: () => close(null) }),
          h('button', { class: 'ghost', text: "Don't Save", 'data-testid': 'unsaved-discard', onclick: () => close('discard') }), save));
      setTimeout(() => save.focus(), 0);
      return dialog;
    }, { onClose: (v) => resolve(v === 'save' || v === 'discard' ? v : 'cancel') });
  });
}
// Close one tab. A dirty file that is shown nowhere else asks first. Returns false when the user cancels.
export async function requestClose(gid, path) {
  const doc = docs.get(path);
  const shownElsewhere = state.groups.some((g) => g.id !== gid && g.tabs.some((t) => t.path === path));
  if (doc && doc.dirty && !shownElsewhere) {
    const choice = await askSave(path);
    if (choice === 'cancel') return false;
    if (choice === 'save' && !(await saveDoc(path))) return false;
  }
  apply(T.closeTab(state, gid, path));
  focusEditor();
  return true;
}
async function closeAll(gid, paths) {
  for (const p of paths) if (!(await requestClose(gid, p))) return false;
  return true;
}
export function closeActiveTab() {
  const p = T.activePath(state);
  return p ? requestClose(state.activeGroup, p) : Promise.resolve(false);
}
export const closeTab = (path) => requestClose(state.activeGroup, path);
export function splitEditor(dir, gid = state.activeGroup) {
  const next = T.splitGroup(state, gid, dir);
  if (next === state) { if (T.groupOf(state, gid) && T.groupOf(state, gid).active) toast(`At most ${T.MAX_GROUPS} editor groups`, 'info', 2500); return; }
  apply(next, { cleanup: false });
  focusEditor();
}
export function cycleTab(step) { apply(T.cycleTab(state, step), { cleanup: false }); focusEditor(); }
export function focusGroupNumber(n) { apply(T.focusGroupNumber(state, n), { cleanup: false }); focusEditor(); }
export function findInEditor(replace = false) {
  if (!replace) { runAction('actions.find'); return; }
  const ed = activeEditor();   // the action id differs between Monaco builds
  runAction(ed && ed.getAction('editor.action.startFindReplace') ? 'editor.action.startFindReplace' : 'editor.action.startFindReplaceAction');
}
export function gotoLine() { statusActions.gotoLine(); }
function tabMenu(gid, path, x, y) {
  const abs = `${(store.get().workspace.root || '').replace(/\/$/, '')}/${path}`;
  const copy = (text) => { if (navigator.clipboard) navigator.clipboard.writeText(text).catch(() => toast('Could not copy to the clipboard', 'error')); };
  const g = T.groupOf(state, gid);
  const hasRight = T.rightOf(state, gid, path).length > 0;
  showMenu(x, y, [
    { label: 'Close', shortcut: 'Ctrl+W', onClick: () => requestClose(gid, path) },
    { label: 'Close Others', disabled: g.tabs.length < 2, onClick: () => closeAll(gid, T.othersOf(state, gid, path)) },
    { label: 'Close to the Right', disabled: !hasRight, onClick: () => closeAll(gid, T.rightOf(state, gid, path)) },
    { label: 'Close Saved', onClick: () => { const clean = T.savedOf(state, gid, (p) => !!(docs.get(p) && docs.get(p).dirty)); apply(T.closeMany(state, gid, clean)); } },
    { separator: true },
    { label: 'Copy Path', onClick: () => copy(abs) },
    { label: 'Copy Relative Path', onClick: () => copy(path) },
    { label: 'Reveal in Explorer', onClick: () => app.reveal && app.reveal(path) },
    { separator: true },
    { label: 'Split Right', shortcut: 'Ctrl+\\', onClick: () => { apply(T.activateTab(state, gid, path), { cleanup: false }); splitEditor('right', gid); } },
    { label: 'Split Down', onClick: () => { apply(T.activateTab(state, gid, path), { cleanup: false }); splitEditor('down', gid); } },
  ]);
}
// ---- saving, reloading, external changes ----
async function saveDoc(path, force = false) {
  const doc = docs.get(path);
  const model = models.get(path);
  if (!doc || !model || doc.readonly) return true;
  const text = model.getValue();
  try {
    const res = await api.saveFile(path, text, force ? undefined : doc.etag);
    doc.etag = res.etag; doc.dirty = false; doc.text = text; doc.savedVersion = model.getAlternativeVersionId();
    if (path === T.activePath(state)) $('#conflict').classList.add('hidden');
    renderTabs();
    toast(`Saved ${path}`, 'ok', 1800);
    return true;
  } catch (e) {
    if (e.status === 409 && e.code === 'conflict') { if (path === T.activePath(state)) showConflict(doc); else toast(`${path} changed on disk`, 'error'); }
    else toast(e.message, 'error');
    return false;
  }
}
export async function saveActive(force = false) {
  const p = T.activePath(state);
  if (p) await saveDoc(p, force);
}
export function showConflict(tab) {
  const box = clear($('#conflict'));
  box.classList.remove('hidden');
  box.append(h('span', { text: `${tab.path} changed on disk.` }),
    h('button', { class: 'small', text: 'Reload from disk', onclick: () => reloadTab(tab.path) }),
    h('button', { class: 'small', text: 'Keep mine and overwrite', onclick: () => saveActive(true) }));
}
export async function reloadTab(path) {
  const doc = docs.get(path);
  if (!doc) return;
  try {
    const file = await api.readFile(path);
    doc.etag = file.etag; doc.text = file.content; doc.dirty = false;
    const model = models.get(path);
    if (model) { suppress += 1; model.setValue(file.content); suppress -= 1; doc.savedVersion = model.getAlternativeVersionId(); }
    $('#conflict').classList.add('hidden');
    renderTabs();
  } catch (e) { toast(e.message, 'error'); }
}
// Called for fs_changed events: reload clean tabs, flag dirty ones.
export async function onFsChanged(paths) {
  for (const doc of [...docs.values()]) {
    if (!paths.includes(doc.path)) continue;
    try {
      const file = await api.readFile(doc.path);
      if (file.etag === doc.etag) continue;
      if (!doc.dirty) await reloadTab(doc.path);
      else if (T.activePath(state) === doc.path) showConflict(doc);
    } catch (e) { /* the file may have been deleted; keep the tab */ }
  }
}
export function openPaths() { return [...T.openPaths(state)]; }
const under = (p, root) => p === root || p.startsWith(`${root}/`);
// After an explorer rename or move: keep open tabs, models and unsaved text on the new path.
export function retargetPaths(from, to) {
  const hit = [...docs.keys()].filter((p) => under(p, from));
  if (!hit.length) return;
  for (const p of hit) {
    const doc = docs.get(p);
    const m = models.get(p);
    const text = m ? m.getValue() : doc.text;
    dropDoc(p);
    const np = to + p.slice(from.length);
    docs.set(np, { ...doc, path: np, text, savedVersion: doc.dirty ? -1 : 0 });
  }
  apply(T.retargetPaths(state, from, to), { cleanup: false });
}
// After an explorer delete: close tabs below the path without asking.
export async function closePathsUnder(root) { apply(T.closePathsUnder(state, root)); }
// Reopen the tabs saved for this workspace. Files that no longer exist are skipped.
export async function restoreTabs() {
  const saved = persist && persist.get('groups');
  const wanted = [...T.openPaths(T.restore(saved))];
  if (!wanted.length || T.openPaths(state).size) return;
  const files = await Promise.all(wanted.map((p) => api.readFile(p).catch(() => null)));
  const ok = new Map();
  wanted.forEach((p, i) => { if (files[i]) ok.set(p, files[i]); });
  const next = T.restore(saved, (p) => ok.has(p));
  if (T.openPaths(state).size) return;
  for (const p of T.openPaths(next)) docs.set(p, makeDoc(ok.get(p)));
  apply(next, { cleanup: false });
}
export function hasDirty() { return [...docs.values()].some((d) => d.dirty); }
// ---- global keys and unload guard ----
function installGlobals() {
  if (keysInstalled) return;
  keysInstalled = true;
  // Monaco cancels pending work (tokenizing, hovers) when a model or editor is disposed and reports it as a rejected promise.
  window.addEventListener('unhandledrejection', (e) => { if (e.reason && (e.reason.name === 'Canceled' || e.reason.message === 'Canceled')) e.preventDefault(); });
  window.addEventListener('beforeunload', (e) => { if (hasDirty()) { e.preventDefault(); e.returnValue = ''; } });
  window.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229 || modalOpen()) return;
    if (e.target && e.target.closest && e.target.closest('.xterm')) return;
    const act = keyAction({ key: e.key, ctrl: e.ctrlKey, meta: e.metaKey, shift: e.shiftKey, alt: e.altKey });
    if (!act) return;
    e.preventDefault();
    e.stopPropagation();
    if (act === 'closeTab') closeActiveTab();
    else if (act === 'nextTab') cycleTab(1);
    else if (act === 'prevTab') cycleTab(-1);
    else if (act === 'splitRight') splitEditor('right');
    else if (act === 'gotoLine') gotoLine();
    else if (act.startsWith('focusGroup')) focusGroupNumber(Number(act.slice(10)));
  }, true);
}
