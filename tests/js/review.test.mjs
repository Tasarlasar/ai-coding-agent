import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const r = await load('review.js');
const rec = (over = {}) => ({ id: 1, path: 'a.py', role: 'Developer', task_id: 'TASK-1', mode: 'supervised', status: 'pending',
  hunks: [{ index: 0 }, { index: 1 }], decisions: {}, created: false, committed: null, ...over });

test('undecided counts only pending supervised hunks', () => {
  assert.equal(r.undecided(rec()), 2);
  assert.equal(r.undecided(rec({ decisions: { 0: 'accept' } })), 1);
  assert.equal(r.undecided(rec({ status: 'applied', mode: 'auto' })), 0);
  assert.equal(r.undecided(rec({ status: 'reviewed', decisions: { 0: 'accept', 1: 'reject' } })), 0);
});
test('pendingTotal and grouping put records to review first', () => {
  const list = [rec({ id: 1 }), rec({ id: 2, status: 'applied', mode: 'auto' }), rec({ id: 3, hunks: [{ index: 0 }] })];
  assert.equal(r.pendingTotal(list), 3);
  const g = r.groupChanges(list);
  assert.deepEqual(g.toReview.map((c) => c.id), [1, 3]);
  assert.deepEqual(g.rest.map((c) => c.id), [2]);
  assert.equal(r.pendingTotal([]), 0);
});
test('labels describe status, source and commits', () => {
  assert.equal(r.statusLabel(rec()), '2 to review');
  assert.equal(r.statusLabel(rec({ status: 'applied', mode: 'auto' })), 'applied automatically');
  assert.equal(r.statusLabel(rec({ status: 'reviewed' })), 'reviewed');
  assert.equal(r.sourceLabel(rec()), 'Developer TASK-1');
  assert.equal(r.sourceLabel(rec({ role: null, task_id: 'chat-3' })), 'agent');
  assert.match(r.describe(rec({ created: true, committed: 'abc123' })), /new file · committed abc123/);
  assert.match(r.commitNote(rec({ committed: 'abc123' })), /commit stays in git history/);
  assert.equal(r.commitNote(rec()), null);
});
test('toasts: auto mode is quiet, supervised asks for review', () => {
  assert.equal(r.recordedToast({ status: 'applied', path: 'x' }), null);
  assert.match(r.recordedToast({ status: 'pending', path: 'x.py' }), /Review it/);
  assert.equal(r.waitingToast([]), null);
  assert.match(r.waitingToast([rec()]), /2 changes waiting/);
  assert.match(r.waitingToast([rec({ hunks: [{ index: 0 }] })]), /1 change waiting/);
});
test('decision errors are explained', () => {
  assert.match(r.decisionError({ code: 'conflict', message: 'changed' }), /Reload the diff/);
  assert.match(r.decisionError({ code: 'run_active', message: 'a factory run is still going' }), /still going/);
  assert.equal(r.decisionError(null), 'Could not save the decision.');
});
test('normalizeMode only allows the two modes', () => {
  assert.equal(r.normalizeMode('auto'), 'auto');
  assert.equal(r.normalizeMode('yolo'), 'supervised');
});
