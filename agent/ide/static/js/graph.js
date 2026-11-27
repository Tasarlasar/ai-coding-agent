// SVG pipeline graph: columns are stages, rows are nodes, edges follow `deps` (reduced, dimmed, highlighted on hover/selection).
import { h, svg } from './dom.js';
import { H, PAD, COL, W, edgePath, layoutGraph } from './graph-layout.js';

let selected = null;

export function drawGraph(nodes, stages, awaiting, onClick) {
  const { pos, stages: cols, width, height, edges } = layoutGraph(nodes, stages);
  const root = svg('svg', { width, height, viewBox: `0 0 ${width} ${height}`, role: 'img', 'aria-label': 'Factory pipeline graph' });
  cols.forEach((stage, ci) => root.append(svg('text', { class: 'stage-label', x: PAD + ci * COL, y: 14 }, stage)));
  const edgeEls = edges.filter((e) => pos.has(e.from) && pos.has(e.to)).map((e) => {
    const el = svg('path', { class: 'edge', 'data-from': e.from, 'data-to': e.to, d: edgePath(pos.get(e.from), pos.get(e.to)) });
    root.append(el);
    return { e, el };
  });
  const nodeEls = new Map();
  const focus = (id) => {
    root.classList.toggle('focused', Boolean(id));
    for (const { e, el } of edgeEls) el.classList.toggle('hl', Boolean(id) && (e.from === id || e.to === id));
    for (const [nid, g] of nodeEls) {
      const linked = Boolean(id) && (nid === id || edgeEls.some(({ e }) => (e.from === id && e.to === nid) || (e.to === id && e.from === nid)));
      g.classList.toggle('dim', Boolean(id) && !linked);
    }
  };
  for (const n of nodes) {
    const p = pos.get(n.id);
    const status = awaiting.has(n.id) ? 'awaiting' : n.status;
    const label = n.id.length > 20 ? `${n.id.slice(0, 19)}…` : n.id;
    const g = svg('g', { class: 'gnode', 'data-node': n.id,
      onclick: () => { selected = selected === n.id ? null : n.id; focus(selected); onClick(n); },
      onmouseenter: () => focus(n.id), onmouseleave: () => focus(selected) });
    g.append(svg('title', {}, `${n.id}\n${n.role || 'runtime'} · ${status}${n.owns && n.owns.length ? '\nowns: ' + n.owns.join(', ') : ''}`));
    g.append(svg('rect', { class: `n s-${status}`, x: p.x, y: p.y, width: W, height: H, rx: 6 }));
    g.append(svg('text', { x: p.x + 8, y: p.y + 13, class: 'nt1' }, label));
    g.append(svg('text', { x: p.x + 8, y: p.y + 25, class: 'nt2' }, `${n.role || 'runtime'} · ${status}`));
    nodeEls.set(n.id, g);
    root.append(g);
  }
  if (selected && !nodeEls.has(selected)) selected = null;
  focus(selected);
  return h('div', { class: 'graph', 'data-testid': 'pipeline-graph' }, root);
}
