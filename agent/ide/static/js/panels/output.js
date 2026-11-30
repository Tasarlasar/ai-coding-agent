// Bottom "Output" panel: one read-only channel at a time (Agent or Factory).
import { clear, h } from '../dom.js';
import { CHANNELS, clearOutput, onOutput, outputLines } from '../services/output.js';
let host = null;
let channel = 'Agent';
let box = null;
let queued = false;
function render() {
  queued = false;
  if (!host) return;
  clear(host);
  const sel = h('select', { id: 'output-channel', 'aria-label': 'Output channel', onchange: (e) => { channel = e.target.value; render(); } },
    ...CHANNELS.map((c) => h('option', { value: c, text: c, selected: c === channel })));
  host.append(h('div', { class: 'fp-bar' }, sel, h('span', { class: 'spacer' }), h('button', { class: 'small', type: 'button', text: 'Clear', onclick: () => clearOutput(channel) })));
  const lines = outputLines(channel);
  box = h('div', { class: 'log fp-log', 'data-testid': 'output-log', role: 'log', text: lines.join('\n') || `No ${channel.toLowerCase()} output yet.` });
  host.append(box);
  box.scrollTop = box.scrollHeight;
}
export function mountOutput(el) {
  host = el;
  render();
  onOutput((c) => { if (c === channel && !queued) { queued = true; requestAnimationFrame(render); } });
}
