// Output channels for the bottom Output panel ("Agent" and "Factory"). Keeps the last lines of each in memory.
export const CHANNELS = ['Agent', 'Factory'];
const MAX_LINES = 500;
const lines = new Map(CHANNELS.map((c) => [c, []]));
const subs = new Set();
export function appendOutput(channel, line) {
  const list = lines.get(channel);
  if (!list) return;
  list.push(String(line));
  if (list.length > MAX_LINES) list.splice(0, list.length - MAX_LINES);
  subs.forEach((fn) => fn(channel));
}
export const outputLines = (channel) => [...(lines.get(channel) || [])];
export function clearOutput(channel) { if (lines.has(channel)) { lines.set(channel, []); subs.forEach((fn) => fn(channel)); } }
export function onOutput(fn) { subs.add(fn); return () => subs.delete(fn); }
