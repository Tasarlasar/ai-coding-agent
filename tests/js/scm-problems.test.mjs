import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const S = await load('lib/scm-logic.js');
const P = await load('lib/problems-logic.js');
test('status groups: staged, changes, untracked, conflicts, both-sides entries', () => {
  const g = S.groups([
    { path: 'b.py', index: 'M', worktree: '', untracked: false },
    { path: 'a.py', index: 'M', worktree: 'M', untracked: false },
    { path: 'new.txt', index: '?', worktree: '?', untracked: true },
    { path: 'c.py', index: 'U', worktree: 'U', untracked: false, conflict: true },
    { path: 'd.py', index: '', worktree: 'D', untracked: false },
  ]);
  assert.deepEqual(g.staged.map((f) => f.path), ['a.py', 'b.py']);
  assert.deepEqual(g.changes.map((f) => [f.path, f.letter]), [['a.py', 'M'], ['c.py', '!'], ['d.py', 'D'], ['new.txt', 'U']]);
  assert.deepEqual(S.groups(undefined), { staged: [], changes: [] });
});
test('commit gating, discard prompts and path splitting', () => {
  assert.equal(S.canCommit('msg', 1), true);
  assert.equal(S.canCommit('  ', 1), false);
  assert.equal(S.canCommit('msg', 0), false);
  assert.match(S.discardPrompt({ path: 'src/a.py', untracked: false }).title, /Discard changes in a\.py/);
  assert.match(S.discardPrompt({ path: 'src/a.py', untracked: true }).body, /deleted from disk/);
  assert.deepEqual(S.splitPath('src/x/a.py'), ['a.py', 'src/x']);
  assert.deepEqual(S.splitPath('a.py'), ['a.py', '']);
});
test('toMarker clamps positions and maps severity', () => {
  const m = P.toMarker({ line: 0, col: 0, endLine: 0, endCol: 0, message: 'bad', severity: 'warning' });
  assert.deepEqual([m.startLineNumber, m.startColumn, m.endLineNumber, m.endColumn, m.severity], [1, 1, 1, 2, 4]);
  assert.equal(P.toMarker({ line: 3, col: 2, message: 'x', severity: 'error' }).severity, 8);
});
test('normalize, count, group, filter and summary', () => {
  const list = P.normalize([
    { path: 'b.js', line: 5, col: 1, severity: 8, message: 'Boom', source: 'ts' },
    { path: 'a.py', line: 9, col: 1, severity: 4, message: 'warn here', source: 'python' },
    { path: 'a.py', line: 2, col: 4, severity: 8, message: 'syntax', source: 'python' },
    { path: 'a.py', line: 1, col: 1, severity: 1, message: 'hint', source: 'x' },
  ]);
  assert.equal(list.length, 3);
  assert.deepEqual(P.count(list), { errors: 2, warnings: 1, infos: 0 });
  const g = P.group(list);
  assert.deepEqual(g.map((x) => x.path), ['a.py', 'b.js']);
  assert.deepEqual(g[0].problems.map((p) => p.line), [2, 9]);
  assert.equal(P.filter(list, { errors: false }).length, 1);
  assert.equal(P.filter(list, { text: 'BOOM' }).length, 1);
  assert.equal(P.filter(list, { text: 'a.py' }).length, 2);
  assert.equal(P.summary({ errors: 1, warnings: 2 }), '1 error, 2 warnings');
});
