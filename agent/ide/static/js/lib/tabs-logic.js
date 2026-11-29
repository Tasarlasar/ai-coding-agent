// Pure editor-group and tab state. No DOM, no Monaco. Every function returns a new state.
// state: {orientation: 'row'|'col', groups: [{id, tabs: [{path, preview}], active}], activeGroup, nextId}
export const MAX_GROUPS = 6;
const MAX_TABS = 60;
export function emptyState() {
  return { orientation: 'row', groups: [{ id: 1, tabs: [], active: null }], activeGroup: 1, nextId: 2 };
}
export const groupOf = (s, gid) => s.groups.find((g) => g.id === gid) || null;
export const activeGroup = (s) => groupOf(s, s.activeGroup) || s.groups[0];
export const activePath = (s) => activeGroup(s).active;
const put = (s, gid, fn) => ({ ...s, groups: s.groups.map((g) => (g.id === gid ? fn(g) : g)) });
export function openPaths(s) {
  const out = new Set();
  for (const g of s.groups) for (const t of g.tabs) out.add(t.path);
  return out;
}
export function focusGroup(s, gid) { return groupOf(s, gid) ? { ...s, activeGroup: gid } : s; }
// Open (or activate) a file in a group. preview=true opens an italic preview tab that the next preview replaces.
export function openTab(s, gid, path, { preview = false } = {}) {
  if (!groupOf(s, gid)) gid = activeGroup(s).id;
  const next = put(s, gid, (g) => {
    const i = g.tabs.findIndex((t) => t.path === path);
    if (i >= 0) {
      const tabs = !preview && g.tabs[i].preview ? g.tabs.map((t, j) => (j === i ? { ...t, preview: false } : t)) : g.tabs;
      return { ...g, tabs, active: path };
    }
    const pi = preview ? g.tabs.findIndex((t) => t.preview) : -1;
    const tab = { path, preview };
    if (pi >= 0) return { ...g, tabs: g.tabs.map((t, j) => (j === pi ? tab : t)), active: path };
    const at = g.active ? g.tabs.findIndex((t) => t.path === g.active) + 1 : g.tabs.length;
    const tabs = [...g.tabs.slice(0, at), tab, ...g.tabs.slice(at)];
    return { ...g, tabs: tabs.slice(0, MAX_TABS), active: path };
  });
  return { ...next, activeGroup: gid };
}
export function pinTab(s, gid, path) {
  return put(s, gid, (g) => ({ ...g, tabs: g.tabs.map((t) => (t.path === path && t.preview ? { ...t, preview: false } : t)) }));
}
export function pinPathEverywhere(s, path) {
  return { ...s, groups: s.groups.map((g) => ({ ...g, tabs: g.tabs.map((t) => (t.path === path && t.preview ? { ...t, preview: false } : t)) })) };
}
export function activateTab(s, gid, path) {
  const g = groupOf(s, gid);
  if (!g || !g.tabs.some((t) => t.path === path)) return s;
  return { ...put(s, gid, (x) => ({ ...x, active: path })), activeGroup: gid };
}
// Drop empty groups when more than one exists.
function prune(s) {
  if (s.groups.length < 2) return s;
  const keep = s.groups.filter((g) => g.tabs.length > 0);
  if (keep.length === s.groups.length) return s;
  if (keep.length === 0) return { ...s, groups: [s.groups[0]], activeGroup: s.groups[0].id };
  const idx = s.groups.findIndex((g) => g.id === s.activeGroup);
  const activeStays = keep.some((g) => g.id === s.activeGroup);
  let activeGroupId = s.activeGroup;
  if (!activeStays) {
    const before = s.groups.slice(0, idx).reverse().find((g) => g.tabs.length);
    const after = s.groups.slice(idx + 1).find((g) => g.tabs.length);
    activeGroupId = (before || after || keep[0]).id;
  }
  return { ...s, groups: keep, activeGroup: activeGroupId };
}
export function closeTab(s, gid, path) {
  const g = groupOf(s, gid);
  if (!g) return s;
  const i = g.tabs.findIndex((t) => t.path === path);
  if (i < 0) return s;
  const tabs = g.tabs.filter((t) => t.path !== path);
  const active = g.active === path ? (tabs[i] || tabs[i - 1] || { path: null }).path : g.active;
  return prune(put(s, gid, (x) => ({ ...x, tabs, active })));
}
export function closeMany(s, gid, paths) {
  return paths.reduce((acc, p) => closeTab(acc, gid, p), s);
}
export const othersOf = (s, gid, path) => (groupOf(s, gid) ? groupOf(s, gid).tabs.filter((t) => t.path !== path).map((t) => t.path) : []);
export function rightOf(s, gid, path) {
  const g = groupOf(s, gid);
  const i = g ? g.tabs.findIndex((t) => t.path === path) : -1;
  return i < 0 ? [] : g.tabs.slice(i + 1).map((t) => t.path);
}
export const savedOf = (s, gid, isDirty) => (groupOf(s, gid) ? groupOf(s, gid).tabs.filter((t) => !isDirty(t.path)).map((t) => t.path) : []);
// Move or reorder a tab. `index` is the insertion position in the target group's tab list before the move.
export function moveTab(s, fromGid, path, toGid, index) {
  const from = groupOf(s, fromGid);
  const to = groupOf(s, toGid);
  if (!from || !to) return s;
  const fi = from.tabs.findIndex((t) => t.path === path);
  if (fi < 0) return s;
  const moving = { path, preview: false };
  let at = Math.max(0, Math.min(index, to.tabs.length));
  if (fromGid === toGid) {
    if (fi < at) at -= 1;
    const rest = from.tabs.filter((t) => t.path !== path);
    const tabs = [...rest.slice(0, at), moving, ...rest.slice(at)];
    return { ...put(s, fromGid, (g) => ({ ...g, tabs, active: path })), activeGroup: fromGid };
  }
  const dupe = to.tabs.findIndex((t) => t.path === path);
  let next = put(s, fromGid, (g) => {
    const tabs = g.tabs.filter((t) => t.path !== path);
    return { ...g, tabs, active: g.active === path ? (tabs[fi] || tabs[fi - 1] || { path: null }).path : g.active };
  });
  next = put(next, toGid, (g) => {
    const rest = g.tabs.filter((t) => t.path !== path);
    if (dupe >= 0 && dupe < at) at -= 1;
    return { ...g, tabs: [...rest.slice(0, at), moving, ...rest.slice(at)], active: path };
  });
  return prune({ ...next, activeGroup: toGid });
}
// Split: the new group sits after `gid` and shows the active tab of `gid`. dir 'right' lays groups out in a row, 'down' in a column.
export function splitGroup(s, gid, dir) {
  const g = groupOf(s, gid);
  if (!g || !g.active || s.groups.length >= MAX_GROUPS) return s;
  const orientation = dir === 'down' ? 'col' : 'row';
  const id = s.nextId;
  const at = s.groups.findIndex((x) => x.id === gid) + 1;
  const fresh = { id, tabs: [{ path: g.active, preview: false }], active: g.active };
  const groups = [...s.groups.slice(0, at), fresh, ...s.groups.slice(at)];
  return { ...s, orientation, groups, activeGroup: id, nextId: id + 1 };
}
export function cycleTab(s, step) {
  const g = activeGroup(s);
  if (g.tabs.length < 2) return s;
  const i = g.tabs.findIndex((t) => t.path === g.active);
  const n = g.tabs[(i + step + g.tabs.length) % g.tabs.length].path;
  return put(s, g.id, (x) => ({ ...x, active: n }));
}
// Focus group number n (1-based).
export function focusGroupNumber(s, n) {
  const g = s.groups[n - 1];
  return g ? { ...s, activeGroup: g.id } : s;
}
const under = (p, root) => p === root || p.startsWith(`${root}/`);
export function retargetPaths(s, from, to) {
  const map = (p) => (under(p, from) ? to + p.slice(from.length) : p);
  return { ...s, groups: s.groups.map((g) => ({ ...g, active: g.active ? map(g.active) : g.active, tabs: g.tabs.map((t) => ({ ...t, path: map(t.path) })) })) };
}
export function closePathsUnder(s, root) {
  let next = s;
  for (const g of s.groups) for (const t of g.tabs) if (under(t.path, root)) next = closeTab(next, g.id, t.path);
  return next;
}
// ---- persistence ----
export function serialize(s) {
  return { v: 1, orientation: s.orientation, groups: s.groups.map((g) => ({ tabs: g.tabs.map((t) => ({ path: t.path, preview: !!t.preview })), active: g.active })),
    activeGroup: Math.max(0, s.groups.findIndex((g) => g.id === s.activeGroup)) };
}
// Rebuild a valid state from saved data. `exists` filters out files that vanished. Bad input gives an empty state.
export function restore(saved, exists = () => true) {
  if (!saved || saved.v !== 1 || !Array.isArray(saved.groups)) return emptyState();
  const groups = [];
  let id = 1;
  for (const raw of saved.groups.slice(0, MAX_GROUPS)) {
    if (!raw || !Array.isArray(raw.tabs)) continue;
    const seen = new Set();
    const tabs = [];
    for (const t of raw.tabs.slice(0, MAX_TABS)) {
      if (!t || typeof t.path !== 'string' || !t.path || seen.has(t.path) || !exists(t.path)) continue;
      seen.add(t.path);
      tabs.push({ path: t.path, preview: !!t.preview && !tabs.some((x) => x.preview) });
    }
    if (!tabs.length) continue;
    groups.push({ id: id++, tabs, active: tabs.some((t) => t.path === raw.active) ? raw.active : tabs[0].path });
  }
  if (!groups.length) return emptyState();
  const ag = Number.isInteger(saved.activeGroup) ? saved.activeGroup : 0;
  const activeIdx = Math.min(Math.max(ag, 0), groups.length - 1);
  return { orientation: saved.orientation === 'col' ? 'col' : 'row', groups, activeGroup: groups[activeIdx].id, nextId: id };
}
