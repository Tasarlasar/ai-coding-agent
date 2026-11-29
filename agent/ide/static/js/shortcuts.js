// Global keyboard shortcuts. Ignores key events during IME composition.
import { modalOpen } from './dom.js';

export function installShortcuts(actions) {
  window.addEventListener('keydown', (e) => {
    if (e.isComposing || e.keyCode === 229) return;
    const mod = e.ctrlKey || e.metaKey;
    const key = e.key.toLowerCase();
    if (mod && !e.shiftKey && key === 's') { e.preventDefault(); actions.save(); }
    else if (mod && !e.shiftKey && key === 'p') { e.preventDefault(); actions.quickOpen(); }
    else if (mod && e.shiftKey && key === 'p') { e.preventDefault(); actions.commands(); }
    else if (e.ctrlKey && (e.key === '`' || e.code === 'Backquote')) { e.preventDefault(); actions.terminal(); }
    else if (mod && !e.shiftKey && key === 'b') { e.preventDefault(); actions.toggleSide(); }
    else if (mod && !e.shiftKey && key === 'j') { e.preventDefault(); actions.togglePanel(); }
    else if (mod && !e.shiftKey && key === 'l') { e.preventDefault(); actions.focusChat(); }
    else if (e.key === 'Escape' && !modalOpen() && document.activeElement && document.activeElement.id === 'chat-input') actions.stop();
  });
}
