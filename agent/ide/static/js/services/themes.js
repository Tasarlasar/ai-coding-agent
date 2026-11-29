// Dark Modern / Light Modern. CSS tokens (--vscode-*) are the single source of colors; Monaco and xterm read them.
import { createPersist } from './persist.js';
export const THEMES = [
  { id: 'dark', label: 'Dark Modern', monaco: 'dark-modern', base: 'vs-dark' },
  { id: 'light', label: 'Light Modern', monaco: 'light-modern', base: 'vs' },
];
const GLOBAL_KEY = 'theme';
const MONACO_COLORS = ['editor.background', 'editor.foreground', 'editor.selectionBackground', 'editor.lineHighlightBackground',
  'editorCursor.foreground', 'editorLineNumber.foreground', 'editorLineNumber.activeForeground', 'editorIndentGuide.background',
  'editorWidget.background', 'editorWidget.border', 'editorSuggestWidget.background', 'input.background', 'input.border', 'input.foreground',
  'list.hoverBackground', 'list.activeSelectionBackground', 'list.activeSelectionForeground', 'focusBorder', 'scrollbarSlider.background',
  'editorGroupHeader.tabsBackground', 'tab.activeBackground', 'tab.inactiveBackground', 'sideBar.background', 'panel.background', 'badge.background'];
const ALIASES = { 'editorSuggestWidget.background': 'editorWidget.background' };
const HEX = /^#[0-9a-fA-F]{3,8}$/;
export function themeById(id) { return THEMES.find((t) => t.id === id) || THEMES[0]; }
export function cssVarName(colorId) { return `--vscode-${colorId.replace(/\./g, '-')}`; }
// getVar(name) returns the computed value of a CSS custom property. Non-hex values are skipped.
export function monacoThemeData(id, getVar) {
  const colors = {};
  for (const c of MONACO_COLORS) {
    const v = String(getVar(cssVarName(ALIASES[c] || c)) || '').trim();
    if (HEX.test(v)) colors[c] = v;
  }
  return { base: themeById(id).base, inherit: true, rules: [], colors };
}
export function xtermTheme(getVar) {
  const g = (n) => String(getVar(n) || '').trim() || undefined;
  return { background: g('--vscode-terminal-background'), foreground: g('--vscode-terminal-foreground'),
    cursor: g('--vscode-terminalCursor-foreground'), selectionBackground: g('--vscode-terminal-selectionBackground') };
}
const computedVar = (n) => getComputedStyle(document.documentElement).getPropertyValue(n);
export const readXtermTheme = () => xtermTheme(computedVar);
export function defineMonacoThemes(monaco) {
  for (const t of THEMES) monaco.editor.defineTheme(t.monaco, monacoThemeData(t.id, (n) => themeValue(t.id, n)));
}
// Token values for a theme that is not currently applied: apply it briefly to a detached probe element.
function themeValue(id, name) {
  const root = document.documentElement;
  const prev = root.getAttribute('data-theme');
  if (prev === id) return computedVar(name);
  root.setAttribute('data-theme', id);
  const v = computedVar(name);
  root.setAttribute('data-theme', prev);
  return v;
}
let persist = null;
export function bindWorkspace(name) { persist = createPersist(localStorage, name); }
export function currentTheme() {
  const saved = (persist && persist.get('theme')) || localStorage.getItem(GLOBAL_KEY);
  return saved === 'light' || saved === 'dark' ? saved : 'dark';
}
const listeners = new Set();
export function onThemeChange(fn) { listeners.add(fn); return () => listeners.delete(fn); }
// Applies the theme to the page, persists it (per workspace plus a global copy for the first paint) and tells listeners.
export function applyTheme(id) {
  const theme = themeById(id);
  document.documentElement.setAttribute('data-theme', theme.id);
  localStorage.setItem(GLOBAL_KEY, theme.id);
  if (persist) persist.set('theme', theme.id);
  listeners.forEach((fn) => fn(theme));
}
export function toggleTheme() { applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark'); }
