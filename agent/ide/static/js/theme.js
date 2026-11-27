// Light/dark theme, persisted in localStorage, default from prefers-color-scheme.
const KEY = 'theme';

export function currentTheme() {
  const saved = localStorage.getItem(KEY);
  if (saved === 'light' || saved === 'dark') return saved;
  return window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
}

export function applyTheme(theme, editorApi) {
  document.documentElement.setAttribute('data-theme', theme);
  localStorage.setItem(KEY, theme);
  if (editorApi) editorApi.setTheme(theme);
}

export function toggleTheme(editorApi) {
  applyTheme(document.documentElement.getAttribute('data-theme') === 'dark' ? 'light' : 'dark', editorApi);
}
