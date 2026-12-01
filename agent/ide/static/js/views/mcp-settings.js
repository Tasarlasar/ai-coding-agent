// MCP Servers view: per-server status badges, enable toggle, first-enable Confirm, and Retry.
// Data comes from GET /api/mcp/status; mcp_status_changed events trigger a refresh while open.
import { api } from '../api.js';
import { $, clear, h, toast } from '../dom.js';
import { icon } from '../services/icons.js';
import { store } from '../store.js';

let open = false;
let busy = false;

const BADGE = {
  connected: 'ok',
  connecting: 'info',
  'pending-confirm': 'warn',
  unconfirmed: 'warn',
  error: 'err',
  disabled: 'muted',
  disconnected: 'muted',
};

function stateBadge(state) {
  const cls = BADGE[state] || 'muted';
  return h('span', { class: `mcp-state ${cls}`, text: state.replace('-', ' ') });
}

async function act(fn, okText) {
  if (busy) return null;
  busy = true;
  try {
    const res = await fn();
    if (okText) toast(okText, 'ok', 2000);
    return res;
  } catch (e) {
    toast(e.message, 'error', 5000);
    return null;
  } finally {
    busy = false;
  }
}

function row(server, servers) {
  const enabled = server.state !== 'disabled';
  const confirmNeeded = server.state === 'pending-confirm' || server.state === 'unconfirmed';
  return h('div', { class: 'mcp-server', dataset: { name: server.name } },
    h('div', { class: 'mcp-head' },
      icon('plug', 16),
      h('strong', { text: server.name }),
      h('span', { class: 'muted', text: server.transport }),
      stateBadge(server.state),
      h('span', { class: 'spacer' }),
      confirmNeeded ? h('button', { class: 'small primary', text: 'Confirm…', title: 'Approve the first launch of this server', onclick: async () => {
        const res = await act(() => api.mcpConfirm(server.name));
        if (res && res.confirmed) { toast(`${server.name} confirmed and connected`, 'ok'); refresh(); }
        else if (res) toast('Declined; the server stays disabled', 'info', 4000);
      } }) : null,
      server.state === 'error' || server.state === 'disconnected' ? h('button', { class: 'small', text: 'Retry', title: 'Try to (re)connect', onclick: async () => {
        const res = await act(() => api.mcpRetry(server.name));
        if (res) refresh();
      } }) : null,
      h('button', { class: 'small', text: enabled ? 'Disable' : 'Enable', title: 'Toggle this server in the workspace config', onclick: async () => {
        const res = await act(() => api.mcpToggle(server.name, !enabled));
        if (res) refresh();
      } })),
    h('div', { class: 'mcp-meta', text: `${server.tool_count} tool(s)` }),
    server.last_error ? h('div', { class: 'mcp-error', role: 'note', text: server.last_error }) : null);
}

async function refresh() {
  const view = $('#view');
  if (!open || !view) return;
  let servers = [];
  try {
    servers = (await api.mcpStatus()).servers;
  } catch (e) {
    toast(e.message, 'error', 4000);
    return;
  }
  const center = view.querySelector('.mcp-list');
  if (!center) return;
  clear(center);
  if (!servers.length) {
    center.append(h('div', { class: 'muted', text: 'No MCP servers configured. Add entries to the "mcp_servers" block in this workspace\'s .agent/config.json, then reload.' }));
    return;
  }
  center.append(...servers.map((s) => row(s, servers)));
}

export function onMcpStatus() {
  if (open) refresh();
}

export function mountMcp(side, center) {
  open = true;
  clear(side);
  side.append(h('div', { class: 'view-title', text: 'MCP Servers' }),
    h('div', { class: 'muted', style: 'padding:0 10px', text: 'External tool servers. Stdio servers need one-time confirmation before their first launch.' }));
  clear(center);
  center.classList.add('view');
  const list = h('div', { class: 'mcp-list', style: 'max-width:760px;margin:0 auto;padding:12px 20px' });
  const head = h('div', { style: 'display:flex;align-items:center;gap:10px;padding:12px 20px;max-width:760px;margin:0 auto' },
    h('h2', { text: 'MCP Servers' }),
    h('span', { class: 'spacer' }),
    h('button', { class: 'small', text: 'Refresh', onclick: refresh }));
  center.append(head, list);
  refresh();
}

export function unmountMcp() {
  open = false;
}

// The side-bar collapse / view switch bookkeeping lives in main.js; this module only renders.
export function isMcpOpen() { return open; }
