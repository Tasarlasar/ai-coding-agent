// Event WebSocket with request/ack tracking and reconnect (0.5 s, 1 s, 2 s ... capped at 10 s).
export function createSocket({ onEvent, onSnapshot, onStatus }) {
  let socket = null;
  let attempt = 0;
  let counter = 0;
  const pending = new Map();
  let closedByUs = false;

  function connect() {
    onStatus('connecting');
    socket = new WebSocket(`ws://${location.host}/ws`);
    socket.addEventListener('open', () => {
      attempt = 0;
      onStatus('open');
      send('hello', {}).catch(() => {});
    });
    socket.addEventListener('message', (m) => {
      let frame;
      try { frame = JSON.parse(m.data); } catch (e) { return; }
      if (frame.kind === 'event') onEvent(frame.event);
      else if (frame.kind === 'snapshot') onSnapshot(frame.data);
      else if (frame.kind === 'ack' || frame.kind === 'error') {
        const p = pending.get(frame.id);
        if (!p) return;
        pending.delete(frame.id);
        if (frame.kind === 'ack') p.resolve(frame);
        else { const err = new Error(frame.message || frame.code); err.code = frame.code; p.reject(err); }
      }
    });
    socket.addEventListener('close', () => {
      for (const p of pending.values()) { const err = new Error('connection lost'); err.code = 'closed'; p.reject(err); }
      pending.clear();
      onStatus('closed');
      if (closedByUs) return;
      const delay = Math.min(10000, 500 * 2 ** attempt);
      attempt += 1;
      setTimeout(connect, delay);
    });
  }

  function send(type, data) {
    return new Promise((resolve, reject) => {
      if (!socket || socket.readyState !== WebSocket.OPEN) {
        const err = new Error('Not connected. Reconnecting...'); err.code = 'closed'; reject(err); return;
      }
      counter += 1;
      const id = `c${counter}`;
      pending.set(id, { resolve, reject });
      socket.send(JSON.stringify({ id, type, data: data || {} }));
    });
  }

  connect();
  return { send, close() { closedByUs = true; if (socket) socket.close(); } };
}
