// Status bar: left items (workspace, branch, problems), right items (cursor, indentation, encoding, EOL, language, model, agent state, theme, connection).
import { clear, h } from '../dom.js';
import { icon } from '../services/icons.js';
const LEFT = ['ws', 'branch', 'problems', 'factory'];
const RIGHT = ['pos', 'spaces', 'enc', 'eol', 'lang', 'model', 'agent', 'theme', 'conn', 'bell'];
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
  setStatus('branch', { icon: 'source-control', text: 'no branch', title: 'Source control is not available yet' });
  setStatus('factory', { hidden: true });
  setStatus('pos', { hidden: true });
  setStatus('spaces', { hidden: true });
  setStatus('enc', { hidden: true });
  setStatus('eol', { hidden: true });
  setStatus('lang', { hidden: true });
  setStatus('model', { text: 'model: default', title: 'Model (click to open settings)' });
  setStatus('agent', { icon: 'pulse', text: 'Agent idle', title: 'Agent state' });
  setStatus('theme', { text: 'Dark Modern', title: 'Color theme (click to toggle)' });
  setStatus('conn', { text: 'connecting', title: 'Server connection' });
  setStatus('bell', { icon: 'bell', text: '', title: 'Notifications' });
}
export function setStatus(id, { text, title, icon: name, hidden = false }) {
  const node = items.get(id);
  if (!node) return;
  node.hidden = hidden;
  if (hidden) return;
  clear(node);
  if (name) node.append(icon(name, 14));
  node.append(h('span', { text }));
  if (title) node.title = title;
  if (title && node.tagName === 'BUTTON') node.setAttribute('aria-label', `${title}: ${text}`);
}
