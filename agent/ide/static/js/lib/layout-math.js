// Pure layout math for the resizable side bars and the bottom panel (no DOM).
export const LIMITS = { sideMin: 170, sideMaxFrac: 0.5, panelMin: 80, panelMaxFrac: 0.8, chatMin: 280, chatMaxFrac: 0.5 };
export const DEFAULTS = { sideW: 260, chatW: 380, panelH: 260, sideVisible: true, chatVisible: true, panelVisible: true, panelTab: 'terminal', view: 'explorer' };
export const STEP = 16;
export function clamp(v, min, max) { return Math.max(min, Math.min(max, v)); }
const num = (v, fallback) => (typeof v === 'number' && Number.isFinite(v) ? v : fallback);
// total is the available width (or height); the minimum wins when the window is tiny.
export function clampSide(w, total) { return clamp(num(w, DEFAULTS.sideW), LIMITS.sideMin, Math.max(LIMITS.sideMin, total * LIMITS.sideMaxFrac)); }
export function clampChat(w, total) { return clamp(num(w, DEFAULTS.chatW), LIMITS.chatMin, Math.max(LIMITS.chatMin, total * LIMITS.chatMaxFrac)); }
export function clampPanel(h, total) { return clamp(num(h, DEFAULTS.panelH), LIMITS.panelMin, Math.max(LIMITS.panelMin, total * LIMITS.panelMaxFrac)); }
// Size after dragging a sash. edge 'right' means the sash sits on the right edge of the element (side bar),
// 'left' on its left edge (chat), 'top' on its top edge (panel). delta is pointer movement in px.
export function dragSize(start, delta, edge) { return edge === 'right' ? start + delta : start - delta; }
// Keyboard: arrow keys move the sash by STEP in the visual direction.
export function keySize(size, key, edge) {
  const dir = { ArrowRight: 1, ArrowDown: 1, ArrowLeft: -1, ArrowUp: -1 }[key];
  if (!dir) return null;
  return edge === 'right' ? size + dir * STEP : size - dir * STEP;
}
// Merge persisted JSON over the defaults, dropping anything of the wrong type.
export function sanitizeLayout(raw) {
  const out = { ...DEFAULTS };
  if (!raw || typeof raw !== 'object') return out;
  for (const k of ['sideW', 'chatW', 'panelH']) out[k] = num(raw[k], out[k]);
  for (const k of ['sideVisible', 'chatVisible', 'panelVisible']) if (typeof raw[k] === 'boolean') out[k] = raw[k];
  for (const k of ['panelTab', 'view']) if (typeof raw[k] === 'string' && /^[a-z]{1,20}$/.test(raw[k])) out[k] = raw[k];
  return out;
}
