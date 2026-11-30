// Agent chat: streaming steps, collapsible tool-call cards, diff cards with Accept/Reject, inline permission prompts,
// #file/#folder context chips, model picker and stop. Pure helpers live in lib/chat-logic.js.
import { api } from './api.js';
import { $, clear, h, toast } from './dom.js';
import { openFile } from './editor.js';
import { renderInto } from './markdown.js';
import { decisionError, describe, normalizeMode, statusLabel } from './review.js';
import { app, store } from './store.js';
import { workspaceFiles } from './services/files-index.js';
import { icon } from './services/icons.js';
import { CONTROL_HINT, addChip, chipLabel, clip, completions, historyStep, inputState, isWriteTool, outcomeLabel, pushHistory,
  sendPayload, stepsLabel, stripToken, targetPath, hashToken } from './lib/chat-logic.js';
let log, input, sendBtn, stopBtn, modeSel, modelSel, chipBox, suggest, hint;
let running = false;
let chips = [];
let history = [];
let histIndex = -1;
let draft = '';
let turn = null;                // {group, body, summary, steps}
let suggestItems = [];
let suggestSel = 0;
const toolNodes = new Map();
const diffCards = new Map();    // change id -> card element
export const chatHost = { get log() { return log; }, scroll() { if (log) log.scrollTop = log.scrollHeight; } };
function add(kind, text, extra) {
  const el = h('div', { class: `msg ${kind}${extra ? ' ' + extra : ''}`, text });
  log.append(el);
  chatHost.scroll();
  return el;
}
function setRunning(flag) {
  running = flag;
  if (!sendBtn) return;
  sendBtn.disabled = flag;
  stopBtn.classList.toggle('hidden', !flag);
  input.setAttribute('aria-busy', String(flag));
}
function showHint(text) { hint.textContent = text || ''; hint.classList.toggle('hidden', !text); }
// ---- composer: chips and #autocomplete ----
function renderChips() {
  clear(chipBox);
  chipBox.classList.toggle('hidden', chips.length === 0);
  chips.forEach((c) => chipBox.append(h('span', { class: 'chip', 'data-testid': 'chat-chip', title: c.path },
    h('span', { text: chipLabel(c) }),
    h('button', { class: 'chip-x', type: 'button', 'aria-label': `Remove ${c.path}`, onclick: () => { chips = chips.filter((x) => x !== c); renderChips(); input.focus(); } }, icon('close', 10)))));
}
function closeSuggest() { suggestItems = []; suggest.classList.add('hidden'); clear(suggest); }
function drawSuggest() {
  clear(suggest);
  suggest.classList.toggle('hidden', suggestItems.length === 0);
  suggestItems.forEach((it, i) => suggest.append(h('div', { class: `sg-item${i === suggestSel ? ' sel' : ''}`, role: 'option', 'data-path': it.path,
    onmousedown: (e) => { e.preventDefault(); pick(i); } }, h('span', { class: 'sg-kind', text: it.kind === 'folder' ? 'dir' : 'file' }), h('span', { text: it.path + (it.kind === 'folder' ? '/' : '') }))));
}
async function updateSuggest() {
  const tok = hashToken(input.value, input.selectionStart);
  if (!tok) { closeSuggest(); return; }
  let files = [];
  try { files = await workspaceFiles(); } catch (e) { closeSuggest(); return; }
  const again = hashToken(input.value, input.selectionStart);
  if (!again) { closeSuggest(); return; }
  suggestItems = completions(files, again.query, 8);
  suggestSel = 0;
  drawSuggest();
}
function pick(i) {
  const it = suggestItems[i];
  const tok = hashToken(input.value, input.selectionStart);
  if (!it || !tok) { closeSuggest(); return; }
  const before = chips.length;
  chips = addChip(chips, it);
  if (chips.length === before && chips.length >= 10) toast('At most 10 context items per message.', 'info', 3000);
  const next = stripToken(input.value, tok);
  input.value = next;
  input.setSelectionRange(tok.start, tok.start);
  closeSuggest();
  renderChips();
  input.focus();
}
async function dropPath(path) {
  let files = [];
  try { files = await workspaceFiles(); } catch (e) { /* treat as folder */ }
  chips = addChip(chips, { kind: files.includes(path) ? 'file' : 'folder', path });
  renderChips();
}
// ---- sending ----
function newTurn() {
  const summary = h('summary', { class: 'steps-sum', text: 'Working…' });
  const body = h('div', { class: 'steps-body' });
  const group = h('details', { class: 'steps', open: true, 'data-testid': 'chat-steps' }, summary, body);
  log.append(group);
  turn = { group, body, summary, steps: 0 };
}
async function send() {
  const raw = input.value;
  const state = inputState(raw);
  if (state === 'empty' || running) return;
  if (state === 'control') { showHint(CONTROL_HINT); input.value = ''; return; }
  showHint('');
  const text = raw.trim();
  try {
    await app.ws.send('chat.send', sendPayload(text, chips, modelSel.value, store.get().reviewMode));
    const shown = add('user', text);
    if (chips.length) shown.append(h('div', { class: 'user-chips' }, ...chips.map((c) => h('span', { class: 'chip', text: chipLabel(c) }))));
    history = pushHistory(history, text);
    histIndex = -1;
    input.value = '';
    chips = [];
    renderChips();
    closeSuggest();
    setRunning(true);
  } catch (e) {
    if (e.code === 'busy') toast('Another task is running. Stop it first.', 'error');
    else if (e.code === 'bad_context') toast(`Context rejected: ${e.message}`, 'error');
    else toast(e.message, 'error');
  }
}
export function stopChat() {
  app.ws.send('chat.stop', {}).catch((e) => toast(e.message, 'error'));
}
export async function newChat() {
  try { await app.ws.send('chat.reset', {}); } catch (e) { toast(e.code === 'busy' ? 'Stop the running task before starting a new chat.' : e.message, 'error'); return; }
  toolNodes.clear(); diffCards.clear(); turn = null; chips = [];
  clear(log);
  renderChips();
  welcome();
}
function welcome() {
  add('info', 'Describe a task. The agent reads and edits files in this workspace. Type # to attach a file or folder. Writes and shell commands ask for permission here in the chat.');
}
// ---- tool cards ----
function toolCard(d) {
  const path = targetPath(d.target);
  const head = h('button', { class: 'tool-head', type: 'button', 'aria-expanded': 'false' },
    h('span', { class: 'tool-state' }), h('strong', { text: d.name }), ' ',
    path ? h('a', { class: 'tool-path', href: '#', text: d.target, onclick: (e) => { e.preventDefault(); e.stopPropagation(); openFile(path); } }) : h('span', { class: 'muted', text: d.target || '' }));
  const body = h('div', { class: 'tool-body hidden' }, h('div', { class: 'muted', text: `${d.name} ${d.target || ''}`.trim() }));
  const el = h('div', { class: 'msg tool run', 'data-tool': d.name }, head, body);
  head.addEventListener('click', () => { const open = body.classList.toggle('hidden') === false; head.setAttribute('aria-expanded', String(open)); });
  el._body = body;
  return el;
}
function finishTool(d) {
  const el = toolNodes.get(d.id);
  if (!el) return;
  el.classList.remove('run');
  el.classList.add(d.ok ? 'ok' : 'fail');
  const { text, more } = clip(d.preview || '');
  const pre = h('pre', { class: 'tool-out', text: text || '(no output)' });
  el._body.append(pre);
  if (more) el._body.append(h('button', { class: 'small', type: 'button', text: `Show more (${more} chars)`, onclick: (e) => { pre.textContent = d.preview; e.target.remove(); } }));
  if (!d.ok) el.querySelector('.tool-head').append(h('span', { class: 'tool-err', text: ` ${(d.preview || '').split('\n')[0].slice(0, 120)}` }));
}
// ---- diff cards ----
function hunkRows(rec, decide) {
  return rec.hunks.map((hk) => {
    const state = rec.decisions[String(hk.index)];
    return h('div', { class: 'hunk', 'data-testid': 'chat-hunk' },
      h('div', { class: 'hunk-head' }, h('strong', { text: `Hunk ${hk.index + 1}` }), h('span', { class: 'muted', text: `line ${hk.after_start + 1}` }), h('span', { class: 'spacer' }),
        state ? h('span', { class: 'pill', text: state === 'reject' ? 'rejected' : 'accepted' }) : null,
        h('button', { class: 'small hk-accept', type: 'button', text: 'Accept', onclick: () => decide({ [String(hk.index)]: 'accept' }) }),
        h('button', { class: 'small hk-reject', type: 'button', text: 'Reject', onclick: () => decide({ [String(hk.index)]: 'reject' }) })),
      h('pre', { class: 'del', text: hk.before_lines.map((l) => `- ${l.replace(/\n$/, '')}`).join('\n') }),
      h('pre', { class: 'add', text: hk.after_lines.map((l) => `+ ${l.replace(/\n$/, '')}`).join('\n') }));
  });
}
async function renderDiffCard(id, card) {
  let rec;
  try { rec = await api.change(id); } catch (e) { card.textContent = `Could not load the change: ${e.message}`; return; }
  clear(card);
  card.dataset.status = rec.status;
  const decide = async (decisions) => {
    try { await api.decide(id, decisions); await renderDiffCard(id, card); app.explorer.refresh(); const m = await import('./diff.js'); m.refreshChanges(); }
    catch (e) { toast(decisionError(e), 'error'); }
  };
  const all = (v) => Object.fromEntries(rec.hunks.map((hk) => [String(hk.index), v]));
  card.append(h('div', { class: 'diff-head' }, icon('diff', 14), h('strong', { text: rec.path }), h('span', { class: 'muted', text: describe(rec) }), h('span', { class: 'spacer' }),
    h('button', { class: 'small', type: 'button', text: 'Open diff', title: 'Open in the diff editor', onclick: async () => { const m = await import('./diff.js'); m.openDiff(id); } }),
    rec.diffable && rec.status === 'pending' ? h('button', { class: 'small card-accept', type: 'button', text: 'Accept all', onclick: () => decide(all('accept')) }) : null,
    rec.diffable ? h('button', { class: 'small card-reject', type: 'button', text: 'Reject all', onclick: () => decide(all('reject')) }) : null));
  if (rec.mode === 'auto') card.append(h('div', { class: 'muted', text: `${statusLabel(rec)}. Reject reverts the file.` }));
  if (!rec.diffable) { card.append(h('div', { class: 'muted', text: 'No text diff for this file (binary, large or unreadable).' })); return; }
  if (rec.hunks.length > 6) card.append(h('div', { class: 'muted', text: `${rec.hunks.length} hunks. Open diff for the full view.` }));
  hunkRows({ ...rec, hunks: rec.hunks.slice(0, 6) }, decide).forEach((r) => card.append(r));
}
export function onChangeRecorded(d) {
  if (!log || !String(d.run_id || '').startsWith('chat-')) { const c = diffCards.get(d.id); if (c) renderDiffCard(d.id, c); return; }
  let card = diffCards.get(d.id);
  if (!card) {
    card = h('div', { class: 'msg diffcard', 'data-testid': 'diff-card', 'data-change': String(d.id) });
    diffCards.set(d.id, card);
    log.append(card);
  }
  renderDiffCard(d.id, card).then(chatHost.scroll);
}
// ---- events ----
export function onChatEvent(ev) {
  const d = ev.data || {};
  switch (ev.type) {
    case 'chat_started': setRunning(true); toolNodes.clear(); newTurn(); break;
    case 'agent_message': {
      const el = h('div', { class: 'msg assistant md' });
      renderInto(el, d.text || '');
      log.append(el);
      chatHost.scroll();
      break;
    }
    case 'tool_call': {
      if (!turn) newTurn();
      const el = toolCard(d);
      toolNodes.set(d.id, el);
      turn.steps += 1;
      turn.summary.textContent = `Working… ${stepsLabel(turn.steps)}`;
      turn.body.append(el);
      chatHost.scroll();
      break;
    }
    case 'tool_result': finishTool(d); break;
    case 'warning': add('info', `warning: ${d.message}`); break;
    case 'error': {
      const el = add('error', d.message || 'error');
      el.append(' ', h('button', { class: 'small', text: 'Settings', onclick: () => app.setView('settings') }));
      break;
    }
    case 'done': {
      setRunning(false);
      if (turn) {
        turn.summary.textContent = stepsLabel(d.steps ?? turn.steps);
        turn.group.open = false;
        if (!turn.steps) turn.group.remove();
        turn = null;
      }
      add('info', outcomeLabel(d));
      break;
    }
    case 'context_usage': store.set({ usage: { ...store.get().usage, context_tokens: d.tokens, context_budget: d.budget } }); break;
    default: break;
  }
}
export function restoreChat(snapshot) { setRunning(Boolean(snapshot && snapshot.running)); }
async function loadModels() {
  let list = ['default'];
  try { list = (await api.models()).models; } catch (e) { /* keep default */ }
  const keep = modelSel.value;
  clear(modelSel);
  list.forEach((m) => modelSel.append(h('option', { value: m, text: m })));
  if (list.includes(keep)) modelSel.value = keep;
}
export function refreshModels() { if (modelSel) loadModels(); }
export function mountChat(el) {
  clear(el);
  log = h('div', { id: 'chat-log', role: 'log', 'aria-live': 'polite' });
  input = h('textarea', { id: 'chat-input', rows: 3, placeholder: 'Ask the agent to work in this workspace. # attaches a file or folder. Enter sends, Shift+Enter adds a line.' });
  sendBtn = h('button', { class: 'primary', id: 'chat-send', type: 'button', onclick: send }, icon('send', 12), 'Send');
  stopBtn = h('button', { class: 'danger hidden', id: 'chat-stop', type: 'button', text: 'Stop', title: 'Stop the running task (Esc)', onclick: stopChat });
  chipBox = h('div', { id: 'chat-chips', class: 'chips hidden' });
  suggest = h('div', { id: 'chat-suggest', class: 'suggest hidden', role: 'listbox' });
  hint = h('div', { id: 'chat-hint', class: 'chat-hint hidden', role: 'status' });
  modelSel = h('select', { id: 'chat-model', title: 'Model for this chat', 'aria-label': 'Model' }, h('option', { value: 'default', text: 'default' }));
  modeSel = h('select', { id: 'review-mode', title: 'Supervised: the write happens, then you accept or reject each hunk (reject reverts the file). Auto: writes are applied and listed; you can still reject afterwards.',
    onchange: () => store.set({ reviewMode: normalizeMode(modeSel.value) }) },
    h('option', { value: 'supervised', text: 'Supervised' }), h('option', { value: 'auto', text: 'Auto' }));
  modeSel.value = store.get().reviewMode;
  store.subscribe((st) => { if (modeSel.value !== st.reviewMode) modeSel.value = st.reviewMode; });
  input.addEventListener('input', () => { showHint(''); updateSuggest(); });
  input.addEventListener('click', updateSuggest);
  input.addEventListener('blur', () => setTimeout(closeSuggest, 120));
  input.addEventListener('keydown', (e) => {
    if (e.isComposing) return;
    if (suggestItems.length) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); suggestSel = (suggestSel + (e.key === 'ArrowDown' ? 1 : suggestItems.length - 1)) % suggestItems.length; drawSuggest(); return; }
      if (e.key === 'Enter' || e.key === 'Tab') { e.preventDefault(); pick(suggestSel); return; }
      if (e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); closeSuggest(); return; }
    }
    if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); send(); return; }
    if ((e.key === 'ArrowUp' || e.key === 'ArrowDown') && !e.shiftKey && (input.value === '' || histIndex >= 0) && !e.altKey) {
      if (histIndex < 0) draft = input.value;
      const r = historyStep(history, histIndex, e.key === 'ArrowUp' ? 'up' : 'down', draft);
      e.preventDefault();
      histIndex = r.index;
      input.value = r.value;
    }
  });
  el.addEventListener('dragover', (e) => { if (e.dataTransfer && e.dataTransfer.types.includes('application/x-agentide-path')) { e.preventDefault(); e.dataTransfer.dropEffect = 'copy'; } });
  el.addEventListener('drop', (e) => {
    const p = e.dataTransfer && e.dataTransfer.getData('application/x-agentide-path');
    if (p) { e.preventDefault(); dropPath(p); }
  });
  el.append(h('div', { class: 'chat-head' }, h('span', { text: 'Agent' }), h('span', { class: 'spacer' }),
    h('span', { class: 'muted', text: 'review:' }), modeSel,
    h('button', { class: 'ghost small', id: 'chat-new', type: 'button', title: 'Start a new chat', text: 'New chat', onclick: newChat })),
  log,
  h('div', { id: 'chat-form' }, chipBox, h('div', { class: 'composer' }, input, suggest), hint,
    h('div', { class: 'row' }, modelSel, h('span', { class: 'spacer' }), stopBtn, sendBtn)));
  welcome();
  loadModels();
}
export function focusChat() { const i = $('#chat-input'); if (i) i.focus(); }
export function focusModel() { if (modelSel) { modelSel.focus(); if (modelSel.showPicker) { try { modelSel.showPicker(); } catch (e) { /* needs a user gesture */ } } } }
export { isWriteTool };
