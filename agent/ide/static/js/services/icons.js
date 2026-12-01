// Offline codicon-style icon set: 16x16 stroke paths, drawn with inline SVG so no font or CDN is needed.
import { svg } from '../dom.js';
export const ICONS = {
  files: ['M4 1.5h5l3.5 3.5v9.5h-8.5z', 'M9 1.5v3.5h3.5'],
  search: ['M11 6.5a4.5 4.5 0 1 1-9 0a4.5 4.5 0 0 1 9 0z', 'M10 10l4.5 4.5'],
  'source-control': ['M5.5 3a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0z', 'M5.5 13a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0z', 'M13.5 5.5a1.5 1.5 0 1 1-3 0a1.5 1.5 0 0 1 3 0z', 'M4 4.5v7', 'M12 7c0 3-8 2-8 4.5'],
  factory: ['M2 13.5V7l4 2V7l4 2V4h4v9.5z', 'M5 13.5v-2 M8 13.5v-2 M11 13.5v-2'],
  chat: ['M2 3h12v8H8l-3 3v-3H2z'],
  gear: ['M8 5.5a2.5 2.5 0 1 1 0 5a2.5 2.5 0 0 1 0-5z', 'M8 1v2 M8 13v2 M1 8h2 M13 8h2 M3 3l1.4 1.4 M11.6 11.6L13 13 M13 3l-1.4 1.4 M4.4 11.6L3 13'],
  terminal: ['M2 3h12v10H2z', 'M4.5 6l2.5 2-2.5 2', 'M8.5 10.5h3'],
  warning: ['M8 2l6.5 12h-13z', 'M8 6.5v3.5', 'M8 12v.01'],
  error: ['M8 1.5a6.5 6.5 0 1 1 0 13a6.5 6.5 0 0 1 0-13z', 'M5.5 5.5l5 5', 'M10.5 5.5l-5 5'],
  output: ['M2 2.5h12v11H2z', 'M4.5 5.5h7', 'M4.5 8h7', 'M4.5 10.5h4'],
  diff: ['M5.5 2v6', 'M2.5 5h6', 'M8 11.5h6', 'M2 14h12'],
  pulse: ['M1 8h3l2-5 4 10 2-5h3'],
  info: ['M8 1.5a6.5 6.5 0 1 1 0 13a6.5 6.5 0 0 1 0-13z', 'M8 7v4', 'M8 4.8v.01'],
  bell: ['M3.5 11.5v-4a4.5 4.5 0 0 1 9 0v4l1 1.5h-11z', 'M6.5 14.5h3'],
  check: ['M3 8.5l3.5 3.5 6.5-8'],
  close: ['M3.5 3.5l9 9', 'M12.5 3.5l-9 9'],
  plus: ['M8 3v10', 'M3 8h10'],
  minus: ['M3 8h10'],
  discard: ['M3 6.5h7a3.5 3.5 0 0 1 0 7H6', 'M5.5 3.5l-3 3 3 3'],
  'go-to-file': ['M4 1.5h5l3.5 3.5v9.5h-8.5z', 'M9 1.5v3.5h3.5', 'M6.5 9.5h3', 'M8.5 8l1.5 1.5-1.5 1.5'],
  'chevron-right': ['M6 3l5 5-5 5'],
  'chevron-down': ['M3 6l5 5 5-5'],
  'layout-panel': ['M2 2.5h12v11H2z', 'M2 9.5h12'],
  'color-mode': ['M8 1.5a6.5 6.5 0 1 0 0 13z'],
  'new-file': ['M4 1.5h5l3.5 3.5v9.5h-8.5z', 'M9 1.5v3.5h3.5', 'M8 8v4', 'M6 10h4'],
  'new-folder': ['M1.5 3.5h4l1.5 1.5h7.5v8.5h-13z', 'M8 7.5v4', 'M6 9.5h4'],
  refresh: ['M13 8a5 5 0 1 1-1.6-3.7', 'M13 2.5v3h-3'],
  plug: ['M5 1.5v3.5', 'M11 1.5v3.5', 'M3 5h10v3.5a5 5 0 0 1-10 0z', 'M8 13.5v1.5'],
  book: ['M3 2.5h8.5a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H3z', 'M3 2.5v12', 'M5.5 5.5h4 M5.5 8h4'],
  collapse: ['M2 2.5h12v11H2z', 'M5 8h6'],
  lock: ['M4.5 7.5h7v6h-7z', 'M6 7.5v-2a2 2 0 0 1 4 0v2'],
  'split-right': ['M2 2.5h12v11H2z', 'M8 2.5v11'],
  'split-down': ['M2 2.5h12v11H2z', 'M2 8h12'],
  preview: ['M1.5 8s2.5-4.5 6.5-4.5S14.5 8 14.5 8s-2.5 4.5-6.5 4.5S1.5 8 1.5 8z', 'M8 6.5a1.5 1.5 0 1 1 0 3a1.5 1.5 0 0 1 0-3z'],
  clock: ['M8 1.5a6.5 6.5 0 1 1 0 13a6.5 6.5 0 0 1 0-13z', 'M8 4.5V8l2.5 1.5'],
  sync: ['M13 8a5 5 0 1 1-1.6-3.7', 'M13 2.5v3h-3'],
  play: ['M4.5 2.5l8 5.5-8 5.5z'],
  pause: ['M5 3v10', 'M11 3v10'],
  stop: ['M3.5 3.5h9v9h-9z'],
  send: ['M2 2l12 6-12 6 2-6z', 'M4 8h6'],
  remote: ['M2 8h12', 'M2 8l3-3', 'M2 8l3 3', 'M14 8l-3-3', 'M14 8l-3 3'],
};
export function icon(name, size = 16) {
  const paths = ICONS[name] || [];
  const el = svg('svg', { class: 'icon', viewBox: '0 0 16 16', width: size, height: size, 'aria-hidden': 'true', focusable: 'false' },
    paths.map((d) => svg('path', { d })));
  return el;
}

