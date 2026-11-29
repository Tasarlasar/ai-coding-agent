// Pure helpers for the Problems panel: severity mapping, counting, grouping and filtering.
export const SEVERITY = { hint: 1, info: 2, warning: 4, error: 8 };
export function severityName(n) { return n >= 8 ? 'error' : n >= 4 ? 'warning' : n >= 2 ? 'info' : 'hint'; }
// Backend checker output -> Monaco marker.
export function toMarker(p) {
  const line = Math.max(1, p.line | 0 || 1);
  const col = Math.max(1, p.col | 0 || 1);
  return {
    startLineNumber: line, startColumn: col, endLineNumber: Math.max(line, p.endLine | 0 || line), endColumn: Math.max(col + 1, p.endCol | 0 || col + 1),
    message: String(p.message || 'problem'), severity: p.severity === 'warning' ? SEVERITY.warning : SEVERITY.error, source: p.source || 'python',
  };
}
// Monaco markers (as returned by editorApi.markers) -> display records. Hints are dropped.
export function normalize(markers) {
  return markers.filter((m) => m.severity >= SEVERITY.info).map((m) => ({
    path: m.path, line: m.line, col: m.col, severity: severityName(m.severity), message: m.message, source: m.source || '',
  }));
}
export function count(problems) {
  let errors = 0, warnings = 0, infos = 0;
  for (const p of problems) { if (p.severity === 'error') errors += 1; else if (p.severity === 'warning') warnings += 1; else infos += 1; }
  return { errors, warnings, infos };
}
const RANK = { error: 0, warning: 1, info: 2 };
// Group by file (sorted by path), problems sorted by severity, line, column.
export function group(problems) {
  const by = new Map();
  for (const p of problems) { if (!by.has(p.path)) by.set(p.path, []); by.get(p.path).push(p); }
  return [...by.keys()].sort().map((path) => ({
    path, problems: by.get(path).sort((a, b) => RANK[a.severity] - RANK[b.severity] || a.line - b.line || a.col - b.col),
  }));
}
export function filter(problems, { errors = true, warnings = true, text = '' } = {}) {
  const t = text.trim().toLowerCase();
  return problems.filter((p) => (p.severity === 'error' ? errors : p.severity === 'warning' ? warnings : errors && warnings)
    && (!t || p.message.toLowerCase().includes(t) || p.path.toLowerCase().includes(t)));
}
export function summary({ errors, warnings }) {
  return `${errors} error${errors === 1 ? '' : 's'}, ${warnings} warning${warnings === 1 ? '' : 's'}`;
}
