// Per-workspace persistence over a Storage-like object (localStorage). Never throws.
const PREFIX = 'agentide';
export function workspaceKey(name) { return String(name || 'default').replace(/[^\w.-]+/g, '_').slice(0, 80) || 'default'; }
export function createPersist(storage, workspace) {
  const ns = `${PREFIX}:${workspaceKey(workspace)}:`;
  return {
    get(key, fallback = null) {
      try {
        const raw = storage.getItem(ns + key);
        return raw === null || raw === undefined ? fallback : JSON.parse(raw);
      } catch (e) { return fallback; }
    },
    set(key, value) {
      try { storage.setItem(ns + key, JSON.stringify(value)); return true; } catch (e) { return false; }
    },
    remove(key) { try { storage.removeItem(ns + key); } catch (e) { /* ignore */ } },
  };
}
