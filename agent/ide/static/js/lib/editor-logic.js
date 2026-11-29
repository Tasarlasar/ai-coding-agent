// Pure helpers for the editor area: breadcrumbs, status bar labels, key routing.
export function breadcrumbs(path) {
  const parts = String(path || '').split('/').filter(Boolean);
  return parts.map((name, i) => ({ name, path: parts.slice(0, i + 1).join('/'), isFile: i === parts.length - 1 }));
}
export function cursorLabel(pos, selectedChars = 0, selections = 1) {
  const base = `Ln ${pos.lineNumber}, Col ${pos.column}`;
  if (selections > 1) return `${base} (${selections} selections)`;
  return selectedChars > 0 ? `${base} (${selectedChars} selected)` : base;
}
export function eolLabel(text) { return /\r\n/.test(text || '') ? 'CRLF' : 'LF'; }
const LANGS = { python: 'Python', javascript: 'JavaScript', typescript: 'TypeScript', json: 'JSON', markdown: 'Markdown', html: 'HTML', css: 'CSS',
  yaml: 'YAML', shell: 'Shell Script', plaintext: 'Plain Text', rust: 'Rust', go: 'Go', java: 'Java', c: 'C', cpp: 'C++', sql: 'SQL', xml: 'XML', toml: 'TOML', ini: 'INI' };
export function languageLabel(id) { return LANGS[id] || (id ? id[0].toUpperCase() + id.slice(1) : 'Plain Text'); }
export const AGENT_STATES = { idle: 'Agent idle', thinking: 'Agent working', waiting: 'Agent waiting for you' };
export function agentLabel(state) { return AGENT_STATES[state] || AGENT_STATES.idle; }
// Map a keydown description to an editor-area action id, or null. Cmd (macOS) and Ctrl both count as the modifier.
export function keyAction({ key, ctrl, meta, shift, alt }) {
  const mod = ctrl || meta;
  const k = String(key).toLowerCase();
  if (ctrl && !meta && !alt && k === 'tab') return shift ? 'prevTab' : 'nextTab';
  if (ctrl && !alt && !meta && (k === 'pagedown' || k === 'pageup')) return k === 'pagedown' ? 'nextTab' : 'prevTab';
  if (mod && !shift && !alt && k === 'w') return 'closeTab';
  if (mod && !shift && !alt && k === '\\') return 'splitRight';
  if (mod && !shift && !alt && ['1', '2', '3', '4', '5', '6'].includes(k)) return `focusGroup${k}`;
  if (ctrl && !shift && !alt && !meta && k === 'g') return 'gotoLine';
  return null;
}
