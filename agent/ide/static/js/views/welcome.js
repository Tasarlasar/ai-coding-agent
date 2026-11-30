// Welcome page: start actions, recent actions and files, walkthrough cards. Shown on the first open of a workspace.
import { clear, h } from '../dom.js';
import { icon } from '../services/icons.js';
import * as commands from '../services/commands.js';
import { START, WALKTHROUGH, recentItems, shouldShowWelcome, toggleDone } from '../lib/welcome-logic.js';

const STARTUP_KEY = 'agentide:welcome-startup';
let persist = null;
let host = null;
let deps = { openPaths: () => [], openFile: () => {}, close: () => {} };

export const startupEnabled = () => localStorage.getItem(STARTUP_KEY) !== 'false';
export function initWelcome(p, d) { persist = p; deps = { ...deps, ...d }; }
export function wantWelcome(hasTabs) {
  return shouldShowWelcome({ seen: persist && persist.get('welcomeSeen', false), startup: startupEnabled(), hasTabs });
}
export function markSeen() { if (persist) persist.set('welcomeSeen', true); }

const run = (id) => { deps.close(); commands.execute(id); };

export function renderWelcome(el) {
  host = el;
  clear(el);
  el.classList.add('view');
  const done = new Set((persist && persist.get('walkthrough', [])) || []);
  const recent = recentItems(commands.recentIds(), (id) => { const c = commands.get(id); return c ? c.title : ''; });
  const files = deps.openPaths().slice(0, 5);
  el.append(h('div', { class: 'welcome', 'data-testid': 'welcome' },
    h('div', { class: 'row', style: 'justify-content:space-between' }, h('h1', { text: 'Welcome' }),
      h('button', { class: 'ghost', id: 'welcome-close', title: 'Close Welcome', 'aria-label': 'Close Welcome', onclick: () => deps.close() }, icon('close', 16))),
    h('div', { class: 'muted', text: 'Agent IDE: a code editor with an agent and a software factory built in.' }),
    h('div', { class: 'w-cols' },
      h('div', {}, h('h2', { text: 'Start' }), ...START.map((s) => h('button', { class: 'link', dataset: { cmd: s.command }, text: s.label, onclick: () => run(s.command) })),
        h('h2', { text: 'Recent' }),
        recent.length || files.length ? [...files.map((p) => h('button', { class: 'link', text: p, onclick: () => { deps.close(); deps.openFile(p); } })),
          ...recent.map((r) => h('button', { class: 'link', title: 'Recent action', text: r.title, onclick: () => run(r.id) }))]
          : h('div', { class: 'muted', id: 'welcome-no-recent', text: 'No recent files or actions yet.' })),
      h('div', {}, h('h2', { text: 'Walkthrough' }), ...WALKTHROUGH.map((w) => h('div', { class: 'w-card', dataset: { step: w.id } },
        h('label', { class: 'w-title' }, h('input', { type: 'checkbox', checked: done.has(w.id), 'aria-label': `Mark "${w.title}" done`, onchange: () => {
          if (persist) persist.set('walkthrough', toggleDone([...done], w.id));
          renderWelcome(host);
        } }), ` ${w.title}`),
        h('div', { class: 'muted', text: w.text }),
        h('button', { class: 'small', text: w.label, onclick: () => run(w.command) }))))),
    h('label', { class: 'w-startup' }, h('input', { type: 'checkbox', id: 'welcome-startup', checked: startupEnabled(),
      onchange: (e) => localStorage.setItem(STARTUP_KEY, e.target.checked ? 'true' : 'false') }), ' Show welcome page on startup')));
}
