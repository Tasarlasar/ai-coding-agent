// Layout shell: resizable side bar, agent chat side bar and bottom panel. Sizes and visibility persist per workspace.
import { DEFAULTS, STEP, clampChat, clampPanel, clampSide, dragSize, keySize, sanitizeLayout } from '../lib/layout-math.js';
let state = { ...DEFAULTS };
let persist = null;
const app = () => document.getElementById('app');
export const getLayout = () => ({ ...state });
function save() { if (persist) persist.set('layout', state); }
// Applies state to CSS variables and classes. Hidden bars collapse their grid column to 0.
export function applyLayout() {
  const root = app();
  const w = window.innerWidth;
  const h = window.innerHeight;
  state.sideW = clampSide(state.sideW, w);
  state.chatW = clampChat(state.chatW, w);
  state.panelH = clampPanel(state.panelH, h);
  root.style.setProperty('--side-w', `${state.sideVisible ? state.sideW : 0}px`);
  root.style.setProperty('--chat-w', `${state.chatVisible ? state.chatW : 0}px`);
  root.style.setProperty('--panel-h', `${state.panelH}px`);
  root.classList.toggle('side-hidden', !state.sideVisible);
  root.classList.toggle('chat-hidden', !state.chatVisible);
  document.getElementById('bottom').classList.toggle('collapsed', !state.panelVisible);
  setAria('sash-side', state.sideW, 170);
  setAria('sash-chat', state.chatW, 280);
  setAria('sash-panel', state.panelH, 80);
}
function setAria(id, value, min) {
  const el = document.getElementById(id);
  el.setAttribute('aria-valuenow', String(Math.round(value)));
  el.setAttribute('aria-valuemin', String(min));
}
export function updateLayout(patch) { state = { ...state, ...patch }; applyLayout(); save(); }
const SASHES = [
  { id: 'sash-side', key: 'sideW', edge: 'right', axis: 'x', total: () => window.innerWidth },
  { id: 'sash-chat', key: 'chatW', edge: 'left', axis: 'x', total: () => window.innerWidth },
  { id: 'sash-panel', key: 'panelH', edge: 'top', axis: 'y', total: () => window.innerHeight },
];
function wireSash(s) {
  const el = document.getElementById(s.id);
  const clampers = { sideW: clampSide, chatW: clampChat, panelH: clampPanel };
  let start = null;
  el.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    el.setPointerCapture(e.pointerId);
    start = { pos: s.axis === 'x' ? e.clientX : e.clientY, size: state[s.key] };
    el.classList.add('dragging');
    document.body.classList.add('resizing');
    e.preventDefault();
  });
  el.addEventListener('pointermove', (e) => {
    if (!start) return;
    const delta = (s.axis === 'x' ? e.clientX : e.clientY) - start.pos;
    state[s.key] = clampers[s.key](dragSize(start.size, delta, s.edge), s.total());
    applyLayout();
  });
  const end = () => {
    if (!start) return;
    start = null;
    el.classList.remove('dragging');
    document.body.classList.remove('resizing');
    save();
  };
  el.addEventListener('pointerup', end);
  el.addEventListener('pointercancel', end);
  el.addEventListener('keydown', (e) => {
    const next = keySize(state[s.key], e.key, s.edge);
    if (next === null) return;
    e.preventDefault();
    updateLayout({ [s.key]: clampers[s.key](next, s.total()) });
  });
  el.addEventListener('dblclick', () => updateLayout({ [s.key]: DEFAULTS[s.key] }));
}
export function mountLayout(persistence) {
  persist = persistence;
  state = sanitizeLayout(persist.get('layout'));
  SASHES.forEach(wireSash);
  window.addEventListener('resize', applyLayout);
  applyLayout();
}
export { STEP };
