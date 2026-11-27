// Pure layout for the pipeline graph: columns are stages, rows are nodes, edges follow `deps`.
export const W = 138, H = 30, COL = 176, ROW = 42, PAD = 14, TOP = 26;

/** Drop edges implied by a longer path (A->C when A->B->C exists). Keeps the graph's meaning, loses the clutter. */
export function reduceEdges(nodes) {
  const ids = new Set(nodes.map((n) => n.id));
  const deps = new Map(nodes.map((n) => [n.id, (n.deps || []).filter((d) => ids.has(d))]));
  const memo = new Map();
  const reach = (id) => {            // every node reachable by following deps from id
    if (memo.has(id)) return memo.get(id);
    memo.set(id, new Set());          // guards against a cycle in bad data
    const out = new Set();
    for (const d of deps.get(id) || []) { out.add(d); reach(d).forEach((x) => out.add(x)); }
    memo.set(id, out);
    return out;
  };
  const edges = [];
  for (const n of nodes) {
    const direct = deps.get(n.id);
    for (const d of direct) {
      const viaOther = direct.some((o) => o !== d && reach(o).has(d));
      if (!viaOther) edges.push({ from: d, to: n.id });
    }
  }
  return edges;
}

export function layoutGraph(nodes, stages) {
  const cols = stages && stages.length ? stages : [...new Set(nodes.map((n) => n.stage))];
  const perStage = new Map(cols.map((s) => [s, []]));
  for (const n of [...nodes].sort((a, b) => a.order - b.order)) {
    if (!perStage.has(n.stage)) perStage.set(n.stage, []);
    perStage.get(n.stage).push(n);
  }
  const pos = new Map();
  let maxRows = 1;
  [...perStage.keys()].forEach((stage, ci) => {
    perStage.get(stage).forEach((n, ri) => pos.set(n.id, { x: PAD + ci * COL, y: TOP + ri * ROW }));
    maxRows = Math.max(maxRows, perStage.get(stage).length);
  });
  return { pos, stages: [...perStage.keys()], width: PAD * 2 + perStage.size * COL, height: TOP + maxRows * ROW + PAD,
    edges: reduceEdges(nodes) };
}

/** SVG path for one edge: a smooth curve to the right, or a small bracket on the left when both ends share a column. */
export function edgePath(from, to) {
  const y1 = from.y + H / 2, y2 = to.y + H / 2;
  if (to.x > from.x + W) {
    const x1 = from.x + W, x2 = to.x, dx = Math.max(24, (x2 - x1) / 2);
    return `M${x1},${y1} C${x1 + dx},${y1} ${x2 - dx},${y2} ${x2},${y2}`;
  }
  const x = Math.min(from.x, to.x);
  return `M${from.x},${y1} C${x - 16},${y1} ${x - 16},${y2} ${to.x},${y2}`;
}

/** Ids of the edges touching a node (for highlighting). */
export function touching(edges, id) {
  return edges.filter((e) => e.from === id || e.to === id);
}
