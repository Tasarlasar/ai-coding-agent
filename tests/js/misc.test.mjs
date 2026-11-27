import test from 'node:test';
import assert from 'node:assert/strict';
import { load } from './helpers.mjs';
const { createStore } = await load('store.js');
const { renderMarkdown } = await load('markdown.js');

test('store merges patches, notifies and unsubscribes', () => {
  const s = createStore({ a: 1, b: 2 });
  const seen = [];
  const off = s.subscribe((st) => seen.push(st.a));
  s.set({ a: 5 });
  s.set((st) => ({ b: st.a + 1 }));
  assert.deepEqual(s.get(), { a: 5, b: 6 });
  off();
  s.set({ a: 9 });
  assert.deepEqual(seen, [5, 5]);
});
test('markdown escapes HTML and refuses script links', () => {
  const html = renderMarkdown('# T\n<script>alert(1)</script> [x](javascript:alert(1)) [ok](./a.md)');
  assert.ok(!html.includes('<script>'));
  assert.ok(!/href="javascript/i.test(html));
  assert.ok(html.includes('<a href="./a.md">ok</a>'));
  assert.ok(html.includes('<h1>T</h1>'));
});
test('markdown renders lists, tables and fenced code', () => {
  const html = renderMarkdown('- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |\n\n```\n<b>\n```');
  assert.match(html, /<ul><li>one<\/li><li>two<\/li><\/ul>/);
  assert.match(html, /<th>a<\/th>/);
  assert.match(html, /<pre><code>&lt;b&gt;<\/code><\/pre>/);
});
