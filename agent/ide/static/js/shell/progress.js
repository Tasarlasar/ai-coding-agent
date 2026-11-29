// The 2px activity bar under the title bar. Sources come from services/progress.js (reference counted).
import { $ } from '../dom.js';
import { createProgress } from '../services/progress.js';
export const progress = createProgress((busy) => {
  const el = $('#progress');
  if (!el) return;
  el.classList.toggle('hidden', !busy);
  el.setAttribute('aria-busy', String(busy));
});
