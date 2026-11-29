// Tiny DOM helpers. Text always enters the DOM through textContent / text nodes, never innerHTML.
const SVG_NS = 'http://www.w3.org/2000/svg';

export function h(tag, props, ...children) {
  const el = document.createElement(tag);
  applyProps(el, props);
  append(el, children);
  return el;
}

export function svg(tag, attrs, ...children) {
  const el = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null) continue;
    if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else el.setAttribute(k, String(v));
  }
  append(el, children);
  return el;
}

function applyProps(el, props) {
  for (const [k, v] of Object.entries(props || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'text') el.textContent = v;
    else if (k === 'style') el.style.cssText = v; // CSSOM, so it works without style-src 'unsafe-inline' for attributes
    else if (k === 'dataset') Object.assign(el.dataset, v);
    else if (k.startsWith('on') && typeof v === 'function') el.addEventListener(k.slice(2).toLowerCase(), v);
    else if (k in el && !k.includes('-')) el[k] = v;
    else el.setAttribute(k, v === true ? '' : String(v));
  }
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));
  }
}

export function clear(el) {
  while (el.firstChild) el.removeChild(el.firstChild);
  return el;
}

export function $(sel, root = document) { return root.querySelector(sel); }

// shell/toast.js installs the real implementation (icons, actions, history); this fallback keeps early calls working.
let toastSink = null;
export function setToastSink(fn) { toastSink = fn; }
export function toast(message, kind = 'info', ms, actions) {
  if (toastSink) return toastSink(message, kind, ms, actions);
  const el = h('div', { class: `toast ${kind}`, text: message });
  $('#toasts').append(el);
  setTimeout(() => el.remove(), ms || 5000);
  return el;
}
// ---- dialogs ----
let openCount = 0;

export function showModal(build, { onClose } = {}) {
  const root = $('#modal-root');
  const overlay = h('div', { class: 'overlay' });
  const close = (value) => {
    overlay.remove();
    openCount -= 1;
    if (onClose) onClose(value);
  };
  const dialog = build(close);
  overlay.append(dialog);
  overlay.addEventListener('mousedown', (e) => { if (e.target === overlay && dialog.dataset.sticky !== '1') close(null); });
  root.append(overlay);
  openCount += 1;
  return { close, overlay };
}

export function modalOpen() { return openCount > 0; }

export function askText(title, value = '', placeholder = '') {
  return new Promise((resolve) => {
    showModal((close) => {
      const input = h('input', { type: 'text', value, placeholder, style: 'width:100%' });
      const done = () => close(input.value.trim());
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') done();
        if (e.key === 'Escape') close(null);
      });
      setTimeout(() => { input.focus(); input.select(); }, 0);
      return h('div', { class: 'dialog' }, h('h3', { text: title }), input,
        h('div', { class: 'actions' }, h('button', { class: 'ghost', text: 'Cancel', onclick: () => close(null) }),
          h('button', { class: 'primary', text: 'OK', onclick: done })));
    }, { onClose: resolve });
  });
}

export function confirmBox(title, body, okLabel = 'OK', danger = false) {
  return new Promise((resolve) => {
    showModal((close) => h('div', { class: 'dialog' }, h('h3', { text: title }), h('div', { text: body }),
      h('div', { class: 'actions' }, h('button', { class: 'ghost', text: 'Cancel', onclick: () => close(false) }),
        h('button', { class: danger ? 'danger' : 'primary', text: okLabel, onclick: () => close(true) }))),
    { onClose: (v) => resolve(v === true) });
  });
}

export function fmtTokens(n) {
  if (n === null || n === undefined) return 'n/a';
  return n >= 1000 ? `${(n / 1000).toFixed(1)}k` : String(n);
}
