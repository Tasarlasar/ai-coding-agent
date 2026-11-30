import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const c = await load('lib/chat-logic.js');
const f = await load('lib/factory-logic.js');
test('control-character-only input is detected, plain whitespace is just empty', () => {
  assert.equal(c.inputState('\u0012'), 'control');
  assert.equal(c.inputState('\u001b[A'), 'control');
  assert.equal(c.inputState('\u0003\u0004'), 'control');
  assert.equal(c.inputState('   \n '), 'empty');
  assert.equal(c.inputState(''), 'empty');
  assert.equal(c.inputState('fix the bug'), 'ok');
  assert.equal(c.inputState('\u0012 fix'), 'ok');
});
test('hashToken finds the token at the caret only', () => {
  assert.deepEqual(c.hashToken('look at #src/a', 14), { start: 8, end: 14, query: 'src/a' });
  assert.equal(c.hashToken('issue#12 here', 8), null);
  assert.equal(c.hashToken('plain text'), null);
  assert.deepEqual(c.hashToken('#'), { start: 0, end: 1, query: '' });
  assert.equal(c.stripToken('look at #src/a now', { start: 8, end: 14 }), 'look at now');
});
test('completions rank files and folders; chips dedupe and cap at 10', () => {
  const files = ['src/app.py', 'src/ui/view.js', 'README.md'];
  assert.deepEqual(c.foldersOf(files), ['src', 'src/ui']);
  const r = c.completions(files, 'app');
  assert.equal(r[0].path, 'src/app.py');
  assert.ok(c.completions(files, 'ui').some((x) => x.kind === 'folder' && x.path === 'src/ui'));
  let chips = [];
  chips = c.addChip(chips, { kind: 'file', path: 'a' }); chips = c.addChip(chips, { kind: 'file', path: 'a' });
  assert.equal(chips.length, 1);
  for (let i = 0; i < 20; i += 1) chips = c.addChip(chips, { kind: 'file', path: `f${i}` });
  assert.equal(chips.length, 10);
  assert.equal(c.chipLabel({ kind: 'folder', path: 'src' }), '#src/');
});
test('send payload keeps the text and drops the default model', () => {
  const p = c.sendPayload('do #x', [{ kind: 'file', path: 'x', extra: 1 }], 'default', 'auto');
  assert.deepEqual(p, { text: 'do #x', review_mode: 'auto', context: [{ kind: 'file', path: 'x' }] });
  assert.equal(c.sendPayload('t', [], 'gpt-x', 'supervised').model, 'gpt-x');
});
test('clip, history and countdown', () => {
  assert.deepEqual(c.clip('abc', 2), { text: 'ab', more: 1 });
  assert.equal(c.clip('abc').more, 0);
  const hist = ['one', 'two'];
  assert.deepEqual(c.historyStep(hist, -1, 'up', 'draft'), { index: 0, value: 'two' });
  assert.deepEqual(c.historyStep(hist, 0, 'up', 'draft'), { index: 1, value: 'one' });
  assert.deepEqual(c.historyStep(hist, 1, 'up', 'draft'), { index: 1, value: 'one' });
  assert.deepEqual(c.historyStep(hist, 0, 'down', 'draft'), { index: -1, value: 'draft' });
  assert.deepEqual(c.pushHistory(['a'], 'a'), ['a']);
  assert.equal(c.secondsLeft(10500, 10000), 1);
  assert.equal(c.secondsLeft(100, 10000), 0);
  assert.equal(c.targetPath('src/a.py (3 lines)'), 'src/a.py');
  assert.equal(c.targetPath('ls -la'), '');
  assert.equal(c.answerLabel('always'), 'Always allowed this session');
});
test('tree statuses: waiting gate, aggregate stage status, active filter', () => {
  const nodes = [
    { id: 'requirements', stage: 'requirements', status: 'done', order: 1 },
    { id: 'requirements:gate', stage: 'requirements', status: 'running', order: 2 },
    { id: 'TASK-1', stage: 'coding', status: 'running', order: 3 },
    { id: 'TASK-2', stage: 'coding', status: 'pending', order: 4 },
    { id: 'tests', stage: 'testing', status: 'failed', order: 5 },
  ];
  const tree = f.buildTree(nodes, ['requirements', 'coding', 'testing', 'docs'], new Set(['requirements:gate']));
  assert.equal(tree[0].status, 'waiting');
  assert.equal(tree[0].nodes[1].status, 'waiting');
  assert.equal(tree[1].status, 'running');
  assert.equal(tree[2].status, 'failed');
  assert.equal(tree[3].status, 'pending');
  assert.deepEqual(f.buildTree(nodes, ['requirements', 'coding', 'testing', 'docs'], new Set(), true).map((s) => s.stage), ['requirements', 'coding', 'testing']);
  assert.equal(f.stageStatus(['done', 'pending']), 'running');
  assert.equal(f.stageStatus(['done', 'skipped']), 'done');
});
test('debug pill turns red at the limit', () => {
  assert.deepEqual(f.debugPill({ round: 2, max: 5 }, 'running'), { text: 'Debug round 2/5', level: 'warn' });
  assert.equal(f.debugPill({ round: 0, max: 5 }, 'running').level, 'ok');
  assert.equal(f.debugPill({ round: 5, max: 5 }, 'debug_limit').level, 'err');
  assert.equal(f.debugPill({ round: 5, max: 5 }, 'passed').level, 'warn');
});
test('metrics keep n/a and compute cost only with a price', () => {
  const live = f.metricsView({ calls: 4, tokens: null, retries: 1 }, null);
  assert.equal(live.tokens, null); assert.equal(live.cost, 'n/a'); assert.equal(live.passRate, 'n/a');
  const sum = f.metricsView({ calls: { total: 3, per_role: { Developer: 3 } }, tokens: { total: 2000, per_role: { Developer: 2000 } }, wall_seconds: 75, tests: { pass_rate: 0.5 }, stage_seconds: { coding: 10, design: 5 } }, { default: 0.5 });
  assert.equal(sum.cost, '$1.0000'); assert.equal(sum.wall, '1m 15s'); assert.equal(sum.passRate, '50%');
  assert.deepEqual(sum.stages.map((s) => s.pct), [100, 50]);
  assert.equal(f.metricsView({ tokens: { total: 5 } }, null).cost, 'n/a');
});
test('artifact ids, paths and links are validated', () => {
  assert.equal(f.artifactForId('REQ-3'), 'spec.md');
  assert.equal(f.artifactForId('foo'), null);
  assert.deepEqual(f.splitIds('see REQ-1 and TEST-22.'), [{ text: 'see ' }, { id: 'REQ-1', file: 'spec.md' }, { text: ' and ' }, { id: 'TEST-22', file: 'tests.md' }, { text: '.' }]);
  assert.equal(f.artifactPath('run-1', 'reviews/design.md'), '.factory/runs/run-1/reviews/design.md');
  assert.equal(f.artifactPath('run-1', '../x.md'), null);
  assert.equal(f.artifactPath('../x', 'spec.md'), null);
  assert.equal(f.artifactPath('r', '/etc/passwd.md'), null);
});
test('run controls follow the run state', () => {
  assert.deepEqual(f.controls({ live: false }), { start: false, pause: false, resume: false, stop: false });
  assert.deepEqual(f.controls({ live: true, paused: false, state: 'running' }), { start: false, pause: true, resume: false, stop: true });
  assert.equal(f.controls({ live: true, paused: true }).resume, true);
  assert.equal(f.canStart('  ', false), false); assert.equal(f.canStart('x', true), false); assert.equal(f.canStart('x', false), true);
  assert.equal(f.canStart('x'.repeat(4001), false), false);
  assert.deepEqual(f.STACKS, ['auto', 'python-cli', 'python-api', 'static-web', 'node']);
});
