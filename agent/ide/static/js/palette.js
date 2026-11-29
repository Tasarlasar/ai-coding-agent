// Quick pick widget shared by quick open, the command palette and the small pick lists (language, indentation...).
// resolve(text) returns { items: [{label, hint?, keys?, value, positions?}], placeholder? } for what was typed.
import { clear, h, showModal } from './dom.js';
import { fuzzyFilter, highlightParts } from './lib/fuzzy.js';
export const MAX_SHOWN = 50;
export function highlighted(text, positions) {
  return highlightParts(text, positions).map((p) => (p.hit ? h('span', { class: 'hl', text: p.text }) : p.text));
}
let closeCurrent = null;   // only one quick input at a time
export function openQuickPick({ placeholder = '', initial = '', resolve, onPick }) {
  if (closeCurrent) closeCurrent(null);
  showModal((close) => {
    let done = false;
    const shut = () => { if (!done) { done = true; close(null); } };
    closeCurrent = shut;
    let shown = [];
    let sel = 0;
    const list = h('div', { class: 'palette-list', role: 'listbox', id: 'qp-list' });
    const input = h('input', { type: 'text', value: initial, placeholder, class: 'qp-input', role: 'combobox', 'aria-expanded': 'true', 'aria-controls': 'qp-list', 'aria-label': placeholder || 'Quick input', autocomplete: 'off', spellcheck: false });
    const pick = (it) => { shut(); onPick(it.value, it); };
    const draw = () => {
      clear(list);
      shown.slice(0, MAX_SHOWN).forEach((it, i) => list.append(h('div', { class: `palette-item${i === sel ? ' sel' : ''}`, role: 'option', id: `qp-${i}`, 'aria-selected': String(i === sel),
        onclick: () => pick(it) },
      h('span', { class: 'pi-label' }, highlighted(it.label, it.positions)), it.hint ? h('span', { class: 'pi-hint', text: it.hint }) : null,
      it.keys ? h('kbd', { class: 'pi-keys', text: it.keys }) : null)));
      if (!shown.length) list.append(h('div', { class: 'palette-empty', text: 'No matching results' }));
      const cur = list.children[sel];
      if (cur && cur.scrollIntoView) cur.scrollIntoView({ block: 'nearest' });
      input.setAttribute('aria-activedescendant', shown.length ? `qp-${sel}` : '');
    };
    const refresh = () => {
      const r = resolve(input.value);
      shown = r.items;
      if (r.placeholder) input.placeholder = r.placeholder;
      sel = Math.min(sel, Math.max(0, Math.min(shown.length, MAX_SHOWN) - 1));
      draw();
    };
    input.addEventListener('input', () => { sel = 0; refresh(); });
    input.addEventListener('keydown', (e) => {
      const last = Math.max(0, Math.min(shown.length, MAX_SHOWN) - 1);
      if (e.key === 'ArrowDown') { sel = sel >= last ? 0 : sel + 1; draw(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { sel = sel <= 0 ? last : sel - 1; draw(); e.preventDefault(); }
      else if (e.key === 'Enter' && shown[sel]) { e.preventDefault(); pick(shown[sel]); }
      else if (e.key === 'Escape') { e.preventDefault(); shut(); }
    });
    refresh();
    queueMicrotask(() => { input.focus(); input.setSelectionRange(input.value.length, input.value.length); });   // focus as soon as the modal is attached, so a quick Escape still closes it
    return h('div', { class: 'dialog quick' }, input, list);
  }, { onClose: () => { closeCurrent = null; } });
}
// Simple pick list over fixed items: [{label, hint?, value}].
export function openPalette(title, items, onPick) {
  openQuickPick({ placeholder: title, onPick, resolve: (text) => ({
    items: fuzzyFilter(text, items, (it) => it.label, MAX_SHOWN).map((r) => ({ ...r.item, positions: r.positions })) }) });
}
