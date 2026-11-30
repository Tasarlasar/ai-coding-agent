// Bottom "Factory" panel: run state, debug-round counter, pause/continue/stop and the live event log.
import { clear, h } from '../dom.js';
import { continueRun, debugPillEl, onFactoryChange, pauseRun, stopRun } from '../factory.js';
import { controls, runStatus } from '../lib/factory-logic.js';
import { store } from '../store.js';
let host = null;
let logBox = null;
let queued = false;
function render() {
  queued = false;
  if (!host) return;
  const f = store.get().factory;
  const ctl = controls(f);
  const stick = !logBox || logBox.scrollTop + logBox.clientHeight >= logBox.scrollHeight - 8;
  clear(host);
  host.append(h('div', { class: 'fp-bar' },
    h('strong', { text: f.runId ? `run ${f.runId}` : 'No factory run' }),
    f.runId ? h('span', { class: 'muted', 'data-testid': 'fp-state', text: f.paused ? 'paused' : runStatus(f.state, f.live) === 'running' ? 'running' : f.state }) : null,
    f.runId ? debugPillEl(f) : null, h('span', { class: 'spacer' }),
    h('button', { class: 'small', id: 'fp-pause', type: 'button', text: 'Pause', disabled: !ctl.pause, onclick: pauseRun }),
    h('button', { class: 'small', id: 'fp-continue', type: 'button', text: 'Continue', disabled: !ctl.resume, onclick: continueRun }),
    h('button', { class: 'small', id: 'fp-stop', type: 'button', text: 'Stop', disabled: !ctl.stop, onclick: stopRun })));
  logBox = h('div', { class: 'log fp-log', 'data-testid': 'factory-log', role: 'log', text: f.log.join('\n') || 'No events yet. Open Run and Factory to start a run.' });
  host.append(logBox);
  if (stick) logBox.scrollTop = logBox.scrollHeight;
}
export function mountFactoryPanel(el) {
  host = el;
  render();
  onFactoryChange(() => { if (!queued) { queued = true; requestAnimationFrame(render); } });
}
export function refreshFactoryPanel() { render(); }
