// A tiny publish/subscribe store plus the shared `app` object other modules use to find each other.
export function createStore(initial) {
  let state = initial;
  const subs = new Set();
  return {
    get: () => state,
    set(patch) {
      state = { ...state, ...(typeof patch === 'function' ? patch(state) : patch) };
      subs.forEach((fn) => fn(state));
    },
    subscribe(fn) { subs.add(fn); return () => subs.delete(fn); },
  };
}

export const store = createStore({
  workspace: { name: '', platform_pty: true, stub: false },
  conn: 'connecting',
  view: 'explorer',
  tabs: [],          // {path, language, readonly, etag, dirty, text}
  active: null,
  agent: 'idle',     // idle | thinking | waiting (status bar)
  usage: { context_tokens: null, context_budget: null, run_tokens: null },
  changes: [],
  reviewMode: 'supervised', // shared by the chat selector and the factory start form
  settings: null,
  factory: {
    runId: null, state: 'idle', stages: [], nodes: [], checkpoints: [], debug: { round: 0, max: 5 },
    metrics: null, live: false, log: [], selected: null,
  },
});

// Filled in by main.js: socket, editor adapter, explorer, terminal.
export const app = { ws: null, editor: null, explorer: null, terminal: null, factory: null, chat: null };
