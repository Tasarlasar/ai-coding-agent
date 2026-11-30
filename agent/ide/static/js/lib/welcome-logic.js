// Pure helpers for the Welcome page (no DOM).
export const WALKTHROUGH = [
  { id: 'chat', title: 'Ask the agent', text: 'Describe a change in the chat. The agent reads, edits and runs code in your workspace, asking before risky steps.', command: 'focus.agent.chat', label: 'Open Agent Chat' },
  { id: 'factory', title: 'Run the software factory', text: 'Give the factory a goal. Analyst, Architect, Developer, Tester, Debugger and Writer agents work through the SDLC with checkpoints.', command: 'view.show.run.and.factory', label: 'Open Factory' },
  { id: 'scm', title: 'Review with Source Control', text: 'See what changed, stage files, view diffs and commit from the Source Control view.', command: 'view.show.source.control', label: 'Open Source Control' },
  { id: 'settings', title: 'Pick models and limits', text: 'Choose a model per role, set the debug round limit and decide which stages need your approval.', command: 'view.show.settings', label: 'Open Settings' },
];
export const START = [
  { id: 'new', label: 'New File...', command: 'new.file' },
  { id: 'open', label: 'Open File...', command: 'go.to.file' },
  { id: 'palette', label: 'Show All Commands', command: 'show.all.commands' },
  { id: 'settings', label: 'Open Settings', command: 'view.show.settings' },
];
/** Recent command ids -> [{id, title}], skipping ids that are no longer registered. */
export function recentItems(ids, titleOf, max = 5) {
  const out = [];
  for (const id of ids || []) {
    const title = titleOf(id);
    if (title) out.push({ id, title });
    if (out.length >= max) break;
  }
  return out;
}
/** First open of a workspace (not yet seen), startup preference on, and no editors restored. */
export function shouldShowWelcome({ seen, startup, hasTabs }) { return !seen && startup !== false && !hasTabs; }
export function toggleDone(done, id) {
  const set = new Set(Array.isArray(done) ? done : []);
  if (set.has(id)) set.delete(id); else set.add(id);
  return [...set];
}
