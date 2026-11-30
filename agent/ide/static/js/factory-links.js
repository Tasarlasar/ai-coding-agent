// Decorates a rendered factory artifact: REQ/DES/TASK/TEST/DOC ids become links, trace.md gets a status filter.
import { h } from './dom.js';
import { artifactPath, splitIds } from './lib/factory-logic.js';
export function decorateArtifact(el, path, open) {
  const m = /^\.factory\/runs\/([\w.-]+)\/(.+\.md)$/.exec(path);
  if (!m) return;
  const run = m[1];
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT, {
    acceptNode: (n) => (n.parentElement && n.parentElement.closest('a, pre, code') ? NodeFilter.FILTER_REJECT : NodeFilter.FILTER_ACCEPT) });
  const texts = [];
  while (walker.nextNode()) texts.push(walker.currentNode);
  for (const node of texts) {
    const parts = splitIds(node.nodeValue);
    if (parts.length === 1 && parts[0].text !== undefined) continue;
    node.replaceWith(...parts.map((p) => (p.id ? h('a', { class: 'id-link', href: '#', title: `Open ${p.file}`, dataset: { id: p.id },
      onclick: (e) => { e.preventDefault(); const target = artifactPath(run, p.file); if (target) open(target, p.id); } }, p.id) : document.createTextNode(p.text))));
  }
  if (/(^|\/)trace\.md$/.test(m[2])) addTraceFilter(el);
}
function addTraceFilter(el) {
  const table = el.querySelector('table');
  if (!table) return;
  const heads = [...table.querySelectorAll('thead th')].map((t) => t.textContent.trim().toLowerCase());
  const col = heads.findIndex((t) => /status|result|state/.test(t));
  if (col < 0) return;
  const rows = [...table.querySelectorAll('tbody tr')];
  const values = [...new Set(rows.map((r) => (r.children[col] ? r.children[col].textContent.trim() : '')))].filter(Boolean).sort();
  const sel = h('select', { class: 'trace-filter', 'aria-label': 'Filter by status', onchange: () => {
    rows.forEach((r) => { r.hidden = sel.value !== '' && (r.children[col] ? r.children[col].textContent.trim() : '') !== sel.value; });
  } }, h('option', { value: '', text: 'all statuses' }), ...values.map((v) => h('option', { value: v, text: v })));
  table.before(h('div', { class: 'trace-bar' }, 'Filter: ', sel));
}
export function scrollToId(root, id) {
  const hd = [...root.querySelectorAll('h1,h2,h3,h4,h5,h6')].find((x) => x.textContent.trim().startsWith(id));
  if (hd) { hd.scrollIntoView({ block: 'start' }); hd.classList.add('flash'); setTimeout(() => hd.classList.remove('flash'), 1500); }
}
