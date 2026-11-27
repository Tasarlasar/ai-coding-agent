// SVG pipeline graph: columns are stages, rows are nodes, edges follow `deps`.
import { h, svg } from './dom.js';

const W = 138, H = 30, COL = 176, ROW = 42, PAD = 14, TOP = 26;

export function drawGraph(nodes, stages, awaiting, onClick) {
  const cols = stages.length ? stages : [...new Set(nodes.map((n) => n.stage))];
  const perStage = new Map(cols.map((s) => [s, []]));
  for (const n of [...nodes].sort((a, b) => a.order - b.order)) {
    if (!perStage.has(n.stage)) perStage.set(n.stage, []);
    perStage.get(n.stage).push(n);
  }
  const pos = new Map();
  let maxRows = 1;
  [...perStage.keys()].forEach((stage, ci) => {
    perStage.get(stage).forEach((n, ri) => { pos.set(n.id, { x: PAD + ci * COL, y: TOP + ri * ROW }); });
    maxRows = Math.max(maxRows, perStage.get(stage).length);
  });
  const width = PAD * 2 + perStage.size * COL;
  const height = TOP + maxRows * ROW + PAD;
  const root = svg('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Factory pipeline graph' });
  [...perStage.keys()].forEach((stage, ci) => root.append(svg('text', { class: 'stage-label', x: PAD + ci * COL, y: 14 }, stage)));
  for (const n of nodes) {
    const to = pos.get(n.id);
    for (const dep of n.deps || []) {
      const from = pos.get(dep);
      if (!from || !to) continue;
      const x1 = from.x + W, y1 = from.y + H / 2, x2 = to.x, y2 = to.y + H / 2;
      const dx = Math.max(24, Math.abs(x2 - x1) / 2);
      root.append(svg('path', { class: 'edge', d: `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}` }));
    }
  }
  for (const n of nodes) {
    const p = pos.get(n.id);
    const status = awaiting.has(n.id) ? 'awaiting' : n.status;
    const label = n.id.length > 20 ? `${n.id.slice(0, 19)}…` : n.id;
    const g = svg('g', { class: 'gnode', 'data-node': n.id, onclick: () => onClick(n) });
    g.append(svg('title', {}, `${n.id}\n${n.role || 'runtime'} · ${status}${n.owns && n.owns.length ? '\nowns: ' + n.owns.join(', ') : ''}`));
    g.append(svg('rect', { class: `n s-${status}`, x: p.x, y: p.y, width: W, height: H, rx: 6 }));
    g.append(svg('text', { x: p.x + 8, y: p.y + 13, style: 'fill:#fff;font-weight:600' }, label));
    g.append(svg('text', { x: p.x + 8, y: p.y + 25, style: 'fill:#fff;opacity:.85;font-size:10px' }, `${n.role || 'runtime'} · ${status}`));
    root.append(g);
  }
  return h('div', { class: 'graph', 'data-testid': 'pipeline-graph' }, root);
}
