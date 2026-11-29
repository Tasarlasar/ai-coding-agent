// Polls /api/fs/changed for the expanded folders. Slower while the tab is hidden, paused while offline.
export function createFsWatch({ poll, getDirs, onChanged, visible = () => true, online = () => true,
  setTimer = (fn, ms) => setTimeout(fn, ms), clearTimer = (id) => clearTimeout(id), visibleMs = 2000, hiddenMs = 5000 }) {
  let token = 0;
  let timer = null;
  let running = false;
  async function tick() {
    timer = null;
    if (!running) return;
    if (online()) {
      try {
        const res = await poll(token, getDirs());
        token = res.token;
        if (res.changed && res.changed.length) onChanged(res.changed);
      } catch (e) { /* keep polling; the connection banner reports outages */ }
    }
    if (running && timer === null) timer = setTimer(tick, visible() ? visibleMs : hiddenMs);
  }
  return {
    start() { if (running) return; running = true; timer = setTimer(tick, visibleMs); },
    stop() { running = false; if (timer !== null) clearTimer(timer); timer = null; },
    tick,
    get token() { return token; },
  };
}
