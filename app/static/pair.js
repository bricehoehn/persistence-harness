// The page of a device that was not added yet. It asks to connect, and the owner says yes at the PC or on a device that
// is added; or it sends a code from there with a name. The code of the QR picture comes behind the # of the address,
// which no server is sent, and is taken out of the address at once.
"use strict";

const field = (id) => document.getElementById(id);
const given = /^#add=([0-9A-Za-z]{8})$/.exec(location.hash);
if (location.hash) history.replaceState(null, "", "/");
const NO_ANSWER = "No answer from the PC. Try again.";
const AGAIN = 2000;

async function send(method, path, body) {
  const answer = await fetch(path, { method, credentials: "same-origin", cache: "no-store",
    headers: body ? { "Content-Type": "application/json" } : {}, body: body && JSON.stringify(body) });
  const said = await answer.json().catch(() => ({}));
  if (!answer.ok) throw Error(said.error || "The PC did not take it. Try again.");
  return said;
}

// ---- asking

const ENDS = { refused: "The request was declined.", ended: "Nobody answered in time." };

let turn = 0;                                    // (a request that was cancelled is not followed any more)

function waiting(said) {
  const open = said?.state === "asking";
  field("connect").hidden = open;
  field("connecting").hidden = !open;
  if (open) field("number").textContent = said.number;
}

async function ask() {
  field("connect").disabled = true;
  field("asked").textContent = "";
  try { await follow(await send("POST", "/api/pair/ask", {})); }
  catch (e) { waiting(null); field("asked").textContent = e instanceof TypeError ? NO_ANSWER : e.message; }
  field("connect").disabled = false;
}

async function follow(said) {
  const mine = turn += 1;
  let silent = 0;
  while (said.state === "asking" || said.state === "allowed") {
    waiting(said);
    if (said.state === "asking") await new Promise((done) => { setTimeout(done, AGAIN); });
    try {
      if (mine !== turn) return;
      const now = await send("GET", "/api/pair/ask");
      if (mine !== turn) return;
      if (now.state === "allowed") { location.reload(); return; }
      said = now;
      silent = 0;
    } catch (e) {
      if (mine !== turn) return;
      if (!(e instanceof TypeError) || (silent += 1) > 5) throw e;          // (a phone that slept is given a moment)
      await new Promise((done) => { setTimeout(done, AGAIN); });
    }
  }
  waiting(null);
  field("asked").textContent = ENDS[said.state] || NO_ANSWER;
}

async function cancel() {
  turn += 1;
  waiting(null);
  field("connect").disabled = true;
  try { await send("POST", "/api/pair/ask", { cancel: true }); }
  catch (e) { field("asked").textContent = e instanceof TypeError ? NO_ANSWER : e.message; }
  field("connect").disabled = false;
  field("connect").focus();
}

field("connect").addEventListener("click", ask);
field("cancel").addEventListener("click", cancel);

// ---- a code

// An empty box answers with words on this page, not with the browser's own bubble.
field("pair").addEventListener("invalid", (e) => {
  e.preventDefault();
  if (e.target !== field("pair").querySelector(":invalid")) return;              // (the first one alone)
  field("said").textContent = e.target === field("code") ? "Enter the code." : "Give this device a name.";
  e.target.focus();
}, true);
field("pair").addEventListener("input", () => { field("said").textContent = ""; });

field("pair").addEventListener("submit", async (e) => {
  e.preventDefault();
  field("add").disabled = true;
  field("said").textContent = "";
  try {
    await send("POST", "/api/pair", { code: field("code").value, name: field("name").value.trim() });
    location.reload();
    return;
  } catch (fault) { field("said").textContent = fault instanceof TypeError ? NO_ANSWER : fault.message; }
  field("add").disabled = false;
});

if (given) {
  field("code").value = given[1].replace(/^.{4}/, "$&-");
  field("by-code").open = true;
  field("name").focus();
} else if (navigator.standalone || matchMedia("(display-mode: standalone)").matches) {
  ask();                                                                          // (opened as an app on the home screen)
}
