// Changes panel and diff view with per-hunk accept/reject.
import { api } from './api.js';
import { $, clear, h, toast } from './dom.js';
import { commitNote, decisionError, describe, groupChanges, pendingTotal, statusLabel, undecided } from './review.js';
import { app, store } from './store.js';

let disposeDiff = null;

export async function refreshChanges() {
  try {
    const res = await api.changes();
    store.set({ changes: res.changes });
  } catch (e) { toast(e.message, 'error'); return; }
  renderChanges();
}

function item(rec) {
  return h('div', { class: 'list-item', 'data-testid': 'change-item', 'data-status': rec.status, onclick: () => openDiff(rec.id) },
    h('strong', { text: rec.path }), ' ', h('span', { class: 'muted', text: describe(rec) }));
}

export function renderChanges() {
  const box = clear($('#panel-changes'));
  const changes = store.get().changes;
  const open = pendingTotal(changes);
  const pill = $('#changes-count');
  pill.textContent = String(open);
  pill.classList.toggle('hidden', open === 0);
  if (!changes.length) {
    box.append(h('div', { class: 'empty' }, h('div', { text: 'No agent changes yet.' }),
      h('div', { class: 'muted', text: 'Files the agent writes appear here. In Supervised mode you accept or reject each hunk; in Auto mode they are applied and listed.' })));
    return;
  }
  const { toReview, rest } = groupChanges(changes);
  if (toReview.length) {
    box.append(h('div', { class: 'row changes-head' }, h('strong', { text: `To review (${toReview.length} file${toReview.length === 1 ? '' : 's'}, ${open} hunk${open === 1 ? '' : 's'})` }),
      h('span', { class: 'spacer' }),
      h('button', { class: 'small', id: 'accept-all', text: 'Accept all', onclick: acceptAll })));
    toReview.forEach((rec) => box.append(item(rec)));
  }
  if (rest.length) {
    box.append(h('div', { class: 'row changes-head' }, h('strong', { class: 'muted', text: toReview.length ? 'Reviewed or applied' : 'Applied' })));
    rest.forEach((rec) => box.append(item(rec)));
  }
}

async function acceptAll() {
  try { await api.acceptAll(); await refreshChanges(); toast('All pending hunks accepted', 'ok', 2000); }
  catch (e) { toast(decisionError(e), 'error'); }
}

export async function openDiff(id) {
  let rec;
  try { rec = await api.change(id); } catch (e) { toast(e.message, 'error'); return; }
  app.setView('diff');
  const view = clear($('#view'));
  if (disposeDiff) { disposeDiff(); disposeDiff = null; }
  view.append(h('div', { class: 'diff-wrap' }, h('h2', { text: `Review: ${rec.path}` })));
  const wrap = view.firstChild;
  wrap.append(h('div', { class: 'muted', 'data-testid': 'diff-meta', text: `${describe(rec)}${rec.run_id && !rec.run_id.startsWith('chat-') ? ` · run ${rec.run_id}` : ''}` }));
  const note = commitNote(rec);
  if (note) wrap.append(h('div', { class: 'card amber', 'data-testid': 'commit-note', text: note }));
  if (!rec.diffable) {
    wrap.append(h('div', { class: 'empty', text: 'This change has no text diff (binary, large or unreadable file).' }));
    return;
  }
  const holder = h('div', { class: 'diff-editor' });
  wrap.append(holder);
  disposeDiff = app.editor.diff(holder, rec.before, rec.current ?? '', 'plaintext');
  const list = h('div', {});
  wrap.append(h('div', { class: 'diff-hunks' }, list));
  const decide = async (decisions) => {
    try { await api.decide(id, decisions); await refreshChanges(); await openDiff(id); app.explorer.refresh(); }
    catch (e) { toast(decisionError(e), 'error'); }
  };
  const all = (value) => Object.fromEntries(rec.hunks.map((hk) => [String(hk.index), value]));
  list.append(h('div', { class: 'row' }, h('strong', { text: statusLabel(rec) }), h('span', { class: 'spacer' }),
    h('button', { class: 'small', id: 'accept-hunks', text: 'Accept all hunks', onclick: () => decide(all('accept')) }),
    h('button', { class: 'small', id: 'reject-hunks', text: 'Reject all hunks', onclick: () => decide(all('reject')) })));
  rec.hunks.forEach((hk) => {
    const state = rec.decisions[String(hk.index)];
    list.append(h('div', { class: 'hunk' },
      h('div', { class: 'hunk-head' }, h('strong', { text: `Hunk ${hk.index + 1}` }), h('span', { class: 'muted', text: `line ${hk.after_start + 1}` }),
        h('span', { class: 'spacer' }), state ? h('span', { class: 'pill', text: state === 'reject' ? 'rejected' : 'accepted' }) : null,
        h('button', { class: 'small', text: 'Accept', onclick: () => decide({ [String(hk.index)]: 'accept' }) }),
        h('button', { class: 'small', text: 'Reject', onclick: () => decide({ [String(hk.index)]: 'reject' }) })),
      h('pre', { class: 'del', text: hk.before_lines.map((l) => `- ${l.replace(/\n$/, '')}`).join('\n') }),
      h('pre', { class: 'add', text: hk.after_lines.map((l) => `+ ${l.replace(/\n$/, '')}`).join('\n') })));
  });
}

export function disposeDiffView() { if (disposeDiff) { disposeDiff(); disposeDiff = null; } }
export { undecided };
