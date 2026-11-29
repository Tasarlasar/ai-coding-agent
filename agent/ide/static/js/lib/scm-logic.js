// Pure helpers for the Source Control view.
export const LETTER = { M: 'M', A: 'A', D: 'D', R: 'R', C: 'C', T: 'T', U: 'U', '?': 'U' };
const TITLE = { M: 'Modified', A: 'Added', D: 'Deleted', R: 'Renamed', C: 'Copied', T: 'Type changed', U: 'Untracked' };
export const letterOf = (code) => LETTER[code] || code || '';
export const titleOf = (code) => TITLE[letterOf(code)] || 'Changed';
// files: [{path, index, worktree, untracked, conflict}] -> groups with display letters.
export function groups(files) {
  const staged = [], changes = [];
  for (const f of files || []) {
    if (f.conflict) { changes.push({ ...f, letter: '!', staged: false }); continue; }
    if (f.untracked) { changes.push({ ...f, letter: 'U', staged: false }); continue; }
    if (f.index) staged.push({ ...f, letter: letterOf(f.index), staged: true });
    if (f.worktree) changes.push({ ...f, letter: letterOf(f.worktree), staged: false });
  }
  const byPath = (a, b) => a.path.localeCompare(b.path);
  return { staged: staged.sort(byPath), changes: changes.sort(byPath) };
}
export function canCommit(message, stagedCount) { return stagedCount > 0 && String(message || '').trim().length > 0; }
export function discardPrompt(file) {
  const name = file.path.split('/').pop();
  return file.untracked
    ? { title: `Delete ${name}?`, body: `${file.path} is untracked. It will be deleted from disk. This is irreversible.`, ok: 'Delete File' }
    : { title: `Discard changes in ${name}?`, body: `Your changes to ${file.path} will be lost. This is irreversible.`, ok: 'Discard Changes' };
}
export const splitPath = (p) => (p.includes('/') ? [p.slice(p.lastIndexOf('/') + 1), p.slice(0, p.lastIndexOf('/'))] : [p, '']);
