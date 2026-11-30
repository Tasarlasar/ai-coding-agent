// Inline permission prompts: a card inside the chat stream (not a modal), answered through the PermissionGate bridge.
import { h, toast } from './dom.js';
import { chatHost } from './chat.js';
import { PERMISSION_TIMEOUT_S, answerLabel, secondsLeft } from './lib/chat-logic.js';
import { app } from './store.js';
const cards = new Map();   // request_id -> {el, timer, deadline}
let onShown = () => {};
export function setPermissionShown(fn) { onShown = fn; }
function collapse(req, answer, note) {
  const c = cards.get(req.request_id);
  if (!c) return;
  clearInterval(c.timer);
  c.el.className = `msg perm resolved ${answer === 'no' ? 'denied' : 'allowed'}`;
  c.el.removeAttribute('tabindex');
  c.el.removeAttribute('data-testid');
  c.el.replaceChildren(h('span', { class: 'perm-line', text: `${answerLabel(answer)}${note ? ` (${note})` : ''}: ${String(req.prompt).split('\n')[0].slice(0, 120)}` }));
  cards.delete(req.request_id);
}
function render(req) {
  const left = h('span', { class: 'muted perm-left' });
  const answer = async (value) => {
    if (!cards.has(req.request_id)) return;
    try { await app.ws.send('permission.answer', { request_id: req.request_id, answer: value }); }
    catch (e) { if (e.code !== 'not_found') { toast(e.message, 'error'); return; } }
    collapse(req, value);
  };
  const el = h('div', { class: 'msg perm', tabindex: 0, role: 'group', 'aria-label': 'Permission request', 'data-testid': 'permission-card', 'data-request': req.request_id,
    onkeydown: (e) => {
      if (e.target !== el) return;
      if (e.key === 'Enter') { e.preventDefault(); answer('yes'); }
      else if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); answer('no'); }
    } },
  h('div', { class: 'perm-title' }, h('strong', { text: 'The agent asks for permission' }), h('span', { class: 'spacer' }), left),
  h('pre', { class: 'perm-prompt', text: req.prompt }),
  h('div', { class: 'perm-actions' },
    h('button', { class: 'primary perm-yes', type: 'button', text: 'Allow once', onclick: () => answer('yes') }),
    h('button', { class: 'ghost perm-always', type: 'button', text: 'Always allow', title: 'Allow this kind of action for the rest of the session', onclick: () => answer('always') }),
    h('button', { class: 'danger perm-no', type: 'button', text: 'Deny', onclick: () => answer('no') }),
    h('span', { class: 'muted', text: 'Enter allows, Esc denies' })));
  const deadline = Date.now() + PERMISSION_TIMEOUT_S * 1000;
  const tick = () => { left.textContent = `auto-deny in ${secondsLeft(deadline, Date.now())}s`; };
  tick();
  const timer = setInterval(tick, 1000);
  cards.set(req.request_id, { el, timer, deadline });
  chatHost.log.append(el);
  chatHost.scroll();
  onShown();
  const a = document.activeElement;
  if (!a || a === document.body) el.focus({ preventScroll: true });
}
export function onPermissionRequest(data) {
  if (!chatHost.log || cards.has(data.request_id)) return;
  render(data);
}
export function onPermissionResolved(data) {
  const c = cards.get(data.request_id);
  if (c) collapse({ request_id: data.request_id, prompt: c.el.querySelector('.perm-prompt').textContent }, data.answer, 'answered elsewhere or timed out');
}
export function restorePermissions(list) { (list || []).forEach(onPermissionRequest); }
export function pendingPermissions() { return cards.size; }
