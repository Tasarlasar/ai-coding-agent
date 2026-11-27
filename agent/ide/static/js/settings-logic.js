// Pure helpers for the settings form (no DOM): what to send to the server for a typed value.
/** Text field: empty or blank clears the saved value (the server removes the key so the default applies). */
export function textValue(raw) {
  const v = String(raw ?? '').trim();
  return v === '' ? null : v;
}

/** Number field: empty clears it, a number is sent as a number, anything else is invalid (undefined). */
export function numberValue(raw) {
  const v = String(raw ?? '').trim();
  if (v === '') return null;
  const n = Number(v);
  return Number.isFinite(n) ? n : undefined;
}

export function roleSettingKey(role, field) { return `factory.roles.${role}.${field}`; }

/** Build the save request for a per-role field. Returns {key, value, message}; value null means "clear". */
export function roleFieldSave(role, field, raw) {
  const value = field === 'max_steps' ? numberValue(raw) : textValue(raw);
  if (value === undefined) return null;
  const label = field === 'max_steps' ? 'step limit' : field;
  return { key: roleSettingKey(role, field), value, message: value === null ? `${role} ${label} cleared (default applies)` : `${role} ${label} saved` };
}

/** Build the save request for a numeric limit (global or factory). Returns null for invalid input. */
export function limitSave(key, raw, factory = false) {
  const value = numberValue(raw);
  if (value === undefined) return null;
  return { key: factory ? `factory.${key}` : key, value, message: value === null ? 'Cleared (default applies)' : 'Saved' };
}
