import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const t = await load('lib/tabs-logic.js');
const e = await load('lib/editor-logic.js');
const paths = (s, gid = s.activeGroup) => t.groupOf(s, gid).tabs.map((x) => x.path);
test('a preview tab is replaced by the next preview and pinned by a normal open', () => {
  let s = t.openTab(t.emptyState(), 1, 'a.py', { preview: true });
  s = t.openTab(s, 1, 'b.py', { preview: true });
  assert.deepEqual(paths(s), ['b.py']);
  s = t.openTab(s, 1, 'b.py');
  assert.equal(t.groupOf(s, 1).tabs[0].preview, false);
  s = t.openTab(s, 1, 'c.py', { preview: true });
  assert.deepEqual(paths(s), ['b.py', 'c.py']);
  s = t.pinTab(s, 1, 'c.py');
  s = t.openTab(s, 1, 'd.py', { preview: true });
  assert.deepEqual(paths(s), ['b.py', 'c.py', 'd.py']);
});
test('closing the active tab activates a neighbour and the last close leaves an empty group', () => {
  let s = ['a', 'b', 'c'].reduce((acc, p) => t.openTab(acc, 1, p), t.emptyState());
  s = t.activateTab(s, 1, 'b');
  s = t.closeTab(s, 1, 'b');
  assert.equal(t.activePath(s), 'c');
  s = t.closeTab(s, 1, 'c');
  assert.equal(t.activePath(s), 'a');
  s = t.closeTab(s, 1, 'a');
  assert.equal(t.activePath(s), null);
  assert.equal(s.groups.length, 1);
});
test('close others, to the right and saved pick the right tabs', () => {
  const s = ['a', 'b', 'c', 'd'].reduce((acc, p) => t.openTab(acc, 1, p), t.emptyState());
  assert.deepEqual(t.othersOf(s, 1, 'b'), ['a', 'c', 'd']);
  assert.deepEqual(t.rightOf(s, 1, 'b'), ['c', 'd']);
  assert.deepEqual(t.savedOf(s, 1, (p) => p === 'c'), ['a', 'b', 'd']);
  assert.deepEqual(paths(t.closeMany(s, 1, t.rightOf(s, 1, 'b'))), ['a', 'b']);
});
test('reordering inside a group uses the insertion index of the original list', () => {
  const s = ['a', 'b', 'c'].reduce((acc, p) => t.openTab(acc, 1, p), t.emptyState());
  assert.deepEqual(paths(t.moveTab(s, 1, 'a', 1, 3)), ['b', 'c', 'a']);
  assert.deepEqual(paths(t.moveTab(s, 1, 'c', 1, 0)), ['c', 'a', 'b']);
  assert.deepEqual(paths(t.moveTab(s, 1, 'b', 1, 1)), ['a', 'b', 'c']);
});
test('split clones the active tab into a new focused group and caps the group count', () => {
  let s = t.openTab(t.emptyState(), 1, 'a.py');
  s = t.splitGroup(s, 1, 'right');
  assert.equal(s.groups.length, 2);
  assert.equal(s.orientation, 'row');
  assert.equal(s.activeGroup, 2);
  assert.deepEqual(paths(s, 2), ['a.py']);
  assert.equal(t.splitGroup(t.emptyState(), 1, 'down').groups.length, 1, 'nothing to clone in an empty group');
  for (let i = 0; i < 10; i += 1) s = t.splitGroup(s, s.activeGroup, 'down');
  assert.equal(s.groups.length, t.MAX_GROUPS);
  assert.equal(s.orientation, 'col');
});
test('moving the last tab out of a group removes the group', () => {
  let s = t.openTab(t.emptyState(), 1, 'a.py');
  s = t.openTab(s, 1, 'b.py');
  s = t.splitGroup(s, 1, 'right');            // group 2 shows b.py
  s = t.closeTab(s, 2, 'b.py');
  assert.equal(s.groups.length, 1);
  assert.equal(s.activeGroup, 1);
  s = t.splitGroup(s, 1, 'right');
  s = t.moveTab(s, s.activeGroup, 'b.py', 1, 0);
  assert.equal(s.groups.length, 1);
  assert.deepEqual(paths(s, 1), ['b.py', 'a.py']);
});
test('cycling tabs and focusing groups wrap around', () => {
  let s = ['a', 'b', 'c'].reduce((acc, p) => t.openTab(acc, 1, p), t.emptyState());
  assert.equal(t.activePath(t.cycleTab(s, 1)), 'a');
  assert.equal(t.activePath(t.cycleTab(s, -1)), 'b');
  s = t.splitGroup(s, 1, 'right');
  assert.equal(t.focusGroupNumber(s, 1).activeGroup, 1);
  assert.equal(t.focusGroupNumber(s, 5).activeGroup, s.activeGroup);
});
test('retarget and close-under follow explorer renames and deletes', () => {
  let s = ['src/a.py', 'src/b.py', 'x.py'].reduce((acc, p) => t.openTab(acc, 1, p), t.emptyState());
  s = t.retargetPaths(s, 'src', 'lib');
  assert.deepEqual(paths(s), ['lib/a.py', 'lib/b.py', 'x.py']);
  s = t.closePathsUnder(s, 'lib');
  assert.deepEqual(paths(s), ['x.py']);
  assert.equal(t.activePath(s), 'x.py');
});
test('serialize and restore round trip, drop missing files and survive garbage', () => {
  let s = ['a.py', 'b.py'].reduce((acc, p) => t.openTab(acc, 1, p), t.emptyState());
  s = t.splitGroup(s, 1, 'down');
  const back = t.restore(JSON.parse(JSON.stringify(t.serialize(s))));
  assert.equal(back.groups.length, 2);
  assert.equal(back.orientation, 'col');
  assert.equal(t.activePath(back), 'b.py');
  const trimmed = t.restore(t.serialize(s), (p) => p !== 'b.py');
  assert.deepEqual(paths(trimmed, trimmed.groups[0].id), ['a.py']);
  for (const bad of [null, 5, 'x', { v: 2 }, { v: 1, groups: 'no' }, { v: 1, groups: [{ tabs: [{ path: 3 }] }] }]) {
    assert.equal(t.restore(bad).groups[0].tabs.length, 0);
  }
  const dup = t.restore({ v: 1, groups: [{ tabs: [{ path: 'a', preview: true }, { path: 'a' }, { path: 'b', preview: true }], active: 'zzz' }] });
  assert.deepEqual(paths(dup, dup.activeGroup), ['a', 'b']);
  assert.equal(t.activePath(dup), 'a');
  assert.equal(dup.groups[0].tabs[1].preview, false, 'only one preview tab survives');
});
test('breadcrumbs, status labels and key routing', () => {
  assert.deepEqual(e.breadcrumbs('src/pkg/a.py').map((c) => c.path), ['src', 'src/pkg', 'src/pkg/a.py']);
  assert.equal(e.breadcrumbs('src/a.py')[1].isFile, true);
  assert.equal(e.cursorLabel({ lineNumber: 3, column: 7 }), 'Ln 3, Col 7');
  assert.equal(e.cursorLabel({ lineNumber: 3, column: 7 }, 4), 'Ln 3, Col 7 (4 selected)');
  assert.equal(e.cursorLabel({ lineNumber: 1, column: 1 }, 0, 3), 'Ln 1, Col 1 (3 selections)');
  assert.equal(e.eolLabel('a\r\nb'), 'CRLF');
  assert.equal(e.eolLabel('a\nb'), 'LF');
  assert.equal(e.languageLabel('python'), 'Python');
  assert.equal(e.languageLabel(''), 'Plain Text');
  assert.equal(e.agentLabel('weird'), 'Agent idle');
  const k = (o) => ({ key: '', ctrl: false, meta: false, shift: false, alt: false, ...o });
  assert.equal(e.keyAction(k({ key: 'Tab', ctrl: true }), false), 'nextTab');
  assert.equal(e.keyAction(k({ key: 'Tab', ctrl: true, shift: true }), false), 'prevTab');
  assert.equal(e.keyAction(k({ key: 'w', ctrl: true }), false), 'closeTab');
  assert.equal(e.keyAction(k({ key: 'w', meta: true }), true), 'closeTab');
  assert.equal(e.keyAction(k({ key: 'w', ctrl: true }), true), 'closeTab');
  assert.equal(e.keyAction(k({ key: '\\', meta: true }), true), 'splitRight');
  assert.equal(e.keyAction(k({ key: 'w', ctrl: true, shift: true })), null);
  assert.equal(e.keyAction(k({ key: 'g', ctrl: true }), false), 'gotoLine');
  assert.equal(e.keyAction(k({ key: '2', ctrl: true }), false), 'focusGroup2');
  assert.equal(e.keyAction(k({ key: 'x', ctrl: true }), false), null);
});
