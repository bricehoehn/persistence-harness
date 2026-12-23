// The page of a view-only access: one answer every few seconds, shown as text. It sends nothing.
"use strict";

const at = (id) => document.getElementById(id);
const EVERY = 5000, HIDDEN = 30000;
const number = (n) => (typeof n === "number" ? n.toLocaleString() : "–");
const moment = (ts) => (ts ? new Date(ts * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "–");
const View = { failures: 0, timer: 0, asking: false };

function made(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) if (k === "text") node.textContent = v; else node.setAttribute(k, v);
  node.append(...children);
  return node;
}

function showView(page) {
  at("view-state").textContent = page.state + (page.doing ? ` · ${page.doing}` : "");
  at("view-name").textContent = page.name;
  const { no, tokens, window: size } = page.context;
  const facts = [["Context", no ? `${number(no)}${tokens ? ` · ${number(tokens)} of ${number(size)} tokens` : ""}` : "–"],
    ["Speed", page.speed ? `${number(page.speed)} tokens a second` : "–"],
    ["Running since", moment(page.since)], ["Last reply", moment(page.last_reply)], ["Updated", moment(page.now)]];
  at("view-facts").replaceChildren(...facts.map(([name, value]) => made("tr", {}, made("th", { scope: "row", text: name }), made("td", { text: value }))));
  at("view-activity").hidden = !page.activity;
  if (page.activity) {
    at("view-items").replaceChildren(...[...page.activity].reverse().map((item) => made("div", { class: `view-item ${item.group}` },
      made("div", { class: "small muted", text: `${moment(item.ts)} · ${{ thinking: "Thinking", wrote: "Said", did: "Action" }[item.group]}` }), made("pre", { text: item.text }))));
    if (!page.activity.length) at("view-items").textContent = "Nothing yet.";
  }
  at("view-note").textContent = `Access of ${page.who}. ${page.until ? `It ends ${moment(page.until)}.` : "It lasts until the owner ends it."}`;
}

function showTrouble(trouble) {
  at("view-trouble").hidden = !trouble;
  if (!trouble) return;
  at("view-trouble-title").textContent = trouble.title;
  at("view-trouble-words").textContent = trouble.words;
  // Access that ended takes what it showed with it.
  if (trouble.now) { at("view-main").hidden = true; at("view-state").textContent = "Closed"; at("view-name").textContent = ""; }
}

async function look() {
  if (View.asking) return;
  View.asking = true;
  let shut = false;
  try {
    const r = await fetch("/api/view", { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(10000) });
    const body = await r.json().catch(() => null);
    if (!r.ok || !body) throw Object.assign(new Error(), { status: r.status, access: r.headers.get("X-Window-Access") });
    // The same rule as on the owner's page: another run, or another start of the viewer, loads the page once.
    if (Page.hear(...["Run", "Start"].map((name) => r.headers.get(`X-Window-${name}`))) && Tab.mayLoad(Date.now())) return location.reload();
    View.failures = 0;
    at("view-main").hidden = false;
    showTrouble(null);
    showView(body);
  } catch (error) {
    View.failures += 1;
    if (error.access === "device") window.Phone?.ended();
    shut = keyEnded(error);
    showTrouble(troubleToShow(error, View.failures));
  } finally {
    View.asking = false;
    clearTimeout(View.timer);
    // (then only when the reader comes back to this page)
    if (!shut) View.timer = setTimeout(look, document.hidden ? HIDDEN : EVERY);
  }
}

document.addEventListener("visibilitychange", () => { if (!document.hidden) look(); });
if (!globalThis.Whole?.missing) look();
