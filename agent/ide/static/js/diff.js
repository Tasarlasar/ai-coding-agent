// Changes panel and diff view with per-hunk accept/reject.
import { api } from './api.js';
import { $, clear, h, toast } from './dom.js';
import { app, store } from './store.js';

let disposeDiff = null;

export async function refreshChanges() {
  try {
    const res = await api.changes();
    store.set({ changes: res.changes });
  } catch (e) { toast(e.message, 'error'); return; }
  renderChanges();
}

function pending(rec) { return rec.hunks.filter((hk) => !rec.decisions[String(hk.index)]).length; }

export function renderChanges() {
  const box = clear($('#panel-changes'));
  const changes = store.get().changes;
  const open = changes.reduce((n, c) => n + pending(c), 0);
  const pill = $('#changes-count');
  pill.textContent = String(open);
  pill.classList.toggle('hidden', open === 0);
  if (!changes.length) {
    box.append(h('div', { class: 'empty' }, h('div', { text: 'No agent changes yet.' }),
      h('div', { class: 'muted', text: 'Files the agent writes appear here so you can accept or reject each hunk.' })));
    return;
  }
  for (const rec of changes) {
    box.append(h('div', { class: 'list-item', onclick: () => openDiff(rec.id) },
      h('strong', { text: rec.path }), ' ',
      h('span', { class: 'muted', text: `${rec.role || 'agent'}${rec.task_id ? ' ' + rec.task_id : ''} · ${rec.hunks.length} hunk(s), ${pending(rec)} to review${rec.created ? ' · new file' : ''}` })));
  }
}

export async function openDiff(id) {
  let rec;
  try { rec = await api.change(id); } catch (e) { toast(e.message, 'error'); return; }
  app.setView('diff');
  const view = clear($('#view'));
  if (disposeDiff) { disposeDiff(); disposeDiff = null; }
  view.append(h('div', { class: 'diff-wrap' }, h('h2', { text: `Review: ${rec.path}` })));
  const wrap = view.firstChild;
  if (!rec.diffable) {
    wrap.append(h('div', { class: 'empty', text: 'This change has no text diff (binary, large or unreadable file).' }));
    return;
  }
  const holder = h('div', { class: 'diff-editor' });
  wrap.append(holder);
  disposeDiff = app.editor.diff(holder, rec.before, rec.current ?? '', 'plaintext');
  const list = h('div', {});
  wrap.append(h('div', { style: 'max-height:40%;overflow:auto' }, list));
  const decide = async (index, value) => {
    try { await api.decide(id, { [String(index)]: value }); await refreshChanges(); await openDiff(id); app.explorer.refresh(); }
    catch (e) { toast(e.code === 'conflict' || e.code === 'superseded' ? `${e.message} Reload the diff.` : e.message, 'error'); }
  };
  rec.hunks.forEach((hk) => {
    const state = rec.decisions[String(hk.index)];
    list.append(h('div', { class: 'hunk' },
      h('div', { class: 'hunk-head' }, h('strong', { text: `Hunk ${hk.index + 1}` }), h('span', { class: 'muted', text: `line ${hk.after_start + 1}` }),
        h('span', { class: 'spacer' }), state ? h('span', { class: 'pill', text: state === 'reject' ? 'rejected' : 'accepted' }) : null,
        h('button', { class: 'small', text: 'Accept', onclick: () => decide(hk.index, 'accept') }),
        h('button', { class: 'small', text: 'Reject', onclick: () => decide(hk.index, 'reject') })),
      h('pre', { class: 'del', text: hk.before_lines.map((l) => `- ${l.replace(/\n$/, '')}`).join('\n') }),
      h('pre', { class: 'add', text: hk.after_lines.map((l) => `+ ${l.replace(/\n$/, '')}`).join('\n') })));
  });
}

export function disposeDiffView() { if (disposeDiff) { disposeDiff(); disposeDiff = null; } }
