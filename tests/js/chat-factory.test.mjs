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
  assert.equal(f.runStatus('unverified', false), 'unverified');
});