// ---- explorer file and folder icons (outline glyphs, colored by CSS class fi-<kind>) ----
const FILE = ['M4 1.5h5l3.5 3.5v9.5h-8.5z', 'M9 1.5v3.5h3.5'];
const GLYPHS = {
  file: [],
  code: ['M6.5 8.5l-1.5 1.5 1.5 1.5', 'M9.5 8.5l1.5 1.5-1.5 1.5'],
  json: ['M6.8 8.2q-1 0-1 1v.6q0 .6-.6.6q.6 0 .6.6v.6q0 1 1 1', 'M9.2 8.2q1 0 1 1v.6q0 .6.6.6q-.6 0-.6.6v.6q0 1-1 1'],
  markdown: ['M5 12v-3.5l1.5 2 1.5-2V12', 'M10.5 8.5v3 M9.5 10.5l1 1 1-1'],
  text: ['M5.5 8h5', 'M5.5 10h5', 'M5.5 12h3'],
  image: ['M5.5 12l2-2.5 1.5 1.5 1.5-2 1 3z'],
  config: ['M8 9a1.3 1.3 0 1 1 0 2.6a1.3 1.3 0 0 1 0-2.6z'],
  shell: ['M5.5 8.5l1.8 1.5-1.8 1.5', 'M8.5 12h2'],
  package: ['M5.5 8.5h5v3.5h-5z', 'M5.5 10h5'],
  git: ['M8 8l2 2-2 2-2-2z'],
  lock: ['M5.5 10h5v2.5h-5z', 'M6.5 10V9a1.5 1.5 0 0 1 3 0v1'],
};
const EXT_KIND = {
  py: ['code', 'py'], js: ['code', 'js'], mjs: ['code', 'js'], cjs: ['code', 'js'], jsx: ['code', 'js'], ts: ['code', 'ts'], tsx: ['code', 'ts'],
  html: ['code', 'html'], htm: ['code', 'html'], css: ['code', 'css'], scss: ['code', 'css'], go: ['code', 'go'], rs: ['code', 'rs'],
  java: ['code', 'java'], c: ['code', 'c'], h: ['code', 'c'], cpp: ['code', 'c'], rb: ['code', 'rb'], sql: ['code', 'data'],
  json: ['json', 'json'], md: ['markdown', 'md'], txt: ['text', 'text'], log: ['text', 'text'], csv: ['text', 'data'],
  png: ['image', 'img'], jpg: ['image', 'img'], jpeg: ['image', 'img'], gif: ['image', 'img'], svg: ['image', 'img'], ico: ['image', 'img'], webp: ['image', 'img'],
  yml: ['config', 'cfg'], yaml: ['config', 'cfg'], toml: ['config', 'cfg'], ini: ['config', 'cfg'], cfg: ['config', 'cfg'], env: ['config', 'cfg'],
  sh: ['shell', 'sh'], bash: ['shell', 'sh'], zsh: ['shell', 'sh'], lock: ['lock', 'text'],
};
const NAME_KIND = {
  'package.json': ['package', 'js'], 'package-lock.json': ['lock', 'text'], 'pyproject.toml': ['package', 'py'], 'requirements.txt': ['package', 'py'],
  'readme.md': ['markdown', 'readme'], '.gitignore': ['git', 'git'], '.gitattributes': ['git', 'git'], dockerfile: ['config', 'docker'],
  license: ['text', 'readme'], makefile: ['shell', 'sh'],
};
// Pure: which glyph and color class a file name gets.
export function fileIconSpec(name) {
  const lower = String(name).toLowerCase();
  const byName = NAME_KIND[lower];
  if (byName) return { glyph: byName[0], color: byName[1] };
  const dot = lower.lastIndexOf('.');
  const byExt = dot >= 0 ? EXT_KIND[lower.slice(dot + 1)] : null;
  return byExt ? { glyph: byExt[0], color: byExt[1] } : { glyph: 'file', color: 'text' };
}
const SPECIAL_FOLDERS = { tests: 'tests', test: 'tests', '.github': 'git', '.git': 'git', src: 'src', '.factory': 'cfg', '.agent': 'cfg', docs: 'md' };
export function folderIconSpec(name, open) { return { glyph: open ? 'folder-open' : 'folder', color: SPECIAL_FOLDERS[String(name).toLowerCase()] || 'folder' }; }
const FOLDER = ['M1.5 3.5h4l1.5 1.5h7.5v8.5h-13z'];
const FOLDER_OPEN = ['M1.5 13.5v-10h4l1.5 1.5h6v2', 'M1.5 13.5l2-6h12l-2 6z'];
export function fileIcon(name, size = 16) {
  const { glyph, color } = fileIconSpec(name);
  return svg('svg', { class: `icon fi fi-${color}`, viewBox: '0 0 16 16', width: size, height: size, 'aria-hidden': 'true', focusable: 'false' },
    [...FILE, ...(GLYPHS[glyph] || [])].map((d) => svg('path', { d })));
}
export function folderIcon(name, open, size = 16) {
  const { glyph, color } = folderIconSpec(name, open);
  return svg('svg', { class: `icon fi fi-${color}`, viewBox: '0 0 16 16', width: size, height: size, 'aria-hidden': 'true', focusable: 'false' },
    (glyph === 'folder-open' ? FOLDER_OPEN : FOLDER).map((d) => svg('path', { d })));
}
