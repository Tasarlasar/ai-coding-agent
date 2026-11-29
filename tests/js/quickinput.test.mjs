import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const { fuzzyMatch, fuzzyFilter, highlightParts } = await load('lib/fuzzy.js');
const keys = await load('lib/keys.js');
const cmds = await load('services/commands.js');
const { createProgress } = await load('services/progress.js');
const { toastTimeout } = await load('shell/toast.js');

test('fuzzy: subsequence match is case-insensitive and returns ascending positions', () => {
  const r = fuzzyMatch('apy', 'src/App.py');
  assert.deepEqual(r.positions.map((i) => 'src/App.py'[i].toLowerCase()), ['a', 'p', 'y']);
  assert.ok(r.positions.every((p, i) => i === 0 || p > r.positions[i - 1]));
  assert.equal(fuzzyMatch('xyz', 'src/App.py'), null);
  assert.equal(fuzzyMatch('pya', 'app.py'), null, 'order matters');
  assert.deepEqual(fuzzyMatch('', 'anything'), { score: 0, positions: [] });
});

test('fuzzy: consecutive, word-start and basename matches rank higher', () => {
  const files = ['docs/application_notes.md', 'src/app.py', 'src/a/p/p.py', 'lib/wrapper.js'];
  const ranked = fuzzyFilter('app', files, (f) => f).map((r) => r.item);
  assert.equal(ranked[0], 'src/app.py');
  assert.ok(ranked.indexOf('src/app.py') < ranked.indexOf('lib/wrapper.js'));
  assert.equal(fuzzyFilter('fb', ['fooBar', 'fabric', 'afb'], (x) => x)[0].item, 'fooBar', 'camelCase hump counts as a word start');
});

test('fuzzy: filter keeps order for an empty query, honours the limit and handles odd input', () => {
  const items = ['b', 'a', 'c'];
  assert.deepEqual(fuzzyFilter('', items, (x) => x).map((r) => r.item), items);
  assert.equal(fuzzyFilter('', Array.from({ length: 200 }, (_, i) => `f${i}`), (x) => x, 50).length, 50);
  assert.equal(fuzzyMatch('a'.repeat(100), 'a'), null);
  assert.equal(fuzzyMatch('ab', 'x'.repeat(5000) + 'ab'), null, 'text is capped for speed');
  assert.deepEqual(fuzzyMatch('  ', 'abc').positions, []);
});

test('highlightParts groups matched and unmatched runs', () => {
  assert.deepEqual(highlightParts('app.py', [0, 1, 4]), [{ text: 'ap', hit: true }, { text: 'p.', hit: false }, { text: 'p', hit: true }, { text: 'y', hit: false }]);
  assert.deepEqual(highlightParts('', []), []);
});

test('keys: parse, match and format', () => {
  const [s] = keys.parseKeys('mod+shift+p');
  assert.deepEqual(s, { key: 'p', mod: true, ctrl: false, shift: true, alt: false });
  assert.ok(keys.stepMatches({ key: 'P', ctrlKey: true, shiftKey: true }, s));
  assert.ok(keys.stepMatches({ key: 'p', metaKey: true, shiftKey: true }, s));
  assert.ok(!keys.stepMatches({ key: 'p', ctrlKey: true }, s), 'shift is required');
  assert.ok(!keys.stepMatches({ key: 'p', ctrlKey: true, shiftKey: true, altKey: true }, s));
  const [p] = keys.parseKeys('mod+p');
  assert.ok(!keys.stepMatches({ key: 'p', ctrlKey: true, shiftKey: true }, p), 'Ctrl+Shift+P is not Ctrl+P');
  const [bt] = keys.parseKeys('ctrl+`');
  assert.ok(keys.stepMatches({ key: '`', code: 'Backquote', ctrlKey: true }, bt));
  assert.ok(!keys.stepMatches({ key: '`', code: 'Backquote', metaKey: true }, bt));
  assert.equal(keys.parseKeys('mod+k z').length, 2);
  assert.equal(keys.formatKeys('mod+shift+p', false), 'Ctrl+Shift+P');
  assert.equal(keys.formatKeys('mod+shift+p', true), '⇧⌘P');
  assert.equal(keys.formatKeys('mod+k z', false), 'Ctrl+K Z');
  assert.equal(keys.formatKeys('ctrl+tab', false), 'Ctrl+Tab');
});

test('quick input text selects a mode and parses the :line suffix', () => {
  const p = keys.parseQuickInput;
  assert.deepEqual(p('>save'), { mode: 'commands', query: 'save' });
  assert.deepEqual(p('>'), { mode: 'commands', query: '' });
  assert.deepEqual(p(':42'), { mode: 'line', line: 42, col: null });
  assert.deepEqual(p(':42:7'), { mode: 'line', line: 42, col: 7 });
  assert.deepEqual(p(':'), { mode: 'line', line: null, col: null });
  assert.deepEqual(p('app.py:12'), { mode: 'files', query: 'app.py', line: 12, col: null });
  assert.deepEqual(p('src/app.py:12:3'), { mode: 'files', query: 'src/app.py', line: 12, col: 3 });
  assert.deepEqual(p('app'), { mode: 'files', query: 'app', line: null, col: null });
});

test('commands: register, execute, enable rules, recent list', () => {
  const seen = [];
  cmds.register({ id: 'a', title: 'Alpha', run: () => seen.push('a'), keys: 'mod+a' });
  cmds.register({ id: 'b', title: 'Beta', run: () => seen.push('b'), when: () => false });
  cmds.register({ id: 'c', title: 'Charlie', run: () => seen.push('c'), keys: 'mod+c', hint: true });
  assert.deepEqual(cmds.list().map((c) => c.id), ['a', 'c'], 'disabled commands are hidden and the rest is sorted');
  assert.deepEqual(cmds.bound().map((c) => c.id), ['a'], 'hint-only keys are not bound');
  assert.equal(cmds.execute('a'), true);
  assert.equal(cmds.execute('b'), false);
  assert.equal(cmds.execute('nope'), false);
  assert.deepEqual(seen, ['a']);
  assert.throws(() => cmds.register({ id: 'x' }));
  let saved = null;
  cmds.setRecent(['c', 7, 'a'], (ids) => { saved = ids; });
  assert.deepEqual(cmds.recentIds(), ['c', 'a']);
  cmds.execute('a');
  assert.deepEqual(saved, ['a', 'c']);
  assert.deepEqual(cmds.pushRecent(['x', 'y', 'z'], 'y', 3), ['y', 'x', 'z']);
  assert.equal(cmds.pushRecent(['1', '2', '3'], '4', 3).length, 3);
});

test('progress is reference counted', () => {
  const log = [];
  const p = createProgress((busy) => log.push(busy));
  p.start('search'); p.start('search');
  p.stop('search');
  assert.equal(p.busy(), true);
  p.stop('search');
  assert.equal(p.busy(), false);
  p.set('chat', true); p.set('chat', true);
  assert.equal(p.busy(), true);
  p.set('chat', false);
  assert.equal(p.busy(), false);
  p.stop('never-started');
  assert.equal(p.busy(), false);
});

test('toasts: errors stay, others close by themselves', () => {
  assert.equal(toastTimeout('error', 1000), null);
  assert.equal(toastTimeout('info'), 6000);
  assert.equal(toastTimeout('info', 3000), 3000);
  assert.ok(toastTimeout('warning') > 6000);
});
