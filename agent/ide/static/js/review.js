// Pure helpers for the change-review UI (no DOM, so they can be unit tested with node).
export const REVIEW_MODES = ['supervised', 'auto'];

export function normalizeMode(value) { return REVIEW_MODES.includes(value) ? value : 'supervised'; }

/** Hunks of a pending record that still need a decision. Records in auto mode never need one. */
export function undecided(rec) {
  if (!rec || rec.status !== 'pending') return 0;
  return (rec.hunks || []).filter((hk) => !(rec.decisions || {})[String(hk.index)]).length;
}

export function pendingTotal(changes) { return (changes || []).reduce((n, c) => n + undecided(c), 0); }

export function pendingRecords(changes) { return (changes || []).filter((c) => c.status === 'pending'); }

/** Split into records to review (supervised, undecided) and the rest. Order inside each group is kept. */
export function groupChanges(changes) {
  const list = changes || [];
  return { toReview: list.filter((c) => c.status === 'pending'), rest: list.filter((c) => c.status !== 'pending') };
}

export function statusLabel(rec) {
  if (rec.status === 'pending') return `${undecided(rec)} to review`;
  if (rec.status === 'reviewed') return 'reviewed';
  return rec.mode === 'auto' ? 'applied automatically' : 'applied';
}

export function sourceLabel(rec) {
  const who = rec.role || 'agent';
  return rec.task_id && !String(rec.task_id).startsWith('chat-') ? `${who} ${rec.task_id}` : who;
}

export function describe(rec) {
  const bits = [sourceLabel(rec), `${(rec.hunks || []).length} hunk(s)`, statusLabel(rec)];
  if (rec.created) bits.push('new file');
  if (rec.committed) bits.push(`committed ${rec.committed}`);
  return bits.join(' · ');
}

/** What the diff view tells the user about committed factory writes. */
export function commitNote(rec) {
  if (!rec || !rec.committed) return null;
  return `The factory committed this file (${rec.committed}). Rejecting changes your working tree only; the commit stays in git history and the revert shows up as an uncommitted change.`;
}

/** Toast for a freshly recorded change; auto mode stays quiet. */
export function recordedToast(d) {
  if (!d || d.status !== 'pending') return null;
  return `Agent changed ${d.path}. Review it in the Changes panel.`;
}

/** Toast when a task or run ends and supervised changes are waiting. */
export function waitingToast(changes) {
  const n = pendingTotal(changes);
  return n ? `${n} change${n === 1 ? '' : 's'} waiting for your review in the Changes panel.` : null;
}

export function decisionError(err) {
  if (!err) return 'Could not save the decision.';
  if (err.code === 'conflict' || err.code === 'superseded') return `${err.message} Reload the diff.`;
  if (err.code === 'run_active') return `${err.message}.`;
  return err.message;
}
