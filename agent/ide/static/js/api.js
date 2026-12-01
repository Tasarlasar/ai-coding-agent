// fetch wrapper: same-origin, JSON in and out, readable errors. No secrets are ever logged here.
export class ApiError extends Error {
  constructor(status, code, message, data) {
    super(message);
    this.status = status; this.code = code; this.data = data;
  }
}

function explain(status) {
  if (status === 401) return 'Session expired. Restart the IDE to get a new link.';
  if (status === 403) return 'The server refused this request.';
  if (status === 413) return 'That is too large to send.';
  if (status === 429) return 'Too many requests. Wait a moment.';
  return `Request failed (${status}).`;
}

async function request(method, url, body, signal) {
  const opt = { method, headers: {}, credentials: 'same-origin', signal };
  if (body !== undefined) {
    opt.headers['Content-Type'] = 'application/json';
    opt.body = JSON.stringify(body);
  }
  let res;
  try {
    res = await fetch(url, opt);
  } catch (e) {
    if (e && e.name === 'AbortError') throw e;
    throw new ApiError(0, 'network', 'Cannot reach the IDE server. Is it still running?');
  }
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok) throw new ApiError(res.status, (data && data.error) || 'error', (data && data.message) || explain(res.status), data);
  return data;
}

const q = (params) => '?' + new URLSearchParams(params).toString();

export const api = {
  workspace: () => request('GET', '/api/workspace'),
  tree: (path, hidden) => request('GET', '/api/tree' + q({ path, hidden: hidden ? '1' : '0' })),
  readFile: (path) => request('GET', '/api/file' + q({ path })),
  saveFile: (path, content, ifMatch) => request('PUT', '/api/file', { path, content, if_match: ifMatch }),
  create: (path, kind) => request('POST', '/api/fs/create', { path, kind }),
  rename: (from, to) => request('POST', '/api/fs/rename', { from, to }),
  remove: (path) => request('DELETE', '/api/fs' + q({ path })),
  fsChanged: (since, dirs) => request('GET', '/api/fs/changed' + q({ since: String(since), dirs: dirs.join(',') })),
  changes: () => request('GET', '/api/changes'),
  change: (id) => request('GET', `/api/changes/${id}`),
  acceptAll: (ids) => request('POST', '/api/changes/accept_all', ids ? { ids } : {}),
  decide: (id, decisions) => request('POST', `/api/changes/${id}/hunks`, { decisions }),
  settings: () => request('GET', '/api/settings'),
  saveSetting: (scope, key, value) => request('PUT', '/api/settings', { scope, key, value }),
  clearSetting: (scope, key) => request('DELETE', '/api/settings' + q({ scope, key })),
  settingsRaw: (scope) => request('GET', '/api/settings/raw' + q({ scope })),
  saveKey: (key) => request('POST', '/api/settings/api_key', { key }),
  honor: (honor) => request('POST', '/api/settings/honor_loosening', { honor }),
  runs: () => request('GET', '/api/factory/runs'),
  run: (id) => request('GET', `/api/factory/runs/${encodeURIComponent(id)}`),
  activity: (params) => request('GET', '/api/activity' + q(params || {})),
  listFiles: () => request('GET', '/api/files/list'),
  search: (params, signal) => request('GET', '/api/search' + q(params), undefined, signal),
  usage: () => request('GET', '/api/usage'),
  models: () => request('GET', '/api/models'),
  artifact: (run, name) => request('GET', `/api/factory/runs/${encodeURIComponent(run)}/artifact` + q({ name })),
  gitStatus: () => request('GET', '/api/git/status'),
  gitDiff: (path, staged) => request('GET', '/api/git/diff' + q({ path, staged: staged ? '1' : '0' })),
  gitStage: (paths) => request('POST', '/api/git/stage', { paths }),
  gitUnstage: (paths) => request('POST', '/api/git/unstage', { paths }),
  gitCommit: (message) => request('POST', '/api/git/commit', { message }),
  gitDiscard: (paths) => request('POST', '/api/git/discard', { paths, confirm: true }),
  checkPython: (text) => request('POST', '/api/check/python', { text }),
  mcpStatus: () => request('GET', '/api/mcp/status'),
  mcpToggle: (name, enabled) => request('POST', '/api/mcp/toggle', { name, enabled }),
  mcpConfirm: (name) => request('POST', '/api/mcp/confirm', { name }),
  mcpRetry: (name) => request('POST', '/api/mcp/retry', { name }),
  skillList: () => request('GET', '/api/skills'),
  skillGet: (name) => request('GET', `/api/skills/${encodeURIComponent(name)}`),
  skillPin: (name) => request('POST', `/api/skills/${encodeURIComponent(name)}/pin`),
  skillUnpin: (name) => request('DELETE', `/api/skills/${encodeURIComponent(name)}/pin`),
  hooks: () => request('GET', '/api/hooks'),
};
