// Entry point: wires the panels, the socket and the shortcuts together.
import { showActivity } from './activity.js';
import { api } from './api.js';
import { focusChat, mountChat, onChatEvent, restoreChat, stopChat } from './chat.js';
import { disposeDiffView, refreshChanges, renderChanges } from './diff.js';
import { $, clear, h, toast } from './dom.js';
import { activate, activeTab, editorApi, onFsChanged, renderTabs, saveActive } from './editor.js';
import { explorerApi } from './explorer.js';
import { applySnapshot, mountFactorySide, onFactoryEvent, renderFactoryView, unmountFactorySide } from './factory.js';
import { openPalette } from './palette.js';
import { pendingTotal, recordedToast, waitingToast } from './review.js';
import { onPermissionRequest, onPermissionResolved, restorePermissions } from './permissions.js';
import { showSettings } from './settings.js';
import { installShortcuts } from './shortcuts.js';
import { app, store } from './store.js';
import { openTerminal, terminalOpen, focusTerminal, setTerminalTheme } from './terminal.js';
import { THEMES, applyTheme, bindWorkspace, currentTheme, onThemeChange, toggleTheme } from './services/themes.js';
import { createPersist } from './services/persist.js';
import { mountActivityBar, setActive, setBadge, setPressed } from './shell/activitybar.js';
import { DEFAULTS } from './lib/layout-math.js';
import { getLayout, mountLayout, updateLayout } from './shell/layout.js';
import { mountPanelTabs, showPanel } from './shell/panel.js';
import { mountStatusBar, setStatus } from './shell/statusbar.js';
import { renderUsage } from './usage.js';
import { createSocket } from './ws.js';

let persist = createPersist(localStorage, '');
app.editor = editorApi;
app.explorer = explorerApi;

function setConn(status) {
  store.set({ conn: status });
  const badge = $('#conn');
  badge.textContent = status === 'open' ? 'connected' : status === 'connecting' ? 'connecting' : 'reconnecting';
  badge.className = `badge ${status === 'open' ? '' : status === 'connecting' ? 'wait' : 'off'}`;
  setStatus('conn', { icon: status === 'open' ? 'check' : 'warning', text: badge.textContent, title: 'Server connection' });
  const banner = $('#banner');
  if (status === 'closed') { banner.className = 'banner error'; banner.textContent = 'Connection to the IDE server lost. Reconnecting... Running tasks keep going on the server.'; }
  else banner.className = 'banner hidden';
}

function onIdeEvent(ev) {
  const d = ev.data || {};
  if (ev.type === 'fs_changed') { explorerApi.refresh(); onFsChanged(d.paths || []); }
  else if (ev.type === 'change_recorded') { refreshChanges(); const t = recordedToast(d); if (t) toast(t, 'info', 4000); }
  else if (ev.type === 'permission_request') onPermissionRequest(d);
  else if (ev.type === 'permission_resolved') onPermissionResolved(d);
}

function onEvent(ev) {
  if (ev.run_id.startsWith('chat-')) onChatEvent(ev);
  else if (ev.run_id === 'ide') onIdeEvent(ev);
  else onFactoryEvent(ev);
  if (ev.type === 'run_finished' || ev.type === 'done') {
    api.usage().then((u) => store.set({ usage: u })).catch(() => {});
    refreshChanges().then(() => { const t = waitingToast(store.get().changes); if (t) toast(t, 'info', 6000); });
  }
}

function onSnapshot(snap) {
  restoreChat(snap.chat);
  applySnapshot(snap.factory);
  restorePermissions(snap.permissions);
  store.set({ usage: { ...store.get().usage, ...snap.usage } });
  explorerApi.refresh();
  refreshChanges();
  explorerApi.syncWatch();
}

