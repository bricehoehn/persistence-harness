// What every part of the page uses: its state, elements, requests, questions, explanations and ways to say a time
// or a size. Every text from the run is put in the page as text (textContent), never as HTML; links the model wrote
// are plain text. Nothing is loaded from anywhere but this window.
"use strict";

let TOKEN = document.querySelector('meta[name="window-token"]').content;
const $ = (id) => Half.find(id);                 // (of two models each has its own of what is its run's: halves.js)
const MAX_ENTRIES = 1500;

const S = {
  info: null, status: null,
  lastId: 0,            // the newest item the window has heard of
  loadedMin: null, loadedMax: null, atStart: false, atEnd: true,
  sorts: null, mode: "stream", pendingNewer: 0, view: "stream",
  navigation: {}, polling: false, failures: 0,
  stay: null, mailMark: null, pending: [], outgoing: [],
  broken: [],           // the last replies that broke off: still in the stream, with no item
  replies: [],          // being written, or written and not yet in the stream as items
  held: [], heldSince: 0, playing: false, shortLooks: false, runningMark: null,
  pictures: [], files: [], attachment: null, composed: null, problems: [], reading: 0, sending: false, composes: 0,
  shownAlertKey: null, unread: 0, notified: new Set(), tab: "health", away: null,
  left: false,          // the viewer shows another run now: nothing more is asked, taken or stored
  unanswered: new Set(), toRead: new Set(), touched: -Infinity,
};

// ---------------------------------------------------------------- small helpers

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : String(v));
  }
  for (const c of children) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function setText(id, text) { $(id).textContent = text; }

// An icon by its name (the shapes stand in index.html), and a button that is only an icon: its
// words are its hover text and what a screen reader says.
function icon(name) {
  const node = document.querySelector("svg.icon").cloneNode(true);
  node.firstElementChild.setAttribute("href", `#i-${name}`);
  return node;
}
function iconButton(name, words, onclick, extraClass) {
  return el("button", { type: "button", class: `icon-button ${extraClass || ""}`, title: words, "aria-label": words, onclick }, icon(name));
}

// `most`: milliseconds to wait for the answer (a connection that died in silence never ends by itself).
async function api(path, most) {
  const stop = new AbortController(), late = most ? setTimeout(() => stop.abort(), most) : 0;
  try { return await answerOf(path, stop.signal); }
  catch (e) { throw stop.signal.aborted ? new Error(NO_ANSWER) : e; }
  finally { clearTimeout(late); }
}

const NO_ANSWER = "No answer from the PC";
const unanswered = (error) => error.name === "TypeError" || /^no answer from the PC$/i.test(error.message);
// (the browser has words of its own for it, which name neither the PC nor what is wrong)
async function fetched(path, options) {
  try { return await fetch(path, options); }
  catch (e) { throw e.name === "TypeError" ? new TypeError(NO_ANSWER) : e; }
}
// What an open page could not read for want of an answer is read again when the PC answers (app.js, poll).
function readLater(error, again) { if (unanswered(error)) S.toRead.add(again); }
function readNow() {
  const waiting = [...S.toRead];
  S.toRead.clear();
  for (const again of waiting) again();
}

async function answerOf(path, signal) {
  const strict = path === "/api/approval";
  const r = await ask(path, { signal, redirect: strict ? "error" : "follow" });
  if (strict && r.status !== 200) {              // (words only where they are marked as the program's own)
    const said = r.headers?.get("X-Window-Reason") ? await r.json().catch(() => ({})) : {};
    throw Object.assign(new Error(), { status: r.status, why: typeof said.error === "string" ? said.error : "" });
  }
  const body = await r.json().catch((e) => { if (r.ok) throw e; return {}; });        // (a refusal on the way has no words)
  if (!r.ok) throw Object.assign(new Error(body.error || `the window answered ${r.status}`), { status: r.status, access: r.headers?.get("X-Window-Access") });
  return body;
}

// Everything read from the PC comes through here. What another run answers, or what comes after the page
// has let go of its own, is never handed on: whoever asked waits for ever, until the page is loaded again.
const never = () => new Promise(() => {});
async function ask(path, options) {
  if (S.left) return never();
  if (Half.run) {
    if (OF_BOTH.test(path)) return Half.other.ask(path, options);
    if (!/[?&]run=/.test(path)) path += `${path.includes("?") ? "&" : "?"}run=${Half.run}${Page.run && `&for_run=${Page.run}`}`;
  }
  let r;
  try { r = await fetched(path, { credentials: "same-origin", cache: "no-store", ...options }); }
  catch (e) { if (S.left) return never(); throw e; }
  hear(r);
  return S.left ? never() : r;
}

