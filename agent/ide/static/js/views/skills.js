// Skills view: installed skills with source badge, description, session pin toggle, read-only body viewer.
import { api } from '../api.js';
import { $, clear, h, toast } from '../dom.js';
import { icon } from '../services/icons.js';

let open = false;
let busy = false;
let current = null;   // name of the skill whose body is shown

async function act(fn) {
  if (busy) return null;
  busy = true;
  try { return await fn(); }
  catch (e) { toast(e.message, 'error', 5000); return null; }
  finally { busy = false; }
}

const SRC_BADGE = { builtin: 'ok', global: 'info', workspace: 'warn' };

function row(s, render) {
  return h('div', { class: 'sk-row', dataset: { name: s.name } },
    h('div', { class: 'sk-head' },
      icon('book', 16),
      h('strong', { text: s.name }),
      h('span', { class: `sk-src ${SRC_BADGE[s.source] || 'muted'}`, text: s.source }),
      h('span', { class: 'spacer' }),
      h('button', { class: 'small', text: s.pinned ? 'Unpin' : 'Pin',
        title: s.pinned ? 'Remove the session pin' : 'Pin for every task this session',
        onclick: async () => {
          const res = s.pinned ? await act(() => api.skillUnpin(s.name)) : await act(() => api.skillPin(s.name));
          if (res) render();
        } }),
      h('button', { class: 'small', text: 'View', title: 'Read the skill body', onclick: () => showBody(s.name) })),
    h('div', { class: 'sk-desc', text: `${s.when_to_use} — ${s.description}` }));
}

async function showBody(name) {
  const box = $('#sk-body');
  if (!box) return;
  let d;
  try { d = await api.skillGet(name); } catch (e) { toast(e.message, 'error', 5000); return; }
  current = name;
  clear(box);
  box.append(h('h3', { text: d.name }),
    h('div', { class: 'muted', text: `${d.source} · ${d.when_to_use}` }),
    h('pre', { class: 'sk-body', text: d.body }));
}

async function render() {
  const list = $('#sk-list');
  if (!list) return;
  let skills = [];
  try { skills = (await api.skillList()).skills; }
  catch (e) { toast(e.message, 'error', 4000); return; }
  clear(list);
  if (!skills.length) list.append(h('div', { class: 'muted', text: 'No skills installed.' }));
  else list.append(...skills.map((s) => row(s, render)));
}

export function mountSkills(side, center) {
  open = true;
  clear(side);
  side.append(h('div', { class: 'view-title', text: 'Skills' }),
    h('div', { class: 'muted', style: 'padding:0 10px', text: 'Local instruction packs. Pinned skills are included in every task this session.' }));
  clear(center);
  center.classList.add('view');
  const list = h('div', { id: 'sk-list', style: 'max-width:760px;margin:0 auto;padding:12px 20px' });
  const body = h('div', { id: 'sk-body', class: 'card', style: 'max-width:760px;margin:12px auto;padding:12px 20px;white-space:pre-wrap' });
  center.append(h('div', { style: 'display:flex;align-items:center;gap:10px;padding:12px 20px;max-width:760px;margin:0 auto' },
    h('h2', { text: 'Skills' }), h('span', { class: 'spacer' }),
    h('button', { class: 'small', text: 'Refresh', onclick: render })), list, body);
  render();
}

export function unmountSkills() { open = false; }
export function isSkillsOpen() { return open; }
