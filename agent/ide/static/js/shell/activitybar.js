// Activity bar: icon buttons with roving focus (arrow keys), active marker and numeric badges.
import { $, clear, h } from '../dom.js';
import { icon } from '../services/icons.js';
export const TOP_ITEMS = [
  { id: 'explorer', icon: 'files', label: 'Explorer' },
  { id: 'search', icon: 'search', label: 'Search' },
  { id: 'scm', icon: 'source-control', label: 'Source Control' },
  { id: 'factory', icon: 'factory', label: 'Run and Factory' },
  { id: 'mcp', icon: 'plug', label: 'MCP Servers' },
  { id: 'skills', icon: 'book', label: 'Skills' },
  { id: 'chat', icon: 'chat', label: 'Agent Chat' },
];
export const BOTTOM_ITEMS = [{ id: 'settings', icon: 'gear', label: 'Settings' }];
let onSelect = () => {};
function button(item) {
  return h('button', { class: 'ab-item', role: 'tab', 'aria-label': item.label, title: item.label, 'aria-selected': 'false', tabindex: -1,
    dataset: { view: item.id }, onclick: () => onSelect(item.id) }, icon(item.icon, 24), h('span', { class: 'ab-badge hidden', 'aria-hidden': 'true' }));
}
export function mountActivityBar(el, select) {
  onSelect = select;
  clear(el);
  el.setAttribute('role', 'tablist');
  el.setAttribute('aria-orientation', 'vertical');
  el.append(h('div', { class: 'ab-group' }, TOP_ITEMS.map(button)), h('div', { class: 'ab-group' }, BOTTOM_ITEMS.map(button)));
  el.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
    const items = [...el.querySelectorAll('.ab-item')];
    const i = items.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    items[(i + (e.key === 'ArrowDown' ? 1 : items.length - 1)) % items.length].focus();
  });
  setActive('explorer');
}
// active: view id highlighted as selected (null clears it, e.g. when the side bar is collapsed).
export function setActive(id) {
  const items = [...document.querySelectorAll('#rail .ab-item')].filter((b) => b.dataset.view !== 'chat');
  items.forEach((b) => {
    const on = b.dataset.view === id;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on || (id === null && b.dataset.view === 'explorer') ? 0 : -1;
  });
}
export function setBadge(id, count) {
  const b = $(`#rail .ab-item[data-view="${id}"] .ab-badge`);
  if (!b) return;
  b.textContent = count > 99 ? '99+' : String(count);
  b.classList.toggle('hidden', !count);
}
// Toggle-style items (Agent Chat) show pressed state instead of being the selected view.
export function setPressed(id, on) {
  const b = $(`#rail .ab-item[data-view="${id}"]`);
  if (!b) return;
  b.classList.toggle('active', on);
  b.setAttribute('aria-selected', String(on));
}
