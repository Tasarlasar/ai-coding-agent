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
import { recordedToast, waitingToast } from './review.js';
import { onPermissionRequest, onPermissionResolved, restorePermissions } from './permissions.js';
import { showSettings } from './settings.js';
import { installShortcuts } from './shortcuts.js';
import { app, store } from './store.js';
import { openTerminal, terminalOpen, focusTerminal } from './terminal.js';
import { applyTheme, currentTheme, toggleTheme } from './theme.js';
import { renderUsage } from './usage.js';
import { createSocket } from './ws.js';

app.editor = editorApi;
app.explorer = explorerApi;

function setConn(status) {
  store.set({ conn: status });
  const badge = $('#conn');
  badge.textContent = status === 'open' ? 'connected' : status === 'connecting' ? 'connecting' : 'reconnecting';
  badge.className = `badge ${status === 'open' ? '' : status === 'connecting' ? 'wait' : 'off'}`;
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
function setView(name) {
  const view = name === 'diff' ? 'explorer' : name;
  store.set({ view: name });
  document.querySelectorAll('.rail-btn').forEach((b) => b.classList.toggle('active', b.dataset.view === view));
  const side = clear($('#side'));
  const center = $('#view');
  unmountFactorySide();
  if (name !== 'diff') disposeDiffView();
  if (view === 'explorer') {
    explorerApi.mount(side);
    if (name === 'explorer') { center.classList.add('hidden'); const t = activeTab(); if (t) activate(t.path); }
    else center.classList.remove('hidden');
  } else {
    center.classList.remove('hidden');
    clear(center);
    if (view === 'factory') { mountFactorySide(side); renderFactoryView(); }
    else side.append(h('div', { class: 'side-head', text: view === 'settings' ? 'Settings' : 'Activity' }),
      h('div', { class: 'muted', style: 'padding:0 10px', text: view === 'settings' ? 'Permissions, model, API key, limits and per-role models.' : 'What agents changed, by role and run.' }));
    if (view === 'settings') showSettings();
    if (view === 'activity') showActivity();
  }
}
app.setView = setView;

// ---- bottom panel ----
function showPanel(name) {
  document.querySelectorAll('.btab').forEach((b) => b.classList.toggle('active', b.dataset.panel === name));
  $('#panel-terminal').classList.toggle('hidden', name !== 'terminal');
  $('#panel-changes').classList.toggle('hidden', name !== 'changes');
  $('#bottom').classList.remove('collapsed');
  if (name === 'changes') renderChanges();
}

function terminalPlaceholder() {
  const host = clear($('#panel-terminal'));
  host.append(h('div', { class: 'empty' }, h('div', { text: 'The terminal runs a shell in your workspace. It follows the shell permission setting.' }),
    h('button', { class: 'primary', id: 'open-terminal', text: 'Open terminal', onclick: () => openTerminal() })));
}

function toggleTerminal() {
  const bottom = $('#bottom');
  if (!bottom.classList.contains('collapsed') && !$('#panel-terminal').classList.contains('hidden')) { bottom.classList.add('collapsed'); return; }
  showPanel('terminal');
  if (!terminalOpen()) openTerminal(); else focusTerminal();
}

async function quickOpen() {
  const files = await explorerApi.listFiles();
  openPalette('Go to file...', files.map((p) => ({ label: p, value: p })), (p) => import('./editor.js').then((m) => m.openFile(p)));
}

function commands() {
  const items = [
    ['Save file', () => saveActive()], ['Go to file...', quickOpen], ['Toggle terminal', toggleTerminal],
    ['Toggle light/dark theme', () => toggleTheme(editorApi)], ['Show factory', () => setView('factory')],
    ['Show settings', () => setView('settings')], ['Show activity', () => setView('activity')], ['Show explorer', () => setView('explorer')],
    ['New file', () => explorerApi.createNode('file')], ['Focus agent chat', focusChat], ['Stop running task', stopChat],
  ];
  openPalette('Type a command...', items.map(([label, fn]) => ({ label, value: fn })), (fn) => fn());
}

async function boot() {
  applyTheme(currentTheme());
  document.querySelectorAll('.rail-btn').forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
  document.querySelectorAll('.btab').forEach((b) => b.addEventListener('click', () => showPanel(b.dataset.panel)));
  $('#bottom-close').addEventListener('click', () => $('#bottom').classList.add('collapsed'));
  $('#btn-theme').addEventListener('click', () => toggleTheme(editorApi));
  $('#btn-palette').addEventListener('click', commands);
  $('#empty-new').addEventListener('click', () => explorerApi.createNode('file'));
  installShortcuts({ save: saveActive, quickOpen, commands, terminal: toggleTerminal, focusChat, stop: stopChat });
  try {
    store.set({ workspace: await api.workspace() });
  } catch (e) { toast(e.message, 'error'); }
  $('#ws-name').textContent = store.get().workspace.name || 'Agent IDE';
  document.title = `${store.get().workspace.name} · Agent IDE`;
  mountChat($('#chat'));
  terminalPlaceholder();
  renderTabs();
  renderChanges();
  store.subscribe(renderUsage);
  renderUsage();
  setView('explorer');
  app.ws = createSocket({ onEvent, onSnapshot, onStatus: setConn });
  try { await editorApi.init(currentTheme()); document.body.dataset.editor = 'ready'; }
  catch (e) { toast(`The code editor failed to load: ${e.message}`, 'error', 10000); document.body.dataset.editor = 'failed'; }
}

boot();
