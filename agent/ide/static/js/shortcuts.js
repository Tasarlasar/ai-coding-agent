// Global keyboard shortcuts, driven by the command registry (commands with `keys`, see services/commands.js).
// Supports two-step chords such as "mod+k z". Ignores key events during IME composition.
import { modalOpen } from './dom.js';
import { parseKeys, stepMatches } from './lib/keys.js';
import * as commands from './services/commands.js';
export const CHORD_MS = 1500;
const MODIFIER_KEYS = new Set(['Control', 'Meta', 'Shift', 'Alt', 'AltGraph']);
export function installShortcuts({ onEscape }) {
  const parsed = new Map();
  const stepsOf = (c) => { if (!parsed.has(c.id)) parsed.set(c.id, parseKeys(c.keys)); return parsed.get(c.id); };
  let pending = null;
  const clearPending = () => { if (pending) { clearTimeout(pending.timer); pending = null; } };
  window.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229 || MODIFIER_KEYS.has(e.key)) return;
    const bound = commands.bound();
    if (pending) {
      const hit = bound.find((c) => { const s = stepsOf(c); return s.length === 2 && stepMatches(pending.event, s[0]) && stepMatches(e, s[1]); });
      clearPending();
      if (hit) { e.preventDefault(); e.stopPropagation(); commands.execute(hit.id); return; }
    }
    for (const c of bound) {
      const s = stepsOf(c);
      if (!s.length || !stepMatches(e, s[0])) continue;
      e.preventDefault();
      if (s.length === 1) { e.stopPropagation(); commands.execute(c.id); return; }
      pending = { event: { key: e.key, code: e.code, ctrlKey: e.ctrlKey, metaKey: e.metaKey, shiftKey: e.shiftKey, altKey: e.altKey }, timer: setTimeout(clearPending, CHORD_MS) };
      return;
    }
    if (e.key === 'Escape' && !modalOpen()) onEscape(e);
  }, true);
}