// The run and the browser this page belongs to, in the address of what is read all the time.
const fromHere = () => `run=${Half.run && `${Half.run}&for_run=`}${Page.run}${Visitor.id && `&page=${Visitor.id}`}`;
// (of the program, not of one run: the half of the open run asks for it)
const OF_BOTH = /^\/api\/(app\/backups|dictation|statistics\/runs)/;

function hear(r) {
  if (S.left) return hearElsewhere(r);
  // (the other of two models is shown only beside the open one: refused a few times in a row, that has ended)
  if (Half.run && r.status !== 409) S.refused = 0;
  else if (Half.run && (S.refused = (S.refused || 0) + 1) < 5) return;
  const change = Page.hear(...["Run", "Start"].map((name) => r.headers?.get(`X-Window-${name}`)));
  if (change === "run") { leaveRun(); return hearElsewhere(r); }
  if (change === "page") pageChanged();
  const name = nameHeard(r);
  if (S.info && name && name !== S.info.name) { S.info.name = name; showName(); }    // (the owner gave it another one)
}

function nameHeard(r) {
  try { return decodeURIComponent(r.headers?.get("X-Window-Name") || ""); } catch { return ""; }
}
// Whether the program shows no run now (harness/no_run.py): one was moved to Trash and none was opened since.
const noRun = () => S.info?.no_run === true;
// (a run with two models has a name of its own)
const runName = () => S.info.pair?.name || S.info.name;
function showName() {
  setText("life-name", runName());
  $("life-name").title = canRename() ? `${runName()}. Click to rename.` : runName();
  writeTo();
}

// A stop goes to the run the viewer shows now, whatever run this page is of (its answer names the run).
const STOPS = ["/api/power/stop", "/api/power/stop-model", "/api/power/emergency"];
const alwaysSent = (path) => STOPS.some((stop) => path === stop || path === `${stop}-progress`);

async function post(path, body, most) {
  if (S.left && !alwaysSent(path)) return never();
  const stop = new AbortController(), late = most ? setTimeout(() => stop.abort(), most) : 0;
  const waited = path === "/api/send" || STOPS.includes(path), answer = postOf(path, body, stop.signal);
  if (waited) S.unanswered.add(answer);         // (the page does not load itself again under these)
  try { return await answer; }
  catch (e) { throw stop.signal.aborted ? new Error(NO_ANSWER) : e; }
  finally { clearTimeout(late); S.unanswered.delete(answer); }
}

async function postOf(path, body, signal, renewed = false) {
  if (Half.run && OF_BOTH.test(path)) return Half.other.postOf(path, body, signal);
  const r = await fetched(path, {
    method: "POST", signal, credentials: "same-origin", cache: "no-store",
    redirect: path === "/api/approval" ? "error" : "follow",
    headers: { "Content-Type": "application/json", "X-Window-Token": TOKEN },
    body: JSON.stringify({ ...body, ...(Half.run && { run: Half.run }), for_run: Page.run || undefined, from_page: Visitor.id || undefined }),
  });
  hear(r);
  // (refused before it did anything: after a restart of the viewer the page's key is an old one)
  if (r.status === 403 && !renewed && (r.headers?.get("X-Window-Start") || "") !== Page.start && await newKey(signal)) return postOf(path, body, signal, true);
  if (path === "/api/approval" && r.ok && r.status !== 200) throw new Error();
  let out;
  try { out = await r.json(); }
  catch (e) {
    // The bridge can reject an old tab's token without a JSON reply.
    if (path === "/api/send" && r.status === 403 && e instanceof SyntaxError) e.stalePage = true;
    throw e;
  }
  if (!r.ok) {
    const error = new Error(out?.error || `the window answered ${r.status}`);
    error.status = r.status;
    error.access = r.headers?.get("X-Window-Access");
    if (typeof out?.error === "string" && out.error) error.answer = out;           // (words of the PC's own, with what goes with them)
    error.refused = !!error.answer && r.status < 500;
    throw error;
  }
  return out;
}

