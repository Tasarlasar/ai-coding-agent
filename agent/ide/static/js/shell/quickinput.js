// Quick open (files, "name:42" and ":42" for a line) and the command palette (">" prefix).
import { fuzzyFilter } from '../lib/fuzzy.js';
import { formatKeys, parseQuickInput } from '../lib/keys.js';
import { MAX_SHOWN, openQuickPick } from '../palette.js';
import * as commands from '../services/commands.js';
const isMac = () => /mac/i.test((navigator.userAgentData && navigator.userAgentData.platform) || navigator.platform || '');
// deps: { files: () => string[], openPaths: () => string[], openFile(path, line, col), gotoLine(line, col) }
export function openQuickInput(initial, deps) {
  const mac = isMac();
  const place = (mode) => (mode === 'commands' ? 'Type a command to run' : mode === 'line' ? 'Type a line number to go to' : 'Search files by name (append :line to jump, type > for commands)');
  const resolve = (text) => {
    const p = parseQuickInput(text);
    if (p.mode === 'commands') return { placeholder: place('commands'), items: commandItems(p.query, mac) };
    if (p.mode === 'line') {
      const label = p.line ? `Go to line ${p.line}${p.col ? `, column ${p.col}` : ''}` : 'Type a line number';
      return { placeholder: place('line'), items: p.line ? [{ label, value: { kind: 'line', line: p.line, col: p.col } }] : [] };
    }
    return { placeholder: place('files'), items: fileItems(p, deps) };
  };
  openQuickPick({ initial, resolve, placeholder: place(parseQuickInput(initial).mode), onPick: (value) => {
    if (value.kind === 'command') commands.execute(value.id);
    else if (value.kind === 'line') deps.gotoLine(value.line, value.col);
    else deps.openFile(value.path, value.line, value.col);
  } });
}
function commandItems(query, mac) {
  const recent = commands.recentIds();
  const all = commands.list();
  const ordered = query ? all : [...recent.map((id) => all.find((c) => c.id === id)).filter(Boolean), ...all.filter((c) => !recent.includes(c.id))];
  return fuzzyFilter(query, ordered, (c) => c.title, MAX_SHOWN).map((r) => ({
    label: r.item.title, positions: r.positions, keys: r.item.keys ? formatKeys(r.item.keys, mac) : null,
    hint: !query && recent.includes(r.item.id) ? 'recently used' : null, value: { kind: 'command', id: r.item.id } }));
}
function fileItems(p, deps) {
  const files = deps.files();
  const open = deps.openPaths();
  const pool = p.query ? files : [...open, ...files.filter((f) => !open.includes(f))];
  return fuzzyFilter(p.query, pool, (f) => f, MAX_SHOWN).map((r) => ({
    label: r.item, positions: r.positions, hint: !p.query && open.includes(r.item) ? 'opened' : null,
    value: { kind: 'file', path: r.item, line: p.line, col: p.col } }));
}
