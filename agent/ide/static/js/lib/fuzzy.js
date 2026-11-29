// Fuzzy matching for quick open and the command palette (pure, no DOM).
// A query matches when its characters appear in order in the text (case-insensitive). The best-scoring
// placement wins: consecutive characters, word starts (after / . _ - space or a camelCase hump) and matches in
// the last path segment score higher; gaps cost a little.
const MAX_TEXT = 300;
const MAX_QUERY = 60;
const isSep = (c) => c === '/' || c === '\\' || c === '.' || c === '_' || c === '-' || c === ' ' || c === ':';
function boundaryBonus(text, j) {
  if (j === 0) return 8;
  const prev = text[j - 1];
  if (isSep(prev)) return 8;
  if (prev === prev.toLowerCase() && text[j] !== text[j].toLowerCase()) return 6;
  return 0;
}
// Returns null (no match) or { score, positions } where positions are ascending indexes into `text`.
export function fuzzyMatch(query, text) {
  const q = String(query || '').replace(/\s+/g, '').slice(0, MAX_QUERY);
  const t = String(text || '').slice(0, MAX_TEXT);
  if (!q) return { score: 0, positions: [] };
  if (q.length > t.length) return null;
  const ql = q.toLowerCase();
  const tl = t.toLowerCase();
  const n = ql.length;
  const m = tl.length;
  const lastSlash = Math.max(t.lastIndexOf('/'), t.lastIndexOf('\\'));
  const NEG = -1e9;
  // score[i][j]: best score with query char i matched at text index j.
  const score = Array.from({ length: n }, () => new Array(m).fill(NEG));
  const from = Array.from({ length: n }, () => new Array(m).fill(-1));
  for (let i = 0; i < n; i += 1) {
    for (let j = 0; j < m; j += 1) {
      if (tl[j] !== ql[i]) continue;
      let base = 1 + boundaryBonus(t, j) + (j > lastSlash ? 3 : 0);
      if (ql[i] === t[j]) base += 1;           // exact-case hit
      if (i === 0) { score[i][j] = base - Math.min(j, 6) * 0.2; continue; }
      let best = NEG;
      let bestK = -1;
      for (let k = i - 1; k < j; k += 1) {
        const s = score[i - 1][k];
        if (s <= NEG) continue;
        const gap = j - k - 1;
        const v = s + base + (gap === 0 ? 6 : -Math.min(gap, 8) * 0.5);
        if (v > best) { best = v; bestK = k; }
      }
      if (bestK >= 0) { score[i][j] = best; from[i][j] = bestK; }
    }
  }
  let end = -1;
  let top = NEG;
  for (let j = 0; j < m; j += 1) if (score[n - 1][j] > top) { top = score[n - 1][j]; end = j; }
  if (end < 0) return null;
  const positions = new Array(n);
  for (let i = n - 1, j = end; i >= 0; i -= 1) { positions[i] = j; j = from[i][j]; }
  // Shorter texts rank above longer ones with the same match.
  return { score: top - t.length * 0.01, positions };
}
// Filters and ranks items. getText(item) gives the text to match. Stable for equal scores. limit caps the result.
export function fuzzyFilter(query, items, getText = (x) => x, limit = 50) {
  const out = [];
  items.forEach((item, index) => {
    const r = fuzzyMatch(query, getText(item));
    if (r) out.push({ item, score: r.score, positions: r.positions, index });
  });
  if (String(query || '').trim()) out.sort((a, b) => b.score - a.score || a.index - b.index);
  return out.slice(0, limit);
}
// Splits text into [{text, hit}] runs for highlighting.
export function highlightParts(text, positions) {
  const hits = new Set(positions || []);
  const parts = [];
  for (let i = 0; i < text.length; i += 1) {
    const hit = hits.has(i);
    const last = parts[parts.length - 1];
    if (last && last.hit === hit) last.text += text[i]; else parts.push({ text: text[i], hit });
  }
  return parts;
}