// Enter in any box one can type in presses the main button of its form: the one of type submit, with its own
// checks and only while it can be pressed. Shift+Enter starts a new line. A touch keyboard has no Shift+Enter,
// so there Enter keeps starting a new line where a box takes several, and the button confirms. Heard before
// anything else on the page, as a key held down must press nothing more: an answer can have moved the focus to
// a button, or a question opened, since the first press.
const enterHint = () => el("span", { class: "enter-hint", "aria-hidden": "true", text: " Shift+Enter starts a new line." });
function confirmByEnter(e) {
  if (e.key !== "Enter") return;
  const box = e.target, lines = box.matches?.("textarea"), form = box.form;
  if (e.repeat && !lines) return e.preventDefault();
  // (229: the Enter that ends a word of an input method; Safari says isComposing only of the others)
  if (e.shiftKey || e.isComposing || e.keyCode === 229) return;
  if (Halves.parts().some((half) => box === half.$("message") && half.takeCommand())) return e.preventDefault();
  if (lines && e.altKey) return;                                      // (a new line on a Mac)
  if (!form || !(lines || box.matches("input:not([type]), input[type=text], input[type=search], input[type=number], input[type=datetime-local]"))) return;
  if (lines && matchMedia("(pointer: coarse)").matches) return;
  e.preventDefault();
  const button = [...form.querySelectorAll("button[type=submit]")].find((one) => one.form === form);   // (not that of a form inside it)
  // (never one that takes something away, nor one put aside for a question or a conflict)
  if (e.repeat || button?.matches(".danger")) return;
  if (!button || button.disabled || button.closest("[hidden]")) return form.idle?.();
  button.click();
}

// The second of two quick clicks or taps is never meant for what the first one put under the pointer, above all
// not for the confirming button of a question. It neither presses that nor takes the focus there, where Enter
// would press it: the focus stays where the question put it, on what changes nothing. The half second counts once,
// from the press that was taken: whoever keeps pressing in a hurry gets through as soon as it is over.
const lastClick = { on: null, at: -Infinity, x: 0, y: 0 };
const controlOf = (node) => node.closest?.("button, a, input, select, textarea, summary, [role=button]") || node.closest?.("label")?.control || null;
function secondClick(e) {
  const on = controlOf(e.target);
  if (!e.detail || on === lastClick.on) return false;             // (detail 0: pressed with the keyboard)
  if (e.timeStamp - lastClick.at >= 500) return false;                   // (when it was pressed, however busy the page is)
  const r = (on || e.target).getBoundingClientRect(), { x, y } = lastClick;
  return e.detail > 1 || (x >= r.left && x <= r.right && y >= r.top && y <= r.bottom);
}
function dropSecondClick(e) {
  const second = secondClick(e);
  if (second) e.preventDefault();                                       // (of a mouse press: no focus for what is under it)
  if (e.type !== "click" || !e.detail) return;
  if (second) e.stopImmediatePropagation();
  else Object.assign(lastClick, { on: controlOf(e.target), at: e.timeStamp, x: e.clientX, y: e.clientY });
}

// An answer to Enter can stand below a long form, out of sight.
const intoView = (node) => node.scrollIntoView({ block: "nearest" });

// Words about what is typed in a form: they go as soon as it is typed again (its oninput calls `typed`). What
// stays true whatever is typed, as a conflict or a lost answer, is not said this way.
function aboutTyped(form, node, words, { kind = "problem", after = "" } = {}) {
  form.typed?.();
  const before = node.className;
  node.className = kind;
  node.textContent = words;
  intoView(node);
  form.typed = () => {
    form.typed = null;
    if (node.textContent === words) { node.className = before; node.textContent = after; }
  };
}

// What Enter says where the main button waits for a change. A reason that stands there already is enough.
const sayIdle = (form, node) => () => { if (!node.textContent) aboutTyped(form, node, "Nothing has changed, so there is nothing to save.", { kind: "muted" }); };

// Before the fields of a form are switched off, which would lose the focus: it waits on the panel. What is given
// back puts it where it was, if it still waits there and that can be written in again.
function holdFocus(form) {
  const at = document.activeElement, panel = $("panel");
  if (!form.contains(at)) return () => {};
  panel.focus({ preventScroll: true });
  return () => { if (at.isConnected && document.activeElement === panel) at.focus({ preventScroll: true }); };
}

