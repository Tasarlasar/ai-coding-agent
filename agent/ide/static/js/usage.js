// Context/token usage indicator in the top bar.
import { $, fmtTokens } from './dom.js';
import { store } from './store.js';

export function renderUsage() {
  const u = store.get().usage;
  const fill = $('#usage-fill');
  const text = $('#usage-text');
  if (u.context_tokens === null || u.context_tokens === undefined) {
    fill.style.width = '0%';
    text.textContent = 'context n/a';
    return;
  }
  const pct = u.context_budget ? Math.min(100, Math.round((100 * u.context_tokens) / u.context_budget)) : 0;
  fill.style.width = `${pct}%`;
  text.textContent = `context ${fmtTokens(u.context_tokens)}/${fmtTokens(u.context_budget)}` + (u.run_tokens != null ? ` · run ${fmtTokens(u.run_tokens)}` : '');
}
