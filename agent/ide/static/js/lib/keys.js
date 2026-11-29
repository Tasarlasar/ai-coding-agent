// Key specs such as "mod+shift+p" or "mod+k z" (a chord: two steps separated by a space). Pure, no DOM.
// `mod` matches Ctrl or Cmd so shortcuts work on every platform; `ctrl` means the Control key only.
export function parseKeys(spec) {
  return String(spec || '').trim().toLowerCase().split(/\s+/).filter(Boolean).map((step) => {
    const parts = step.split('+');
    const key = parts.pop() || '+';
    const mods = new Set(parts);
    return { key, mod: mods.has('mod'), ctrl: mods.has('ctrl'), shift: mods.has('shift'), alt: mods.has('alt') };
  });
}
// e: { key, code, ctrlKey, metaKey, shiftKey, altKey }
export function stepMatches(e, step) {
  const key = String(e.key || '').toLowerCase();
  const keyOk = key === step.key || (step.key === '`' && e.code === 'Backquote') || (step.key === '\\' && e.code === 'Backslash');
  if (!keyOk) return false;
  if (!!e.altKey !== step.alt) return false;
  const shiftFree = step.key.length > 1 || /[^a-z0-9]/.test(step.key);   // symbols and named keys are reported shifted on some layouts
  if (!shiftFree && !!e.shiftKey !== step.shift) return false;
  if (shiftFree && step.shift && !e.shiftKey) return false;
  if (step.mod) return !!(e.ctrlKey || e.metaKey);
  if (step.ctrl) return !!e.ctrlKey && !e.metaKey;
  return !e.ctrlKey && !e.metaKey;
}
const NAMES = { escape: 'Esc', arrowup: 'Up', arrowdown: 'Down', arrowleft: 'Left', arrowright: 'Right', tab: 'Tab', enter: 'Enter' };
export function formatKeys(spec, mac = false) {
  return parseKeys(spec).map((s) => {
    const k = NAMES[s.key] || (s.key.length === 1 ? s.key.toUpperCase() : s.key[0].toUpperCase() + s.key.slice(1));
    if (mac) return `${s.ctrl ? '⌃' : ''}${s.alt ? '⌥' : ''}${s.shift ? '⇧' : ''}${s.mod ? '⌘' : ''}${k}`;
    return [s.mod || s.ctrl ? 'Ctrl' : '', s.alt ? 'Alt' : '', s.shift ? 'Shift' : '', k].filter(Boolean).join('+');
  }).join(' ');
}
// Splits what the user typed into the quick input into a mode and its arguments.
//   ">cmd" commands, ":42" or ":42:7" go to line in the active editor, "name:42" opens name at line 42.
export function parseQuickInput(text) {
  const raw = String(text || '');
  if (raw.startsWith('>')) return { mode: 'commands', query: raw.slice(1).trim() };
  const lineOnly = /^:(\d*)(?::(\d+))?$/.exec(raw);
  if (lineOnly) return { mode: 'line', line: lineOnly[1] ? Number(lineOnly[1]) : null, col: lineOnly[2] ? Number(lineOnly[2]) : null };
  const suffix = /^(.*?)[:#](\d+)(?::(\d+))?$/.exec(raw);
  if (suffix && suffix[1]) return { mode: 'files', query: suffix[1].trim(), line: Number(suffix[2]), col: suffix[3] ? Number(suffix[3]) : null };
  return { mode: 'files', query: raw.trim(), line: null, col: null };
}
