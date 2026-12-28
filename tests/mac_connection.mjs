import { readFileSync } from "node:fs";
import assert from "node:assert/strict";
import vm from "node:vm";
const source = readFileSync(new URL("../ui/static/connection.js", import.meta.url), "utf8");
const context = vm.createContext({
  location: { hostname: "127.0.0.1", origin: "http://127.0.0.1:8771" },
  navigator: { userAgent: "Mozilla/5.0 (Macintosh) AppleWebKit" }
});
vm.runInContext(source, context);
const expired = () => context.connectionTrouble({ access: "key" });
assert.match(expired().words, /Reconnect to Harness .*⌘R/);
assert.equal(expired().now, true);
assert.doesNotMatch(context.connectionTrouble({ access: "key" }, false).words, /⌘R/);
context.location.origin = "http://127.0.0.1:8772";
assert.match(expired().words, /Reconnect to Harness .*⌘R/);
context.location.origin = "http://127.0.0.1:8770";
assert.doesNotMatch(expired().words, /⌘R/);
context.location.origin = "http://127.0.0.1:8771";
context.navigator.userAgent = "Mozilla/5.0 (Windows NT 10.0)";
assert.doesNotMatch(expired().words, /⌘R/);
console.log("Window session messages passed");