// A control that is switched off while it works, or drawn anew, loses the keyboard. It gets it back when it stands there
// again, else the one in its place. Any press or key of the user's meanwhile ends that.
const CONTROLS = "button, input, select, textarea, summary", LOST_MS = 1500;
function keepKeyboard() {
  if (!globalThis.MutationObserver) return;
  let was = null, late = 0;
  const nameOf = (node) => node.id || node.getAttribute("aria-label") || node.textContent.trim();
  const usable = (node) => !!node && node.isConnected && showing(node) && !node.disabled;
  const there = () => {
    const { node, name, root, list, row, at } = was;
    if (node.isConnected && showing(node)) return node;
    return [...root.querySelectorAll(CONTROLS)].find((one) => showing(one) && nameOf(one) === name)
      || (list?.isConnected && [...(list.children[Math.min(row, list.children.length - 1)]?.querySelectorAll(CONTROLS) || [])][at]);
  };
  const lost = () => was && (document.activeElement === document.body || (document.activeElement === was.node && !usable(was.node)));
  const look = () => {
    if (!lost()) return;
    if (was.tab !== S.tab) return forget();
    const now = there();
    if (usable(now)) now.focus({ preventScroll: true });
    else if (!now) late ||= setTimeout(() => {
      late = 0;
      if (lost() && !there()) $($("drawer").hidden ? "stream" : "panel").focus({ preventScroll: true });
    }, LOST_MS);
  };
  const changes = new MutationObserver(look);
  const forget = () => { was = null; clearTimeout(late); late = 0; changes.disconnect(); };
  const asked = (e) => $("ask").contains(e.target);
  for (const kind of ["pointerdown", "keydown"]) document.addEventListener(kind, (e) => { if (!asked(e)) forget(); }, true);
  document.addEventListener("click", (e) => {
    const at = document.activeElement, node = at?.matches(CONTROLS) ? at : e.target.closest?.(CONTROLS);
    if (!node || asked(e) || node.matches(".info, #message")) return;
    const row = node.closest("li"), list = row?.parentElement;
    was = { node, name: nameOf(node), root: node.closest("#panel, #strip, .half-head") || document.body, tab: S.tab, list,
      row: list && [...list.children].indexOf(row), at: row && [...row.querySelectorAll(CONTROLS)].indexOf(node) };
    changes.observe(document.body, { subtree: true, childList: true, attributeFilter: ["disabled", "hidden"] });
  }, true);
}

// What became of something done in Settings, said where it was done: after `by`, the row, buttons or list it was
// done in, and always brought into view.
function sayAt(said, words, problem, by) {
  if (by && by.nextElementSibling !== said) by.parentNode.insertBefore(said, by.nextElementSibling || null);
  said.className = problem ? "answer problem" : "answer";
  said.textContent = words;
  if (words) said.scrollIntoView({ block: "nearest" });
}

// The question opened last on the open page is closed by its own Escape, also when the focus is not in it.
const QUESTIONS = ".checkpoint-ask";
function escapeQuestion() {
  const last = [...$("panel").querySelectorAll(QUESTIONS)].filter(showing).pop();
  last?.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape" }));
  return !!last;
}
const onEscape = (close) => (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } };

// Asked before something typed or kept is given up, one question at a time; true only when the button that
// gives it up is pressed. The focus stands on Cancel, so Enter keeps everything, as do Escape and a press
// anywhere else (which then does what it does). The page goes on behind it: look again after the answer.
let answerAsk = null;
// `other`: a third way, whose button gives "other". (Without `yes` it is the only one: nothing is given up.)
function askFirst(words, yes, only = false, other = "") {                  // (only: there is nothing to say no to)
  if (Half.run) return Half.other.askFirst(words, yes, only, other);
  answerAsk?.(false);
  const box = $("ask"), from = document.activeElement;
  return new Promise((done) => {
    const answer = answerAsk = (value) => {
      answerAsk = null;
      const inside = box.contains(document.activeElement);
      box.hidden = true;
      box.replaceChildren();
      if (inside) (from?.isConnected && !from.disabled ? from : $("panel")).focus({ preventScroll: true });
      done(value);
    };
    // (new buttons each time: the second of two quick clicks cannot answer the next question)
    const button = (id, text, value) => el("button", { id, type: "button", text, class: value === true ? (only ? "primary" : "danger") : value ? "primary" : "", onclick: () => answer(value) });
    const no = button("ask-no", "Cancel", false), give = yes && button("ask-yes", yes, true), third = other && button("ask-other", other, "other");
    const all = [!only && no, give, third].filter(Boolean);
    box.replaceChildren(el("div", { id: "ask-words", text: words }), el("div", { class: "row" }, ...all));
    box.onkeydown = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); answer(false); }
      else if (e.key === "Tab") { e.preventDefault(); all.at((all.indexOf(document.activeElement) + (e.shiftKey ? -1 : 1)) % all.length).focus(); }
    };
    box.hidden = false;
    (only ? give : no).focus({ preventScroll: true });
  });
}
const askElsewhere = (e) => { if (answerAsk && !$("ask").contains(e.target)) answerAsk(false); };

