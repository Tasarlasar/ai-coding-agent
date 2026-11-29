// Notifications: toasts (bottom right) with severity icon, optional action buttons and a close button, plus a history list.
// Info and success toasts close by themselves, warnings after a longer time, errors stay until dismissed.
import { $, clear, h, setToastSink } from '../dom.js';
import { icon } from '../services/icons.js';
export const MAX_VISIBLE = 5;
export const MAX_HISTORY = 50;
const ICON = { info: 'info', ok: 'check', success: 'check', warning: 'warning', error: 'error' };
const TIMEOUT = { info: 6000, ok: 6000, success: 6000, warning: 10000 };
let history = [];
let unread = 0;
let seq = 0;
let onCount = () => {};
let center = null;
export const notifications = () => [...history];
// Pure: how long a toast of this kind stays (null = until dismissed).
export function toastTimeout(kind, ms) {
  if (kind === 'error') return null;
  return typeof ms === 'number' && ms > 0 ? ms : (TIMEOUT[kind] || 6000);
}
export function notify(message, kind = 'info', ms, actions = []) {
  const root = $('#toasts');
  const entry = { id: ++seq, message: String(message), kind, time: Date.now() };
  history = [entry, ...history].slice(0, MAX_HISTORY);
  unread += 1;
  onCount(unread, history.length);
  if (center) drawCenter();
  const el = h('div', { class: `toast ${kind}`, role: kind === 'error' ? 'alert' : 'status', 'aria-live': kind === 'error' ? 'assertive' : 'polite' },
    icon(ICON[kind] || 'info', 16), h('div', { class: 'toast-body' }, h('span', { class: 'toast-msg', text: entry.message }),
      actions.length ? h('div', { class: 'toast-actions' }, actions.slice(0, 3).map((a) => h('button', { class: 'small', text: a.label, onclick: () => { el.remove(); a.run(); } }))) : null),
    h('button', { class: 'toast-close ghost', 'aria-label': 'Dismiss notification', title: 'Dismiss', onclick: () => el.remove() }, icon('close', 12)));
  while (root.children.length >= MAX_VISIBLE) root.firstChild.remove();
  root.append(el);
  const t = toastTimeout(kind, ms);
  if (t) setTimeout(() => el.remove(), t);
  return el;
}
const ago = (t) => { const s = Math.round((Date.now() - t) / 1000); return s < 60 ? 'just now' : s < 3600 ? `${Math.round(s / 60)} min ago` : `${Math.round(s / 3600)} h ago`; };
function drawCenter() {
  clear(center);
  center.append(h('div', { class: 'nc-head' }, h('strong', { text: 'Notifications' }), h('span', { class: 'grow' }),
    h('button', { class: 'small', text: 'Clear All', onclick: () => { history = []; unread = 0; onCount(0, 0); drawCenter(); } }),
    h('button', { class: 'ghost', 'aria-label': 'Close notifications', onclick: closeCenter }, icon('close', 12))));
  if (!history.length) center.append(h('div', { class: 'nc-empty', text: 'No new notifications' }));
  history.forEach((n) => center.append(h('div', { class: `nc-item ${n.kind}` }, icon(ICON[n.kind] || 'info', 14), h('span', { class: 'nc-msg', text: n.message }), h('span', { class: 'nc-time', text: ago(n.time) }))));
}
export function closeCenter() { if (center) { center.remove(); center = null; } }
export function toggleCenter() {
  if (center) { closeCenter(); return; }
  center = h('div', { class: 'notif-center', role: 'dialog', 'aria-label': 'Notifications' });
  unread = 0;
  onCount(0, history.length);
  drawCenter();
  document.body.append(center);
}
// onCountChange(unread, total) updates the status bar bell.
export function mountToasts(onCountChange) {
  onCount = onCountChange;
  setToastSink(notify);
  onCount(0, 0);
}
