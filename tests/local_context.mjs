import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";

const source = readFileSync(new URL("../ui/static/run.js", import.meta.url), "utf8");
let server, sent, control;
function el(tag, attrs, ...children) {
  return {tag, ...attrs, children, append(node) { this.children.push(node); }, replaceChildren(...kids) { this.children = kids; },
          replaceWith(node) { control = node; }, focus() {}};
}
const page = vm.createContext({ URLSearchParams, el, num: String, thousands: String,
  diskSize: String, api: async () => server, askFirst: async () => true,
  post: async (path, data) => { sent = {path, data}; } });
vm.runInContext(source, page);
const sizes = page.contextChoice("context", { value:32768, least:32768, most:2147483647, external:true },
    n => { sent=n; }, () => { sent="refused"; });
assert.deepEqual(sizes.children.map(o=>o.value),[32768,65536,131072,"other"]);
assert.match(sizes.children[1].text,/64K/);
sizes.value="other";
sizes.onchange();
control.value="65536.5";
control.onchange();
assert.equal(sent,"refused");
control.value="91001";
control.onchange();
assert.equal(sent,91001);
async function state(editable=true, handover=false) {
  const box=page.serverContext({id:"r", revision:"rev"},65536,editable,handover);
  await new Promise(resolve => setImmediate(resolve));
  return box.children;
}
server={loaded:32768,trained:1048576,each:4352,free:1000};
const [note,row] = await state();
assert.match(note.textContent,/32768.*1048576.*65536.*memory/);
assert.equal(row.children.length,1);
server.loaded=65536;
await row.children[0].onclick();
assert.doesNotMatch(note.textContent,/reload it/);
server={loaded:32768,trained:32768,managed:true};
assert.match((await state())[0].textContent,/exceeds the training context/);
assert.equal((await state(false))[1].children.length,1);
assert.equal((await state(true,true))[1].children.length,1);
const [,buttons]=await state();
await buttons.children[1].onclick();
assert.equal(sent.path,"/api/models/context-restart");
assert.equal(sent.data.size,65536);
server={loaded:null,trained:null};
assert.match((await state())[0].textContent,/unknown/);
console.log("Context controls, custom values, pressure, reload and restart checks passed.");