// ---- views ----
const EDITOR_VIEWS = new Set(['explorer', 'search', 'scm']);
const RAIL_OF = { diff: 'explorer', activity: 'scm' };
function stubView(side, title, ...body) {
  side.append(h('div', { class: 'view-title', text: title }), h('div', { class: 'muted', style: 'padding:6px 20px;display:flex;flex-direction:column;gap:8px;align-items:flex-start' }, ...body));
}
function setView(name) {
  store.set({ view: name });
  setActive(RAIL_OF[name] || name);
  updateLayout({ view: name === 'diff' ? 'explorer' : name });
  const side = clear($('#side'));
  const center = $('#view');
  unmountFactorySide();
  if (name !== 'diff') disposeDiffView();
  if (EDITOR_VIEWS.has(name) || name === 'diff') {
    if (name === 'explorer' || name === 'diff') explorerApi.mount(side);
    else if (name === 'search') stubView(side, 'Search', h('input', { type: 'text', disabled: true, placeholder: 'Search (not available yet)', 'aria-label': 'Search' }), 'Workspace search is not available yet. Use Go to file (Ctrl/Cmd+P) to find files by name.');
    else stubView(side, 'Source Control', `${store.get().changes.length} file(s) changed by agents.`,
      h('button', { class: 'small', text: 'Open Changes panel', onclick: () => showPanel('changes') }),
      h('button', { class: 'small', text: 'Show agent activity', onclick: () => setView('activity') }));
    if (name !== 'diff') { center.classList.add('hidden'); const t = activeTab(); if (t) activate(t.path); }
    else center.classList.remove('hidden');
  } else {
    center.classList.remove('hidden');
    clear(center);
    if (name === 'factory') { mountFactorySide(side); renderFactoryView(); }
    else side.append(h('div', { class: 'side-head', text: name === 'settings' ? 'Settings' : 'Activity' }),
      h('div', { class: 'muted', style: 'padding:0 10px', text: name === 'settings' ? 'Permissions, model, API key, limits and per-role models.' : 'What agents changed, by role and run.' }));
    if (name === 'settings') showSettings();
    if (name === 'activity') showActivity();
  }
}
app.setView = setView;
// Activity bar click: the active item collapses the side bar, others show it. Agent Chat toggles the right side bar.
function selectActivity(id) {
  if (id === 'chat') { toggleChat(); return; }
  const l = getLayout();
  const current = RAIL_OF[store.get().view] || store.get().view;
  if (l.sideVisible && current === id && id !== 'settings') { updateLayout({ sideVisible: false }); setActive(null); return; }
  updateLayout({ sideVisible: true });
  setView(id);
}
function toggleChat() {
  const on = !getLayout().chatVisible;
  updateLayout({ chatVisible: on });
  setPressed('chat', on);
  if (on) focusChat();
}
function toggleSide() {
  const on = !getLayout().sideVisible;
  updateLayout({ sideVisible: on });
  setActive(on ? RAIL_OF[store.get().view] || store.get().view : null);
}
function togglePanel() {
  if (getLayout().panelVisible) updateLayout({ panelVisible: false }); else showPanel(getLayout().panelTab);
}
// ---- bottom panel ----
function onPanelShown(name) {
  if (name === 'changes') renderChanges();
}
function terminalPlaceholder() {
  const host = clear($('#panel-terminal'));
  host.append(h('div', { class: 'empty' }, h('div', { text: 'The terminal runs a shell in your workspace. It follows the shell permission setting.' }),
    h('button', { class: 'primary', id: 'open-terminal', text: 'Open terminal', onclick: () => openTerminal() })));
}
function toggleTerminal() {
  const l = getLayout();
  if (l.panelVisible && l.panelTab === 'terminal') { updateLayout({ panelVisible: false }); return; }
  showPanel('terminal');
  if (!terminalOpen()) openTerminal(); else focusTerminal();
}
async function quickOpen() {
  const files = await explorerApi.listFiles();
  openPalette('Go to file...', files.map((p) => ({ label: p, value: p })), (p) => import('./editor.js').then((m) => m.openFile(p)));
}

