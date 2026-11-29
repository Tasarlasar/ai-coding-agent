// Bottom panel tab strip: Terminal, Problems, Output, Changes, Factory.
import { clear, h } from '../dom.js';
import { icon } from '../services/icons.js';
import { updateLayout, getLayout } from './layout.js';
export const PANELS = [
  { id: 'terminal', label: 'Terminal' },
  { id: 'problems', label: 'Problems' },
  { id: 'output', label: 'Output' },
  { id: 'changes', label: 'Changes' },
  { id: 'factory', label: 'Factory' },
];
const STUBS = {
  problems: ['No problems have been detected in the workspace.', 'Diagnostics from tests and the debug loop will be listed here.'],
  output: ['No output yet.', 'Agent and factory output channels will appear here.'],
};
let onShow = () => {};
export function activePanel() { return getLayout().panelTab; }
export function mountPanelTabs(el, show) {
  onShow = show;
  clear(el);
  PANELS.forEach((p) => el.append(h('button', { class: 'ptab', role: 'tab', 'aria-selected': 'false', tabindex: -1, dataset: { panel: p.id }, onclick: () => showPanel(p.id) },
    p.label, p.id === 'changes' ? h('span', { id: 'changes-count', class: 'pill hidden', text: '0' }) : null)));
  el.append(h('span', { class: 'spacer' }),
    h('button', { id: 'bottom-close', class: 'ghost small', title: 'Hide panel', 'aria-label': 'Hide panel', onclick: () => updateLayout({ panelVisible: false }) }, icon('close', 14)));
  el.addEventListener('keydown', (e) => {
    if (e.key !== 'ArrowLeft' && e.key !== 'ArrowRight') return;
    const tabs = [...el.querySelectorAll('.ptab')];
    const i = tabs.indexOf(document.activeElement);
    if (i < 0) return;
    e.preventDefault();
    const next = tabs[(i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length];
    next.focus();
    showPanel(next.dataset.panel);
  });
  for (const [id, [title, hint]] of Object.entries(STUBS)) {
    clear(document.getElementById(`panel-${id}`)).append(h('div', { class: 'empty' }, h('div', { text: title }), h('div', { class: 'muted', text: hint })));
  }
  const f = document.getElementById('panel-factory');
  clear(f).append(h('div', { class: 'empty' }, h('div', { text: 'Factory log' }), h('div', { class: 'muted', text: 'Pipeline events of the running factory show here. Open Run and Factory to start a run.' })));
}
export function showPanel(name) {
  if (!PANELS.some((p) => p.id === name)) name = 'terminal';
  document.querySelectorAll('.ptab').forEach((b) => {
    const on = b.dataset.panel === name;
    b.classList.toggle('active', on);
    b.setAttribute('aria-selected', String(on));
    b.tabIndex = on ? 0 : -1;
  });
  PANELS.forEach((p) => document.getElementById(`panel-${p.id}`).classList.toggle('hidden', p.id !== name));
  updateLayout({ panelTab: name, panelVisible: true });
  onShow(name);
}