// A small "i" where a thing needs an explanation: pointing at it, reaching it with the keyboard or
// tapping it shows the words in one small box, always whole inside the window. A click keeps the box
// until the next click, Escape or a click elsewhere. Never for what must be seen before a stop.
const Tip = Half.other?.Tip || {
  from: null, kept: false, late: 0,
  show(button, words) {
    clearTimeout(this.late);
    const box = $("tip");
    if (this.from !== button) this.kept = false;
    this.from = button;
    box.textContent = typeof words === "function" ? words() : words;
    box.style.maxWidth = box.style.maxHeight = "";
    box.hidden = false;
    const at = button.getBoundingClientRect(), w = box.offsetWidth, h = box.offsetHeight, edge = 8;
    const room = document.documentElement.clientWidth;
    // Keep the whole column of info buttons reachable while a description is open.
    if ($("filters").contains(button)) {
      const right = at.right + 14;
      const beside = right + w <= room - edge;
      if (!beside) box.style.maxWidth = `${at.left - 2 * edge}px`;
      const height = box.offsetHeight;
      box.style.left = `${beside ? right : at.left - edge - box.offsetWidth}px`;
      const top = beside ? at.top + (at.height - height) / 2
        : at.bottom + height + 12 <= innerHeight ? at.bottom + 4 : at.top - height - 4;
      box.style.top = `${Math.max(edge, Math.min(top, innerHeight - height - edge))}px`;
      return;
    }
    // On a page the words stand beside their button where there is room, so that the tabs or the next button under it stay free.
    const right = at.right + 10, beside = room - right - edge;
    if ($("drawer").contains(button) && beside >= Math.min(w, 260)) {
      const title = $("drawer-info").contains(button), floor = title ? $("pages").getBoundingClientRect().top : innerHeight;
      box.style.maxWidth = `${Math.min(title ? 560 : 340, beside)}px`;
      const height = box.offsetHeight;
      box.style.left = `${right}px`;
      box.style.top = `${Math.max(edge, Math.min(at.top + (at.height - height) / 2, floor - height - edge))}px`;
      return;
    }
    box.style.left = `${Math.max(edge, Math.min(at.left + at.width / 2 - w / 2, room - w - edge))}px`;
    // (never over the box for writing: below the button if the words end above that box, else above the button;
    // words that fit neither way take the side with more room and scroll there)
    const dock = $("dock").getBoundingClientRect().top, floor = dock > at.bottom ? dock : innerHeight;
    const below = floor - at.bottom - 6 - edge, above = at.top - 6 - edge, under = h <= below || (h > above && below >= above);
    if (h > (under ? below : above)) box.style.maxHeight = `${under ? below : above}px`;
    box.style.top = `${under ? at.bottom + 6 : Math.max(edge, at.top - 6 - h)}px`;
  },
  hide() { clearTimeout(this.late); this.from = null; this.kept = false; $("tip").hidden = true; },
  // (a moment's time, so that the pointer can go over to the box itself)
  leave() { clearTimeout(this.late); this.late = setTimeout(() => { if (!this.kept && this.from !== document.activeElement) this.hide(); }, 300); },
};
function infoButton(about, words) {
  const b = el("button", { type: "button", class: "icon-button small-button quiet info", "aria-label": `About ${about}`, "aria-describedby": "tip" }, icon("info"));
  b.addEventListener("pointerenter", (e) => { if (e.pointerType === "mouse") Tip.show(b, words); });
  b.addEventListener("pointerleave", (e) => { if (e.pointerType === "mouse") Tip.leave(); });
  b.addEventListener("focus", () => Tip.show(b, words));
  b.addEventListener("blur", () => Tip.hide());
  b.addEventListener("click", () => {
    if (Tip.from === b && Tip.kept) { Tip.hide(); return; }
    Tip.show(b, words);
    Tip.kept = true;
  });
  return b;
}
// An empty or impossible box answers with words on the page, as every other refusal does, not with the
// browser's own bubble. The first one of its form says it, until something is typed there.
function sayInvalid(e) {
  e.preventDefault();
  const box = e.target, form = box.form;
  if (!form) return;
  if (form.querySelector(".invalid-words")) { form.querySelector(":invalid")?.focus(); return; }   // (pressed again)
  const said = el("div", { class: "problem invalid-words", role: "alert", text: box.validity.valueMissing ? "Fill this in first."
    : box.type === "number" && box.min !== "" && box.max !== "" ? `Enter a number from ${box.min} to ${box.max}.`
    : box.validationMessage });
  (box.closest("label") || box).after(said);
  box.addEventListener("input", () => said.remove(), { once: true });
  box.focus();
}
function setupTips() {
  document.addEventListener("invalid", sayInvalid, true);
  $("tip").addEventListener("pointerenter", () => clearTimeout(Tip.late));
  $("tip").addEventListener("pointerleave", () => Tip.leave());
  document.addEventListener("click", (e) => { if (Tip.from && !Tip.from.contains(e.target) && !$("tip").contains(e.target)) Tip.hide(); });
  // (the stream scrolls all the time: only what moves the button itself counts)
  document.addEventListener("scroll", (e) => { if (Tip.from && e.target.contains(Tip.from)) Tip.hide(); }, true);
  addEventListener("resize", () => Tip.hide());
}

