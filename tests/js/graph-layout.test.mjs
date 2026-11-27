import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const g = await load('graph-layout.js');
const n = (id, stage, order, deps = []) => ({ id, stage, order, deps });

test('transitive edges are removed, direct ones kept', () => {
  const nodes = [n('a', 's1', 0), n('b', 's1', 1, ['a']), n('c', 's2', 2, ['a', 'b']), n('d', 's2', 3, ['c', 'a'])];
  const edges = g.reduceEdges(nodes).map((e) => `${e.from}>${e.to}`).sort();
  assert.deepEqual(edges, ['a>b', 'b>c', 'c>d']);
});
test('unknown deps and cycles do not break the reduction', () => {
  const edges = g.reduceEdges([n('a', 's', 0, ['ghost', 'b']), n('b', 's', 1, ['a'])]);
  assert.ok(edges.length <= 2);
});
test('layout places stages in columns and rows by order', () => {
  const nodes = [n('r', 'req', 0), n('d1', 'dev', 1), n('d2', 'dev', 2)];
  const l = g.layoutGraph(nodes, ['req', 'dev']);
  assert.ok(l.pos.get('d1').x > l.pos.get('r').x);
  assert.equal(l.pos.get('d1').x, l.pos.get('d2').x);
  assert.ok(l.pos.get('d2').y > l.pos.get('d1').y);
  assert.ok(l.width > 0 && l.height > 0);
});
test('edge paths: curve to the right, left bracket inside one column', () => {
  const right = g.edgePath({ x: 14, y: 26 }, { x: 190, y: 68 });
  assert.match(right, /^M152,41 C/);
  const same = g.edgePath({ x: 190, y: 26 }, { x: 190, y: 68 });
  assert.ok(same.startsWith('M190,41') && same.includes('174'));      // bracket left of the column
});
test('touching finds the edges of a node', () => {
  const edges = [{ from: 'a', to: 'b' }, { from: 'b', to: 'c' }, { from: 'x', to: 'y' }];
  assert.equal(g.touching(edges, 'b').length, 2);
});
