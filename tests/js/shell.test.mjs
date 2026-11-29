import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const m = await load('lib/layout-math.js');
const { createPersist, workspaceKey } = await load('services/persist.js');
const themes = await load('services/themes.js');
const { ICONS } = await load('services/icons.js');
test('side bar, chat and panel sizes are clamped to min and max fractions', () => {
  assert.equal(m.clampSide(50, 1200), 170);
  assert.equal(m.clampSide(900, 1200), 600);
  assert.equal(m.clampSide(300, 1200), 300);
  assert.equal(m.clampSide(900, 200), 170, 'minimum wins on a tiny window');
  assert.equal(m.clampPanel(10, 800), 80);
  assert.equal(m.clampPanel(790, 800), 640);
  assert.equal(m.clampChat(100, 1000), 280);
  assert.equal(m.clampSide(NaN, 1200), m.DEFAULTS.sideW);
});
test('drag direction depends on which edge the sash is on', () => {
  assert.equal(m.dragSize(260, 40, 'right'), 300);
  assert.equal(m.dragSize(380, 40, 'left'), 340);
  assert.equal(m.dragSize(260, -30, 'top'), 290);
});
test('arrow keys move a sash by one step in the visual direction', () => {
  assert.equal(m.keySize(260, 'ArrowRight', 'right'), 260 + m.STEP);
  assert.equal(m.keySize(380, 'ArrowRight', 'left'), 380 - m.STEP);
  assert.equal(m.keySize(260, 'ArrowUp', 'top'), 260 + m.STEP);
  assert.equal(m.keySize(260, 'a', 'right'), null);
});
test('sanitizeLayout keeps valid values and drops the rest', () => {
  assert.deepEqual(m.sanitizeLayout(null), m.DEFAULTS);
  const out = m.sanitizeLayout({ sideW: 300, chatW: 'x', panelVisible: false, sideVisible: 'no', view: 'search', panelTab: '../bad' });
  assert.equal(out.sideW, 300);
  assert.equal(out.chatW, m.DEFAULTS.chatW);
  assert.equal(out.panelVisible, false);
  assert.equal(out.sideVisible, true);
  assert.equal(out.view, 'search');
  assert.equal(out.panelTab, 'terminal');
});
test('persistence is keyed per workspace and survives broken storage', () => {
  const mem = new Map();
  const storage = { getItem: (k) => (mem.has(k) ? mem.get(k) : null), setItem: (k, v) => mem.set(k, v), removeItem: (k) => mem.delete(k) };
  const a = createPersist(storage, 'proj a');
  const b = createPersist(storage, 'proj-b');
  a.set('layout', { sideW: 301 });
  assert.deepEqual(a.get('layout'), { sideW: 301 });
  assert.equal(b.get('layout'), null);
  mem.set('agentide:proj_a:bad', '{not json');
  assert.equal(a.get('bad', 7), 7);
  const broken = createPersist({ getItem() { throw new Error('x'); }, setItem() { throw new Error('x'); } }, 'w');
  assert.equal(broken.get('k', 1), 1);
  assert.equal(broken.set('k', 1), false);
  assert.equal(workspaceKey(''), 'default');
});
test('monaco theme data is built from CSS tokens and skips non-hex values', () => {
  const vars = { '--vscode-editor-background': ' #1f1f1f ', '--vscode-editor-foreground': 'red', '--vscode-editorWidget-background': '#202020' };
  const t = themes.monacoThemeData('dark', (n) => vars[n]);
  assert.equal(t.base, 'vs-dark');
  assert.equal(t.colors['editor.background'], '#1f1f1f');
  assert.equal(t.colors['editor.foreground'], undefined);
  assert.equal(t.colors['editorSuggestWidget.background'], '#202020');
  assert.equal(themes.monacoThemeData('light', () => '').base, 'vs');
  assert.equal(themes.cssVarName('editorIndentGuide.background'), '--vscode-editorIndentGuide-background');
  assert.equal(themes.themeById('nope').id, 'dark');
  assert.equal(themes.xtermTheme((n) => (n === '--vscode-terminal-background' ? ' #181818' : '')).background, '#181818');
});
test('every icon the shell uses exists', () => {
  for (const n of ['files', 'search', 'source-control', 'factory', 'chat', 'gear', 'terminal', 'close', 'remote', 'check', 'warning', 'error']) {
    assert.ok(Array.isArray(ICONS[n]) && ICONS[n].length > 0, n);
  }
});
