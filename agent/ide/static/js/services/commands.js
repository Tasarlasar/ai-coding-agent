// Command registry: every palette entry and keyboard shortcut is a command {id, title, run, keys?, hint?, when?}.
// `hint: true` marks commands whose key is handled elsewhere (e.g. by the editor); the key is only displayed.
const commands = new Map();
let recent = [];
let onRecent = null;
export const MAX_RECENT = 8;
export function register(cmd) {
  if (!cmd || !cmd.id || !cmd.title || typeof cmd.run !== 'function') throw new Error('a command needs id, title and run');
  commands.set(cmd.id, { keys: null, hint: false, when: null, ...cmd });
  return cmd.id;
}
export function get(id) { return commands.get(id) || null; }
export const enabled = (c) => !c.when || c.when();
// Enabled commands, alphabetical by title.
export function list() { return [...commands.values()].filter(enabled).sort((a, b) => a.title.localeCompare(b.title)); }
export function all() { return [...commands.values()]; }
export function execute(id, ...args) {
  const c = commands.get(id);
  if (!c || !enabled(c)) return false;
  if (c.recent !== false) noteRecent(id);
  const out = c.run(...args);
  if (out && typeof out.catch === 'function') out.catch(() => {});
  return true;
}
// Most recent first, unique, capped. Pure so it can be tested.
export function pushRecent(ids, id, max = MAX_RECENT) { return [id, ...ids.filter((x) => x !== id)].slice(0, max); }
export function noteRecent(id) {
  recent = pushRecent(recent, id);
  if (onRecent) onRecent(recent);
}
export function setRecent(ids, save) {
  recent = Array.isArray(ids) ? ids.filter((x) => typeof x === 'string').slice(0, MAX_RECENT) : [];
  onRecent = save || null;
}
export function recentIds() { return [...recent]; }
// Key-bound commands (not hints) for the keyboard service.
export function bound() { return [...commands.values()].filter((c) => c.keys && !c.hint); }
