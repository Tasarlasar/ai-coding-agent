// Entry point: wires the panels, the socket and the shortcuts together.
import { onHookInvoked, showActivity } from './activity.js';
import { api } from './api.js';
import { focusChat, focusModel, mountChat, newChat, onChangeRecorded, onChatEvent, refreshModels, restoreChat, stopChat } from './chat.js';
import { disposeDiffView, refreshChanges, renderChanges } from './diff.js';
import { $, clear, h, askText, toast } from './dom.js';
import { activate, activeTab, closeActiveTab, cycleTab, editorApi, findInEditor, focusGroupNumber, gotoLine, onFsChanged, openFile, openPaths, renderTabs, restoreTabs, saveActive, splitEditor, statusActions } from './editor.js';
import { explorerApi } from './explorer.js';
import { applySnapshot, continueRun, mountFactorySide, onFactoryChange, onFactoryEvent, openArtifact, pauseRun, renderFactoryView, resolveCheckpoint, startRun, stopRun, unmountFactorySide } from './factory.js';
import { mountFactoryPanel } from './panels/factory.js';
import { mountOutput } from './panels/output.js';
import { appendOutput } from './services/output.js';
import { checkpointText } from './lib/factory-logic.js';
import { disposeGitDiff, focusCommitBox, mountScm, unmountScm, commit as scmCommit, stageAll, unstageAll } from './views/scm.js';
import { mountProblems } from './panels/problems.js';
import { initProblems } from './services/problems.js';
import * as git from './services/git.js';
import { focusSearch, mountSearch, unmountSearch } from './search.js';
import { pendingTotal, recordedToast, waitingToast } from './review.js';
import { onPermissionRequest, onPermissionResolved, restorePermissions, setPermissionShown } from './permissions.js';
import { applyEditorPrefs, initSettings, showSettings } from './settings.js';
import { initWelcome, markSeen, renderWelcome, wantWelcome } from './views/welcome.js';
import { mountMcp, onMcpStatus, unmountMcp } from './views/mcp-settings.js';
import { mountSkills, unmountSkills } from './views/skills.js';
import { installShortcuts } from './shortcuts.js';
import { app, store } from './store.js';
import { openTerminal, terminalOpen, focusTerminal, setTerminalTheme } from './terminal.js';
import { THEMES, applyTheme, bindWorkspace, currentTheme, onThemeChange, toggleTheme } from './services/themes.js';
import { createPersist } from './services/persist.js';
import * as commands from './services/commands.js';
import { invalidateFiles, workspaceFiles } from './services/files-index.js';
import { progress } from './shell/progress.js';
import { openQuickInput } from './shell/quickinput.js';
import { mountToasts, toggleCenter } from './shell/toast.js';
import { mountActivityBar, setActive, setBadge, setPressed } from './shell/activitybar.js';
import { DEFAULTS } from './lib/layout-math.js';
import { getLayout, mountLayout, updateLayout } from './shell/layout.js';
import { mountPanelTabs, showPanel } from './shell/panel.js';
import { mountStatusBar, setStatus } from './shell/statusbar.js';
import { agentLabel } from './lib/editor-logic.js';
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