function commands() {
  const items = [
    ['Save file', () => saveActive()], ['Go to file...', quickOpen], ['View: Toggle Terminal', toggleTerminal],
    ['View: Toggle Side Bar', toggleSide], ['View: Toggle Panel', togglePanel], ['View: Toggle Agent Chat', toggleChat],
    ['View: Reset Layout', () => { updateLayout({ ...DEFAULTS, view: store.get().view }); setActive(RAIL_OF[store.get().view] || store.get().view); setPressed('chat', true); }],
    ...THEMES.map((t) => [`Preferences: Color Theme: ${t.label}`, () => applyTheme(t.id)]),
    ['Preferences: Toggle light/dark theme', toggleTheme],
    ['View: Show Explorer', () => selectView('explorer')], ['View: Show Search', () => selectView('search')], ['View: Show Source Control', () => selectView('scm')],
    ['View: Show Run and Factory', () => selectView('factory')], ['View: Show Settings', () => selectView('settings')], ['View: Show Activity', () => selectView('activity')],
    ['New file', () => explorerApi.createNode('file')], ['New folder', () => explorerApi.createNode('dir')],
    ['Reveal active file in Explorer', () => { const t = activeTab(); if (t) { selectView('explorer'); explorerApi.reveal(t.path); } }], ['Focus agent chat', focusChat], ['Stop running task', stopChat],
  ];
  openPalette('Type a command...', items.map(([label, fn]) => ({ label, value: fn })), (fn) => fn());
}
function selectView(name) { updateLayout({ sideVisible: true }); setView(name); }
function syncStatus() {
  const s = store.get();
  const tab = s.tabs.find((t) => t.path === s.active);
  setStatus('lang', { text: tab ? tab.language || 'plaintext' : 'Plain Text', title: 'Language mode' });
  setBadge('scm', pendingTotal(s.changes));
}
function onTheme(theme) {
  editorApi.setTheme(theme.id);
  setTerminalTheme();
  setStatus('theme', { text: theme.label, title: 'Color theme (click to toggle)' });
}
async function boot() {
  applyTheme(currentTheme());
  mountActivityBar($('#rail'), selectActivity);
  mountStatusBar($('#statusbar'), { theme: toggleTheme, problems: () => showPanel('problems'), conn: null, pos: null, ws: () => selectView('explorer') });
  $('#btn-theme').addEventListener('click', toggleTheme);
  $('#btn-palette').addEventListener('click', commands);
  $('#empty-new').addEventListener('click', () => explorerApi.createNode('file'));
  installShortcuts({ save: saveActive, quickOpen, commands, terminal: toggleTerminal, focusChat, stop: stopChat, toggleSide, togglePanel });
  try {
    store.set({ workspace: await api.workspace() });
  } catch (e) { toast(e.message, 'error'); }
  const wsName = store.get().workspace.name || 'Agent IDE';
  $('#ws-name').textContent = wsName;
  document.title = `${wsName} · Agent IDE`;
  setStatus('ws', { icon: 'remote', text: wsName, title: 'Workspace' });
  persist = createPersist(localStorage, wsName);
  explorerApi.setPersist(persist);
  bindWorkspace(wsName);
  onThemeChange(onTheme);
  applyTheme(currentTheme());
  mountLayout(persist);
  mountPanelTabs($('#bottom-tabs'), onPanelShown);
  const panelWasVisible = getLayout().panelVisible;
  showPanel(getLayout().panelTab);
  updateLayout({ panelVisible: panelWasVisible });
  setPressed('chat', getLayout().chatVisible);
  mountChat($('#chat'));
  terminalPlaceholder();
  renderTabs();
  renderChanges();
  store.subscribe(renderUsage);
  store.subscribe(syncStatus);
  syncStatus();
  renderUsage();
  const first = ['explorer', 'search', 'scm', 'factory'].includes(getLayout().view) ? getLayout().view : 'explorer';
  setView(first);
  if (!getLayout().sideVisible) setActive(null);
  app.ws = createSocket({ onEvent, onSnapshot, onStatus: setConn });
  editorApi.onCursor((p) => setStatus('pos', { text: `Ln ${p.lineNumber}, Col ${p.column}`, title: 'Cursor position' }));
  try { await editorApi.init(currentTheme()); document.body.dataset.editor = 'ready'; }
  catch (e) { toast(`The code editor failed to load: ${e.message}`, 'error', 10000); document.body.dataset.editor = 'failed'; }
}
boot();
