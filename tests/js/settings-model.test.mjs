import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const m = await load('lib/settings-model.js');
const w = await load('lib/welcome-logic.js');
const schema = m.buildSchema();
const view = { settings: { model: 'gpt', max_steps: 25, permissions: { read: 'allow', write: 'deny' } }, factory: { concurrency: 4, checkpoints: { design: true }, git_commits: false },
  roles: { Developer: { model: 'dev-m', max_steps: null } }, security: { bind: '127.0.0.1 only', protected_dirs: ['.agent', '.factory'] } };
const find = (k) => schema.find((e) => e.key === k);

test('filter: all words must match key, label or description', () => {
  assert.ok(m.filterSettings(schema, 'font size').some((e) => e.key === 'editor.fontSize'));
  assert.equal(m.filterSettings(schema, '').length, schema.length);
  assert.deepEqual(m.filterSettings(schema, 'zzzz-nothing'), []);
  const dev = m.filterSettings(schema, 'developer model');
  assert.ok(dev.every((e) => e.role === 'Developer' || /developer/i.test(e.description + e.key)));
  assert.ok(dev.some((e) => e.key === 'factory.roles.Developer.model'));
});
test('grouping keeps the section order and drops empty groups', () => {
  const g = m.groupSettings(m.filterSettings(schema, 'debug'));
  assert.deepEqual(g.map((x) => x.group), ['Factory']);
  assert.deepEqual(m.groupSettings(schema).map((x) => x.group), m.GROUPS);
});
test('highlight runs mark every query word', () => {
  const r = m.highlightRuns('Debug Rounds', 'debug round');
  assert.deepEqual(r, [{ text: 'Debug', hit: true }, { text: ' ', hit: false }, { text: 'Round', hit: true }, { text: 's', hit: false }]);
  assert.deepEqual(m.highlightRuns('abc', ''), [{ text: 'abc', hit: false }]);
});
test('current values come from the right place', () => {
  assert.equal(m.currentValue(find('permissions.write'), view), 'deny');
  assert.equal(m.currentValue(find('factory.concurrency'), view), 4);
  assert.equal(m.currentValue(find('factory.checkpoints.design'), view), true);
  assert.equal(m.currentValue(find('factory.checkpoints.coding'), view), false);
  assert.equal(m.currentValue(find('factory.roles.Developer.model'), view), 'dev-m');
  assert.equal(m.currentValue(find('factory.roles.Tester.model'), view), '');
  assert.equal(m.currentValue(find('editor.fontSize'), view, { 'editor.fontSize': 16 }), 16);
  assert.equal(m.currentValue(find('security.protected_dirs'), view), '.agent, .factory');
});
test('the API key entry never has a value', () => {
  const k = find('api_key');
  assert.equal(k.type, 'secret');
  assert.equal(m.currentValue(k, { ...view, key_set: true, api_key: 'sk-leak' }), '');
  assert.equal(m.isModified(k, ''), false);
});
test('toRequest: empty clears, range and enum are validated', () => {
  assert.deepEqual(m.toRequest(find('factory.roles.Developer.model'), '  '), { key: 'factory.roles.Developer.model', value: null });
  assert.equal(m.toRequest(find('factory.roles.Developer.max_steps'), '').value, null);
  assert.equal(m.toRequest(find('factory.debug_max_rounds'), '99'), null);
  assert.equal(m.toRequest(find('factory.debug_max_rounds'), '7').value, 7);
  assert.equal(m.toRequest(find('permissions.write'), 'maybe'), null);
  assert.equal(m.toRequest(find('max_steps'), 'abc'), null);
});
test('scopes: global-only entries are not workspace entries', () => {
  assert.deepEqual(find('model').scopes, ['global']);
  assert.deepEqual(find('factory.roles.Developer.model').scopes, ['global']);
  assert.ok(find('factory.roles.Developer.max_steps').scopes.includes('workspace'));
  assert.ok(find('editor.fontSize').scopes.includes('workspace'));
});
test('modified, checkpoint merge and editor options', () => {
  assert.equal(m.isModified(find('factory.concurrency'), 4), true);
  assert.equal(m.isModified(find('factory.concurrency'), 3), false);
  assert.deepEqual(m.checkpointRequest(view, 'coding', true).value, { design: true, coding: true });
  assert.deepEqual(m.editorOptions({ 'editor.fontSize': 99, 'editor.wordWrap': 'on', 'editor.minimap.enabled': false }), { fontSize: 13, minimap: { enabled: false }, wordWrap: 'on' });
  assert.deepEqual(m.mergePrefs({ a: 1, b: 1 }, { b: 2 }), { a: 1, b: 2 });
});
test('welcome logic', () => {
  assert.equal(w.shouldShowWelcome({ seen: false, startup: true, hasTabs: false }), true);
  assert.equal(w.shouldShowWelcome({ seen: true, startup: true, hasTabs: false }), false);
  assert.equal(w.shouldShowWelcome({ seen: false, startup: false, hasTabs: false }), false);
  assert.equal(w.shouldShowWelcome({ seen: false, startup: true, hasTabs: true }), false);
  assert.deepEqual(w.recentItems(['a', 'gone', 'b'], (id) => ({ a: 'A', b: 'B' }[id] || '')), [{ id: 'a', title: 'A' }, { id: 'b', title: 'B' }]);
  assert.deepEqual(w.toggleDone(['x'], 'y').sort(), ['x', 'y']);
  assert.deepEqual(w.toggleDone(['x'], 'x'), []);
  assert.ok(w.WALKTHROUGH.length >= 3);
});