let chatRunning = false;
function setChatRunning(on) { chatRunning = on; progress.set('chat', on); }
function outputChat(ev) {
  const d = ev.data || {};
  const stamp = (ev.ts || '').slice(11, 19);
  if (ev.type === 'chat_started') appendOutput('Agent', `${stamp} task started: ${d.text || ''}`);
  else if (ev.type === 'tool_call') appendOutput('Agent', `${stamp} ${d.name} ${d.target || ''}`.trimEnd());
  else if (ev.type === 'tool_result' && !d.ok) appendOutput('Agent', `${stamp}   failed: ${(d.preview || '').split('\n')[0].slice(0, 160)}`);
  else if (ev.type === 'warning' || ev.type === 'error') appendOutput('Agent', `${stamp} ${ev.type}: ${d.message}`);
  else if (ev.type === 'done') appendOutput('Agent', `${stamp} task ${d.outcome} after ${d.steps} step(s)`);
}
// Checkpoint approval banner above the editor, status bar item and activity bar badge.
let cpKey = null;
function renderCheckpointBanner() {
  const f = store.get().factory;
  const key = f.checkpoints.map((c) => c.checkpoint_id).join(',');
  if (key === cpKey) return;
  cpKey = key;
  const banner = $('#cp-banner');
  const c = f.checkpoints[0];
  setBadge('factory', f.checkpoints.length);
  setStatus('factory', f.checkpoints.length ? { icon: 'bell', text: `approval needed: ${c.stage}`, title: 'A factory checkpoint is waiting for you. Click to open it.', hidden: false } : { hidden: true });
  const node = document.querySelector('[data-item=factory]');
  if (node) node.classList.toggle('sb-warn', f.checkpoints.length > 0);
  if (!c) { banner.className = 'banner cp hidden'; clear(banner); return; }
  banner.className = 'banner cp';
  clear(banner);
  banner.append(h('span', { class: 'cp-text', text: checkpointText(c) }), h('span', { class: 'spacer' }),
    ...(c.artifacts || []).slice(0, 3).map((a) => h('button', { class: 'small', type: 'button', text: a, onclick: () => openArtifact(a) })),
    h('button', { class: 'small primary cpb-approve', type: 'button', text: 'Approve', onclick: () => resolveCheckpoint(c, 'approve') }),
    c.can_reject ? h('button', { class: 'small cpb-reject', type: 'button', text: 'Reject…', onclick: async () => { const note = await askText('Why reject this stage?', '', 'what should change'); if (note) resolveCheckpoint(c, 'reject', note); } }) : null,
    h('button', { class: 'small', type: 'button', text: 'Open', onclick: () => selectView('factory') }));
}
function onIdeEvent(ev) {
  const d = ev.data || {};
  if (ev.type === 'fs_changed') { invalidateFiles(); git.refresh(); explorerApi.refresh(); onFsChanged(d.paths || []); }
  else if (ev.type === 'change_recorded') { refreshChanges(); onChangeRecorded(d); const t = recordedToast(d); if (t) toast(t, 'info', 4000); }
  else if (ev.type === 'permission_request') { onPermissionRequest(d); store.set({ agent: 'waiting' }); }
  else if (ev.type === 'permission_resolved') { onPermissionResolved(d); store.set({ agent: chatRunning ? 'thinking' : 'idle' }); }
  else if (ev.type === 'mcp_status_changed') onMcpStatus(d);
  else if (ev.type === 'hook_invoked') onHookInvoked(d);
}

function onEvent(ev) {
  if (ev.run_id.startsWith('chat-')) {
    onChatEvent(ev);
    outputChat(ev);
    if (ev.type === 'chat_started') { setChatRunning(true); store.set({ agent: 'thinking' }); }
    else if (ev.type === 'done') { setChatRunning(false); store.set({ agent: 'idle' }); }
  }
  else if (ev.run_id === 'ide') onIdeEvent(ev);
  else onFactoryEvent(ev);
  if (ev.type === 'run_finished' || ev.type === 'done') {
    api.usage().then((u) => store.set({ usage: u })).catch(() => {});
    refreshChanges().then(() => { const t = waitingToast(store.get().changes); if (t) toast(t, 'info', 6000); });
  }
}

function onSnapshot(snap) {
  restoreChat(snap.chat);
  setChatRunning(Boolean(snap.chat && snap.chat.running));
  store.set({ agent: chatRunning ? 'thinking' : 'idle' });
  applySnapshot(snap.factory);
  restorePermissions(snap.permissions);
  store.set({ usage: { ...store.get().usage, ...snap.usage } });
  explorerApi.refresh();
  refreshChanges();
  explorerApi.syncWatch();
}

