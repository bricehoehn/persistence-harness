// Run with node tests/folded.mjs. No model, archive or browser required.
import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";

const source = readFileSync(new URL("../ui/static/base.js", import.meta.url), "utf8");
const code = source.slice(source.indexOf("async function expandText"), source.indexOf("function thumbs"));
let fetchItem;
const el = () => ({
  children: [],
  append(child) { this.children.push(child); },
  setAttribute(key, value) { this[key] = value; },
  addEventListener(name, handler) { this[name] = handler; }
});
const folded = vm.runInNewContext(code + "\nfolded", {
  el, num: String, api: () => fetchItem()
});
async function roundTrip(text, lines, hidden, cut = false) {
  const item = { id: 27, text: cut ? text.slice(0, 4000) : text, length: [...text].length, cut };
  fetchItem = () => ({ id: item.id, text, cut: false });
  const [pre, button] = folded(item, lines).children;
  if (!hidden) {
    assert.equal(button, undefined);
    assert.equal(pre.textContent, text);
    return;
  }
  const preview = pre.textContent;
  assert.equal([...preview.slice(0, -2)].length, item.length - hidden);
  const expected = 'show ' + hidden + ' more character' + (hidden === 1 ? '' : 's');
  assert.equal(button.textContent, expected);
  assert.equal(button['aria-expanded'], 'false');
  await button.click();
  assert.equal(button.textContent, 'show less');
  assert.equal(button['aria-expanded'], 'true');
  assert.equal(pre.textContent, text);
  await button.click();
  assert.equal(pre.textContent, preview);
  assert.equal(button.textContent, expected);
}
await roundTrip('a'.repeat(742), 3, 82);
await roundTrip('a'.repeat(660), 3, 0);
await roundTrip('a'.repeat(660) + '\n', 3, 0);
await roundTrip('🔥'.repeat(660) + 'x', 3, 1);
await roundTrip("a\nb\nc   \nd", 3, 5);
await roundTrip('a'.repeat(3200), 14, 0);
await roundTrip('a'.repeat(5000), 14, 3800, true);
await roundTrip('a'.repeat(14000), 400, 10000, true);
const [, retry] = folded({id: 27, text: "short", length: 5000, cut: true}, 3).children;
fetchItem = () => { throw new Error("Offline"); };
await retry.click();
assert.match(retry.textContent, /Retry/);
assert.equal(retry.disabled, false);
fetchItem = () => ({id: 27, text: "a".repeat(5000), cut: false});
await retry.click();
assert.equal(retry.textContent, "show less");
console.log("9 folded text checks passed");
