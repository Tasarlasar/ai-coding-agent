// Pure settings schema and helpers (no DOM). The Settings editor renders this list.
// kind: 'ui' = browser preference (localStorage), 'server' = agent config file.
export const GROUPS = ['Editor', 'Workbench', 'Agent', 'Security'];
export const PERMISSION_CATEGORIES = ['read', 'write', 'edit', 'shell'];
const MODES = ['allow', 'ask', 'deny'];
const BOTH = ['global', 'workspace'];
const GLOBAL = ['global'];

function s(key, group, type, def, scopes, kind, label, description, extra = {}) {
  return { key, group, type, default: def, scopes, kind, label, description, ...extra };
}

const SEC = (id, label) => s(`security.${id}`, 'Security', 'readonly', '', [], 'security', label, `Read-only. ${label}.`);
export function buildSchema(categories = PERMISSION_CATEGORIES) {
  const out = [
    s('editor.fontSize', 'Editor', 'number', 13, BOTH, 'ui', 'Font Size', 'Controls the font size in pixels.', { min: 8, max: 40 }),
    s('editor.minimap.enabled', 'Editor', 'boolean', true, BOTH, 'ui', 'Minimap', 'Controls whether the minimap is shown.'),
    s('editor.wordWrap', 'Editor', 'enum', 'off', BOTH, 'ui', 'Word Wrap', 'Controls how lines should wrap.', { enum: ['off', 'on'] }),
    s('workbench.colorTheme', 'Workbench', 'enum', 'dark', BOTH, 'ui', 'Color Theme', 'Specifies the color theme used in the workbench.', { enum: ['dark', 'light'], labels: { dark: 'Dark Modern', light: 'Light Modern' } }),
    s('model', 'Agent', 'string', '', GLOBAL, 'server', 'Default Model', 'Optional chat model in the picker. Local goals always use Qwen3 4B Instruct.', { placeholder: 'e.g. gpt-4o or openai/my-model' }),
    s('api_base', 'Agent', 'string', '', GLOBAL, 'server', 'API Base URL', 'OpenAI-compatible endpoint. Global only.', { placeholder: 'localhost:8000/v1' }),
    s('api_key', 'Agent', 'secret', '', GLOBAL, 'secret', 'API Key', 'Write-only. The stored value is never sent to the browser.'),
    s('max_steps', 'Agent', 'number', 25, BOTH, 'server', 'Max Steps', 'Maximum agent steps per task.', { min: 1, max: 200 }),
    s('shell_timeout_s', 'Agent', 'number', 60, BOTH, 'server', 'Shell Timeout', 'Seconds before a shell command is stopped.', { min: 1, max: 600 }),
    s('output_limit_chars', 'Agent', 'number', 8000, BOTH, 'server', 'Output Limit', 'Local goals cap each output stream at 1600 characters.', { min: 500, max: 100000 }),
    s('context_budget_tokens', 'Agent', 'number', 60000, BOTH, 'server', 'Context Budget', 'Local goals cap this setting at 4096 tokens.', { min: 2000, max: 2000000 }),
  ];
  for (const c of categories) {
    out.push(s(`permissions.${c}`, 'Agent', 'enum', c === 'read' ? 'allow' : 'ask', BOTH, 'server', `Permission: ${c}`, `What happens when the agent wants to use the ${c} tools. ask opens a dialog, deny blocks the tool.`, { enum: MODES }));
  }
  for (const [id, label] of SECURITY_ROWS) out.push(SEC(id, label));
  return out;
}

export const SECURITY_ROWS = [['bind', 'Network binding'], ['auth', 'Authentication'], ['protected_dirs', 'Protected folders (read-only for agents and editor)'],
  ['key_storage', 'API key storage'], ['workspace_loosening', 'Workspace files that loosen permissions']];

/** Case-insensitive match on key, label, description and group; every word must match. Returns the entries to show. */
export function filterSettings(schema, query) {
  const words = String(query || '').toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return schema;
  return schema.filter((e) => {
    const hay = `${e.key} ${e.label} ${e.description} ${e.group}`.toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

/** Group entries in GROUPS order, dropping empty groups. */
export function groupSettings(entries) {
  return GROUPS.map((g) => ({ group: g, items: entries.filter((e) => e.group === g) })).filter((x) => x.items.length);
}

/** Split text into [{text, hit}] runs for highlighting query words. */
export function highlightRuns(text, query) {
  const words = String(query || '').toLowerCase().split(/\s+/).filter(Boolean);
  const src = String(text);
  if (!words.length) return [{ text: src, hit: false }];
  const low = src.toLowerCase();
  const mark = new Array(src.length).fill(false);
  for (const w of words) {
    let i = low.indexOf(w);
    while (i >= 0) { for (let k = i; k < i + w.length; k++) mark[k] = true; i = low.indexOf(w, i + w.length); }
  }
  const runs = [];
  for (let i = 0; i < src.length; i++) {
    const last = runs[runs.length - 1];
    if (last && last.hit === mark[i]) last.text += src[i]; else runs.push({ text: src[i], hit: mark[i] });
  }
  return runs;
}

const dig = (obj, path) => path.split('.').reduce((o, k) => (o && typeof o === 'object' ? o[k] : undefined), obj);

/** Current value of an entry. view = GET /api/settings; prefs = merged UI preferences. */
export function currentValue(entry, view, prefs = {}) {
  if (entry.kind === 'security') { const v = view && view.security ? view.security[entry.key.slice(9)] : ''; return Array.isArray(v) ? v.join(', ') : String(v ?? ''); }
  if (entry.kind === 'ui') return prefs[entry.key] === undefined ? entry.default : prefs[entry.key];
  if (!view) return entry.default;
  if (entry.kind === 'secret') return '';
  const v = entry.key.startsWith('permissions.') ? dig(view.settings, entry.key) : (view.settings || {})[entry.key];
  return v === undefined || v === null ? entry.default : v;
}

export function isModified(entry, value) {
  if (entry.type === 'secret' || entry.type === 'readonly') return false;
  return value !== entry.default;
}

/** Request to send for a typed value. Empty string/number field means clear (value null). Returns null if invalid. */
export function toRequest(entry, raw) {
  let value = raw;
  if (entry.type === 'number') {
    const t = String(raw ?? '').trim();
    if (t === '') value = null;
    else { value = Number(t); if (!Number.isFinite(value) || (entry.min != null && value < entry.min) || (entry.max != null && value > entry.max)) return null; }
  } else if (entry.type === 'string') {
    const t = String(raw ?? '').trim();
    value = t === '' ? null : t;
  } else if (entry.type === 'enum' && !entry.enum.includes(raw)) return null;
  return { key: entry.key, value };
}

export function validationMessage(entry) {
  if (entry.type !== 'number') return '';
  return `Enter a whole number from ${entry.min} to ${entry.max}, or empty for the default.`;
}

/** UI prefs: user scope (global) overridden by workspace scope. */
export function mergePrefs(user, workspace) { return { ...(user || {}), ...(workspace || {}) }; }

/** Monaco options for the editor preferences. */
export function editorOptions(prefs) {
  const size = Number(prefs['editor.fontSize']);
  return {
    fontSize: Number.isFinite(size) && size >= 8 && size <= 40 ? size : 13,
    minimap: { enabled: prefs['editor.minimap.enabled'] !== false },
    wordWrap: prefs['editor.wordWrap'] === 'on' ? 'on' : 'off',
  };
}

/** Scopes where the entry can be saved, as the UI names them. */
export const scopeName = (scope) => (scope === 'global' ? 'User' : 'Workspace');
