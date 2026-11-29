// Status bar skeleton: left items (workspace, problems), right items (cursor, language, theme, connection).
import { clear, h } from '../dom.js';
import { icon } from '../services/icons.js';
const LEFT = ['ws', 'problems'];
const RIGHT = ['pos', 'lang', 'theme', 'conn'];
const items = new Map();
export function mountStatusBar(el, handlers = {}) {
  clear(el);
  const mk = (id) => {
    const clickable = handlers[id];
    const node = h(clickable ? 'button' : 'span', { class: `sb-item${id === 'ws' ? ' remote' : ''}`, dataset: { item: id }, onclick: clickable || null });
    items.set(id, node);
    return node;
  };
  el.append(h('div', { class: 'sb-side' }, LEFT.map(mk)), h('div', { class: 'sb-side' }, RIGHT.map(mk)));
  setStatus('ws', { icon: 'remote', text: 'Workspace', title: 'Workspace' });
  setStatus('problems', { icon: 'error', text: '0', title: 'Errors' });
  setStatus('pos', { text: 'Ln 1, Col 1', title: 'Cursor position' });
  setStatus('lang', { text: 'Plain Text', title: 'Language mode' });
  setStatus('theme', { text: 'Dark Modern', title: 'Color theme (click to toggle)' });
  setStatus('conn', { text: 'connecting', title: 'Server connection' });
}
export function setStatus(id, { text, title, icon: name }) {
  const node = items.get(id);
  if (!node) return;
  clear(node);
  if (name) node.append(icon(name, 14));
  node.append(h('span', { text }));
  if (title) node.title = title;
  if (title && node.tagName === 'BUTTON') node.setAttribute('aria-label', `${title}: ${text}`);
}
