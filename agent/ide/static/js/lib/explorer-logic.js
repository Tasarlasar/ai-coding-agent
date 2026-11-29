// Pure helpers for the explorer: paths, name validation, drag rules, retargeting.
export const join = (dir, name) => (dir === '.' || dir === '' ? name : `${dir}/${name}`);
export const parentOf = (p) => (p.includes('/') ? p.slice(0, p.lastIndexOf('/')) : '.');
export const baseName = (p) => p.slice(p.lastIndexOf('/') + 1);
export const isInside = (p, dir) => dir === '.' || p === dir || p.startsWith(`${dir}/`);
export const PROTECTED_TOP = ['.factory', '.agent'];
export const isProtected = (p) => PROTECTED_TOP.includes(p.split('/')[0]);

// Returns an error message, or null when the name is acceptable for a new file, folder or rename.
export function validateName(raw, siblings = []) {
  const name = String(raw ?? '').trim();
  if (!name) return 'A file or folder name must be provided.';
  if (name === '.' || name === '..') return 'The name "." or ".." is not allowed.';
  if (/[\\/]/.test(name)) return 'The name must not contain slashes.';
  if (name.includes('\0')) return 'The name contains an invalid character.';
  if (name.length > 255) return 'The name is too long.';
  if (siblings.includes(name)) return `A file or folder "${name}" already exists at this location.`;
  return null;
}

// Selection range [start, end) for the rename input: the name without its extension.
export function renameSelection(name) {
  const dot = name.lastIndexOf('.');
  return [0, dot > 0 ? dot : name.length];
}

// Can `src` be dropped on the folder `target`? Returns the new path or null.
export function dropTarget(src, target, targetReadonly = false) {
  if (!src || src === '.' || targetReadonly || isProtected(src)) return null;
  if (isInside(target, src) && target !== '.') return null;   // a folder into itself or its child
  if (parentOf(src) === target) return null;                 // already there
  return join(target, baseName(src));
}

// Map a path after `from` was renamed to `to` (the path itself or anything below it).
export function retarget(p, from, to) {
  if (p === from) return to;
  return p.startsWith(`${from}/`) ? to + p.slice(from.length) : p;
}

// Rebuild a Set of expanded folders after a rename or delete (to === null deletes).
export function retargetSet(set, from, to) {
  const out = new Set();
  for (const p of set) {
    if (p === from || p.startsWith(`${from}/`)) { if (to !== null) out.add(retarget(p, from, to)); } else out.add(p);
  }
  return out;
}

// Flat, ordered list of visible rows for keyboard navigation.
export function visibleRows(cache, expanded, dir = '.', out = []) {
  for (const e of cache.get(dir) || []) {
    const path = join(dir, e.name);
    out.push({ path, type: e.type, readonly: !!e.readonly });
    if (e.type === 'dir' && expanded.has(path)) visibleRows(cache, expanded, path, out);
  }
  return out;
}

export function sanitizeExpanded(value) {
  const list = Array.isArray(value) ? value.filter((p) => typeof p === 'string' && p && !p.startsWith('/') && !p.split('/').includes('..')) : [];
  return [...new Set(['.', ...list])].slice(0, 200);
}