// ---- views ----
const EDITOR_VIEWS = new Set(['explorer', 'search', 'scm']);
const RAIL_OF = { diff: 'explorer', activity: 'scm', gitdiff: 'scm' };
function stubView(side, title, ...body) {
  side.append(h('div', { class: 'view-title', text: title }), h('div', { class: 'muted', style: 'padding:6px 20px;display:flex;flex-direction:column;gap:8px;align-items:flex-start' }, ...body));
}
function setView(name) {
  welcomeOpen = false;
  store.set({ view: name });
  refreshModel();
  setActive(RAIL_OF[name] || name);
  updateLayout({ view: name === 'diff' ? 'explorer' : name === 'gitdiff' ? 'scm' : name });
  const side = clear($('#side'));
  const center = $('#view');
  unmountFactorySide();
  unmountSearch();
  unmountScm();
  unmountMcp();
  unmountSkills();
  if (name !== 'diff') disposeDiffView();
  if (name !== 'gitdiff') disposeGitDiff();
  if (EDITOR_VIEWS.has(name) || name === 'diff' || name === 'gitdiff') {
    if (name === 'explorer' || name === 'diff') explorerApi.mount(side);
    else if (name === 'search') mountSearch(side);
    else mountScm(side);
    if (name !== 'diff' && name !== 'gitdiff') { center.classList.add('hidden'); const t = activeTab(); if (t) activate(t.path); }
    else center.classList.remove('hidden');
  } else {
    center.classList.remove('hidden');
    clear(center);
    if (name === 'factory') { mountFactorySide(side); renderFactoryView(); }
    else if (name === 'mcp') { mountMcp(side, center); }
    else if (name === 'skills') { mountSkills(side, center); }
    else if (name !== 'settings') side.append(h('div', { class: 'side-head', text: 'Activity' }),
      h('div', { class: 'muted', style: 'padding:0 10px', text: 'What agents changed, by role and run.' }));
    if (name === 'settings') showSettings(side);
    if (name === 'activity') showActivity();
  }
}
app.setView = setView;
// Opening a file or artifact must not stay hidden under a center view that belongs to the side bar (Factory, Activity, diff, Welcome).
app.revealEditor = () => {
  welcomeOpen = false;
  if (store.get().view !== 'settings') $('#view').classList.add('hidden');
};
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
function showChat() { if (!getLayout().chatVisible) { updateLayout({ chatVisible: true }); setPressed('chat', true); } }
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
const isZen = () => $('#app').classList.contains('zen');
function toggleZen() {
  $('#app').classList.toggle('zen');
  window.dispatchEvent(new Event('resize'));
  if (isZen()) toast('Zen Mode: press Esc twice to exit.', 'info', 3000);
}
const quickDeps = {
  files: () => cachedFiles, openPaths,
  openFile: (path, line, col) => openFile(path, line || undefined, { col: col || undefined }),
  gotoLine: (line, col) => { if (!activeTab()) { toast('Open a file first to go to a line.', 'info', 3000); return; } editorApi.revealLine(line, col || 1); },
};
let cachedFiles = [];
let welcomeOpen = false;
function closeWelcome() {
  if (!welcomeOpen) return;
  welcomeOpen = false;
  $('#view').classList.add('hidden');
  const t = activeTab();
  if (t) activate(t.path);
}
function openWelcome() {
  const v = store.get().view;
  if (v === 'settings' || v === 'factory' || v === 'activity') setView('explorer');
  welcomeOpen = true;
  const center = $('#view');
  center.classList.remove('hidden');
  renderWelcome(center);
  markSeen();
}
// Opens at once (typing right after the shortcut must not be lost); the file list fills in when it arrives.
function showQuickInput(initial) {
  openQuickInput(initial, quickDeps);
  workspaceFiles().then((files) => {
    cachedFiles = files;
    const input = $('.qp-input');
    if (input) input.dispatchEvent(new Event('input'));
  }).catch((e) => toast(e.message, 'error'));
}
const quickOpen = () => showQuickInput('');
const commandPalette = () => showQuickInput('>');
const slug = (t) => t.toLowerCase().replace(/[^a-z0-9]+/g, '.').replace(/^\.|\.$/g, '');
function reg(title, run, keys, opts) { commands.register({ id: slug(title), title, run, keys, ...opts }); }
function registerCommands() {
  const hint = { hint: true };
  reg('Save file', () => saveActive(), 'mod+s');
  reg('Go to file...', quickOpen, 'mod+p', { recent: false });
  reg('Show All Commands', commandPalette, 'mod+shift+p', { recent: false });
  reg('View: Toggle Terminal', toggleTerminal, 'ctrl+`');
  reg('View: Toggle Side Bar', toggleSide, 'mod+b');
  reg('View: Toggle Panel', togglePanel, 'mod+j');
  reg('View: Toggle Agent Chat', toggleChat);
  reg('View: Toggle Zen Mode', toggleZen, 'mod+k z');
  reg('View: Show Explorer', () => selectView('explorer'), 'mod+shift+e');
  reg('View: Show Search', () => { selectView('search'); focusSearch(); }, 'mod+shift+f');
  reg('Search: Find in Files', () => { selectView('search'); focusSearch(); });
  reg('View: Show Source Control', () => selectView('scm'), 'mod+shift+g');
  reg('View: Show Problems', () => showPanel('problems'), 'mod+shift+m');
  reg('Git: Commit', () => { selectView('scm'); focusCommitBox(); scmCommit(); });
  reg('Git: Focus Commit Message', () => { selectView('scm'); setTimeout(focusCommitBox, 50); });
  reg('Git: Stage All Changes', stageAll);
  reg('Git: Unstage All Changes', unstageAll);
  reg('Git: Refresh', () => git.refresh());
  reg('View: Show Run and Factory', () => selectView('factory'));
  reg('View: Show Settings', () => selectView('settings'));
  reg('Help: Welcome', openWelcome);
  reg('Preferences: Open Settings (JSON)', () => { selectView('settings'); setTimeout(() => { const b = $('#settings-json-btn'); if (b && b.textContent.startsWith('Open')) b.click(); }, 400); });
  reg('View: Show Activity', () => selectView('activity'));
  reg('Focus agent chat', focusChat, 'mod+l');
  reg('Stop running task', stopChat);
  reg('Chat: New Chat', newChat);
  reg('Chat: Select Model', () => { showChat(); focusModel(); });
  reg('Factory: Start Run', () => { selectView('factory'); startRun(); });
  reg('Factory: Pause Run', pauseRun);
  reg('Factory: Continue Run', continueRun);
  reg('Factory: Stop Run', stopRun);
  reg('View: Show Output', () => showPanel('output'));
  reg('View: Show Changes', () => showPanel('changes'));
  reg('View: Show Factory Panel', () => showPanel('factory'));
  reg('Notifications: Show Notifications', toggleCenter);
  reg('View: Split Editor Right', () => splitEditor('right'), 'mod+\\', hint);
  reg('View: Split Editor Down', () => splitEditor('down'));
  reg('View: Close Editor', closeActiveTab, 'mod+w', hint);
  reg('View: Open Next Editor', () => cycleTab(1), 'ctrl+tab', hint);
  reg('View: Open Previous Editor', () => cycleTab(-1));
  [1, 2, 3].forEach((n) => reg(`View: Focus ${['First', 'Second', 'Third'][n - 1]} Editor Group`, () => focusGroupNumber(n), `mod+${n}`, hint));
  reg('Go to Line/Column...', gotoLine, 'ctrl+g', hint);
  reg('Find in File', () => findInEditor(false), 'mod+f', hint);
  reg('Replace in File', () => findInEditor(true), 'mod+h', hint);
  reg('Change Language Mode', statusActions.pickLanguage);
  reg('Change End of Line Sequence', statusActions.toggleEol);
  reg('Change Indentation', statusActions.pickSpaces);
  reg('View: Reset Layout', () => { updateLayout({ ...DEFAULTS, view: store.get().view }); setActive(RAIL_OF[store.get().view] || store.get().view); setPressed('chat', true); });
  THEMES.forEach((t) => reg(`Preferences: Color Theme: ${t.label}`, () => applyTheme(t.id)));
  reg('Preferences: Toggle light/dark theme', toggleTheme);
  reg('New file', () => explorerApi.createNode('file'));
  reg('New folder', () => explorerApi.createNode('dir'));
  reg('Reveal active file in Explorer', () => { const t = activeTab(); if (t) { selectView('explorer'); explorerApi.reveal(t.path); } }, null, { when: () => Boolean(activeTab()) });
}
function selectView(name) { updateLayout({ sideVisible: true }); setView(name); }
function refreshModel() {
  api.settings().then((d) => setStatus('model', { text: `model: ${(d.settings && d.settings.model) || 'default'}`, title: 'Chat model (click to choose)' })).catch(() => {});
  refreshModels();
}
let lastEsc = 0;
function onEscape() {
  if (isZen()) { const now = Date.now(); if (now - lastEsc < 700) { toggleZen(); lastEsc = 0; } else lastEsc = now; return; }
  if (document.activeElement && document.activeElement.id === 'chat-input') stopChat();
}
function syncStatus() {
  const s = store.get();
  progress.set('factory', Boolean(s.factory && s.factory.live));
  const agent = s.agent !== 'idle' ? s.agent : (s.factory && s.factory.live ? 'thinking' : 'idle');
  setStatus('agent', { icon: 'pulse', text: agentLabel(agent), title: 'Agent state (click to focus chat)' });
  updateScmBadge();
}
function updateScmBadge() {
  const g = git.getStatus();
  setBadge('scm', g.repo ? g.files.length : pendingTotal(store.get().changes));
}
function onGitStatus(g) {
  setStatus('branch', g.repo ? { icon: 'source-control', text: g.branch || '', title: `Branch: ${g.branch}${g.detached ? ' (detached HEAD)' : ''}. Click to open Source Control` }
    : { icon: 'source-control', text: 'no repository', title: 'The folder is not a git repository' });
  updateScmBadge();
}
function onTheme(theme) {
  editorApi.setTheme(theme.id);
  setTerminalTheme();
  setStatus('theme', { text: theme.label, title: 'Color theme (click to toggle)' });
}
async function boot() {
  applyTheme(currentTheme());
  mountActivityBar($('#rail'), selectActivity);
  mountStatusBar($('#statusbar'), { theme: toggleTheme, problems: () => showPanel('problems'), conn: null, ws: () => selectView('explorer'),
    branch: () => selectView('scm'), pos: statusActions.gotoLine, spaces: statusActions.pickSpaces, eol: statusActions.toggleEol,
    lang: statusActions.pickLanguage, model: () => { showChat(); focusModel(); }, agent: focusChat, bell: toggleCenter, factory: () => selectView('factory') });
  mountToasts((unread, total) => setStatus('bell', { icon: 'bell', text: unread ? String(unread) : '', title: total ? `Notifications (${unread} new)` : 'No notifications' }));
  $('#btn-theme').addEventListener('click', toggleTheme);
  $('#btn-palette').addEventListener('click', commandPalette);
  $('#empty-new').addEventListener('click', () => explorerApi.createNode('file'));
  registerCommands();
  installShortcuts({ onEscape });
  try {
    store.set({ workspace: await api.workspace() });
  } catch (e) { toast(e.message, 'error'); }
  const wsName = store.get().workspace.name || 'Agent IDE';
  $('#ws-name').textContent = wsName;
  document.title = `${wsName} · Agent IDE`;
  setStatus('ws', { icon: 'remote', text: wsName, title: 'Workspace' });
  persist = createPersist(localStorage, wsName);
  commands.setRecent(persist.get('recent', []), (ids) => persist.set('recent', ids));
  explorerApi.setPersist(persist);
  editorApi.setPersist(persist);
  app.reveal = (path) => { selectView('explorer'); explorerApi.reveal(path); };
  initSettings({ persist, editor: editorApi });
  initWelcome(persist, { openPaths, openFile: (p) => openFile(p), close: closeWelcome });
  editorApi.watchModels((e) => { if (e.type === 'open') closeWelcome(); });
  refreshModel();
  workspaceFiles().then((f) => { cachedFiles = f; }).catch(() => {});   // warm the quick open index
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
  mountOutput($('#panel-output'));
  mountFactoryPanel($('#panel-factory'));
  setPermissionShown(showChat);
  onFactoryChange(renderCheckpointBanner);
  mountProblems($('#panel-problems'));
  git.onStatus(onGitStatus);
  git.startPolling();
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
  try { await editorApi.init(currentTheme()); initProblems(editorApi); await restoreTabs().catch(() => {}); applyEditorPrefs(); document.body.dataset.editor = 'ready'; if (wantWelcome(openPaths().length > 0)) openWelcome(); }
  catch (e) { toast(`The code editor failed to load: ${e.message}`, 'error', 10000); document.body.dataset.editor = 'failed'; }
}
boot();
