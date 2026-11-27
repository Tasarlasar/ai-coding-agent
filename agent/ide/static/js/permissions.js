// Permission dialog: one request at a time, answered through the PermissionGate bridge.
import { h, showModal, toast } from './dom.js';
import { app } from './store.js';

const queue = [];
let current = null;

function next() {
  if (current || !queue.length) return;
  const req = queue[0];
  current = showModal((close) => {
    const answer = async (value) => {
      try { await app.ws.send('permission.answer', { request_id: req.request_id, answer: value }); }
      catch (e) { if (e.code !== 'not_found') toast(e.message, 'error'); }
      close(value);
    };
    const el = h('div', { class: 'dialog', dataset: { sticky: '1' } },
      h('h3', { text: 'The agent asks for permission' }), h('pre', { text: req.prompt }),
      h('div', { class: 'actions' },
        h('button', { class: 'danger', text: 'Deny', onclick: () => answer('no') }),
        h('button', { class: 'ghost', text: 'Always (this session)', onclick: () => answer('always') }),
        h('button', { class: 'primary', text: 'Allow once', onclick: () => answer('yes') })));
    return el;
  }, { onClose: () => { queue.shift(); current = null; next(); } });
}

export function onPermissionRequest(data) {
  if (queue.some((q) => q.request_id === data.request_id)) return;
  queue.push(data);
  next();
}

export function onPermissionResolved(data) {
  const idx = queue.findIndex((q) => q.request_id === data.request_id);
  if (idx === 0 && current) current.close(null);
  else if (idx > 0) queue.splice(idx, 1);
}

export function restorePermissions(list) { (list || []).forEach(onPermissionRequest); }
