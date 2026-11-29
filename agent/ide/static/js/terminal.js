// Integrated terminal: xterm.js over /ws/terminal. The shell runs on the server, in the workspace.
import { $, clear, h, toast } from './dom.js';
import { readXtermTheme } from './services/themes.js';
import { store } from './store.js';

let term = null;
let fit = null;
let socket = null;

function size() {
  try { fit.fit(); } catch (e) { /* not visible yet */ }
  return { cols: term.cols || 80, rows: term.rows || 24 };
}

export function terminalOpen() { return socket !== null && socket.readyState <= 1; }

export function openTerminal() {
  const host = clear($('#panel-terminal'));
  if (!store.get().workspace.platform_pty) {
    host.append(h('div', { class: 'empty', text: 'The integrated terminal needs macOS or Linux.' }));
    return;
  }
  if (typeof window.Terminal !== 'function') {
    host.append(h('div', { class: 'empty', text: 'The terminal library did not load.' }));
    return;
  }
  term = new window.Terminal({ cursorBlink: true, fontSize: 13, fontFamily: 'Menlo, Monaco, "Cascadia Code", "SF Mono", Consolas, "DejaVu Sans Mono", "Courier New", monospace', theme: readXtermTheme() });
  fit = new window.FitAddon.FitAddon();
  term.loadAddon(fit);
  const mount = h('div', { style: 'height:100%' });
  host.append(mount);
  term.open(mount);
  const { cols, rows } = size();
  socket = new WebSocket(`ws://${location.host}/ws/terminal?cols=${cols}&rows=${rows}`);
  socket.addEventListener('message', (m) => {
    let f;
    try { f = JSON.parse(m.data); } catch (e) { return; }
    if (f.t === 'o') term.write(f.d);
    else if (f.t === 'x') term.write(`\r\n[process exited${f.code === null ? '' : ' with code ' + f.code}]\r\n`);
    else if (f.t === 'n') term.write('\r\n[input rate limited]\r\n');
  });
  socket.addEventListener('close', () => { socket = null; showRestart(); });
  socket.addEventListener('error', () => toast('Terminal could not open. The shell permission may be set to deny, or the request was not approved.', 'error'));
  term.onData((d) => { if (socket && socket.readyState === 1) socket.send(JSON.stringify({ t: 'i', d })); });
  new ResizeObserver(() => {
    if (!socket || socket.readyState !== 1) return;
    const s = size();
    socket.send(JSON.stringify({ t: 'r', cols: s.cols, rows: s.rows }));
  }).observe(host);
  term.focus();
}

function showRestart() {
  const host = $('#panel-terminal');
  const bar = h('div', { style: 'position:absolute;right:10px;top:6px' },
    h('button', { class: 'small', text: 'New terminal', onclick: () => openTerminal() }));
  host.append(bar);
}

export function setTerminalTheme() { if (term) term.options.theme = readXtermTheme(); }
export function focusTerminal() { if (term) term.focus(); }
