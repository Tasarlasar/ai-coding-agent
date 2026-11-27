import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const s = await load('settings-logic.js');

test('empty text clears a role field, non-empty is trimmed', () => {
  assert.equal(s.textValue('   '), null);
  assert.equal(s.textValue(' gpt-4o '), 'gpt-4o');
  const clear = s.roleFieldSave('Developer', 'model', '');
  assert.deepEqual([clear.key, clear.value], ['factory.roles.Developer.model', null]);
  assert.match(clear.message, /cleared/);
  assert.match(s.roleFieldSave('Developer', 'model', 'x').message, /saved/);
});
test('numbers: empty clears, junk is invalid', () => {
  assert.equal(s.numberValue(''), null);
  assert.equal(s.numberValue('12'), 12);
  assert.equal(s.numberValue('abc'), undefined);
  assert.equal(s.roleFieldSave('Reviewer', 'max_steps', 'abc'), null);
  assert.equal(s.roleFieldSave('Reviewer', 'max_steps', '').value, null);
  assert.equal(s.roleFieldSave('Reviewer', 'max_steps', '20').value, 20);
});
test('limit keys: factory limits are prefixed', () => {
  assert.equal(s.limitSave('concurrency', '4', true).key, 'factory.concurrency');
  assert.equal(s.limitSave('max_steps', '', false).value, null);
  assert.equal(s.limitSave('max_steps', 'x'), null);
});