const pad = (n) => String(n).padStart(2, "0");
function day(ts) { return new Date(ts * 1000).toLocaleDateString(undefined, { weekday: "short", year: "numeric", month: "short", day: "numeric" }); }
function clock(ts) { const d = new Date(ts * 1000); return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`; }
function when(ts) { return ts ? `${day(ts)} ${clock(ts)}` : "–"; }
function span(seconds) {
  if (seconds === null || seconds === undefined || !isFinite(seconds)) return "–";
  seconds = Math.max(0, Math.round(seconds));
  const d = Math.floor(seconds / 86400), h = Math.floor(seconds % 86400 / 3600),
        m = Math.floor(seconds % 3600 / 60), s = seconds % 60;
  if (d) return `${d}d ${h}h`;
  if (h) return `${h}h ${m}m`;
  if (m) return `${m}m ${s}s`;
  return `${s}s`;
}
const num = (n) => (n === null || n === undefined) ? "–" : Number(n).toLocaleString();
const store = {
  // (what was seen is of one run; how it is looked at stays with the folder)
  key: (k) => ["sidebar", "sidebarWidth"].includes(k) || k.startsWith("two:") ? `window:${k}`
    : ["lastSeen", "seenAlert", "readAlert", "unsent", "outgoing"].includes(k) ? `window:run:${Page.run}:${k}` : `window:${S.info ? S.info.folder : ""}:${k}`,
  get(k, d) { try { const v = localStorage.getItem(this.key(k)); return v === null ? d : JSON.parse(v); } catch { return d; } },
  set(k, v) { if (S.left) return; try { localStorage.setItem(this.key(k), JSON.stringify(v)); } catch { /* full or off */ } },
};

// A long text folded to its first lines, with a button for the rest. When the
// window sent only part of it, the rest is fetched by item number.
async function expandText(item) {
  if (!item.cut) return;
  const full = await api(`/api/item?id=${item.id}`, 10000);
  if (full.id !== item.id || full.cut || typeof full.text !== "string") throw new Error("Full text unavailable");
  item.text = full.text;
  item.cut = false;
}

function folded(item, lines, extraClass) {
  const box = el("div", { class: "body" + (extraClass ? " " + extraClass : "") });
  const pre = el("pre");
  // Count Unicode code points, as Python does for item.length. Never include
  // the decorative ellipsis or split an emoji's surrogate pair at the cutoff.
  const total = item.cut ? item.length : Array.from(item.text).length;
  let short = Array.from(item.text.split("\n", lines).join("\n")).slice(0, lines * 220);
  if (item.cut && short.length > total / 3) short = short.slice(0, 1200);
  const prefix = short.join("").trimEnd();
  const long = item.cut || (total - short.length >= (lines > 3 ? 300 : 1) && prefix !== item.text.trimEnd());
  const preview = long ? prefix : item.text;
  const collapsed = long ? preview + " …" : preview;
  pre.textContent = collapsed;
  box.append(pre);
  if (long) {
    let open = false;
    const btn = el("button", { class: "more", type: "button" });
    const shown = Array.from(preview).length;
    const label = () => {
      const remaining = total - shown;
      btn.textContent = open ? "show less" : remaining > 0
        ? `show ${num(remaining)} more character${remaining === 1 ? "" : "s"}` : "show more";
      btn.setAttribute("aria-expanded", String(open));
    };
    label();
    btn.addEventListener("click", async () => {
      open = !open;
      if (open && item.cut) {
        btn.disabled = true;
        try { await expandText(item); }
        catch (e) { open = false; btn.textContent = `${e.message}. Retry`; return; }
        finally { btn.disabled = false; }
      }
      pre.textContent = open ? item.text : collapsed;
      label();
    });
    box.append(btn);
  }
  return box;
}

function thumbs(item) {
  const row = el("div", { class: "thumbs" });
  for (let n = 0; n < item.pictures; n++) {
    const src = `/api/picture/${item.id}/${n}?${fromHere()}`;
    row.append(el("button", { type: "button", class: "thumb", title: "Show it large", onclick: () => enlarge(src) },
      el("img", { src, alt: `picture ${n + 1} of item ${item.id}`, loading: "lazy" })));
  }
  return row;
}

// `screen`: the model's screen, which goes on being shown as it is now (screenLoop), with the time of its picture.
function enlarge(src, screen = false) {
  for (const half of Halves.parts()) { half.seenEdges.clear(); half.S.largeScreen = false; }
  S.enlargedFrom = document.activeElement;
  S.largeScreen = screen;
  $("overlay-img").src = src;
  $("overlay-img").hidden = false;
  $("overlay-words").hidden = !screen;
  if (screen) largeScreenWords();
  document.body.classList.add("large");
  $("overlay").hidden = false;
  placeLarge();
  $("overlay").focus();
}
function largeScreenWords() {
  setText("overlay-words", $("screen-img").hidden ? $("screen-words").textContent : $("screen-time").textContent);
}
// What is not as it should be (#news) stays above a picture shown large; the picture goes below it (style.css).
function placeLarge() {
  if ($("overlay").hidden) return;
  const news = $("news");
  const below = news.offsetHeight ? Math.max(0, Math.ceil(news.getBoundingClientRect().bottom) + 12) : 0;
  $("overlay").style.setProperty("--over-top", `${below}px`);
}
function closeLarge() {
  $("overlay").hidden = true;
  document.body.classList.remove("large");
  for (const half of Halves.parts()) half.S.largeScreen = false;
  if (S.enlargedFrom && S.enlargedFrom.isConnected) S.enlargedFrom.focus({ preventScroll: true });
}

async function copyFrom(input, button, text = input.value) {
  input.select();
  try { await navigator.clipboard.writeText(text); } catch { return; }
  const words = button.textContent;
  if (words === "Copied") return;
  button.textContent = "Copied";
  setTimeout(() => { button.textContent = words; }, 1500);
}

function copyLine(text, label, words = "Copy") {
  const input = el("input", { readonly: true, value: text, "aria-label": label || "a command to copy", onclick: (e) => e.target.select() });
  return el("div", { class: "copyline" }, input,
    el("button", { type: "button", text: words, onclick: (e) => copyFrom(input, e.currentTarget) }));
}

function table(head, rows) {
  return el("table", {}, el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows.map((r) => r instanceof Node ? r : el("tr", {}, ...r.map((c) => c instanceof Node ? el("td", {}, c) : el("td", { text: c ?? "" }))))));
}

function historyButton(words, before, read, failure) {
  const button = el("button", { type: "button", text: words, hidden: !before });
  button.addEventListener("click", async () => {
    const focused = document.activeElement === button;
    button.disabled = true;
    try {
      before = await read(before);
      button.hidden = !before;
      button.textContent = words;
    } catch (e) { button.textContent = `${failure || e.message}. Retry`; }
    finally { button.disabled = false; }
    // (a button that is off or gone loses the focus: a keyboard goes on from here, or from the page)
    if (focused && [button, document.body].includes(document.activeElement)) (button.hidden ? $("panel") : button).focus({ preventScroll: true });
  });
  return button;
}
