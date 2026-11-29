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
  bell: ['M3.5 11.5v-4a4.5 4.5 0 0 1 9 0v4l1 1.5h-11z', 'M6.5 14.5h3'],
  check: ['M3 8.5l3.5 3.5 6.5-8'],
  close: ['M3.5 3.5l9 9', 'M12.5 3.5l-9 9'],
  plus: ['M8 3v10', 'M3 8h10'],
  'chevron-right': ['M6 3l5 5-5 5'],
  'chevron-down': ['M3 6l5 5 5-5'],
  'layout-panel': ['M2 2.5h12v11H2z', 'M2 9.5h12'],
  'color-mode': ['M8 1.5a6.5 6.5 0 1 0 0 13z'],
  remote: ['M2 8h12', 'M2 8l3-3', 'M2 8l3 3', 'M14 8l-3-3', 'M14 8l-3 3'],
};
export function icon(name, size = 16) {
  const paths = ICONS[name] || [];
  const el = svg('svg', { class: 'icon', viewBox: '0 0 16 16', width: size, height: size, 'aria-hidden': 'true', focusable: 'false' },
    paths.map((d) => svg('path', { d })));
  return el;
}
