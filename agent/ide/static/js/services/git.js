// Git status model: one shared snapshot of /api/git/status, refreshed by polling and after every git action.
import { api } from '../api.js';
const subs = new Set();
let status = { git: true, repo: false, branch: null, files: [], loaded: false };
let timer = null;
let inflight = null;
export const POLL_MS = 4000;
export const getStatus = () => status;
export function onStatus(fn) { subs.add(fn); return () => subs.delete(fn); }
export function refresh() {
  if (inflight) return inflight;
  inflight = api.gitStatus().then((s) => { status = { ...s, loaded: true }; subs.forEach((f) => f(status)); return status; })
    .catch(() => status).finally(() => { inflight = null; });
  return inflight;
}
export function startPolling() {
  if (timer) return;
  refresh();
  timer = setInterval(() => { if (!document.hidden) refresh(); }, POLL_MS);
}
export function stopPolling() { if (timer) clearInterval(timer); timer = null; }
// Run a mutation, then refresh the snapshot even when it failed (the tree may have changed).
export async function act(fn) {
  try { return await fn(); } finally { await refresh(); }
}
