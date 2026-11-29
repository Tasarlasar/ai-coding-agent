// One context menu component: items, separators, shortcut hints, keyboard navigation, closes on Esc/blur.
import { h } from '../dom.js';

let current = null;

export function closeMenu() {
  if (!current) return;
  const { el, restore, off } = current;
  current = null;
  off();
  el.remove();
  if (restore && restore.isConnected) restore.focus({ preventScroll: true });
}

// items: {label, shortcut?, onClick, disabled?} or {separator: true}
export function showMenu(x, y, items) {
  closeMenu();
  const restore = document.activeElement;
  const buttons = [];
  const el = h('div', { class: 'ctx-menu', role: 'menu', tabIndex: -1 });
  for (const it of items) {
    if (it.separator) { el.append(h('div', { class: 'ctx-sep', role: 'separator' })); continue; }
    const b = h('button', { class: 'ctx-item', role: 'menuitem', disabled: !!it.disabled, type: 'button',
      onclick: () => { closeMenu(); it.onClick && it.onClick(); } },
    h('span', { class: 'ctx-label', text: it.label }), it.shortcut ? h('span', { class: 'ctx-key', text: it.shortcut }) : null);
    buttons.push(b);
    el.append(b);
  }
  document.body.append(el);
  const r = el.getBoundingClientRect();
  el.style.left = `${Math.max(0, Math.min(x, window.innerWidth - r.width - 4))}px`;
  el.style.top = `${Math.max(0, Math.min(y, window.innerHeight - r.height - 4))}px`;
  const enabled = () => buttons.filter((b) => !b.disabled);
  const move = (d) => {
    const list = enabled();
    if (!list.length) return;
    const i = list.indexOf(document.activeElement);
    list[(i + d + list.length) % list.length].focus();
  };
  const onKey = (e) => {
    if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeMenu(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); move(1); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
    else if (e.key === 'Home') { e.preventDefault(); enabled()[0]?.focus(); }
    else if (e.key === 'End') { e.preventDefault(); enabled().at(-1)?.focus(); }
    else if (e.key === 'Tab') { e.preventDefault(); closeMenu(); }
  };
  const onDown = (e) => { if (!el.contains(e.target)) closeMenu(); };
  const onBlur = () => closeMenu();
  el.addEventListener('keydown', onKey, true);
  window.addEventListener('mousedown', onDown, true);
  window.addEventListener('blur', onBlur);
  window.addEventListener('resize', onBlur);
  const off = () => {
    window.removeEventListener('mousedown', onDown, true);
    window.removeEventListener('blur', onBlur);
    window.removeEventListener('resize', onBlur);
  };
  current = { el, restore, off };
  (enabled()[0] || el).focus();
  return el;
}
