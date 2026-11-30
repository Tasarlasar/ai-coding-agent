// Pure helpers for the Agent Chat view (no DOM, unit tested with node).
import { fuzzyFilter } from './fuzzy.js';
export const MAX_CONTEXT = 10;
export const RESULT_CLIP = 2000;
export const PERMISSION_TIMEOUT_S = 120;
// eslint-disable-next-line no-control-regex
const CONTROL = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f]/g;
/** 'ok' when the composer holds something to send, 'empty' for nothing, 'control' for control characters only (terminal escapes, Ctrl keys). */
export function inputState(text) {
  const raw = String(text ?? '');
  const cleaned = raw.replace(/\u001b\[[0-9;?]*[A-Za-z]/g, '').replace(CONTROL, '');
  if (cleaned.trim()) return 'ok';
  return raw.replace(/\s/g, '') ? 'control' : 'empty';
}
export const CONTROL_HINT = 'That input only held control characters. Type a task in words.';
/** The `#query` token that ends at the caret, or null. */
export function hashToken(value, caret = value.length) {
  const before = String(value).slice(0, caret);
  const m = /(^|\s)#([^\s#]*)$/.exec(before);
  return m ? { start: before.length - m[2].length - 1, end: caret, query: m[2] } : null;
}
/** Folders implied by a file list ("src/", "src/ui/"), without the trailing slash. */
export function foldersOf(files) {
  const set = new Set();
  for (const f of files) {
    const parts = f.split('/');
    for (let i = 1; i < parts.length; i += 1) set.add(parts.slice(0, i).join('/'));
  }
  return [...set].sort();
}
/** Autocomplete items for `#query`: folders first when the query ends with "/", otherwise ranked fuzzy over both. */
export function completions(files, query, limit = 8) {
  const items = [...foldersOf(files).map((path) => ({ kind: 'folder', path })), ...files.map((path) => ({ kind: 'file', path }))];
  return fuzzyFilter(query, items, (i) => i.path, limit).map((r) => ({ ...r.item, positions: r.positions }));
}
/** Replaces the `#token` in the text (the chip carries it instead). */
export function stripToken(value, tok) {
  const out = value.slice(0, tok.start) + value.slice(tok.end);
  return out.replace(/ {2,}/g, ' ');
}
export function addChip(chips, item) {
  if (chips.some((c) => c.path === item.path && c.kind === item.kind)) return chips;
  if (chips.length >= MAX_CONTEXT) return chips;
  return [...chips, { kind: item.kind, path: item.path }];
}
export const chipLabel = (c) => `#${c.path}${c.kind === 'folder' ? '/' : ''}`;
/** Payload of chat.send. Text outside chips is sent untouched. */
export function sendPayload(text, chips, model, reviewMode) {
  const out = { text, review_mode: reviewMode, context: chips.map((c) => ({ kind: c.kind, path: c.path })) };
  if (model && model !== 'default') out.model = model;
  return out;
}
export function clip(text, max = RESULT_CLIP) {
  const t = String(text ?? '');
  return t.length > max ? { text: t.slice(0, max), more: t.length - max } : { text: t, more: 0 };
}
/** History with Up/Down. Returns {index, value}; index -1 is the draft. */
export function historyStep(history, index, dir, draft) {
  if (!history.length) return { index: -1, value: draft };
  const next = index + (dir === 'up' ? 1 : -1);
  if (next < 0) return { index: -1, value: draft };
  const i = Math.min(next, history.length - 1);
  return { index: i, value: history[history.length - 1 - i] };
}
export function pushHistory(history, text, max = 50) {
  const t = text.trim();
  if (!t || history[history.length - 1] === t) return history;
  return [...history, t].slice(-max);
}
export function secondsLeft(deadline, now) { return Math.max(0, Math.ceil((deadline - now) / 1000)); }
const WRITES = new Set(['write_file', 'edit_file', 'write', 'edit']);
export const isWriteTool = (name) => WRITES.has(name);
/** Path in a tool target like "src/a.py" or "src/a.py (12 lines)". Empty when none. */
export function targetPath(target) {
  const first = String(target || '').trim().split(/\s+/)[0] || '';
  return /^[\w./@+-]+$/.test(first) && (first.includes('.') || first.includes('/')) ? first : '';
}
export function stepsLabel(n) { return `Worked for ${n} step${n === 1 ? '' : 's'}`; }
export function outcomeLabel(d) {
  const label = { done: 'Finished', cancelled: 'Stopped', step_limit: 'Stopped: step limit reached', provider_error: 'Stopped: provider error' }[d.outcome] || `Ended: ${d.outcome}`;
  return `${label} (${d.steps} step${d.steps === 1 ? '' : 's'})`;
}
/** Short label for a resolved permission. */
export function answerLabel(answer) { return { yes: 'Allowed once', always: 'Always allowed this session', no: 'Denied' }[answer] || 'Resolved'; }
