// Agent chat panel: streams steps, tool calls, results and answers of a single-agent task.
import { $, clear, h, toast } from './dom.js';
import { normalizeMode } from './review.js';
import { app, store } from './store.js';

let log, input, sendBtn, stopBtn, modeSel;
let running = false;
const toolNodes = new Map();

function add(kind, text, extra) {
  const el = h('div', { class: `msg ${kind}${extra ? ' ' + extra : ''}`, text });
  log.append(el);
  log.scrollTop = log.scrollHeight;
  return el;
}

function setRunning(flag) {
  running = flag;
  sendBtn.disabled = flag;
  stopBtn.classList.toggle('hidden', !flag);
}

async function send() {
  const text = input.value.trim();
  if (!text || running) return;
  try {
    await app.ws.send('chat.send', { text, review_mode: store.get().reviewMode });
    add('user', text);
    input.value = '';
    setRunning(true);
  } catch (e) {
    if (e.code === 'busy') toast('Another task is running. Stop it first.', 'error');
    else toast(e.message, 'error');
  }
}

export function stopChat() {
  app.ws.send('chat.stop', {}).catch((e) => toast(e.message, 'error'));
}

// Chat events have run_id "chat-<n>". Factory events are handled by factory.js.
export function onChatEvent(ev) {
  const d = ev.data || {};
  switch (ev.type) {
    case 'chat_started': setRunning(true); toolNodes.clear(); break;
    case 'agent_message': add('assistant', d.text); break;
    case 'tool_call': toolNodes.set(d.id, add('tool', `${d.name} ${d.target || ''}`.trim())); break;
    case 'tool_result': {
      const el = toolNodes.get(d.id);
      if (el) { el.classList.add(d.ok ? 'ok' : 'fail'); if (!d.ok) el.append(h('div', { text: (d.preview || '').split('\n')[0] })); }
      break;
    }
    case 'warning': add('info', `warning: ${d.message}`); break;
    case 'error': {
      const el = add('error', d.message || 'error');
      el.append(' ', h('button', { class: 'small', text: 'Settings', onclick: () => app.setView('settings') }));
      break;
    }
    case 'done': {
      setRunning(false);
      const label = { done: 'Finished', cancelled: 'Stopped', step_limit: 'Stopped: step limit reached', provider_error: 'Stopped: provider error' }[d.outcome] || `Ended: ${d.outcome}`;
      add('info', `${label} (${d.steps} step${d.steps === 1 ? '' : 's'})`);
      break;
    }
    case 'context_usage': store.set({ usage: { ...store.get().usage, context_tokens: d.tokens, context_budget: d.budget } }); break;
    default: break;
  }
}

export function restoreChat(snapshot) {
  setRunning(Boolean(snapshot && snapshot.running));
}

export function mountChat(el) {
  clear(el);
  log = h('div', { id: 'chat-log' });
  input = h('textarea', { id: 'chat-input', placeholder: 'Ask the agent to work in this workspace (Enter to send, Shift+Enter for a new line)' });
  sendBtn = h('button', { class: 'primary', text: 'Send', onclick: send });
  stopBtn = h('button', { class: 'danger hidden', text: 'Stop', onclick: stopChat });
  modeSel = h('select', { id: 'review-mode', title: 'Supervised: changes are applied, then wait in the Changes panel until you accept or reject each hunk. Auto: changes are applied and listed without waiting for you.',
    onchange: () => store.set({ reviewMode: normalizeMode(modeSel.value) }) },
    h('option', { value: 'supervised', text: 'Supervised' }), h('option', { value: 'auto', text: 'Auto' }));
  modeSel.value = store.get().reviewMode;
  store.subscribe((st) => { if (modeSel.value !== st.reviewMode) modeSel.value = st.reviewMode; });
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) { e.preventDefault(); send(); } });
  el.append(h('div', { class: 'chat-head' }, h('span', { text: 'Agent' }), h('span', { class: 'spacer' }),
    h('span', { class: 'muted', text: 'review:' }), modeSel),
  log,
  h('div', { id: 'chat-form' }, input, h('div', { class: 'row' }, sendBtn, stopBtn, h('span', { class: 'spacer' }),
    h('span', { class: 'muted', text: 'Ctrl/Cmd+L focus' }))));
  add('info', 'Describe a task. The agent reads and edits files in this workspace; writes and shell commands ask for permission.');
}

export function focusChat() { const i = $('#chat-input'); if (i) i.focus(); }
