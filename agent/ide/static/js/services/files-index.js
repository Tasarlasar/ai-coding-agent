// Cached list of workspace files for quick open. Refreshed after changes and after a short time.
import { api } from '../api.js';
const TTL_MS = 5000;
let cache = null;
let at = 0;
let pending = null;
export function invalidateFiles() { cache = null; }
export async function workspaceFiles(now = Date.now()) {
  if (cache && now - at < TTL_MS) return cache;
  if (!pending) {
    pending = api.listFiles().then((r) => { cache = r.files; at = Date.now(); return cache; }).finally(() => { pending = null; });
  }
  return pending;
}
