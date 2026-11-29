import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const L = await load('lib/explorer-logic.js');
const { createFsWatch } = await load('services/fswatch.js');
const { fileIconSpec, folderIconSpec } = await load('services/icons.js');
test('validateName rejects empty, slashes, dots, NUL and duplicates', () => {
  assert.ok(L.validateName(''));
  assert.ok(L.validateName('   '));
  assert.ok(L.validateName('a/b'));
  assert.ok(L.validateName('a\\b'));
  assert.ok(L.validateName('..'));
  assert.ok(L.validateName('.'));
  assert.ok(L.validateName('a\0b'));
  assert.ok(L.validateName('x'.repeat(256)));
  assert.ok(L.validateName('a.py', ['a.py']));
  assert.equal(L.validateName('.env'), null);
  assert.equal(L.validateName(' ok.py ', ['b.py']), null);
});
test('rename selection excludes the extension but keeps dotfiles whole', () => {
  assert.deepEqual(L.renameSelection('app.test.py'), [0, 8]);
  assert.deepEqual(L.renameSelection('README'), [0, 6]);
  assert.deepEqual(L.renameSelection('.gitignore'), [0, 10]);
});
test('dropTarget refuses self, descendants, same parent, protected sources and readonly targets', () => {
  assert.equal(L.dropTarget('a/f.txt', 'b'), 'b/f.txt');
  assert.equal(L.dropTarget('a/f.txt', '.'), 'f.txt');
  assert.equal(L.dropTarget('a', 'a'), null);
  assert.equal(L.dropTarget('a', 'a/b'), null);
  assert.equal(L.dropTarget('a/f.txt', 'a'), null);
  assert.equal(L.dropTarget('ab', 'a'), 'a/ab');
  assert.equal(L.dropTarget('.factory/x', 'b'), null);
  assert.equal(L.dropTarget('f', 'b', true), null);
  assert.equal(L.dropTarget('.', 'b'), null);
});
test('retarget maps the path and its children only', () => {
  assert.equal(L.retarget('a/b/c.py', 'a/b', 'x/b'), 'x/b/c.py');
  assert.equal(L.retarget('a/bc', 'a/b', 'x'), 'a/bc');
  assert.deepEqual([...L.retargetSet(new Set(['.', 'a', 'a/b', 'c']), 'a', 'z')].sort(), ['.', 'c', 'z', 'z/b']);
  assert.deepEqual([...L.retargetSet(new Set(['.', 'a', 'a/b', 'c']), 'a', null)].sort(), ['.', 'c']);
});
test('visibleRows follows expanded folders in order', () => {
  const cache = new Map([['.', [{ name: 'a', type: 'dir' }, { name: 'z.txt', type: 'file' }]], ['a', [{ name: 'b.py', type: 'file', readonly: true }]]]);
  assert.deepEqual(L.visibleRows(cache, new Set(['.'])).map((r) => r.path), ['a', 'z.txt']);
  assert.deepEqual(L.visibleRows(cache, new Set(['.', 'a'])).map((r) => r.path), ['a', 'a/b.py', 'z.txt']);
});
test('sanitizeExpanded drops absolute, traversal and non-string entries', () => {
  assert.deepEqual(L.sanitizeExpanded(['/etc', '../x', 'a/../b', 5, 'ok', 'ok']), ['.', 'ok']);
  assert.deepEqual(L.sanitizeExpanded('nope'), ['.']);
});
test('file icons by extension and special names', () => {
  assert.deepEqual(fileIconSpec('app.py'), { glyph: 'code', color: 'py' });
  assert.deepEqual(fileIconSpec('package.json'), { glyph: 'package', color: 'js' });
  assert.deepEqual(fileIconSpec('README.md'), { glyph: 'markdown', color: 'readme' });
  assert.deepEqual(fileIconSpec('.gitignore'), { glyph: 'git', color: 'git' });
  assert.deepEqual(fileIconSpec('Dockerfile'), { glyph: 'config', color: 'docker' });
  assert.deepEqual(fileIconSpec('weird.unknown'), { glyph: 'file', color: 'text' });
  assert.deepEqual(folderIconSpec('tests', true), { glyph: 'folder-open', color: 'tests' });
  assert.deepEqual(folderIconSpec('misc', false), { glyph: 'folder', color: 'folder' });
});
test('fswatch polls, reports changes, slows when hidden and pauses offline', async () => {
  const timers = [];
  let vis = true, on = true, token = 0;
  const seen = [];
  const calls = [];
  const w = createFsWatch({
    poll: async (since, dirs) => { calls.push([since, dirs]); token += 1; return { token, changed: token === 2 ? ['a'] : [] }; },
    getDirs: () => ['.', 'a'], onChanged: (d) => seen.push(d), visible: () => vis, online: () => on,
    setTimer: (fn, ms) => { timers.push(ms); return timers.length; }, clearTimer: () => {},
  });
  w.start();
  await w.tick();
  await w.tick();
  assert.deepEqual(seen, [['a']]);
  assert.deepEqual(calls[1], [1, ['.', 'a']]);
  vis = false; await w.tick();
  assert.equal(timers.at(-1), 5000);
  on = false; const n = calls.length; await w.tick();
  assert.equal(calls.length, n);
  w.stop();
  await w.tick();
  assert.equal(calls.length, n);
});
