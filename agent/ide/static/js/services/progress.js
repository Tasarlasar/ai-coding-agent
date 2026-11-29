// Reference-counted progress sources. The UI shows a bar while at least one source is active.
export function createProgress(onChange) {
  const active = new Map();
  const notify = () => onChange(active.size > 0, [...active.keys()]);
  return {
    start(id) { active.set(id, (active.get(id) || 0) + 1); notify(); },
    stop(id) {
      const n = (active.get(id) || 0) - 1;
      if (n > 0) active.set(id, n); else active.delete(id);
      notify();
    },
    // For sources that report a boolean state (chat running, factory live).
    set(id, on) { if (on && !active.has(id)) { active.set(id, 1); notify(); } else if (!on && active.has(id)) { active.delete(id); notify(); } },
    busy: () => active.size > 0,
  };
}
