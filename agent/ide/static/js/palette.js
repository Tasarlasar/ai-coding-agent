// Quick open and command palette: one filterable list in a modal.
import { clear, h, showModal } from './dom.js';

export function openPalette(title, items, onPick) {
  // items: [{label, hint?, value}]
  showModal((close) => {
    let shown = items;
    let sel = 0;
    const list = h('div', { class: 'palette-list' });
    const input = h('input', { type: 'text', placeholder: title, style: 'width:100%' });
    const draw = () => {
      clear(list);
      shown.slice(0, 80).forEach((it, i) => list.append(h('div', { class: `palette-item${i === sel ? ' sel' : ''}`,
        onclick: () => { close(null); onPick(it.value); } }, it.label, it.hint ? h('span', { class: 'muted', text: `  ${it.hint}` }) : null)));
      if (!shown.length) list.append(h('div', { class: 'muted', text: 'No matches' }));
    };
    input.addEventListener('input', () => {
      const q = input.value.toLowerCase();
      shown = items.filter((it) => it.label.toLowerCase().includes(q));
      sel = 0; draw();
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowDown') { sel = Math.min(sel + 1, Math.max(0, Math.min(shown.length, 80) - 1)); draw(); e.preventDefault(); }
      else if (e.key === 'ArrowUp') { sel = Math.max(sel - 1, 0); draw(); e.preventDefault(); }
      else if (e.key === 'Enter' && shown[sel]) { close(null); onPick(shown[sel].value); }
      else if (e.key === 'Escape') close(null);
    });
    draw();
    queueMicrotask(() => input.focus());   // focus as soon as the modal is attached, so a quick Escape still closes it
    return h('div', { class: 'dialog' }, input, list);
  });
}
