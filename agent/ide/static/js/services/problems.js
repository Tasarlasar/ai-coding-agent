// Problems model. Monaco's language services mark JS/TS/JSON/CSS/HTML; Python is checked by the backend (ast.parse, never executed)
// and shown as markers with owner "ast". Only open files have markers.
import { api } from '../api.js';
import { count, normalize, toMarker } from '../lib/problems-logic.js';
export const DEBOUNCE_MS = 600;
const subs = new Set();
let current = [];
let editor = null;
const timers = new Map();
const seqs = new Map();
export const getProblems = () => current;
export function onProblems(fn) { subs.add(fn); return () => subs.delete(fn); }
function publish() {
  current = normalize(editor.markers());
  const c = count(current);
  subs.forEach((f) => f(current, c));
}
let pending = null;
const schedulePublish = () => { if (!pending) pending = setTimeout(() => { pending = null; publish(); }, 50); };
async function checkPython(path) {
  const text = editor.getText(path);
  if (text === null) return;
  const mine = (seqs.get(path) || 0) + 1;
  seqs.set(path, mine);
  try {
    const res = await api.checkPython(text);
    if (seqs.get(path) !== mine) return;
    editor.setMarkers(path, 'ast', res.problems.map(toMarker));
  } catch (e) { /* the checker is unavailable: leave the old markers */ }
}
function onModel({ type, path, language }) {
  if (language !== 'python') return;
  clearTimeout(timers.get(path));
  if (type === 'close') { timers.delete(path); seqs.delete(path); return; }
  timers.set(path, setTimeout(() => checkPython(path), type === 'open' ? 50 : DEBOUNCE_MS));
}
export function initProblems(editorApi) {
  editor = editorApi;
  editor.watchModels(onModel);
  editor.watchMarkers(schedulePublish);
  publish();
}
