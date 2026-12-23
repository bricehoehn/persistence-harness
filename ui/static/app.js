// The window's page. Every text from the life is put in the page as text
// (textContent), never as HTML; links the model wrote are plain text. Nothing is
// loaded from anywhere but this window.
"use strict";

let TOKEN = document.querySelector('meta[name="window-token"]').content;
const $ = (id) => document.getElementById(id);
const MAX_ENTRIES = 1500;

const S = {
  info: null, status: null,
  lastId: 0,            // the newest item the window has heard of
  loadedMin: null, loadedMax: null, atStart: false, atEnd: true,
  groups: null, mode: "stream", pendingNewer: 0, view: "stream", settings: false,
  navigation: {}, polling: false, failures: 0,
  stay: null, mailStay: null, mailMark: null, pending: [],
  broken: [],           // the last replies that broke off: still in the stream, with no item
  replies: [],          // being written, or written and not yet in the stream as items
  held: [], heldSince: 0, playing: false, shortLooks: false, runningMark: null,
  pictures: [], attachment: null, composed: null, problems: [], reading: 0, sending: false, composes: 0,
  shownAlertKey: null, shownNoticeKey: null, notified: new Set(), tab: "state", away: null,
  left: false,          // the viewer shows another run now: nothing more is asked, taken or stored
  unanswered: new Set(), touched: -Infinity,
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

const NO_ANSWER = "no answer from the PC";

async function answerOf(path, signal) {
  const strict = path === "/api/approval" || path.startsWith("/api/draft-policy?");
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
  let r;
  try { r = await fetch(path, { credentials: "same-origin", cache: "no-store", ...options }); }
  catch (e) { if (S.left) return never(); throw e; }
  hear(r);
  return S.left ? never() : r;
}

// The run and the browser this page belongs to, in the address of what is read all the time.
const fromHere = () => `run=${Page.run}${Visitor.id && `&page=${Visitor.id}`}`;

function hear(r) {
  if (S.left) return hearElsewhere(r);
  const change = Page.hear(...["Run", "Start"].map((name) => r.headers?.get(`X-Window-${name}`)));
  if (change === "run") { leaveRun(); return hearElsewhere(r); }
  if (change === "page") pageChanged();
  const name = nameHeard(r);
  if (S.info && name && name !== S.info.name) { S.info.name = name; showName(); }    // (the owner gave it another one)
}

function nameHeard(r) {
  try { return decodeURIComponent(r.headers?.get("X-Window-Name") || ""); } catch { return ""; }
}
function showName() { setText("life-name", S.info.name + (S.info.live ? "" : " (a finished test run)")); }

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
  const restore = path === "/api/checkpoints/restore";
  const localChoice = path === "/api/run-choices" || path === "/api/run-trash" || path === "/api/model-check" ||
    path === "/api/approval" || path === "/api/draft-policy" || restore;
  const r = await fetch(path, {
    method: "POST", signal, credentials: "same-origin", cache: "no-store",
    redirect: localChoice ? "error" : "follow",
    headers: { "Content-Type": "application/json", "X-Window-Token": TOKEN },
    body: JSON.stringify({ ...body, for_run: Page.run || undefined, from_page: Visitor.id || undefined }),
  });
  hear(r);
  // (refused before it did anything: after a restart of the viewer the page's key is an old one)
  if (r.status === 403 && !renewed && (r.headers?.get("X-Window-Start") || "") !== Page.start && await newKey(signal)) return postOf(path, body, signal, true);
  if (localChoice && !restore && r.ok && r.status !== 200) throw new Error();
  let out;
  try { out = await r.json(); }
  catch (e) {
    // The bridge can reject an old tab's token without a JSON reply.
    if (path === "/api/send" && r.status === 403 && e instanceof SyntaxError) e.stalePage = true;
    throw e;
  }
  // A restore can publish a copy without switching. Only HTTP 200 carries a viewer ticket.
  // (the program's own fixed reason of a refusal, marked as that; never other words of an answer)
  const why = r.headers?.get("X-Window-Reason") && typeof out?.error === "string" ? out.error : "";
  if (restore) return { status: r.status, body: out, why };
  if (!r.ok) {
    const error = new Error(out?.error || `the window answered ${r.status}`);
    error.status = r.status;
    error.fits = out?.fits;
    error.why = why;
    error.refused = r.status >= 400 && r.status < 500 && typeof out?.error === "string" && !!out.error;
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
  if (lines && e.altKey) return;                                      // (a new line on a Mac)
  if (!form || !(lines || box.matches("input:not([type]), input[type=text], input[type=search], input[type=number], input[type=datetime-local]"))) return;
  if (lines && matchMedia("(pointer: coarse)").matches) return;
  e.preventDefault();
  const button = form.querySelector("button[type=submit]");
  // (never one that takes something away, nor one put aside for a question or a conflict)
  if (e.repeat || !button || button.matches(".danger")) return;
  if (button.disabled || button.closest("[hidden]")) return form.idle?.();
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

// What became of something done in Settings, said where it was done: after `by`, the row, buttons or list it was
// done in, and always brought into view.
function sayAt(said, words, problem, by) {
  if (by && by.nextElementSibling !== said) by.parentNode.insertBefore(said, by.nextElementSibling || null);
  said.className = problem ? "answer problem" : "answer";
  said.textContent = words;
  if (words) said.scrollIntoView({ block: "nearest" });
}

// The question opened last on the open page is closed by its own Escape, also when the focus is not in it.
const QUESTIONS = ".checkpoint-ask, #branch-panel, #restore-panel, #trash-review, #choice-review, #copy-review, #prepare-panel, #opening-review";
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
function askFirst(words, yes) {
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
    const button = (id, text, value) => el("button", { id, type: "button", text, class: value ? "danger" : "", onclick: () => answer(value) });
    const no = button("ask-no", "Cancel", false), give = button("ask-yes", yes, true);
    box.replaceChildren(el("div", { id: "ask-words", text: words }), el("div", { class: "row" }, no, give));
    box.onkeydown = (e) => {
      if (e.key === "Escape") { e.stopPropagation(); answer(false); }
      else if (e.key === "Tab") { e.preventDefault(); (document.activeElement === no ? give : no).focus(); }
    };
    box.hidden = false;
    no.focus({ preventScroll: true });
  });
}
const askElsewhere = (e) => { if (answerAsk && !$("ask").contains(e.target)) answerAsk(false); };

// A small "i" where a thing needs an explanation: pointing at it, reaching it with the keyboard or
// tapping it shows the words in one small box, always whole inside the window. A click keeps the box
// until the next click, Escape or a click elsewhere. Never for what must be seen before a stop.
const Tip = {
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
  const size = S.info.context;
  $("ctx").after(infoButton("the context", () => `The context is what the model has in view at once: ${$("ctx-bar").getAttribute("aria-label")}. ${size.ends[0].toUpperCase()}${size.ends.slice(1)}. After it a new one begins.`));
  $("mail-head").append(infoButton("messages", () => messagesDisabled() ? "Message history is read only for this run."
    : (S.info.no_door ? "This run has no way in for messages: what you send is kept, not delivered."
    : S.info.post ? "Pending: waiting to be listed, possibly until the next context. Listed: in ~/Post/inbox. Read: fetched with post read."
    : S.info.mail_delivery === "shown" ? "Sent: it waits for the model's next time line, which shows it. Read: the model has seen it."
    : "Sent: the model's time line counts it as unread. Read: the model has opened it with read_mail.")
    + " New: a message from the model not yet seen in full on your screen."));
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
  key: (k) => k === "sidebar" || k === "sidebarWidth" ? `window:${k}`
    : ["lastSeen", "seenAlert", "seenNotice"].includes(k) ? `window:run:${Page.run}:${k}` : `window:${S.info ? S.info.folder : ""}:${k}`,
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
  const all = item.text.split("\n");
  const long = all.length > lines || item.text.length > lines * 220;
  const short = long ? all.slice(0, lines).join("\n").slice(0, lines * 220) : item.text;
  pre.textContent = short + (long ? " …" : "");
  box.append(pre);
  if (long || item.cut) {
    let open = false;
    const btn = el("button", { class: "more", type: "button" });
    const label = () => { btn.textContent = open ? "show less" : `show all (${num(item.length)} characters)`; };
    label();
    btn.addEventListener("click", async () => {
      open = !open;
      if (open && item.cut) {
        btn.disabled = true;
        try { await expandText(item); }
        catch (e) { open = false; btn.textContent = `${e.message}. Retry`; return; }
        finally { btn.disabled = false; }
      }
      pre.textContent = open ? item.text : short + " …";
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
  seenEdges.clear();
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
  S.largeScreen = false;
  if (S.enlargedFrom && S.enlargedFrom.isConnected) S.enlargedFrom.focus({ preventScroll: true });
}

// ---------------------------------------------------------------- staying at the newest, or not

// A box that follows its newest line only while the reader is there (Stay, flow.js), with a
// button to go back. `live()`: whether the box shows the newest at all just now.
function follower(box, button, changed, live) {
  const stay = new Stay();
  const f = {
    get on() { return stay.on; },
    set(on) { stay.on = on; if (on) f.pin(); f.show(); },
    pin() { if (stay.on && live()) { box.scrollTop = box.scrollHeight; stay.last = box.scrollTop; } },
    show() { button.hidden = stay.on && live(); changed(stay.on); },
  };
  const heard = (was) => { if (was !== stay.on) f.show(); };
  box.addEventListener("scroll", () => {
    const was = stay.on;
    if (live()) stay.scrolled(box.scrollTop, box.scrollHeight, box.clientHeight); else stay.last = box.scrollTop;
    heard(was);
  });
  box.addEventListener("wheel", (e) => { const was = stay.on; stay.wheel(e.deltaY, box.scrollHeight, box.clientHeight); heard(was); }, { passive: true });
  // Text being marked in the box stays under the pointer.
  document.addEventListener("selectionchange", () => {
    const s = document.getSelection();
    if (stay.on && s && !s.isCollapsed && s.anchorNode && box.contains(s.anchorNode)) { stay.on = false; f.show(); }
  });
  box.addEventListener("load", () => f.pin(), true);            // (a picture that takes its room late)
  new ResizeObserver(() => f.pin()).observe(box);
  return f;
}

// ---------------------------------------------------------------- the stream

function headNode(item) {
  return el("div", { class: "head" },
    el("span", { class: "time", text: clock(item.ts) }), el("span", { class: "label", text: item.label }),
    el("span", { class: "num", text: item.id ? `item ${item.id}` : "now" }),
    S.info?.bookmarks && (item.id ? markButton(item.id) : el("span", { class: "mark" })));
}

// ---- the owner's bookmarks (harness/owner_marks.py): kept on the PC, and the model is never told of
// them. Read with the page and when their own page is opened, changed by the owner only, never polled.

const marked = new Set();

function markButton(id) {
  const button = iconButton("bookmark", "", () => openMark(id, button));
  button._marks = id;
  button.setAttribute("aria-haspopup", "dialog");
  showMarked(button);
  return button;
}

function showMarked(button) {
  const saved = marked.has(button._marks);
  const words = saved ? `Edit the bookmark of item ${button._marks}` : `Bookmark item ${button._marks}`;
  button.className = `icon-button quiet mark${saved ? " saved" : ""}`;
  button.setAttribute("title", words);
  button.setAttribute("aria-label", words);
}

function showMarks() { for (const node of entries().querySelectorAll(".mark")) if (node._marks) showMarked(node); }

async function loadMarks() {
  const { items } = await api("/api/bookmarks/items", 10000);
  marked.clear();
  for (const id of items) marked.add(id);
  S.marksRead = true;
  showMarks();
}

// The editor of one bookmark, over the page without covering the run controls. `from`: the button it
// was opened with. `done` is told what is saved now (null: removed) and can name what gets the focus.
function openMark(id, from, done, removing = false) {
  if (S.markOpen) {
    if (S.markOpen.id === id || S.markOpen.unsaved()) return S.markOpen.stay(id);
    S.markOpen.close();
  }
  let revision = 0, saved = "", busy = false;
  const note = el("textarea", { id: "mark-note", rows: 4, maxlength: 4000, "aria-describedby": "mark-status" });
  const status = el("div", { id: "mark-status", class: "small", role: "status" });
  const theirs = el("pre", { class: "block", role: "region", tabindex: "0", "aria-label": "The note saved on the PC", hidden: true });
  const save = el("button", { type: "submit", class: "primary", text: "Save" });
  const cancel = el("button", { type: "button", text: "Cancel", onclick: () => close() });
  const remove = el("button", { type: "button", text: "Remove", hidden: true, onclick: () => ask(true) });
  const yes = el("button", { type: "button", class: "danger", text: "Remove", onclick: () => change(true) });
  const keep = el("button", { type: "button", text: "Keep", onclick: () => { ask(false); note.focus(); } });
  const actions = el("div", { class: "row" }, save, cancel, remove);
  const sure = el("div", { class: "row", hidden: true }, el("span", { text: "Remove this bookmark and its note?" }), yes, keep);
  const form = el("form", { id: "mark-editor", role: "dialog", "aria-labelledby": "mark-title",
    onsubmit: (e) => { e.preventDefault(); return change(false); },
    onkeydown: (e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      if (busy) return;
      if (unsaved()) say("This note is not saved. Save it, or Cancel to discard it."); else close();
    } },
  el("h2", { id: "mark-title", text: `Bookmark, item ${id}` }),
  el("label", { for: "mark-note", text: "Private note (optional)" }), note, status, theirs, actions, sure);

  const unsaved = () => note.value !== saved;
  const say = (words, problem = false) => { status.className = problem ? "small problem" : "small"; status.textContent = words; };
  const remember = () => rememberEdit(unsaved() ? form : null, "mark");
  const ask = (on) => { actions.hidden = on; sure.hidden = !on; if (on) keep.focus(); };
  const hold = (on) => { busy = note.readOnly = on; for (const button of [save, cancel, remove, yes, keep]) button.disabled = on; };
  function take(mark) {
    const mine = unsaved();
    revision = mark ? mark.revision : 0;
    saved = mark ? mark.note : "";
    if (!mine) note.value = saved;
    remove.hidden = !mark;
    remember();
    return mine;
  }
  function close(target = from) {
    form.remove();
    S.markOpen = null;
    rememberEdit(null, "mark");
    (target.isConnected ? target : $($("drawer").hidden ? "stream" : "panel")).focus({ preventScroll: true });
  }
  function finish(mark) {
    if (mark) marked.add(id); else marked.delete(id);
    showMarks();
    close(done?.(mark) || from);
  }
  const current = async () => (await api(`/api/bookmarks?item=${id}`, 10000)).bookmark;
  async function read() {
    hold(true);
    say("Loading…");
    try {
      const mark = await current();
      if (removing && !mark) return finish(null);
      take(mark);
      hold(false);
      say("");
      if (removing) ask(true);
    } catch (e) {
      // (a save from here names no saved note, so it cannot replace one: it is refused and shown)
      hold(false);
      say(`What is saved could not be read: ${e.message}`, true);
    }
  }
  async function change(gone) {
    if (busy) return;
    const text = note.value;
    hold(true);
    theirs.hidden = true;
    say(gone ? "Removing…" : "Saving…");
    try {
      const out = await post(gone ? "/api/bookmarks/remove" : "/api/bookmarks", gone ? { item: id, revision } : { item: id, note: text, revision }, 10000);
      return finish(gone ? null : out.bookmark);
    } catch (e) {
      let words = `Not ${gone ? "removed" : "saved"}: ${e.message}`;
      if (e.status === 409) try {
        const mark = await current();
        // (the answer to an earlier try was lost: what was asked for is so already)
        if (gone ? !mark : mark?.note === text) return finish(mark);
        const mine = take(mark);
        words = !mark ? "Removed in another window. Save adds it again."
          : mine ? "Changed in another window. The note saved there is below. Save replaces it with yours."
          : "Changed in another window. This is the note now.";
        theirs.textContent = mark?.note || "(no note)";
        theirs.hidden = !mark || !mine;
      } catch { /* the refusal above is said */ }
      hold(false);
      ask(false);
      say(words, true);
      note.focus();
    }
  }

  note.addEventListener("input", remember);
  S.markOpen = { id, unsaved, close, stay(asked) { if (asked !== id) say("Save or cancel this note first."); note.focus(); } };
  $("main").append(form);
  note.focus();
  // (what is saved is read again: another device can have changed it since the page was loaded)
  if (removing || marked.has(id) || !S.marksRead) read();
}

function markRow(mark) {
  const { item } = mark;
  const open = (removing) => (e) => openMark(item, e.currentTarget, (now) => {
    const list = row.parentNode;
    if (!list) return null;
    if (now) {
      const changed = markRow(now);
      row.replaceWith(changed);
      return changed.querySelector("button.mark-edit");
    }
    row.remove();
    if (!list.firstElementChild) showTab("bookmarks", true);
    return $("panel");
  }, removing);
  const row = eventRow(mark.found ? mark.label : "This item is not in the archive any more",
    mark.found ? dotted(when(mark.ts), mark.ctx && `context ${mark.ctx}`, itemLink(item, `item ${item}`)) : `item ${item}`,
    mark.found && el("div", { class: "small muted excerpt", text: mark.text }),
    mark.note && el("pre", { class: "mark-text", text: mark.note }),
    el("div", { class: "row" },
      mark.found && el("button", { type: "button", class: "mark-edit", text: mark.note ? "Edit note" : "Add note", "aria-label": `${mark.note ? "Edit" : "Add"} note, item ${item}`, onclick: open(false) }),
      el("button", { type: "button", text: "Remove", "aria-label": `Remove the bookmark of item ${item}`, onclick: open(true) })));
  return row;
}

// Measure rendered rows so the same call works on a phone, a split pane and a wide stream.
// Only complete single lines need measuring. Batch reads before changing the layout.
const previewWidths = new ResizeObserver((changes) => {
  const updates = [];
  for (const { target: line } of changes) {
    if (!line.isConnected) { previewWidths.unobserve(line); continue; }
    if (!line.clientWidth) continue;
    const toggle = line.nextElementSibling;
    const fits = line.scrollWidth <= line.clientWidth;
    if (toggle.hidden !== fits) updates.push([toggle, fits]);
  }
  if (updates.length) keepPlace(() => {
    for (const [toggle, fits] of updates) toggle.hidden = fits;
  });
});

function toolPreview(node, item) {
  const label = item.group === "did" ? "exact request" : "exact result";
  const first = item.text.split(/\r\n?|\n/, 1)[0];
  const partial = item.cut || first !== item.text;
  const line = el("div", { class: "line", text: first + (partial ? " …" : "") });
  const btn = el("button", { class: "more", type: "button", text: label,
    hidden: !partial, "aria-expanded": "false" });
  const full = el("pre", { class: "body", hidden: true });
  node.append(line, btn, full);
  if (!partial) previewWidths.observe(line);
  btn.addEventListener("click", async () => {
    const open = full.hidden;
    btn.disabled = true;
    try {
      if (open) await expandText(item);
      full.textContent = open ? item.text : "";
      full.hidden = !open;
      line.hidden = open;
      btn.setAttribute("aria-expanded", String(open));
      btn.textContent = open ? "hide" : label;
    } catch (e) { btn.textContent = `${label}: ${e.message}. Retry`; }
    finally { btn.disabled = false; }
  });
}

function itemNode(item) {
  // The item may have been pending when an older page was sampled.
  if (item.kind === "mail_out" && item.delivery === "pending") pendingMail.add(item.id);
  const node = el("div", { class: `item g-${item.group} k-${item.kind}` + (item.error ? " error" : ""),
                           "data-id": item.id });
  const action = item.group === "did";
  node.append(headNode(action ? { ...item, label: "Action" } : item));
  if (action || item.group === "came_back") {
    toolPreview(node, item);
  } else if (item.group === "shown") {
    node.append(folded(item, item.fold ? 1 : 3));
  } else {
    node.append(folded(item, item.group === "thinking" ? 14 : 24));
  }
  if (item.pictures) node.append(thumbs(item));
  return node;
}

function dividers(prev, item) {
  const out = [];
  if (!prev || day(prev.ts) !== day(item.ts)) out.push(el("div", { class: "divider", text: day(item.ts) }));
  if (prev && item.ctx !== null && prev.ctx !== item.ctx) out.push(el("div", { class: "divider ctx", text: `new context ${item.ctx}` }));
  if (!prev && item.ctx !== null) out.push(el("div", { class: "divider ctx", text: `context ${item.ctx}` }));
  return out;
}

function entryNode(prev, item) {
  const entry = el("div", { class: "entry" }, ...dividers(prev, item), itemNode(item));
  entry._item = item;
  return entry;
}

function entries() { return $("entries"); }

// The entries of the archive in the stream; an entry still being written (`_live`) has no item yet.
function firstEntry() { let n = entries().firstElementChild; while (n && !n._item) n = n.nextElementSibling; return n; }
function lastEntry() { let n = entries().lastElementChild; while (n && !n._item) n = n.previousElementSibling; return n; }
function firstLive() {
  let found = null;
  for (let n = entries().lastElementChild; n && n._live; n = n.previousElementSibling) found = n;
  return found;
}

function shows(item) { return !S.groups || S.groups.has(item.group); }
function atNewest() { return S.mode === "stream" && S.atEnd; }

function topNode() {
  for (const e of entries().children) {
    const n = e._item || e._live ? e.lastElementChild : e;
    if (n && n.offsetTop + n.offsetHeight > $("stream").scrollTop) return n;
  }
}

// Another text size or spacing: every line moves, so a place inside a long entry is kept by its share of it.
function keepReading(change) {
  const box = $("stream"), n = topNode(), part = n ? (box.scrollTop - n.offsetTop) / n.offsetHeight : 0;
  keepPlace(change, n);
  if (part > 0 && !(S.stay.on && atNewest())) box.scrollTop = n.offsetTop + part * n.offsetHeight;
  S.mailStay.pin();
}

// Changes the stream without moving what is being read: at the newest it stays there; elsewhere the
// entry at the top of the box keeps its place (Safari does not do this by itself).
function keepPlace(change, mark) {
  const box = $("stream");
  if (S.stay.on && atNewest()) { change(); S.stay.pin(); return; }
  if (!mark?.isConnected) mark = topNode();
  // (the place from before the change: a box that got shorter has moved by itself)
  const before = mark ? box.scrollTop - mark.offsetTop : 0;
  change();
  if (mark && mark.isConnected) box.scrollTop = before + mark.offsetTop;
  return mark;
}

function bounds() {
  const first = firstEntry(), last = lastEntry();
  if (first) S.loadedMin = first._item.id;
  if (last) S.loadedMax = last._item.id;
}

function appendItems(items) {
  const box = entries();
  keepPlace(() => {
    for (const item of items) {
      if (box.querySelector(`.item[data-id="${Number(item.id)}"]`) || adopted(item) || !shows(item)) continue;
      const prev = lastEntry();
      box.insertBefore(entryNode(prev ? prev._item : null, item), firstLive());
      if (!S.stay.on) S.pendingNewer += 1;
    }
    while (S.stay.on && box.childElementCount > MAX_ENTRIES) { box.firstElementChild.remove(); S.atStart = false; }
  });
  bounds();
  // (read far back for a long time: what is new waits behind the button)
  if (!S.stay.on && atNewest() && box.childElementCount > 2 * MAX_ENTRIES) { S.atEnd = false; dropLiveNodes(); }
  topLine();
  newerButton();
}

function prependItems(items) {
  const box = entries();
  keepPlace(() => {
    const oldFirst = firstEntry();
    const frag = document.createDocumentFragment();
    let prev = null;
    for (const item of items) { frag.append(entryNode(prev, item)); prev = item; }
    box.prepend(frag);
    if (oldFirst && prev) {                       // the old first item now has an item before it
      oldFirst.querySelectorAll(":scope > .divider").forEach((d) => d.remove());
      oldFirst.prepend(...dividers(prev, oldFirst._item));
    }
    if (box.childElementCount > 2 * MAX_ENTRIES) {
      dropLiveNodes();
      while (box.childElementCount > 2 * MAX_ENTRIES) box.lastElementChild.remove();
      S.atEnd = false;
    }
  });
  bounds();
  topLine();
  newerButton();
}

function topLine() {
  setText("stream-top", S.groups?.size === 0 ? "No groups selected." : S.atStart ? "Beginning of the run" : (S.loadedMin ? "Scroll up for earlier items." : ""));
}

function newerButton() {
  const n = S.pendingNewer;
  setText("newer-words", n ? `${num(n)} new` : "Newest");
  $("newer").hidden = S.mode === "stream" ? S.atEnd && S.stay.on : !n;
}

function groupsParam() { return S.groups ? `&groups=${[...S.groups].join(",")}` : ""; }

// Every replacement owns its continuations, including scroll pages. A newest
// request covers a fixed interval. Keep arrivals beyond that interval until it returns.
function beginView(query = "") {
  const view = S.navigation = { query };
  dropLiveNodes();
  S.mode = "loading";
  S.loadedMin = S.loadedMax = null;
  S.pendingNewer = 0;
  entries().replaceChildren();
  setText("stream-top", S.groups?.size === 0 ? "No groups selected." : "Loading…");
  newerButton();
  return view;
}

async function loadNewest() {
  const view = beginView();
  for (;;) {
    const through = S.lastId;
    view.arrivals = [];
    let page;
    try {
      page = S.groups?.size === 0 ? { items: [] } :
        await api(`/api/items?before=${through + 1}${groupsParam()}`, 10000);
    } catch {
      if (view !== S.navigation) return;
      setText("stream-top", "Stream unavailable. Trying again…");
      await pause(3000);
      if (view !== S.navigation) return;
      continue;
    }
    if (view !== S.navigation) return;
    Activity.take(page.items);
    S.mode = "stream";
    S.atEnd = true;
    S.pendingNewer = 0;
    S.atStart = page.items.length < 100;
    S.stay.set(true);
    view.through = through;
    appendItems([...page.items, ...view.arrivals.filter((item) => item.id > through)]);
    delete view.arrivals;
    drawLive();
    return;
  }
}

async function loadOlder() {
  const view = S.navigation;
  if (view.older || S.atStart || S.loadedMin === null || S.mode !== "stream") return;
  view.older = true;
  const before = S.loadedMin;
  try {
    const page = await api(`/api/items?before=${before}${groupsParam()}`, 10000);
    if (view !== S.navigation || before !== S.loadedMin) return;
    if (page.items.length < 100) S.atStart = true;
    prependItems(page.items);
  } catch (e) { if (view === S.navigation) setText("stream-top", e.message); }
  finally { view.older = false; }
}

async function loadNewerPage() {
  const view = S.navigation, through = S.lastId;
  if (S.atEnd || S.loadedMax === null || view.newer || S.mode !== "stream") return;
  view.newer = true;
  const after = S.loadedMax;
  try {
    const page = await api(`/api/items?after=${after}${groupsParam()}`, 10000);
    if (view !== S.navigation || after !== S.loadedMax || S.atEnd) return;
    S.stay.set(false);
    appendItems(page.items);
    S.pendingNewer = 0;
    if ((!page.items.length && through === S.lastId) || S.loadedMax >= S.lastId) { S.atEnd = true; drawLive(); }
    newerButton();
  } catch (e) { if (view === S.navigation) setText("newer-words", "Update failed · Newest"); }
  finally { view.newer = false; }
}

async function jumpTo(id) {
  showView("stream");
  if (S.groups?.size === 0) return loadNewest();
  const view = beginView();
  let page;
  try { page = await api(`/api/items?around=${id}${groupsParam()}`, 10000); }
  catch (e) { if (view === S.navigation) return loadNewest(); return; }
  if (view !== S.navigation) return;
  S.mode = "stream";
  S.stay.set(false);
  S.atStart = false; S.atEnd = false;
  appendItems(page.items);
  S.pendingNewer = 0;
  S.atEnd = S.loadedMax !== null && S.loadedMax >= S.lastId;
  if (S.atEnd) drawLive();
  newerButton();
  const node = entries().querySelector(`.item[data-id="${Number(id)}"]`);
  // (an entry taller than the stream begins at its top, so that its time, kind and number are seen)
  if (node) { node.classList.add("hit"); node.scrollIntoView({ block: node.offsetHeight > $("stream").clientHeight ? "start" : "center" }); }
}

function onNewItems(items) {
  if (!items.length) return;
  if (S.navigation?.arrivals) S.navigation.arrivals.push(...items);
  else if (atNewest()) {
    // Playback can release a whole poll after Newest has already loaded the
    // tail of that interval. Its earlier rows belong on the Older page.
    const covered = Math.max(S.navigation.through || 0, S.loadedMax || 0);
    appendItems(items.filter((item) => item.id > covered));
  } else { items.forEach(adopted); S.pendingNewer += items.filter(shows).length; newerButton(); }
  for (const item of items) if (item.kind === "mail_out") deliveryChanged(item);
}

const pendingMail = new Set(), checkingMail = new Set();
function deliveryChanged(item) {
  if (item.delivery === "pending") pendingMail.add(item.id);
  else {
    pendingMail.delete(item.id);
    // Either the page or the delivery check can finish first.
    for (const row of S.navigation.arrivals || []) {
      if (row.id === item.id) Object.assign(row, { delivery: item.delivery, label: item.label });
    }
    const entry = entries().querySelector(`.item[data-id="${Number(item.id)}"]`);
    if (entry) entry.querySelector(".label").textContent = item.label;
  }
  if (item.delivery === "sent") notify("New message", item.text.slice(0, 140), "mail" + item.id, "messages");
}

function checkDeliveries(pending) {
  if (!pending) return;
  for (const id of pending) pendingMail.add(id);
  for (const id of pendingMail) {
    if (pending.includes(id) || checkingMail.has(id)) continue;
    checkingMail.add(id);
    api(`/api/item?id=${id}`, 10000).then(deliveryChanged)
      .catch(() => {}).finally(() => checkingMail.delete(id));
  }
}

async function search(q) {
  if (!q.trim()) return loadNewest();
  showView("stream");
  const view = beginView(q);
  S.mode = "search";
  S.stay.set(false);
  const box = entries(), label = el("div", { class: "divider" });
  let count = 0, before;
  const more = historyButton("Earlier results", true, async () => {
    await page();
    return before;
  });
  async function page() {
    const res = await api(`/api/search?q=${encodeURIComponent(q)}${groupsParam()}${before ? "&before=" + before : ""}`, 10000);
    if (view !== S.navigation) return;
    count += res.items.length;
    before = res.more && res.items.at(-1)?.id;
    label.textContent = `${count} shown${before ? " (more available)" : ""} for “${q.length > 80 ? q.slice(0, 80) + "…" : q}”, newest first` +
      (res.words_cut ? " · only the first 16 words searched" : "");
    for (const item of res.items) {
      const node = itemNode(item);
      node.querySelector(".head").prepend(el("span", { text: day(item.ts) }));
      node.append(el("div", {}, el("button", { class: "more", type: "button", text: "show it in the stream", onclick: () => jumpTo(item.id) })));
      box.insertBefore(node, more);
    }
    more.hidden = !before;
    setText("stream-top", "");
  }
  box.replaceChildren(label, el("button", { type: "button", text: "Back to the stream", onclick: () => { $("search").value = ""; loadNewest(); } }), more);
  $("stream").scrollTop = 0;
  more.hidden = true;
  if (S.groups?.size === 0) return;
  try { await page(); }
  catch (e) { if (view === S.navigation) setText("stream-top", e.message); }
}

// ---------------------------------------------------------------- the entry being written

// A reply being written (/api/live): its thinking, then what it says after it, each the newest entry
// of the stream, growing at its end. Once the archive has the item, the same entry becomes that
// item (`adopted`): nothing is drawn a second time.
const LIVE_LABEL = { thinking: "thinking", text: "said (not sent to you)", call: "writing an action" };
const LIVE_GROUP = { thinking: "thinking", text: "wrote", call: "did" };
const HOLD_SECONDS = 50;
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

function newReply(line) {
  const part = (kind) => ({ kind, group: LIVE_GROUP[kind], raw: "", entry: null, pre: null, done: false });
  return { reply: line.reply, began: line.began || line.now / 1000, next: 0, ended: false, polls: 0,
           player: new Player(), seen: {}, parts: { thinking: part("thinking"), text: part("text"), call: part("call") } };
}

// One element for each line of the text: only the last one is laid out again as it grows, and
// what stands there is never touched (a selection in it stays).
function grow(pre, text) {
  text.split("\n").forEach((line, i) => {
    if (i || !pre.lastChild) pre.append(el("div", { class: "ln" }, document.createTextNode("")));
    if (line) pre.lastChild.lastChild.appendData(line);
  });
}

function drawPart(reply, part) {
  if (part.entry || part.done || !part.raw.trim() || !atNewest() || !shows(part)) return;
  const pre = el("pre", { class: "live-text" });
  grow(pre, part.raw);
  const node = el("div", { class: `item live g-${part.group}` },
    headNode({ ts: reply.began, label: LIVE_LABEL[part.kind] }), el("div", { class: "body" }, pre));
  part.entry = el("div", { class: "entry" }, node);
  part.entry._live = part;
  part.pre = pre;
  entries().append(part.entry);
}

function drawLive() {
  dropLiveNodes();
  for (const r of S.replies) for (const p of Object.values(r.parts)) drawPart(r, p);
  S.stay.pin();
}

function dropLiveNodes() {
  for (const r of S.replies) for (const p of Object.values(r.parts)) { if (p.entry) p.entry.remove(); p.entry = null; }
}

function write(reply, out) {
  for (const [kind, text] of out) {
    const part = reply.parts[kind];
    part.raw += text;
    if (part.entry) grow(part.pre, text); else drawPart(reply, part);
  }
  if (out.length) S.stay.pin();
}

// The item of a finished reply takes over the entry it was written in, where it stands. True: it
// is in the stream (or left out by the filter) and needs no entry of its own.
function adopted(item) {
  if (item.kind === "action" || item.kind === "cut_reply") {       // (a call as it was written: its item says it better)
    const r = [...S.broken, ...S.replies].find((x) => x.parts.call.raw && !x.parts.call.done && item.ts >= x.began - 1 &&
      (item.kind === "cut_reply" || x.parts.call.raw.startsWith(item.tool + " ")));
    if (r) {
      if (r.player.waiting) write(r, r.player.rest());
      r.parts.call.done = true;
      if (r.parts.call.entry) r.parts.call.entry.remove();
      r.parts.call.entry = null;
    }
  }
  if (item.kind !== "thought" && item.kind !== "cut_reply") return false;
  const same = (a, b) => !!a && !!b && (a.startsWith(b) || b.startsWith(a));
  for (const r of S.replies) {
    const { thinking, text } = r.parts;
    const part = item.kind === "cut_reply" ? (thinking.raw && !thinking.done ? thinking : text)
               : item.group === "thinking" ? thinking : text;
    if (part.done || item.ts < r.began - 1) continue;
    if (r.player.waiting && same(part.raw, item.text)) write(r, r.player.rest());
    if (!same(part.raw, item.text)) continue;
    part.done = true;
    if (item.kind === "cut_reply" && text !== part) {   // (one item holds both)
      text.done = true;
      if (text.entry) text.entry.remove();
      text.entry = null;
    }
    const entry = part.entry;
    part.entry = null;
    if (!entry) return false;
    if (!shows(item)) { entry.remove(); return true; }
    // Preserve archive order when identical text in quick replies matched a later entry.
    if (entry !== firstLive()) {
      entry.remove();
      return false;
    }
    if (item.text.length > part.raw.length) { grow(part.pre, item.text.slice(part.raw.length)); part.raw = item.text; }
    if (part.raw !== item.text && (!item.cut || [...part.raw].length !== item.length || part.gap)) {
      entry.remove();
      return false;
    }
    item.text = part.raw;
    item.cut = false;
    let prev = entry.previousElementSibling;
    while (prev && !prev._item) prev = prev.previousElementSibling;
    const node = entry.lastElementChild;
    node.className = `item g-${item.group} k-${item.kind}`;
    node.dataset.id = item.id;
    const head = headNode(item);
    node.firstElementChild.replaceWith(head);
    if (item.text.length > 1500 || item.cut) {
      const btn = el("button", { class: "more", type: "button", text: "fold" });
      btn.addEventListener("click", () => keepPlace(() => { part.pre.parentNode.replaceWith(folded(item, 14)); btn.remove(); }));
      head.insertBefore(btn, head.querySelector(".num"));
    }
    delete entry._live;
    entry._item = item;
    entry.prepend(...dividers(prev ? prev._item : null, item));
    return true;
  }
  // (one called broken off that the archive got after all: its entry goes, the item comes as any other)
  for (const r of S.broken) for (const p of Object.values(r.parts)) {
    if (p.entry && p.kind !== "call" && item.ts >= r.began - 1 && same(p.raw, item.text)) { p.entry.remove(); p.entry = null; }
  }
  return false;
}

// Replies that are over go from the list once the archive has them. One the archive never got (the
// model server went away in the middle of it) stays readable, and says so.
function settleReplies() {
  S.replies = S.replies.filter((r) => {
    if (!r.ended || r.player.waiting) return true;
    const open = Object.values(r.parts).filter((p) => p.raw.trim() && !p.done);
    if (!open.length) return false;
    if (++r.polls < 4) return true;
    for (const p of open) if (p.entry) {
      const there = [...entries().children].slice(-60).some((e) => e._item && e._item.kind === "thought" && e._item.ts >= r.began - 1 && p.raw.startsWith(e._item.text));
      if (there) { p.entry.remove(); p.entry = null; continue; }
      p.entry.querySelector(".num").textContent = "broken off, not kept";
      p.entry.lastElementChild.classList.remove("live");
      delete p.entry._live;                             // (what comes now stands below it)
    }
    S.broken = [...S.broken, r].slice(-5);
    return false;
  });
}

function endReply(r) {
  if (r.ended) return;
  r.ended = true;
  setTimeout(poll, 120);                         // (its items are in the archive a moment later)
}

// The piece file may stop mid-reply. Reuse the live entry only when the
// fallback tail overlaps text already received.
function continueTail(r, line) {
  if (!line.tail || !line.live || !r || r.ended || r.reply === line.reply) return;
  write(r, r.player.rest());
  for (const kind of ["thinking", "text"]) {
    const have = r.parts[kind].raw, tail = line.tail[kind];
    if (!have || !tail || !(tail.startsWith(have) || tail.includes(have.slice(-200)))) continue;
    r.reply = line.reply;
    r.next = 0;
    r.seen = { thinking: r.parts.thinking.raw, text: r.parts.text.raw };
    return;
  }
}

function onLive(line) {
  const local = performance.now();
  let r = S.replies[S.replies.length - 1];
  continueTail(r, line);
  if (line.reply && (!r || r.reply !== line.reply)) {
    if (!line.live) { if (r && line.over) endReply(r); return; }
    if (r) { write(r, r.player.rest()); endReply(r); }
    r = newReply(line);
    S.replies.push(r);
    // What was written before the page looked is there at once; from then on it flows.
    const pieces = line.pieces || [], old = pieces.filter((p) => p[1] < line.now - 2000);
    write(r, old.map(([kind, , text]) => [kind, text]));
    line.pieces = pieces.slice(old.length);
  }
  if (!r || r.ended) return;
  if (line.reply === r.reply) {
    if (line.next) r.next = line.next;
    if (line.pieces?.length) S.wroteAt = line.pieces.at(-1)[1] / 1000;
    if (line.pieces && line.pieces.length) r.player.take(line.pieces, line.now, local);
    if (line.tail) takeTail(r, line, local);
  }
  if (line.over && !line.live) endReply(r);                    // (only when it is known: silence is no end)
  if (r.player.waiting) play();
}

// A harness that offers only the end of the reply, twice a second: what is new in it.
function takeTail(r, line, local) {
  for (const kind of ["thinking", "text"]) {
    const tail = line.tail[kind] || "", have = r.seen[kind] || "";
    if (!tail || tail === have) continue;
    S.wroteAt = line.now / 1000;
    let from = tail.startsWith(have) ? have.length : -1;
    if (from < 0) {
      const end = have.slice(-200), at = tail.lastIndexOf(end);
      if (at >= 0) from = at + end.length;
    }
    if (from < 0) r.parts[kind].gap = true;
    r.player.take([[kind, line.now, from < 0 ? "\n[…]\n" + tail : tail.slice(from), 500]], line.now, local);
    r.seen[kind] = tail;
  }
}

function play() {
  if (S.playing) return;
  S.playing = true;
  const frame = () => {
    let more = false;
    for (const r of S.replies) { write(r, r.player.step(performance.now())); more = more || r.player.waiting; }
    if (more) requestAnimationFrame(frame);
    else { S.playing = false; heldItems(); }
  };
  requestAnimationFrame(frame);
}

// New items wait (at most a second and a half) until the end of the reply they belong to has appeared.
function heldItems(items) {
  if (items && items.length) { if (!S.held.length) S.heldSince = performance.now(); S.held.push(...items); }
  if (!S.held.length) return;
  const r = S.replies[0];
  if (r && S.replies.length === 1 && r.player.waiting && !document.hidden && performance.now() - S.heldSince < 1500) return;
  onNewItems(S.held.splice(0));
}

// One answer that stays open and brings each piece as it comes; where something on the way holds
// the answer back until it is whole, short looks instead.
async function liveLoop() {
  for (;;) {
    if (document.hidden || S.shut) { await pause(1000); continue; }
    const r = S.replies[S.replies.length - 1];
    const from = (r && !r.ended ? `reply=${encodeURIComponent(r.reply)}&from=${r.next}` : "reply=&from=0") + `&${fromHere()}`;
    const stop = new AbortController();
    let first = 0;
    try {
      if (S.shortLooks) {
        const line = await api(`/api/live?${from}`, 10000);
        onLive(line);
        await pause(line.live ? 120 : 500);
        continue;
      }
      first = setTimeout(() => { S.shortLooks = true; stop.abort(); }, 4000);
      const answer = await ask(`/api/live?${from}&hold=${HOLD_SECONDS}`, { signal: stop.signal });
      if (!answer.ok || !answer.body) throw new Error("no live words");
      const reader = answer.body.getReader(), words = new TextDecoder();
      let rest = "", least = Infinity, late = 0, heard = false;
      for (;;) {
        const { done, value } = await reader.read();
        if (done || S.left) break;
        clearTimeout(first);
        first = setTimeout(() => stop.abort(), 12000);  // (a line comes every 5 seconds at least)
        heard = true;
        rest += words.decode(value, { stream: true });
        const lines = rest.split("\n");
        rest = lines.pop();
        for (const text of lines) {
          const line = JSON.parse(text), took = Date.now() - line.now;
          least = Math.min(least, took);
          if (took - least > 1500 && ++late > 20) { S.shortLooks = true; stop.abort(); }
          onLive(line);
        }
        if (document.hidden) stop.abort();
      }
      if (S.left) stop.abort();
      if (!heard) await pause(1000);
    } catch { await pause(500); }
    clearTimeout(first);
  }
}

// The action under way, marked on its own entry.
function showRunning(d, now) {
  let found = null;
  if (d.what === "tool" && d.call_id) {
    found = [...entries().children].find((e) => e._item?.group === "did" && e._item.call_id === d.call_id);
  }
  if (S.runningMark && (!found || !found.contains(S.runningMark))) { S.runningMark.remove(); S.runningMark = null; }
  if (!found) return;
  if (!S.runningMark) {
    S.runningMark = el("span", { class: "running" });
    const n = found.querySelector(".num");
    n.parentNode.insertBefore(S.runningMark, n);
  }
  S.runningMark.textContent = `running, ${span(d.since ? now - d.since : 0)}`;
}

// ---------------------------------------------------------------- state at a glance

const SLOW_START = 300;                   // seconds after which a start is called long (a model loads in one or two minutes)
const DOING = { tool: "Running a tool", waiting: "Waiting", paused: "Pausing" };
// What a start waits for (ui/life.py _waits_for), in the few words the line under the title has room for.
const startWaits = (what) => /start failed/.test(what) ? "start failed, shutting its computer down"
  : /still starting up/.test(what) ? "its computer is starting up" : "waiting for its computer";

function showStatus(st) {
  const runningChanged = S.status?.running !== st.running;
  if (S.info.live && !messagesDisabled() && S.status?.awaiting_archive !== st.awaiting_archive) {
    for (const id of ["message", "attach", "files"]) $(id).disabled = !!st.awaiting_archive;
    $("message").placeholder = st.awaiting_archive ? "Messages available after Start" : "Write to the model";
  }
  const wasStopped = checkpointsEnabled() && checkpointStopped();
  S.status = st;
  showRunState();
  showOtherMachine(st);
  if (wasStopped && !checkpointStopped() && !S.checkpointPending) {
    const form = $("checkpoint-form");
    if (form && !form.hidden) {
      form.hidden = true;
      setText("checkpoint-status", st.running ? "The run is active. Reopen Checkpoints after it stops."
        : "Reopen Checkpoints once the run is stopped and the VM is off.");
    }
    for (const button of document.querySelectorAll(".checkpoint-branch, .checkpoint-restore, #branch-confirm, #restore-confirm")) button.hidden = true;
  }
  const info = S.info;
  const d = st.doing || {};
  let head = st.state_words;
  // (the title stays short and inside its column: what a start waits for is in the small line below it)
  const waits = st.state === "starting" && !st.running && st.waits_for || "";
  let slow = "";
  if (st.state === "never_started") head = stateWords(st);
  if (st.state === "starting") {
    head = "Starting…";
    if (S.normal?.kind === "start" && !S.normal.problem && !S.urgent) $("power-said").hidden = true;
  }
  if (st.state === "unknown") head = "Activity unconfirmed";
  if (st.state === "running") {
    head = DOING[d.what] || d.words || "Running";
    if (d.until) head += ` until ${clock(d.until)}`;
    else if (d.since) head += ` · ${span(st.now - d.since)}`;
  }
  if (st.state === "stopped_by_hand") head = stopHeadline(st.facts);
  if (st.state === "stopped_by_harness") head = "Stopped by the harness";       // (why: Details, Status)
  // A start that hangs still says it is starting: how long, and after some minutes what can be done.
  const began = st.state === "starting" ? st.starting_since : st.state === "running" && d.what === "starting" ? d.since : null;
  if (began) {
    if (st.state === "starting") head += ` ${span(st.now - began)}`;
    if (st.now - began > SLOW_START) slow = `longer than usual. You can press ${st.running ? "Stop" : "Emergency stop"}.`;
  }
  if (st.power?.emergency) head = "Emergency stop in effect";
  head = head[0].toUpperCase() + head.slice(1);
  setText("state", head);
  const under = st.power?.emergency ? [] : [slow, waits && startWaits(waits)].filter(Boolean);
  const whole = st.power?.emergency ? [] : [waits && `Waiting for ${waits}.`, slow && `${slow[0].toUpperCase()}${slow.slice(1)}`,
    slow && "The file harness-log.txt in the run's folder says more."].filter(Boolean);
  $("state").title = [head, ...whole].join("\n");
  $("state").className = "big" + (/stopped_by_harness|emergency|crashed|down/.test(st.state) ||
    st.power?.emergency || head === "Stop unconfirmed" ? " problem" : "");
  setText("doing", [...under, d.tool].filter(Boolean).map((words) => ` · ${words}`).join(""));
  $("doing").parentNode.title = [info.folder, ...whole, d.tool].filter(Boolean).join("\n");
  showRunning(d, st.now);
  showFacts(st);

  showContext(st.context || {});
  setText("speed", st.speed ? `${st.speed} tok/s` : "–");
  setText("uptime", st.uptime_since ? span(st.now - st.uptime_since) : "–");

  if (detailVisible("state")) followState();
  showPower(st);
  showAlert(st);
  showActivity(st);
  checkDeliveries(st.pending_out);
  // The inbox can stay unchanged while the model starts or stops.
  if (runningChanged && S.pending.length && !info.no_door) {
    for (const m of S.pending) {
      const node = mailNodes.get(m.key);
      if (node) updateMailMeta(node, m);
    }
    S.mailStay.pin();
  }
  if (S.mailMark !== st.mail_mark) { S.mailMark = st.mail_mark; loadMail(); }
  lookForSeen();                                    // (and one not noted yet is noted again)
  $("mail-count").hidden = !st.unread;
  setText("mail-count", st.unread > 99 ? "99+" : String(st.unread || ""));
  const mail = messagesDisabled() ? "Message history" : "Messages";
  $("toggle-mail").setAttribute("aria-label", st.unread ? `${mail}, ${st.unread} unread` : mail);
  setText("mail-title", st.unread ? `${mail} (${st.unread} new)` : mail);
  // Added to a Dock, a home screen or as an app, the page keeps its own name: the window's title may be taken
  // for the app's. In a browser's tab the run and what it does say more. (The run's name is in the page.)
  const installed = navigator.standalone === true || matchMedia("(display-mode: standalone), (display-mode: minimal-ui)").matches;
  document.title = ($("alert").hidden ? "" : "ALERT ") + (st.unread ? `(${st.unread}) ` : "") + (installed ? document.querySelector('meta[name="application-name"]')?.content || "Persistence Harness" : `${info.name}: ${head}`);
}

function showContext(c) {
  const size = S.info.context, tokens = c.tokens || 0, first = size.marks[0];
  const fill = $("ctx-fill");
  fill.style.width = `${Math.min(100, tokens / size.window * 100)}%`;
  fill.classList.toggle("past", first.after ? tokens > first.at : tokens >= first.at);
  setText("ctx-words", num(tokens) + " / " + Math.round(size.window / 1000) + "K");
  $("ctx-bar").setAttribute("aria-label", `${c.no ? `number ${c.no}` : c.last ? `none open, the last was number ${c.last}` : "none yet"}, ${num(tokens)} of ${num(size.window)} tokens`);
}

// Context thresholds, marked and named on the bar itself.
function setupContext() {
  const size = S.info.context, row = $("ctx-labels");
  size.marks.forEach((m, i) => {
    const at = m.at / size.window * 100, last = i === size.marks.length - 1 ? " ceiling" : "";
    const mark = el("div", { class: "mark" + last });
    mark.style.left = `${at}%`;
    $("ctx-bar").append(mark);
    const label = m.at % 1000 ? num(m.at) : `${m.at / 1000}K`;
    const words = el("span", { class: "mark-words" + last, text: `${m.words} ${label}` });
    words.title = m.words + (m.after ? " past " : " at ") + num(m.at) + " tokens";
    row.append(words);
  });
}

// Stopped or not, as three separate facts (harness/stopfacts.py): the model's thinking, the model's machine,
// the model's internet. A headline that says "stopped" while the model's machine runs or the model's internet is open
// says so, never one plain "stopped" for all three.
const FACTS = [["thinking", "the model's thinking"], ["machine", "the model's machine"], ["internet", "the model's internet"]];
const AS_IT_SHOULD = {
  runs: { thinking: ["running"], machine: ["running", "none"], internet: ["open", "none"] },
  stopped: { thinking: ["stopped"], machine: ["frozen", "off", "none"], internet: ["cut", "none"] },
};

function stopHeadline(facts) {
  if (!facts || facts.error) return "Stop unconfirmed";
  if (facts.all_stopped) return "Stopped";
  if (facts.thinking?.value === "stopped") return "Model stopped";
  return facts.thinking?.value === "stopping" ? "Stopping…" : "Stop unconfirmed";
}

function stateWords(st) {
  const f = st.facts;
  if (st.awaiting_archive && st.state === "never_started") return "Ready to start";
  if (!/stopped|crashed/.test(st.state)) return st.state_words;
  if (!f || f.error) return `${st.state_words} (the model's thinking; the model's machine and internet not looked at yet)`;
  if (f.all_stopped) return st.state_words;
  const still = [];
  if (f.thinking.value !== "stopped") still.push(`the model's thinking ${f.thinking.value}`);
  if (f.machine.value === "running") still.push("the model's machine running");
  if (f.internet.value === "open" || f.internet.value === "down") still.push(`the model's internet ${f.internet.value}`);
  for (const [key, label] of FACTS) if (f[key].value === "unknown") still.push(`${label} not known`);
  return `${st.state_words}, the model's thinking only: ${still.join(", ")}`;
}

// Every notice (#news) floats under the row of tabs and goes by itself: off the screen only, what it says
// stays under Alerts and in the title. A stop that failed or is not confirmed, and what needs an answer, stay
// until closed. Each state of a notice is shown once, however often it is read again.
const NEWS_MS = 5000;
const newsStays = (n) => n === $("approval-alert") || n === $("changed") ||
  n === $("other-machine") ||                                     // (the only place with its button)
  (n === $("alert") && /\burgent\b/.test(n.className)) || (n === $("connection") && (S.shut || !$("connection-open").hidden)) ||
  (n === $("power-said") && /\bproblem\b/.test(n.className) && (S.powerRequest?.kind !== "start" || !!S.urgent?.problem));
const newsState = (n) => n === $("alert") ? S.shownAlertKey : n === $("notice") ? S.shownNoticeKey
  : n === $("connection") ? $("connection-title").textContent + $("connection-words").textContent
  : n === $("power-said") ? $("power-summary").textContent : n.textContent;

function settleNews(n) {
  const stays = !n.hidden && newsStays(n), now = n.hidden ? "" : `${stays} ${newsState(n)}`;
  if (n._news === now) return;
  n._news = now;
  clearTimeout(n._newsTimer);
  delete n.dataset.gone;
  if (!now || stays) return;
  n._newsTimer = setTimeout(function leave() {
    if (document.hidden || n.matches(":hover, :focus-within")) n._newsTimer = setTimeout(leave, 1000);
    else n.dataset.gone = "";
  }, NEWS_MS);
}

// A dismissal lasts until the condition clears or a different event replaces it.
function showCard(id, key, label, text, why = "", page = "") {
  const card = $(id);
  if (!key) {
    card.hidden = true;
    card._event = null;
    return;
  }
  card.title = why;
  if (card._event === key) return;
  card._event = key;
  if (text) card.replaceChildren(el("span", { text }));
  if (text && page) {
    const go = typeof page === "function", words = go ? "Show" : "Details";
    card.append(el("button", { type: "button", class: "small-button", text: words, "aria-label": `${words}${go ? "" : " of"} ${label}`,
      onclick: () => { card.hidden = true; if (go) page(); else openDrawer(page); } }));
  }
  if (!card.querySelector(".icon-button")) {
    card.append(iconButton("close", "Dismiss " + label, () => { card.hidden = true; }, "small-button"));
  }
  card.hidden = false;
}

// For a minute and a half after a stop's own check found everything stopped, a quick look that cannot tell yet
// is not said beside it. What it sees running or open is always said.
const justChecked = (st) => !st.running && !!st.power?.emergency && !!st.alert && st.now - st.alert.ts < 90 &&
  /emergency stop at /.test(st.alert.text) && !plainAlert(st.alert.text).urgent;

function showFacts(st) {
  const f = st.facts, stopped = /stopped|crashed|never|ended/.test(st.state);
  const should = AS_IT_SHOULD[stopped ? "stopped" : "runs"];
  // While a start is under way the three are only not up yet; Status still shows what was seen. (A stop asked
  // for before the start may stand until the new harness has taken over: it counts only for a run that holds.)
  const starting = !st.power?.emergency && !(st.running && st.power?.stop) && (st.state === "starting" ||
    (st.state === "running" && st.doing?.what === "starting") || (st.state === "never_started" && S.normal?.kind === "start") ||
    (S.normal?.kind === "start" && !S.normal.done && !S.normal.problem && !runsAgain(st)));
  for (const [key, label] of FACTS) {
    const fact = f?.[key];
    let words = "";
    if (S.info.live && !starting && (f || stopped)) {
      if (!f || f.error) {
        if (key === "thinking") words = f ? "Status unavailable" : "Checking status…";
      } else if (!should[key].includes(fact.value) && !(key === "thinking" && st.pc.on) && !(fact.value === "unknown" && justChecked(st))) {
        const inHeader = key === "thinking" && ((fact.value === "unknown" && st.state === "unknown") || st.state === "ending");
        if (!inHeader) {
          const name = { thinking: "Model", machine: "VM", internet: "Internet" }[key];
          words = name + " status: " + (fact.value === "unknown" ? "unconfirmed" : fact.value);
        }
      }
    }
    showCard("fact-" + key, words, label + " status", words, f?.error || fact?.detail, "state");
  }
  showCard("door-problem", st.door_problem, "message warning",
    /could not be entered/.test(st.door_problem) ? "The message folder could not be checked." : "Messages to the model are waiting.", st.door_problem, "state");
}

// For the owner alone, from what was read anyway. Said once for each quiet stretch or repeated thing.
function showActivity(st) {
  // (words being written are heard only while the page is looked at, so it is first heard for a moment)
  if (document.hidden) { S.lookedAt = 0; return; }
  S.lookedAt ||= st.now;
  if (st.now - S.lookedAt < 15) return;
  const { quiet, repeats } = Device.values, since = quiet ? Activity.quietSince(st, S.wroteAt) : null;
  const long = since && st.now - since >= quiet * 60;
  showCard("quiet-note", long ? String(since) : null, "quiet notice", long ? `No new activity from the model since ${cardTime({ ts: since })}.` : "");
  const call = repeats && st.running ? Activity.repeated(Activity.did) : null, found = call || (repeats && st.running ? Activity.repeated(Activity.said) : null);
  const what = call ? `call (${String(call.tool).slice(0, 40)})` : "text";
  showCard("repeat-note", found?.key, "repeat notice", found ? `Same ${what} ${Activity.SAME} times or more in the last ${Activity.LAST}.` : "", "",
    () => { if (!$("drawer").hidden) closeDrawer(); $("stream").focus(); jumpTo(found.id); });
}

// An alert stands above every tab until it was seen; a notice (nothing stopped, nothing to do) goes by
// itself. Both say what happened in plain words (notices.js); every whole line is under Details, Alerts.
// The run really works again: a harness holds it, its activity is confirmed, and no stop is in force.
const runsAgain = (st) => !!(st.running && st.uptime_since && !st.power?.emergency && !st.power?.stop &&
  !["starting", "unknown", "ending", "machine_down", "model_down"].includes(st.state));

// A start that came up ends what an earlier stop left on screen: the words in the bar, and the card, which stays
// under Alerts as a past entry with its time.
function endPastStop(st) {
  if (!runsAgain(st)) return;
  if (st.alert && st.alert.key !== store.get("seenAlert", null) && stopsArePast(st.alert, store.get("seenAlert", null), st.uptime_since)) {
    S.pastAlert = st.alert.key;                          // (held here too, where the browser keeps nothing)
    store.set("seenAlert", st.alert.key);
  }
  const stop = S.urgent;
  if (!stop?.done || stop.problem || !(st.uptime_since > stop.stoppedAt)) return;
  S.urgent = null;
  if (S.normal) setPowerLine(S.normal, S.normal.problem, S.normal.summary, !S.normal.done);
  else $("power-said").hidden = true;
}

function showAlert(st) {
  endPastStop(st);
  showCard("history-note", st.history_note, "history notice", st.history_note, "", "alerts");
  const { alert, notice } = st, box = $("alert"), seen = store.get("seenAlert", null);
  box.hidden = !alert || alert.key === seen || alert.key === S.pastAlert;
  if (!box.hidden && S.shownAlertKey !== alert.key) {
    S.shownAlertKey = alert.key;
    const card = cardAlert(alert, seen);
    S.alertShown = card.line;
    box.className = card.urgent ? "alert urgent" : "alert";
    setText("alert-text", card.text);
    setText("alert-time", cardTime(card));
    const hide = () => {
      store.set("seenAlert", alert.key);
      box.hidden = true;
      if ($("emergency-mark").dataset.above === "true") $("emergency-mark").hidden = true;
    };
    $("alert-seen").onclick = hide;
    $("alert-more").onclick = () => { hide(); openDrawer("alerts"); };
    notify("Alert", card.text, "alert" + alert.key, "alerts");
  }
  // The stop in effect needs no second card while the alert shown is about that same stop.
  const stop = /^emergency stop at \S+ \S+/.exec(st.power?.emergency || "")?.[0];
  $("emergency-mark").dataset.above = String(!box.hidden && !!stop && S.alertShown.includes(stop));
  const line = $("notice"), before = store.get("seenNotice", null);
  line.hidden = !notice || notice.key === before;
  if (!line.hidden && S.shownNoticeKey !== notice.key) {
    S.shownNoticeKey = notice.key;
    setText("notice-text", plainAlert(notice.text).text);
    setText("notice-time", cardTime({ ts: notice.ts, more: unseenLines(notice, before) - 1 }));
    const hide = () => { store.set("seenNotice", notice.key); line.hidden = true; };
    $("notice-seen").onclick = hide;
    $("notice-more").onclick = () => { hide(); openDrawer("alerts"); };
  }
}

// (only what the few words leave out: when, and how many more there are)
function cardTime({ ts, more }) {
  const at = !ts ? "" : day(ts) === day(Date.now() / 1000) ? clock(ts).slice(0, 5) : when(ts).slice(0, -3);
  return [at, more > 0 && `${num(more)} more`].filter(Boolean).join(" · ");
}

function noticeNodes(notices) {
  return notices.map((n) => el("div", { class: "hang", text: `${n.ts ? when(n.ts) + ": " : ""}${n.text}` }));
}

function alertNodes(alerts) {
  return alerts.map((a) => {
    const plain = plainAlert(a.text);
    return el("div", { class: "alert-entry" }, plain.unknown ? null : el("strong", { text: plain.text }),
      el("div", { class: "problem hang", text: `${a.ts ? when(a.ts) + ": " : ""}${appWords(a.text)}` }));
  });
}

// ---------------------------------------------------------------- the one request a second

async function poll() {
  if (!S.ready || S.polling) return;
  if (S.left) return pollElsewhere();
  S.polling = true;
  const gone = new Promise((done) => { S.goneFrom = done; });              // (the rhythm goes on when the page is left)
  // Only a poll started after the switch was acknowledged can unlock it.
  const refreshPc = S.pcBusy === "refresh";
  const observation = S.observation;
  try {
    const r = await Promise.race([api(`/api/poll?after=${S.lastId}&${fromHere()}`, 10000), gone]);
    if (!r) return;
    readObservation(r.observation, observation);
    readApproval(r.approval_pending);
    readAutomation(r.automation);
    S.failures = 0;
    S.shut = false;
    showConnection(null);
    S.heard = Date.now() / 1000;
    if (r.last < S.lastId) return leaveRun(true);        // (the archive was put back: its numbers begin again)
    S.lastId = nextAfter(S.lastId, r);
    if (!S.awayLoading) store.set("lastSeen", S.lastId);
    if (refreshPc) S.pcBusy = false;
    Activity.take(r.items);
    heldItems(r.items);
    showStatus(r.status);
    if (!S.held.length && !r.more) settleReplies();
    if (r.more) setTimeout(poll, 50);
    if (S.outdated) loadWhenCalm();
  } catch (e) {
    S.failures += 1;
    S.shut = keyEnded(e);
    showConnection(e);
    readObservation(null, observation);
    readApproval(null);
    if (S.powerKind === "start") closeConfirm(false);       // (a question about a stop stays: the viewer may just be changing)
    $("power-start").disabled = true;
    syncPcButton();
    setText("state", Moved.trouble(e) ? "Viewer moved to another run" : "Reconnecting…");
    $("state").title = "Unable to reach the PC. Showing the last known status.";
    $("state").className = "big whole problem";
  } finally {
    S.polling = false;
  }
}

function schedule() {
  const wait = document.hidden ? 10000 : (S.failures ? Math.min(10000, 1000 * S.failures) : 1000);
  setTimeout(async () => { if (!S.shut || S.left) await poll(); schedule(); }, wait);
}

// ---------------------------------------------------------------- the two views, and the model's screen

function showView(view) {
  returnToWorkspace();
  if (view !== "screen" || !S.info.live) view = "stream";
  S.view = view;
  store.set("view", view);
  for (const b of document.querySelectorAll("#views button")) {
    const on = b.dataset.view === view;
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
    $(`view-${b.dataset.view}`).classList.toggle("off", !on);
  }
  $("stream-tools").hidden = view !== "stream";
  $("screen-time").hidden = view !== "screen";
  if (view === "screen" && S.screenNow) S.screenNow();
}

let screenUrl = null;
async function screenLoop() {
  if (!S.info.live) return;
  if (S.info.world !== "vm") { setText("screen-words", "This run has no machine."); return; }
  for (;;) {
    let wait = 1000;
    if (document.hidden || S.shut) wait = 1000;
    else if (S.view !== "screen") wait = 5000;        // (asked for only while it is looked at)
    else {
      const stop = new AbortController(), late = setTimeout(() => stop.abort(), 10000);
      try {
        const r = await ask(`/api/screen?${fromHere()}`, { signal: stop.signal });
        if (r.ok && (r.headers.get("Content-Type") || "").startsWith("image/png")) {
          const blob = await r.blob();
          const url = URL.createObjectURL(blob);
          $("screen-img").src = url;
          if (S.largeScreen) { $("overlay-img").src = url; $("overlay-img").hidden = false; }
          if (screenUrl) URL.revokeObjectURL(screenUrl);
          screenUrl = url;
          $("screen-img").hidden = false; $("screen-words").hidden = true;
          const ts = parseFloat(r.headers.get("X-Screen-Time"));
          setText("screen-time", isFinite(ts) ? `picture of ${clock(ts)}` : "");
        } else {
          const body = await r.json().catch(() => ({}));
          $("screen-img").hidden = true; $("screen-words").hidden = false;
          // "stopped" only when the window found the model's machine not running; else no picture, and why
          setText("screen-words", body.screen === "off" ? `stopped / not reachable: ${body.words}`
                                  : `no picture: ${body.words || body.error || "not known why"}`);
          setText("screen-time", "");
          if (S.largeScreen) $("overlay-img").hidden = true;
          wait = 3000;
        }
        if (S.largeScreen) largeScreenWords();
      } catch {
        $("screen-img").hidden = true; $("screen-words").hidden = false;
        setText("screen-words", "Screen update failed. Trying again…");
        setText("screen-time", "");
        if (S.largeScreen) { $("overlay-img").hidden = true; largeScreenWords(); }
        wait = 5000;
      } finally { clearTimeout(late); }
    }
    await Promise.race([pause(wait), new Promise((r) => { S.screenNow = r; })]);
  }
}

// ---------------------------------------------------------------- messages

const mailNodes = new Map();
const messagesDisabled = () => S.info?.messages_disabled === true;

function mailMeta(m) {
  const at = (day(m.ts) === day(Date.now() / 1000) ? "" : `${day(m.ts)} `) + clock(m.ts).slice(0, 5);
  if (m.from === "him") return [m.unread ? el("span", { class: "new", text: "new " }) : null, `The model · ${at}`];
  const idle = m.pending && !S.info.no_door && S.status && !S.status.running ? " · waits until the model runs" : "";
  const state = S.info.no_door ? "Kept, not delivered" : m.opened ? "Read" : m.pending ? "Pending" : m.post ? "Listed" : "Sent";
  return [`You · ${at} · `, el("span", { class: m.opened ? "read" : "sent", text: state }), idle];
}

function mailTitle(m) {
  if (m.pending) return `${when(m.ts)}: ${seenWhen()}`;
  const item = `item ${m.id}, ${when(m.ts)}`;
  if (m.from === "him") return item;
  if (m.post) return `${item}; in ~/Post/inbox as ${m.post}; ${m.opened ? "fetched by the model with post read" : "not fetched yet"}`;
  return `${item}; ${m.opened ? "opened by the model" : "not opened yet"}`;
}

// Each message keeps its element: only what is said about it changes, so a selection stays.
function updateMailMeta(node, m) {
  const meta = node.firstElementChild, said = mailMeta(m).filter(Boolean);
  if (m.pending && m.picture_count === null) said.push(" · picture count unavailable");
  else if (m.pending && m.picture_count) said.push(` · ${m.picture_count} picture${m.picture_count === 1 ? "" : "s"} pending`);
  const words = said.map((x) => x.textContent || x).join("");
  if (meta._words !== words) { meta._words = words; meta.replaceChildren(...said); }
  meta.title = mailTitle(m);
}

async function loadMail(older = false) {
  if (S.mailLoading) { S.mailAgain = true; return; }
  S.mailLoading = true;
  const button = $("mail-older");
  button.disabled = true;
  try {
    const previous = (before) => api(`/api/mail?before=${before}`, 10000);
    const res = older ? await previous(S.mailBefore) : await api("/api/mail", 10000);
    // Refresh through the oldest loaded page. Pending and read states may
    // have changed there too, and a burst can fill a whole page between looks.
    const messages = res.messages;
    let page = res;
    if (older) {
      messages.push(...S.messages);
    } else {
      const oldest = S.mailExpanded || !S.mailStay.on ? S.messages?.[0]?.id : undefined;
      while (page.more && page.before > oldest) {
        page = await previous(page.before);
        messages.unshift(...page.messages);
      }
      if (oldest && messages[0]?.id < oldest) {
        const first = messages.findIndex((m) => m.id >= oldest);
        if (first > 0) {
          messages.splice(0, first);
          page = { more: true, before: oldest };
        }
      }
    }
    S.messages = messages;
    if (!older) S.pending = res.pending.map((p) => ({ ...p, key: `p${p.name}`, from: "you", pending: true }));
    S.mailBefore = page.before;
    button.hidden = !page.more;
    button.textContent = "Earlier messages";
    if (older) { S.mailExpanded = true; S.mailStay.set(false); }
    const all = [...messages.map((m) => ({ ...m, key: `m${m.id}` })), ...S.pending];
    if (messagesDisabled() && (all.length || page.more)) $("toggle-mail").hidden = $("skip-stream").hidden = false;
    const box = $("conversation"), keys = new Set(all.map((m) => m.key));
    const anchor = [...box.children].find((n) => n.getBoundingClientRect().bottom > box.getBoundingClientRect().top);
    const y = anchor?.getBoundingClientRect().top;
    for (const [key, node] of mailNodes) if (!keys.has(key)) { node.remove(); mailNodes.delete(key); }
    box.querySelectorAll(".empty").forEach((n) => n.remove());
    let at = box.firstElementChild;
    for (const m of all) {
      let node = mailNodes.get(m.key);
      if (!node) {
        node = el("div", { class: `msg ${m.from}${m.pending ? " pending" : ""}` }, el("div", { class: "meta" }), el("pre", { text: m.text }));
        if (m.pictures) node.append(thumbs(m));
        for (const id of m.picture_items || []) node.append(thumbs({ id, pictures: 1 }));
        mailNodes.set(m.key, node);
      }
      updateMailMeta(node, m);
      node._seenItem = m.from === "him" && m.unread ? m.id : null;
      if (node === at) at = at.nextElementSibling; else box.insertBefore(node, at);
    }
    if (!all.length) box.append(el("div", { class: "small muted empty", text: page.more ? "Earlier messages available." : "No messages yet." }));
    if (older && anchor?.isConnected) box.scrollTop += anchor.getBoundingClientRect().top - y;
    S.mailStay.pin();
    lookForSeen();
  } catch {
    if (older) button.textContent = "Earlier messages · Retry";
    else S.mailMark = null;
  } finally {
    S.mailLoading = false;
    button.disabled = false;
    if (S.mailAgain) { S.mailAgain = false; loadMail(); }
  }
}

// A message from the model counts as read once it has been on the owner's screen in full, as in a
// mail app: all at once or by scrolling continuously. Only a page in front counts, and nothing over the messages.
// The owner's own list (read-by-owner.txt beside the outbox): the model learns nothing of it.
const seenEdges = new Map(), seenToSay = new Set(), seenSaid = new Set();

function lookForSeen() {
  if (S.seenLook) return;
  S.seenLook = requestAnimationFrame(() => { S.seenLook = 0; noteSeen(); });
}

function noteSeen() {
  if ($("mail").hidden || !$("sidebar-backdrop").hidden || sidebarPreview()) return;
  if (document.hidden || !document.hasFocus() || !$("overlay").hidden || !S.info || !S.info.live) return;
  const panel = $("conversation").getBoundingClientRect(), newest = $("mail-newest");
  const news = $("news").getBoundingClientRect();
  const covered = news.height && news.right > panel.left && news.left < panel.right && news.top < panel.bottom;
  const top = Math.max(panel.top, covered ? news.bottom : 0);
  let bottom = Math.min(panel.bottom, innerHeight);
  if (!newest.hidden) bottom = Math.min(bottom, newest.getBoundingClientRect().top);       // (the button lies over the panel)
  for (const node of mailNodes.values()) {
    const item = node._seenItem;
    if (item == null || seenSaid.has(item)) continue;
    const r = node.getBoundingClientRect(), edges = seenOf(seenEdges.get(item), r.top, r.bottom, top, bottom);
    if (!edges) { seenEdges.delete(item); continue; }
    seenEdges.set(item, edges);
    if (edges.top && edges.end) seenToSay.add(item);
  }
  saySeen();
}

async function saySeen() {
  if (S.seenSaying || !seenToSay.size) return;
  S.seenSaying = true;
  const items = [...seenToSay].slice(0, 10000);
  try {
    const result = await post("/api/mail/read", { items }, 10000);
    if (!Number.isSafeInteger(result?.marked) || result.marked < 0 || result.marked > items.length || result.error) return;
    for (const i of items) { seenToSay.delete(i); seenEdges.delete(i); seenSaid.add(i); }
    poll();                                         // (the count, and the conversation, change)
  } catch { /* said again at the next look */ }
  finally { S.seenSaying = false; }
}

function returnToWorkspace() {
  if (!$("mail").hidden && matchMedia("(max-width: 820px)").matches) showMail(false);
}

function showMail(open) {
  if (open && S.switching) return;
  const toggle = $("toggle-mail");
  if (open && !$("drawer").hidden) closeDrawer();
  $("mail").hidden = !open;
  toggle.setAttribute("aria-expanded", String(open));
  if (!open) {
    seenEdges.clear();
    if ($("mail").contains(document.activeElement)) toggle.focus();
    return;
  }
  S.mailStay.pin();
  $("conversation").focus({ preventScroll: true });
  lookForSeen();
}

function setupMail() {
  if (messagesDisabled()) {
    $("toggle-mail").hidden = $("skip-stream").hidden = true;
    $("toggle-mail").title = "Message history";
  }
  $("toggle-mail").addEventListener("click", () => showMail($("mail").hidden));
  $("close-mail").addEventListener("click", () => { showMail(false); $("toggle-mail").focus(); });
  // The phone reuses the workspace for the conversation. Its toolbar still navigates back.
  $("stream-tools").addEventListener("click", returnToWorkspace);
}

function setupComposer() {
  const live = S.info.live, msg = $("message");
  if (messagesDisabled()) {
    for (const id of ["message", "attach", "files", "send"]) $(id).disabled = true;
    $("composer").hidden = true;
    $("dock").hidden = !msg.value;
    // A browser can restore text before the viewer has loaded the run's settings.
    if (msg.value) {
      const unsent = el("details", { id: "unsent-text" },
        el("summary", { text: "Unsent text in this tab" }), el("pre", { text: msg.value }),
        el("button", { type: "button", text: "Clear unsent text", onclick: async () => {
          if (!await askFirst("Clear the unsent text in this tab?", "Clear")) return;
          msg.value = "";
          unsent.remove();
          $("dock").hidden = true;
        } }));
      $("dock").append(unsent);
    }
    return;
  }
  for (const id of ["message", "attach", "files"]) $(id).disabled = !live;
  if (!live) msg.placeholder = "A finished life: nothing can be sent.";
  else if (S.info.no_door) alertLine("This run has no way in for messages: what you send is kept, not delivered.");
  if (!S.info.pictures) {
    $("attach").title = "Attach a text file (pictures can be chosen and looked at, but not sent yet)";
    $("attach").setAttribute("aria-label", $("attach").title);
  }
  msg.addEventListener("input", () => { oldLineGone(); messageChanged(); if (S.attachment) composePreview(); });
  addEventListener("resize", messageRoom);
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); sendMessage(); });
  $("attach").addEventListener("click", () => $("files").click());
  $("files").addEventListener("change", (e) => { const files = [...e.target.files]; e.target.value = ""; attach(files); });
  msg.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData ? e.clipboardData.files : [])];
    if (!files.length) return;
    // (words copied with a picture are pasted too, by the browser; the mere name of a copied file is not)
    const words = e.clipboardData.getData("text/plain").trim();
    if (!words || words === files.map((f) => f.name).join("\n")) e.preventDefault();
    attach(files);
  });
  // (observing, the button Enter presses cannot be pressed: the reason is said all the same)
  msg.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.defaultPrevented && observationBlocked()) sendMessage(); });
  // Accept drops on the message history and on the permanent composer.
  const dropTarget = (node) => live && ($("composer").contains(node) || $("mail").contains(node));
  let over = 0;
  const mark = (on) => { clearTimeout(over); $("composer").classList.toggle("drop", on); if (on) over = setTimeout(() => mark(false), 600); };
  const holdsFiles = (e) => !!e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  document.addEventListener("dragover", (e) => {
    if (!holdsFiles(e)) return;
    e.preventDefault();
    const here = dropTarget(e.target);
    e.dataTransfer.dropEffect = here ? "copy" : "none";
    mark(here);
  });
  document.addEventListener("drop", (e) => {
    if (!holdsFiles(e)) return;
    e.preventDefault();
    mark(false);
    if (dropTarget(e.target)) attach([...e.dataTransfer.files]);
  });
  messageChanged();                                                    // (a browser can have put text back into the box)
}

// The message box is as high as its lines. style.css says up to where; past that it scrolls.
function messageRoom() {
  const box = $("message"), frame = $("composer-box");
  frame.style.height = frame.offsetHeight + "px";                       // (measured without moving the stream above it)
  box.style.height = "";
  if (box.value) box.style.height = box.scrollHeight + "px";
  frame.style.height = "";
}

function messageChanged() {
  const text = $("message").value;
  messageRoom();
  $("send").disabled = messagesDisabled() || observationBlocked() || !S.info.live || (!S.info.pictures && S.pictures.length > 0)
    || S.sending || S.reading > 0 || !(text.trim() || S.attachment || S.pictures.length);
}

// Files chosen, dropped or pasted: pictures by their kind, everything else is tried as a text file.
async function attach(files) {
  if (S.switching || messagesDisabled()) return;
  const picture = (f) => f.type.startsWith("image/");
  const texts = files.filter((f) => !picture(f));
  S.problems = [];
  S.reading += 1;
  messageChanged();
  try {
    // (the first that can be taken; each of the others is named, with the reason)
    while (texts.length && !await attachText(texts.shift()));
    if (texts.length) S.problems.push(`One text file goes in a message: ${texts.map((f) => f.name).join(", ")} left out.`);
    await addPictures(files.filter(picture));
  } finally { S.reading -= 1; }
  showAttached();
  if (S.attachment) composePreview();
  $("message").focus();
}

const unreadable = (file) => `${file.name || "that file"} could not be read (a folder?) and was left out.`;

async function attachText(file) {
  const limits = S.info.limits;
  if (file.size > limits.text_file_bytes) {
    S.problems.push(`${file.name} is ${num(file.size)} bytes; a text file may be at most ${num(limits.text_file_bytes)} bytes.`);
    return;
  }
  let bytes, text;
  try { bytes = new Uint8Array(await file.arrayBuffer()); }
  catch { S.problems.push(unreadable(file)); return; }
  try { text = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { S.problems.push(`${file.name} is not a text file (not UTF-8 text). Text files and PNG or JPEG pictures can be attached.`); return; }
  if (text.includes("\u0000")) { S.problems.push(`${file.name} holds binary data. Text files and PNG or JPEG pictures can be attached.`); return; }
  S.attachment = { name: file.name, text, size: file.size };
  return true;
}

// The whole message as the model will get it, worked out by the server (the newest answer counts).
async function composePreview() {
  if (messagesDisabled()) return;
  const asked = ++S.composes;
  S.composed = null;
  if (S.attachment) {
    let res;
    try { res = await post("/api/compose", { text: $("message").value, attachment: S.attachment }, 10000); }
    catch (e) { res = { problem: e.message }; }
    if (asked !== S.composes || !S.attachment) return;
    S.composed = res;
  }
  showWhole();
}

const PNG = [0x89, 0x50, 0x4e, 0x47], JPG = [0xff, 0xd8, 0xff];
async function addPictures(files) {
  const limits = S.info.limits, problems = S.problems;
  for (const f of files) {
    if (S.pictures.length >= limits.pictures) { problems.push(`At most ${limits.pictures} pictures in one message.`); break; }
    if (f.size > limits.picture_bytes) { problems.push(`${f.name || "the picture"} is ${(f.size / 1048576).toFixed(1)} MB; at most ${limits.picture_bytes / 1048576} MB.`); continue; }
    let head;
    try { head = new Uint8Array(await f.slice(0, 4).arrayBuffer()); } catch { problems.push(unreadable(f)); continue; }
    const type = PNG.every((b, i) => head[i] === b) ? "image/png" : JPG.every((b, i) => head[i] === b) ? "image/jpeg" : null;
    if (!type) { problems.push(`${f.name || "that file"} is not a PNG or JPEG picture.`); continue; }
    S.pictures.push({ file: f, type, url: URL.createObjectURL(f), name: f.name || "pasted picture" });
  }
}

const fileSize = (n) => n < 1024 ? `${num(n)} bytes` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`;

// What goes with the message: one chip each, with its name, its size and an x.
function showAttached() {
  const box = $("attached");
  const chip = (first, name, size, remove) => el("div", { class: "chip" }, first,
    el("span", { class: "chip-name", title: name, text: name }), el("span", { class: "muted", text: fileSize(size) }),
    iconButton("close", `Remove ${name}`, () => { remove(); S.problems = []; oldLineGone(); showAttached(); $("message").focus(); }, "quiet small-button"));
  const chips = [];
  if (S.attachment) chips.push(chip(icon("file"), S.attachment.name, S.attachment.size, () => { S.attachment = null; composePreview(); }));
  for (const p of S.pictures) chips.push(chip(
    el("button", { type: "button", class: "thumb", title: "Show it large", onclick: () => enlarge(p.url) }, el("img", { src: p.url, alt: p.name })),
    p.name, p.file.size, () => { URL.revokeObjectURL(p.url); S.pictures = S.pictures.filter((x) => x !== p); }));
  const problems = [...S.problems];
  if (S.pictures.length && !S.info.pictures) problems.unshift("Pictures cannot be sent in this life. Remove them to send the text.");
  box.replaceChildren(...problems.map((p) => el("div", { class: "problem", role: "alert", text: p })), ...chips, el("div", { id: "whole" }));
  box.hidden = !chips.length && !problems.length;
  showWhole();
  if (problems.length) box.scrollTop = 0;
  messageChanged();
}

// With a text file: how long the whole message is, what is wrong with it, and, behind it, its exact words.
function showWhole() {
  const box = $("whole"), res = S.composed;
  if (!box) return;
  if (!S.attachment || !res) { box.replaceChildren(); S.mailStay.pin(); return; }
  const open = !!box.querySelector("details[open]");
  box.replaceChildren(...(res.problem ? [el("div", { class: "problem", text: res.problem })] : []),
    ...(res.message ? [el("details", { open }, el("summary", { text: `What the model sees: ${num(res.chars)} of at most ${num(res.limit)} characters` }),
      el("div", { class: "muted", text: "Exactly this; nothing says who sent it:" }), el("pre", { text: res.message }))] : []));
  S.mailStay.pin();
}

function toBase64(file) {
  return new Promise((ok, fail) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",", 2)[1]);
    r.onerror = () => fail(new Error("the picture could not be read"));
    r.readAsDataURL(file);
  });
}

const NOT_SENT = "Not sent. ";
function sayObserving() {
  $("sent-line").className = "small problem";
  setText("sent-line", NOT_SENT + (S.observation.enabled ? "Observation mode is on. Turn it off in Settings to send." : "Observation mode is not confirmed yet. Try again in a moment."));
}

async function sendMessage() {
  if (messagesDisabled() || !S.info.live || S.sending || S.reading) return;
  const text = $("message").value;
  const line = $("sent-line"), attachment = S.attachment, sent = [...S.pictures];
  if (!text.trim() && !S.attachment && !S.pictures.length) return;
  if (observationBlocked()) return sayObserving();
  if (S.pictures.length && !S.info.pictures) { line.className = "small problem"; line.textContent = "Pictures cannot be sent yet. Remove them to send the text."; return; }
  if (S.composed && S.composed.problem) { line.className = "small problem"; line.textContent = S.composed.problem; return; }
  let submitted = false, accepted = false;
  S.unconfirmed = false;
  S.sending = true;
  const slow = setTimeout(() => { line.className = "small muted"; line.textContent = "Still sending…"; }, 5000);
  if (document.activeElement === $("send")) $("message").focus();       // (a button switched off loses the keyboard)
  messageChanged();
  try {
    const pictures = [];
    for (const p of sent) pictures.push({ type: p.type, data: await toBase64(p.file), name: p.name });
    if (observationBlocked()) return sayObserving();
    submitted = true;
    const res = await post("/api/send", { text, attachment, pictures },
      30000 + sent.reduce((n, p) => n + p.file.size, attachment ? attachment.size : 0) / 50);      // (a slow line: 50 KB a second)
    if (res?.error || !Number.isFinite(res?.sent) || typeof res.file !== "string" || !res.file ||
        !Number.isSafeInteger(res.chars) || res.chars < 0 || res.pictures !== sent.length) {
      throw new Error("Unconfirmed receipt");
    }
    line.className = "small" + (S.info.no_door || res.warning === true ? " problem" : "");
    line.textContent = res.not_delivered || "";
    accepted = true;
    S.mailStay.set(true);
    // (what was written or attached while it was on its way stays)
    const now = $("message").value;
    $("message").value = now.startsWith(text) ? now.slice(text.length) : now;
    if (S.attachment === attachment) S.attachment = null;
    sent.forEach((p) => URL.revokeObjectURL(p.url));
    S.pictures = S.pictures.filter((p) => !sent.includes(p));
    S.problems = [];
    composePreview();
    showAttached();
    loadMail();
  } catch (e) {
    line.className = "small problem";
    // (without an answer it is not known whether it arrived; Messages shows it if it did)
    line.textContent = accepted ? "Sent. The window could not refresh the conversation." :
      !submitted || e.refused ? `Not sent: ${e.message}`
      : e.stalePage ? "No confirmation. This page may be out of date. Copy your draft, refresh, then check Messages before sending again."
      : "No confirmation: it is not known whether this was sent. Check Messages before sending again.";
    S.unconfirmed = submitted && !accepted && !e.refused;
    S.mailMark = null;
  } finally { clearTimeout(slow); S.sending = false; messageChanged(); }
}

// ---------------------------------------------------------------- the PC switch, when it is on

async function setPc(on) {
  if (on) return followPower("stop", "model");              // (a stop: nothing here holds it back)
  if (S.pcBusy || S.left || !canReleasePc(S.status)) return;
  if (document.activeElement === $("pc-continue")) $("sidebar-toggle").focus();      // (this one goes away)
  S.pcBusy = true;
  showCard("pc-error", null);
  syncPcButton();
  try {
    S.releasing = post("/api/pc", { on }, 10000);
    const result = await S.releasing;
    if (result?.on !== on) throw new Error("The PC switch change was not confirmed.");
    S.pcBusy = "refresh";
  } catch (e) {
    showCard("pc-error", e.message, "PC mode warning", e.message);
  } finally {
    S.releasing = null;
    if (S.pcBusy === true) S.pcBusy = false;
    poll();
  }
}

function setupPc() {
  $("pc-continue").addEventListener("click", () => setPc(false));
  $("power-model").addEventListener("click", () => {
    if (S.powerKind !== "stop" || $("power-confirm").hidden) return;
    closeConfirm();
    return setPc(true);
  });
}

// (why the last one was not sent: gone once the message is changed)
function oldLineGone() { if (!S.info.no_door) setText("sent-line", ""); }
function alertLine(text) { const l = $("sent-line"); l.className = "small problem"; l.textContent = text; }

// ---------------------------------------------------------------- start, stop gently, emergency stop

const stopWaits = () => span(S.info.stop_seconds).replace(/m 0s$/, " min");

// The run a stop reaches now, as far as this page knows: "" when only known to be another one.
const stopTarget = () => (typeof S.elsewhere === "string" ? S.elsewhere : S.elsewhere ? "" : S.info.name);
const whereTo = (name) => (!S.elsewhere ? "" : name !== S.info.name
  ? ` The viewer shows “${name}” now, not “${S.info.name}”. This stop goes to “${name}”.`
  : " The viewer shows another run now. This stop goes to that run.");

const POWER = {
  start: {
    // (Start is the way on after an emergency stop: harness/power.py, resume)
    what: () => !S.status?.power?.emergency ? "Start this run on the PC?" : "An emergency stop is in effect. Start ends it for this run"
      + (S.info.world === "vm" ? ": its VM and internet access come back, and the model goes on." : " and the model goes on."),
    yes: "Confirm start", path: "/api/power/start",
  },
  stop: {
    what: () => {
      const name = stopTarget() || S.info.name;
      return `Stop “${name}”? Stop model frees GPU memory and may cut a reply short. Active commands continue. Stop everything also shuts down the VM and may lose unsaved work.${whereTo(name)}`;
    },
    yes: "Stop everything", path: "/api/power/stop",
  },
  emergency: {
    what: () => "Stop all runs on this PC now? Tries to cut internet access and freeze their VMs. Forced shutdown is possible. Unsaved work may be lost and recovery can fail.",
    yes: "Stop all now", path: "/api/power/emergency",
  },
};

// Releasing PC mode never starts a stopped run. Details uses this same action.
function canReleasePc(st) {
  return S.info.live && !observationBlocked() && !S.switching && !S.choiceUncertain && st?.pc?.on && !st.power?.emergency && !(st.running && st.power?.stop)
    && !S.pcBusy && !S.powerKind && !S.failures && !S.normal && !(S.urgent && !S.urgent.finished);
}

function syncPcButton(st = S.status) {
  const disabled = !canReleasePc(st);
  $("pc-continue").disabled = disabled;
  const other = $("pc-resume-details");
  if (other) other.disabled = disabled;
}

function showPower(st) {
  const live = S.info.live, p = st.power || {}, under = st.running && p.stop;
  const changing = !!(S.switching || S.choiceUncertain || observationBlocked());
  const box = $("power-confirm");
  if (S.powerKind && (!live || (changing && S.powerKind === "start") || box.dataset.running !== String(!!st.running) ||
      (S.powerKind !== "emergency" && (p.emergency !== S.powerMark ||
        Math.abs((st.uptime_since || 0) - (S.powerSince || 0)) > 1 || p.stop !== S.stopMark)))) closeConfirm(false);
  const busy = !!S.normal || !!(S.urgent && !S.urgent.finished);
  const held = live && st.running && st.pc?.on && !p.emergency;
  $("power-start").hidden = !live || !!held;
  $("power-start").disabled = !live || st.running || st.state === "starting" || busy || changing;
  $("power-start").title = p.emergency && !st.running ? "Ends the emergency stop and starts this run" : "";
  $("pc-continue").hidden = !held;
  syncPcButton(st);
  $("power-stop").disabled = !live || !st.running;
  $("power-stop").title = under ? "Stop requested" : "Stop model or stop everything";
  showCard("stop-waits", under, "stop request", under === "now" ? "Immediate stop requested" : "Stop requested");
  showCard("emergency-mark", p.emergency, "emergency notice");
  $("power-emergency").disabled = !live;
}

// Keep diagnostic text in this page only. Progress updates replace the same entry.
function setPowerLine(request, problem, summary, persistent) {
  if (S.powerRequest === request && $("power-summary").textContent === summary) return;
  S.powerRequest = request;
  setText("power-summary", summary);
  const line = $("power-said");
  line.className = problem ? "said problem" : persistent ? "said" : "said brief";
  line.hidden = !summary;
}

function closeConfirm(refocus = true) {
  const kind = S.powerKind;
  S.powerKind = null;
  syncPcButton();
  S.preview = null;
  $("power-confirm").hidden = true;
  if (kind) {
    const from = $(`power-${kind}`);
    from.setAttribute("aria-expanded", "false");
    if (refocus) from.focus({ preventScroll: true });
  }
}

// Windows console output can arrive with an escaped carriage return before each newline.
function operationText(lines) {
  return appWords(lines.map(line => line.replace(/\\x0d$/i, "")).join("\n"));
}

// What a stop or a start says names files of a project folder. A user of the application has none: its page
// shows its buttons in their place. (Only what is shown: what is recorded stays as it was said.)
function appWords(text) {
  if (!S.info?.help) return text;
  return String(text).replace(/until "?Start the model\.cmd"?/g, "until you press Start").replace(/"?Start the model\.cmd"?/g, "Start")
    .replace(/"?Stop the model\.cmd"?( answered Y)?/g, "Stop").replace(/"?Emergency stop\.cmd"?/g, "Emergency stop")
    .replace(/(vm\\)?stop\.ps1 stops it/g, "Emergency stop ends it");
}

// The owner command can warn about a power cut before it even checks for a running VM.
function shutdownWarning(text) {
  const lines = text.split("\n");
  if (lines.includes("QEMU was ended during cleanup.")) return "VM forced off. Unsaved work may be lost.";
  if (lines.includes("QEMU exited after a quit request.")) return "VM exited after a forced stop request.";
  if (lines.includes("QEMU exited after the guest shut itself down.")) return "";
  if (lines.includes("QEMU exited. Clean shutdown was not verified.") ||
      lines.includes("The quit request was not confirmed.") ||
      lines.includes("QEMU identity could not be confirmed after the wait. No quit was requested.") ||
      lines.includes("The original QEMU is no longer confirmed.")) return "VM off. Clean shutdown unconfirmed.";
  return "";
}

// Emergency output, including its final result, stays until explicitly
// hidden or replaced by another emergency. Never repeat a command.
async function followPower(kind, machine) {
  const emergency = kind === "emergency", request = { kind };
  const channel = emergency ? "urgent" : "normal";
  if (S[channel] && !S[channel].finished) S[channel].summary = "Replaced · outcome unknown";
  if (emergency && S.normal) {
    S.normal.summary = "Interrupted · outcome unknown";
    S.normal = null;
  }
  S[channel] = request;
  const current = () => S[channel] === request;
  const asked = kind === "stop" ? stopTarget() : S.info.name;              // (what the question named)
  const model = machine === "model", releasing = model && S.releasing;
  const name = kind === "start" ? "Start" : emergency ? "Emergency stop" : model ? "Stop model" : machine ? "Shutdown" : "Stop";
  const path = model ? "/api/power/stop-model" : POWER[kind].path;
  S.operations ??= [];
  S.operations.unshift(request);
  S.operations.length = Math.min(S.operations.length, 12);
  request.time = Date.now() / 1000;
  const report = (text, problem, summary, done = false) => {
    if (!current()) return;
    text = appWords(text);
    Object.assign(request, { text, problem, summary, done, run: request.run || asked || S.info.name });
    if (done) request.stoppedAt ??= S.status?.now;       // (the PC's clock, as uptime_since is)
    const reports = [S.normal, S.urgent].filter(Boolean);
    setPowerLine(request, reports.some((r) => r.problem),
      reports.map((r) => r.summary).join(" · "), !done || !!S.urgent);
    if (detailVisible("operations")) showTab("operations", true);
  };
  const pending = kind === "start" ? "Starting…" : emergency ? "Emergency stop requested" : model ? "Stopping model…" : "Stopping…";
  report(`${name} requested. Outcome unknown.`, emergency, pending);
  let first = true, uncertain = false, operation, reached = false;
  // (a folder used anew gives another run the same name: the name alone would read as this page's own)
  const namesake = () => request.other && request.run === S.info.name;
  const where = () => (emergency || !reached ? "" : asked && request.run !== asked ? ` · ${request.run}, not ${asked}`
    : namesake() ? ` · another run named ${request.run}` : S.left || request.other ? ` · ${request.run}` : "");
  for (;;) {
    try {
      let out = await post(first ? path : path + "-progress",
        first && kind === "stop" && !model ? { machine } : {}, first && emergency ? 100000 : 10000);
      if (releasing) {
        // A Load model still under way at the press may have been taken after this stop: so it is sent once more.
        await releasing.catch(() => {});
        out = await post(path, {}, 10000);
      }
      if (!current()) return;
      if (typeof out?.done !== "boolean" || typeof out.ok !== "boolean" ||
          !Array.isArray(out.lines) || !out.lines.every((line) => typeof line === "string")) {
        throw new Error("Unreadable progress");
      }
      // (another viewer answers now: what it says is of another run's stop)
      if (!first && request.other !== undefined && out.run !== request.run) uncertain = true;
      if (first && out.run) {
        reached = true;
        // (its run_id tells another run of the same name before a poll has; it may be the folder's part only)
        const same = !out.run_id || sameRun(Page.run, out.run_id) || sameRun(out.run_id, Page.run);
        Object.assign(request, { run: out.run, other: !!S.elsewhere || out.run !== S.info.name || !same });
      }
      if (first) operation = out.operation;
      // After a lost submission response the last progress may belong to an older request.
      if (operation && operation !== out.operation) uncertain = true;
      const other = out.run && out.run !== S.info.name ? ` (this page showed ${S.info.name})`
        : namesake() ? " (another run of the same name, not the one this page showed)" : "";
      let text = (out.run ? `Run: ${out.run}${other}\n` : "")
        + (reached && asked && request.run !== asked && asked !== S.info.name ? `The question named ${asked}.\n` : "") + (operationText(out.lines) || `${name}: ${out.done ? "command finished without output" : "outcome unknown"}.`);
      if (uncertain) text += `\n${name}: outcome unknown. The output above may be from another request.`;
      const warning = !uncertain && kind === "stop" && machine === true && out.done && out.ok && shutdownWarning(text);
      const summary = uncertain ? name + " status unknown" : !out.done ? pending :
        out.running === false ? (out.held ? "Run is not running, model still held" : "Run is not running, model not held") :
        !out.ok ? (kind === "start" && typeof out.plain === "string" ? `Start failed. ${out.plain}` : name + " failed") : warning ? warning : model ? "Stop model requested" :
        emergency ? "Emergency stop completed" : kind === "start" ? "Run started" : "Run stopped";
      request.see = out.see;                               // (where Details leads)
      report(text, uncertain || !!warning || (out.done ? !out.ok : emergency), summary + where(), out.done);
      if (out.done) break;
    } catch (e) {
      if (!current()) return;
      if (first && e.refused) { report(e.message, true, name + " declined", true); break; }
      if (model) {                                            // (its answer is the whole of it: no progress to ask for)
        const lost = unanswered(e) && stopUnanswered(name, e);
        report(lost || "Stop model: no usable answer. It is not known whether it took effect.", true, lost || "Stop model not confirmed", true);
        break;
      }
      if (first) uncertain = true;
      // (nothing came back at all: a page left behind after a switch waits here for good)
      const lost = kind !== "start" && unanswered(e) && stopUnanswered(name, e);
      report(lost || `${name}: outcome unknown. Checking progress…`, true, lost || name + " status unknown. Checking…");
    }
    first = false;
    await pause(2000);
    if (!current()) return;
  }
  if (emergency) request.finished = true;
  else S[channel] = null;
  poll();
}

// Confirmation never waits for a preview or an earlier request.
async function previewWork(kind) {
  const asked = S.preview = {};
  const output = $("power-work");
  output.hidden = kind === "start";
  if (output.hidden) return;
  if (S.left) { output.textContent = "Current work unknown"; return; }         // (this page has let go of its run)
  const d = S.status?.doing;
  const current = d?.tool || d?.words || "Activity unknown";
  output.textContent = current;
  try {
    const { now, work, more } = await api("/api/stop-work", 3000);
    if (S.preview !== asked || !work.length) return;
    const lines = work.map((item) => {
      const name = item.command ? `Command - ${item.command}` : item.name;
      if (item.until > now) return `Pause - up to ${span(item.until - now)} left`;
      if (item.limit > now) return `${name} - about ${span(item.limit - now)} to time limit`;
      return name;
    });
    if (more) lines.push("More tools pending");
    output.textContent = `Pending at ${clock(now)}\n${lines.join("\n")}`;
  } catch {
    if (S.preview === asked) output.textContent = current + " - Details unavailable";
  }
}

// (whether another run has its model stopped already is not known here)
function offerModel() {
  $("power-model").hidden = S.powerKind !== "stop" || (!S.elsewhere && !!S.status?.pc?.on);
}

// A stop that got no answer at all, as from a tab the viewer has left: said as not confirmed, with what
// still works. The request may have arrived all the same.
const unanswered = (error) => error.name === "TypeError" || error.message === NO_ANSWER;
function stopUnanswered(name, error) {
  const moved = S.left || !!Moved.trouble(error);
  return `${name} NOT confirmed: no answer to this page. `
    + (moved ? "The viewer moved to another run. Check the run there" : "The viewer may be closed, or showing another run. Open it and check")
    + `, or use “${name === "Emergency stop" ? name : S.info?.help ? "Stop the run" : "Stop the model"}” ${S.info?.help ? "at the program's icon beside the clock" : "in the program's folder"} on the PC${name === "Stop model" ? ", which stops the whole run" : ""}.`;
}

function setupPower() {
  const box = $("power-confirm");
  box.hidden = true;
  for (const kind of Object.keys(POWER)) {
    const from = $(`power-${kind}`);
    from.addEventListener("click", () => {
      if (!S.info.live || from.disabled) return;
      if (S.powerKind === kind) return closeConfirm();
      closeConfirm(false);
      S.powerKind = kind;
      if (S.elsewhere) S.elsewhere = true;               // (which one is asked anew)
      syncPcButton();
      S.powerMark = S.status?.power?.emergency;
      S.powerSince = S.status?.uptime_since;
      S.stopMark = S.status?.power?.stop;
      S.armedAt = performance.now();
      box.dataset.kind = kind;
      box.dataset.running = String(!!S.status?.running);
      box.dataset.lifts = String(kind === "start" && !!S.powerMark);         // (Start then ends an emergency stop, and says so)
      setText("power-details", POWER[kind].what());
      previewWork(kind);
      const yes = $("power-yes");
      yes.textContent = POWER[kind].yes;
      yes.setAttribute("aria-label", kind === "emergency" ? "Confirm emergency stop for all runs" : yes.textContent);
      offerModel();
      box.hidden = false;
      if (S.left) pollElsewhere();
      from.setAttribute("aria-expanded", "true");
      $("power-no").focus({ preventScroll: true });
    });
  }
  $("power-no").addEventListener("click", () => closeConfirm());
  // Tab goes round within the question, so one Tab from Cancel is at the button that confirms.
  box.addEventListener("keydown", (e) => {
    const all = ["power-model", "power-yes", "power-no"].map($).filter((b) => !b.hidden), at = all.indexOf(e.target);
    if (e.key !== "Tab" || at < 0) return;
    e.preventDefault();
    all[(at + (e.shiftKey ? all.length - 1 : 1)) % all.length].focus();
  });
  document.addEventListener("click", (e) => {
    if (S.powerKind && !box.contains(e.target) && !$(`power-${S.powerKind}`).contains(e.target)) closeConfirm(false);
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden) closeConfirm(false); });
  $("emergency-details").addEventListener("click", () => {
    $("emergency-mark").hidden = true;
    openDrawer("alerts");
  });
  $("power-hide").addEventListener("click", () => {
    if (S.urgent?.finished) S.urgent = null;
    $("power-said").hidden = true;
  });
  $("power-more").addEventListener("click", () => {
    $("power-said").hidden = true;
    openDrawer(S.powerRequest?.see === "alerts" ? "alerts" : "operations");
  });
  $("power-emergency").disabled = !S.info.live;
  const go = (e) => {
    const kind = S.powerKind;
    if (!kind || box.hidden || !S.info.live || $(`power-${kind}`).disabled) return;
    // An involuntary second tap must not confirm the first one.
    if (kind !== "stop" && e?.detail && performance.now() - S.armedAt < 500) return $("power-no").focus({ preventScroll: true });
    closeConfirm();
    const result = followPower(kind, kind === "stop");        // (the PC knows whether the run has a machine)
    if (S.status) showPower(S.status);
    return result;
  };
  $("power-yes").addEventListener("click", go);
}

// ---------------------------------------------------------------- navigation

function sidebarPreview() { return $("sidebar").className === "peek"; }

// The bar's opener says what pressing it does, and that a decision waits behind it.
function nameToggle() {
  const toggle = $("sidebar-toggle");
  const what = $("sidebar").hidden ? "Open sidebar" : sidebarPreview() ? "Pin sidebar" : "Close sidebar";
  toggle.classList.toggle("pending", !!S.approval);
  toggle.title = S.approval ? `${what} · Tool approval pending` : what;
  toggle.setAttribute("aria-label", toggle.title);
}

function setupSidebarResize(compact, pin, display) {
  const handle = $("sidebar-resize"), edge = $("sidebar-edge"), initial = 232, min = 180;
  const saved = store.get("sidebarWidth", initial);
  let preferred = Number.isFinite(saved) && saved >= min && saved <= 400 ? saved : initial;
  let width, max, drag;
  const enabled = () => !compact.matches && !$("sidebar").hidden && !sidebarPreview();

  function render(next) {
    next = Math.max(min, Math.min(max, Math.round(next)));
    if (width === next) return;
    const change = () => document.body.style.setProperty("--sidebar-width", next + "px");
    if (width && enabled() && S.stay) {
      const mark = keepPlace(change, drag?.mark);
      if (drag) drag.mark = mark; // Reuse the same visible entry for the whole drag.
    } else change();
    width = next;
    handle.setAttribute("aria-valuenow", String(width));
    handle.setAttribute("aria-valuetext", width + " pixels");
  }
  function save(next) {
    render(next ?? initial);
    // A reset keeps the default even when the window can only fit a narrower sidebar.
    preferred = next === undefined ? initial : width;
    store.set("sidebarWidth", preferred);
  }
  function fit() {
    max = Math.max(min, Math.min(400, innerWidth - 880));
    handle.setAttribute("aria-valuemax", String(max));
    render(drag ? width : preferred);
  }
  fit();
  addEventListener("resize", fit);
  handle.addEventListener("keydown", (e) => {
    if (!enabled() || drag) return;
    if (e.key === "Enter") { e.preventDefault(); pin(false); return; }
    const next = { ArrowLeft: width - 10, ArrowRight: width + 10, Home: min, End: max }[e.key];
    if (next === undefined) return;
    e.preventDefault();
    save(next);
  });
  handle.addEventListener("dblclick", () => { if (enabled()) save(); });
  function startDrag(e) {
    const from = e.currentTarget;
    if (compact.matches || drag || e.button !== 0) return;
    from.setPointerCapture(e.pointerId);
    from.dataset.dragging = "true";
    drag = { id: e.pointerId, from, x: e.clientX, width: from === edge ? 0 : width };
    if (from === edge) display(false);
  }
  function move(e) {
    if (!drag || drag.id !== e.pointerId) return;
    drag.next = drag.width + e.clientX - drag.x;
    if (!drag.frame) drag.frame = requestAnimationFrame(() => {
      drag.frame = 0;
      const hide = drag.next < min / 2;
      if (drag.from === edge) {
        if ($("sidebar").hidden !== hide) display(!hide, !hide);
      } else handle.toggleAttribute("data-collapse", hide);
      render(drag.next);
    });
  }
  function finish(e) {
    if (!drag || (e && drag.id !== e.pointerId)) return false;
    if (drag.frame) cancelAnimationFrame(drag.frame);
    const { from, id, x } = drag;
    if (e?.type === "pointerup" && !compact.matches && e.clientX !== x) {
      const next = drag.width + e.clientX - x;
      if (next < min / 2) {
        if (from === handle) {
          pin(false);
          // Releasing capture over the newly exposed edge can fire pointerenter.
          if (e.clientX >= 0 && e.clientX < edge.offsetWidth) edge.dataset.waitForLeave = "true";
        } else display(false);
      } else {
        save(next);
        if (from === edge) pin(true);
      }
    } else if (from === edge) display(false);
    render(preferred);
    delete from.dataset.dragging;
    delete handle.dataset.collapse;
    drag = null;
    if (from.hasPointerCapture(id)) from.releasePointerCapture(id);
    return true;
  }
  for (const target of [handle, edge]) {
    target.addEventListener("pointerdown", startDrag);
    target.addEventListener("pointermove", move);
    for (const type of ["pointerup", "pointercancel", "lostpointercapture"]) target.addEventListener(type, finish);
  }
  return finish;
}

// The entries show before the page has its first answers. A press until then is kept, and the last one counts.
function onceReady(act) { if (S.ready) act(); else S.early = act; }

function setupSidebar() {
  const sidebar = $("sidebar"), toggle = $("sidebar-toggle"), backdrop = $("sidebar-backdrop");
  const compact = matchMedia("(max-width: 1100px)");
  const edge = $("sidebar-edge");
  let desktopOpen = store.get("sidebar", true) !== false, opener = toggle, hover;
  const cancelDrag = setupSidebarResize(compact, pin, display);
  function display(open, peek = false) {
    clearTimeout(hover);
    sidebar.className = peek ? "peek" : "";
    sidebar.hidden = !open;
    backdrop.hidden = !open || !compact.matches;
    toggle.setAttribute("aria-expanded", String(open));
    nameToggle();
    if (!backdrop.hidden || peek) seenEdges.clear();
    else if (!$("mail").hidden) lookForSeen();
  }
  function pin(open) {
    desktopOpen = open;
    store.set("sidebar", open);
    if (S.stay) keepPlace(() => display(open));
    else display(open);
    if (!open) toggle.focus({ preventScroll: true });
  }
  function dismiss() {
    if (cancelDrag()) return true;
    clearTimeout(hover);
    if (backdrop.hidden && !sidebarPreview()) return false;
    const restore = !backdrop.hidden || sidebar.contains(document.activeElement);
    const target = backdrop.hidden ? toggle : opener;
    display(false);
    if (restore) target.focus();
    return true;
  }
  function resize() {
    cancelDrag();
    delete edge.dataset.waitForLeave;
    const focused = sidebar.contains(document.activeElement) || document.activeElement === $("sidebar-resize");
    display(!compact.matches && desktopOpen);
    if (focused && sidebar.hidden) toggle.focus();
  }
  resize();
  compact.addEventListener("change", resize);
  for (const button of [toggle, $("drawer-sections")]) button.addEventListener("click", () => {
    cancelDrag();
    const open = sidebar.hidden || sidebarPreview();
    opener = button;
    if (compact.matches) display(open);
    else pin(open);
    if (open) sidebar.querySelector("[aria-current]").focus();
    else if (compact.matches) toggle.focus();
  });
  edge.addEventListener("pointerenter", (e) => {
    clearTimeout(hover);
    if (sidebar.hidden && !compact.matches && !edge.dataset.waitForLeave && !e.buttons && e.pointerType === "mouse") {
      hover = setTimeout(() => display(true, true), 180);
    }
  });
  for (const target of [edge, sidebar, toggle]) {
    if (target !== edge) target.addEventListener("pointerenter", () => clearTimeout(hover));
    target.addEventListener("pointerleave", () => {
      clearTimeout(hover);
      if (target === edge) delete edge.dataset.waitForLeave;
      if (sidebarPreview() && !edge.dataset.dragging) hover = setTimeout(dismiss, 180);
    });
  }
  backdrop.addEventListener("click", dismiss);
  document.addEventListener("focusin", (e) => {
    if ((!backdrop.hidden || sidebarPreview()) && e.target !== toggle && !sidebar.contains(e.target)) display(false);
  });
  sidebar.addEventListener("click", (e) => {
    const button = e.target.closest("button");
    if (!button) return;
    onceReady(() => {
      if (sidebarPreview()) display(false);
      if (button.dataset.tab) return openDrawer(button.dataset.tab);
      if (!$("drawer").hidden) closeDrawer();
      returnToWorkspace();
      $(`tab-${S.view}`).focus();
    });
  });
  return dismiss;
}

function detailVisible(tab) {
  return !$("drawer").hidden && !S.settings && S.tab === tab;
}

function currentPage(button) {
  const previous = document.querySelector("#sidebar [aria-current]");
  if (previous === button) return;
  previous.removeAttribute("aria-current");
  button.setAttribute("aria-current", "true");
  if (!$("sidebar").hidden) button.scrollIntoView({ block: "nearest" });
}

// One panel over the large area, for the pages the bar names.
function openDrawer(tab) {
  if (S.switching) return;
  if (!$("mail").hidden) showMail(false);
  const from = document.activeElement;                                 // (closing it goes back there)
  if (!$("drawer").contains(from)) S.drawerFrom = from?.matches("button") && !$("sidebar").contains(from) ? from : null;
  $("drawer").hidden = false;
  showTab(tab || S.tab);
  $("panel").focus();
}
function closeDrawer() {
  if (S.switching) return;
  const entry = document.querySelector("#sidebar [aria-current]");
  $("drawer").hidden = true;
  currentPage($("sidebar-live"));
  // (back to what opened it, else to the bar's entry for it, else, the bar being closed, to what opens the bar)
  const from = S.drawerFrom?.isConnected && !S.drawerFrom.disabled && showing(S.drawerFrom) ? S.drawerFrom : null;
  (from || (showing(entry) ? entry : $("sidebar-toggle"))).focus();
}

async function showTab(tab, refresh = false) {
  const settings = tab === "settings" || tab === "checkpoints" || tab === "approval" || tab === "access" || tab === "automation" || tab === "machine" || tab === "remote", panel = $("panel");
  const at = refresh ? panel.scrollTop : 0;
  if (!settings) S.tab = tab;
  S.settings = settings;
  const page = document.querySelector(`#sidebar [data-tab="${settings ? "settings" : tab}"]`);
  currentPage(page);
  setText("drawer-title", { approval: "Tool approval", access: "Access", automation: "Automation", machine: "Environment", remote: "Remote Access", checkpoints: "Checkpoints" }[tab] || page.textContent);
  Tip.hide();
  $("drawer-info").replaceChildren(...(PAGE_INFO[tab] ? [infoButton($("drawer-title").textContent, PAGE_INFO[tab])] : []));
  if (!refresh) panel.replaceChildren(el("div", { class: "muted", text: "…" }));
  const asked = S.tabAsked = {};                    // (a slow answer for a page left since is not shown)
  let nodes;
  try { nodes = await PANELS[tab](); }
  catch (e) { nodes = [el("div", { class: "problem", text: e.message })]; }
  if (asked === S.tabAsked) { panel.replaceChildren(...nodes); panel.scrollTop = at; }
}

// Copies the words of a field; where the browser does not allow it, they are marked, ready to copy.
async function copyFrom(input, button, text = input.value) {
  input.select();
  try { await navigator.clipboard.writeText(text); } catch { return; }
  button.textContent = "Copied";
  setTimeout(() => { button.textContent = "Copy"; }, 1500);
}

function copyLine(text, label) {
  const input = el("input", { readonly: true, value: text, "aria-label": label || "a command to copy", onclick: (e) => e.target.select() });
  return el("div", { class: "copyline" }, input,
    el("button", { type: "button", text: "Copy", onclick: (e) => copyFrom(input, e.currentTarget) }));
}

function table(head, rows) {
  return el("table", {}, el("thead", {}, el("tr", {}, ...head.map((h) => el("th", { text: h })))),
    el("tbody", {}, ...rows.map((r) => el("tr", {}, ...r.map((c) => c instanceof Node ? el("td", {}, c) : el("td", { text: c ?? "" }))))));
}

const IN_POWERSHELL = "In PowerShell, in the project folder:";
const factsTable = (rows) => el("table", { class: "facts-table" }, el("tbody", {}, ...rows.map(([what, words]) =>
  el("tr", {}, el("th", { scope: "row", text: what }), el("td", {}, ...[words].flat())))));

// What a page of Details, or Settings, is, where its name does not say it: behind the "i" beside its title.
// Alerts, in the application, while the harness has stopped the run itself: why, since when, what to look
// at first, and the owner's leave for it to start again. Nothing is started by it.
function allowNodes(stop) {
  const said = el("div", { id: "allow-said", role: "status" });
  const button = el("button", { id: "allow-start", type: "button", text: "Allow this run to start again", onclick: async () => {
    if (!await askFirst("Allow this run to start again? Do this once the cause is dealt with. It starts nothing; the alerts listed now are cleared.", "Allow") || button.disabled) return;
    button.disabled = true;
    try {
      await post("/api/run/allow-start", {}, 30000);
      sayAt(said, "Done. The run can be started with Start.");
    } catch (e) {
      button.disabled = false;
      sayAt(said, e.refused ? e.message : "No answer. Look at the state above before you try again.", true);
    }
  } });
  return [el("h3", { text: "This run is stopped by the harness" }),
    el("p", { text: stop?.reason || "The reason is in the alerts below." }),
    ...(stop?.since ? [el("p", { class: "small muted", text: `Since ${when(stop.since)}.` })] : []),
    el("p", { class: "small", text: "Look first at the newest alert below. The Harness log says more." }),
    el("div", { class: "row" }, button), said];
}

const PAGE_INFO = {
  health: "Current: from the latest samples. Earlier: the last one recorded, now old. Speed is the median of the replies in a sample. " +
    "Power is for all graphics cards together, temperature is the hottest one.",
  contexts: "Newest first. Open one for its size, what it saved and what the next one was shown. A count that was not recorded is said to be so, never given as zero.",
  timeline: "Main events in the order of the archive, newest first. Open an item to see it in the stream.",
  bookmarks: "Your bookmarks and private notes, newest first. They are kept with this run on the PC, are in no export, and the model is never told of them.",
  diagnostics: "For finding faults. It shows only what the archive recorded: a process ended by force can leave the same record as one that ended by itself.",
  away: "Archive items since your last visit. Alerts and notices can arrive without an archive item.",
  notes: "The model's own notes file: every version, newest first. Pick two to compare.",
  journal: "An entry is written when a context ends.",
  stats: () => "Counted over the whole archive" + (S.info.help ? "." : "; the same numbers as python -m harness.stats."),
  storage: "Sizes are the ones the harness measured last while it ran. Nothing is measured when this page is opened.",
  egress: "Every connection the model's machine made, and every refused attempt that names where it was going, newest first.",
  hostlog: "What the harness writes down for you. Never shown to the model. Newest at the bottom. Codes like \\x0a or \\u2028 can stand for hidden characters or be literal text.",
  checkpoints: "The list reports what was saved at capture. Inference state needs a compatibility check before reuse.",
  settings: () => runChoicesEnabled() ? "Run Management can archive the current run and switch this local viewer. Switching does not start a run."
    : S.info.prompt_library === true
    ? "Appearance and notifications stay in this browser. Saved prompts are kept on the PC and do not change an existing run."
    : S.info.run_drafts === true
    ? "Appearance and notifications stay in this browser. Run drafts are saved on the PC, separately from the current run."
    : S.info.run_library === true ? "Appearance and notifications stay in this browser. The Run Library is read only."
    : checkpointsEnabled() ? "Appearance and notifications stay in this browser. Checkpoints are saved on the PC."
    : "Kept in this browser. Nothing here reaches the model.",
};

// Details, Status, while it is open: its table is drawn again when something in it changed.
async function followState() {
  const now = document.querySelector("#panel > .facts-table"), [table] = await PANELS.state();
  if (now && now.isConnected && now.textContent !== table.textContent) now.replaceWith(table);
}

// ---- the reports of a run (harness/details), each read when its page is opened

const figure = (n) => num(Math.round(n * 100) / 100);
const counted = (n, one, many = one + "s") => `${num(n)} ${n === 1 ? one : many}`;
const known = (value, words = num) => value === null || value === undefined ? "not recorded" : words(value);
const named = (key) => key.replaceAll("_", " ").replace(/ gb$/, " (GB)");
const NOTHING_YET = "Nothing recorded yet.";

// name: [how it is called, its value in words]. PC memory and graphics card memory are apart.
const measured = (value, unit) => `${figure(value)} ${unit}`, READINGS = {
  ram_available: ["PC memory available", measured],
  gpu_memory_used: ["Graphics card memory used", measured],
  gpu_power: ["Graphics card power", measured],
  gpu_temperature: ["Graphics card temperature", measured],
  model_speed: ["Model speed", measured],
  harness_uptime: ["Harness running for", span],
  server_uptime: ["Model server running for", span],
};
const CHARTS = [
  ["Speed", ["tokens_per_second", "seconds_per_reply"]],
  ["PC memory", ["ram_available_mib", "server_private_mib", "server_working_set_mib", "qemu_private_mib"]],
  ["Graphics card memory", ["gpu_used_mib"]],
  ["Storage", ["db_mib", "logs_mib"]],
];

const itemLink = (id, text) => el("button", { type: "button", class: "linkish", text, onclick: () => { closeDrawer(); jumpTo(id); } });
const eventList = (rows) => el("ul", { class: "event-list" }, ...rows);
// One entry: what it is, then when and where in small, then anything more.
const eventRow = (what, where, ...more) => el("li", {}, el("div", {}, what), el("div", { class: "small muted" }, ...[where].flat()),
  ...more.filter(Boolean).map((part) => part instanceof Node ? part : el("div", { class: "small", text: part })));
// Parts of one line, with a dot between them.
const dotted = (...parts) => parts.filter(Boolean).flatMap((part, i) => i ? [" · ", part] : [part]);

// A part that is read when it is first opened. A read that failed is tried again at the next opening.
function readWhenOpened(words, read) {
  const body = el("div");
  let asked = false;
  const box = el("details", { ontoggle: async () => {
    if (!box.open || asked) return;
    asked = true;
    body.textContent = "Loading…";
    try { body.replaceChildren(...await read()); }
    catch (e) {
      asked = false;
      body.replaceChildren(el("p", { class: "problem", text: `${e.message}. Close and open this to try again.` }));
    }
  } }, el("summary", { text: words }), body);
  return box;
}

// A list read a page at a time: `rows` makes its entries. The cursor alone says whether there is
// more: a page can be empty and still go on.
function pagedList(first, path, words, rows, nothing) {
  const list = eventList([]), said = el("p", { class: "small muted", role: "status" });
  const add = (page) => {
    const found = rows(page);
    list.append(...found);
    said.textContent = found.length || (!page.before && list.firstElementChild) ? ""
      : page.before ? "None in this stretch. There is more before it." : nothing;
  };
  add(first);
  return [list, said, historyButton(words, first.before, async (before) => {
    const page = await api(`${path}before=${before}`, 20000);
    add(page);
    return page.before;
  })];
}

// What an older or damaged archive does not keep.
const ARCHIVE_PARTS = { alarms: "alarms", calls: "token counts", journal: "saved texts", notes_versions: "notes",
  state: "marks of a cut text", contexts: "contexts", items: "items" };
const notKept = (missing) => missing.length ? [el("p", { class: "small muted",
  text: `This archive does not keep: ${missing.map((name) => ARCHIVE_PARTS[name] || named(name)).join(", ")}.` })] : [];

const CONTEXT_ENDS = { open: "open now", voluntary: "ended by the model", automatic: "ended at its limit",
  interrupted: "interrupted", ended_run: "ended with the run" };
const HOW_SHOWN = { whole: "The next context was shown the whole saved text.", cut: "The next context was shown the beginning of the saved text.",
  later_version: "The next context was shown a later edit of the saved text." };
const exactText = (text, label) => el("pre", { class: "block", tabindex: "0", role: "region", "aria-label": label, text: text || "(empty)" });

function contextNode(c) {
  const t = c.tokens, end = c.ending, saved = c.saved;
  const linked = (part, kind) => !part ? "not recorded" : num(part.count) + (part.count ? ` (${kind} ${part.count > part.newest.length ? "…, " : ""}${part.newest.join(", ")})` : "");
  const rows = [["Began", el("span", {}, ...dotted(known(c.started_ts, when), c.opening_item && itemLink(c.opening_item, "its opening")))]];
  if (end.how !== "open") rows.push(["Ended", el("span", {}, ...dotted(known(c.ended_ts, when), end.why,
    end.item && itemLink(end.item, `item ${end.item}`), !end.item && end.after_item && itemLink(end.after_item, `after item ${end.after_item}`)))]);
  rows.push(["Items", c.first_item ? `${num(c.first_item)} to ${num(c.last_item)}` : "not recorded"],
    ["Tokens", !t || !t.measured ? "not recorded" : `${num(t.first)} at the first reply, ${num(t.peak)} at most` +
      (t.measured < t.replies ? ` (${num(t.measured)} of ${num(t.replies)} replies measured)` : "")],
    ["Replies", known(t && t.replies)]);
  if (c.notices.length) rows.push(["Size notices", el("div", {}, ...c.notices.map((n) => el("div", {}, ...dotted(
    n.stage === "last" ? "last" : `notice ${n.stage}`, n.tokens ? `${n.estimated ? "about " : ""}${num(n.tokens)} tokens` : "tokens not recorded",
    itemLink(n.item, `item ${n.item}`)))))]);
  if (end.how !== "open" || saved) rows.push(["Saved text", saved ? [`${num(saved.characters)} characters`,
    saved.how === "end_context" ? "written with its own call" : saved.how === "last_reply" ? "taken from its last reply" : "",
    saved.cut_off ? "cut off" : saved.cut_off === null ? "whether it was cut off is not recorded" : "",
    saved.edits ? `edited later ${counted(saved.edits, "time")}` : ""].filter(Boolean).join(", ")
    : c.not_saved ? `none: ${c.not_saved}` : "none recorded"]);
  rows.push(["Notes versions", linked(c.notes_versions, "version")], ["Alarms set", linked(c.alarms_set, "alarm")]);
  const settings = c.settings && Object.entries(c.settings);
  return el("details", {}, el("summary", { text: `Context ${c.no}: ${CONTEXT_ENDS[end.how] || "how it ended is not recorded"}, ` +
      (end.how === "open" ? `since ${known(c.started_ts, when)}` : known(c.ended_ts, when)) }),
    factsTable(rows),
    settings ? el("details", {}, el("summary", { text: "Settings recorded at its opening" }), valuesTable(settings))
      : el("p", { class: "small muted", text: "Settings at its opening are not recorded." }),
    end.how === "open" && !saved ? null : readWhenOpened("Saved text and the next opening", async () => handoverNodes(await api(`/api/contexts/handover?no=${c.no}`, 20000))));
}

function handoverNodes(h) {
  const next = h.next_opening;
  return [el("h3", { text: "Text it saved" }), h.saved ? exactText(h.saved.text, `Text saved by context ${h.no}`) : el("p", { text: "No saved text is recorded." }),
    el("h3", { text: "Opening the next context was shown" }),
    next && h.saved ? el("p", { class: "small muted", text: HOW_SHOWN[h.shown] || "The archive does not prove how the saved text was shown." }) : null,
    next ? el("p", { class: "small muted" }, ...dotted(`${num(next.characters)} characters`, itemLink(next.item, `item ${next.item}`))) : null,
    next ? exactText(next.text, `Opening of context ${h.no + 1}`) : el("p", { text: "No next opening is recorded." })].filter(Boolean);
}

const valueWords = (value) => value === null || value === undefined ? "none" : value === true ? "on" : value === false ? "off"
  : typeof value === "number" ? value.toLocaleString(undefined, { maximumFractionDigits: 6 }) : typeof value === "object" ? JSON.stringify(value) : String(value);
const valuesTable = (entries) => entries.length ? factsTable(entries.map(([key, value]) => [named(key), valueWords(value)])) : el("p", { class: "small muted", text: "None recorded." });

// The kinds of event in the timeline, as they are counted.
const EVENT_KINDS = { message: "Messages", message_state: "Message receipts", context: "Contexts begun or ended", saved_text: "Saved texts",
  notes: "Notes changes", stop: "Stops and starts", reply_cut: "Replies cut short", guard: "Repetition stopped", error: "Tool errors", record: "Other records" };
const STOPPED_PARTS = { pc: ["PC in use", "PC free again"], outage: ["Model server unavailable", "Model server available again"],
  machine: ["Machine unavailable", "Machine available again"], files: ["Memory files unavailable", "Memory files available again"] };

function eventWords(e) {
  if (e.type === "message") return e.what === "from_model" ? "Message from the model" : e.from_outside ? "Your message to the model" : "Message to the model";
  if (e.type === "message_state") return { listed: "Message listed for the model", read: "Message shown to or fetched by the model" }[e.what] || "Message not sent";
  if (e.type === "context") return { began: `Context ${e.context} began`, asked: "Last reply of the context asked for",
    ended_by_model: "The model ended the context" }[e.what] || "Context ended";
  if (e.type === "saved_text") return "Text saved for the next context";
  if (e.type === "notes") return String(e.via).startsWith("owner-restore:") ? "Notes: an earlier version put back" : e.from_outside ? "Notes changed from outside the run" : "Notes changed by the model";
  if (e.type === "reply_cut") return "Reply cut short";
  if (e.type === "guard") return "Repetition stopped";
  if (e.type === "error") return e.tool ? `Error from ${e.tool}` : "Error from a tool";
  if (e.type !== "stop") return "Record of the harness";
  const part = STOPPED_PARTS[e.cause];
  if (part && (e.what === "began" || e.what === "ended")) return part[e.what === "began" ? 0 : 1];
  if (e.what === "started") return e.from_outside ? "Started again by you" : "Harness started";
  if (e.what === "ended_by_model") return "The model ended its running";
  if (e.what === "at_once") return "Stopped at once";
  if (e.what === "restarted") return "Restarted after an unfinished stop";
  if (e.what === "cleared") return "Stop cleared";
  return e.cause === "by_hand" ? "Stopped by hand" : e.cause === "self" ? "Stopped by the harness" : "Stopped";
}

async function timelineNodes(after = 0) {
  const path = `/api/timeline?${after ? `after=${after}&` : ""}`, first = await api(path.slice(0, -1), 20000);
  if (first.waiting) return [el("p", { text: NOTHING_YET })];
  return [...notKept(first.unavailable), ...pagedList(first, path, "Earlier events", (page) => page.events.map((e) =>
    eventRow(eventWords(e), dotted(known(e.ts, when), e.context && `context ${e.context}`, itemLink(e.item, `item ${e.item}`),
      e.about && itemLink(e.about, `message in item ${e.about}`)), e.text)), "No events recorded.")];
}

// What is new since item `since`: each kind counted, then all of it in order.
async function eventsSince(since) {
  const [new_, list] = await Promise.all([api(`/api/timeline/since?item=${since}`, 20000), timelineNodes(since)]);
  if (new_.place === "past_the_end") return [el("p", { text: "That place is past the end of this archive, so nothing can be counted from it." })];
  const rows = Object.keys(EVENT_KINDS).filter((kind) => new_.events?.[kind]).map((kind) => {
    const found = new_.events[kind];
    return [EVENT_KINDS[kind], num(found.count), itemLink(found.first, "go to the first")];
  });
  return [...(rows.length ? [table(["event", "how many", ""], rows)] : []), ...list];
}

const RUN_STARTS = { started: "Started", restarted: "Restarted after an unfinished stop", again: "Started again by you", no_record: "Began with the archive" };
const RUN_ENDS = { by_hand: "Stopped by hand", at_once: "Stopped at once", self: "Stopped by the harness", ended_by_model: "Ended by the model",
  unclean: "Ended without a recorded stop", running: "Still marked as running", no_record: "No record of how it ended" };
const RUN_PARTS = { pc: "PC use", outage: "model server", machine: "machine", files: "memory files" };

function runRow(run) {
  const { start, end } = run, parts = Object.entries(run.interruptions).filter(([, n]) => n);
  const stopped = ["by_hand", "at_once", "self"].includes(end.kind);
  return eventRow(RUN_ENDS[end.kind] || named(end.kind), dotted(
    end.ts ? when(end.ts) : `last record ${known(run.last_ts, when)}`, end.item && itemLink(end.item, `item ${end.item}`)),
  `${RUN_STARTS[start.how] || named(start.how)}: ${start.ts ? when(start.ts) : "time not recorded"}.`,
  end.kind === "at_once" && !end.recorded_by && "The record does not say what stopped it.",
  stopped && end.marked_stopped === false && "The stop was not marked as finished.",
  stopped && end.marked_stopped === null && "Whether the stop finished is not recorded.",
  parts.length > 0 && `Interruptions: ${parts.map(([part, n]) => `${RUN_PARTS[part] || named(part)} ${num(n)}`).join(", ")}.`);
}

function setupRow(s) {
  const values = s.setup && s.setup.values, changed = s.changed && Object.entries(s.changed);
  return eventRow(!values ? "Setup not recorded" : [values.model || values.model_file || "Model not recorded", values.engine].filter(Boolean).join(", "),
    dotted(known(s.ts, when), s.context && `context ${s.context}`, counted(s.replies, "reply", "replies")),
    changed && (changed.length ? "Changed: " + changed.map(([key, [before, now]]) => `${named(key)} from ${valueWords(before)} to ${valueWords(now)}`).join(", ") + "."
      : "Something changed that is not shown here."),
    values && el("details", {}, el("summary", { class: "small", text: "All values" }), valuesTable(Object.entries(values)), withheldNote(s.setup.withheld)));
}
const withheldNote = (names) => names.length ? el("p", { class: "small muted", text: `Recorded but not shown in full: ${names.map(named).join(", ")}.` }) : null;

function problemNodes(p) {
  const counts = (found) => !found ? "not recorded" : Object.entries(found).map(([key, n]) => `${named(key)} ${num(n)}`).join(", ") || "none";
  const out = [factsTable([["Tool calls", known(p.calls)], ["Replies cut short", counts(p.replies_cut)],
    ["Repetition stopped", counts(p.guard)], ["Requests without an answer", known(p.requests_unfinished)],
    ["Contexts that could not be sent", known(p.contexts_rejected)]])];
  if (!p.calls_not_done) return out;
  out.push(el("h3", { text: "Tool calls not done" }));
  if (!p.calls_not_done.length) return [...out, el("p", { text: "None." })];
  if (p.groups > p.calls_not_done.length) out.push(el("p", { class: "small muted", text: `The ${p.calls_not_done.length} most frequent of ${num(p.groups)} kinds.` }));
  return [...out, table(["tool", "how many", "last"], p.calls_not_done.map((g) => [
    el("div", { class: "any-wrap" }, g.tool, el("div", { class: "small muted", text: [named(g.outcome), g.kind].filter(Boolean).join(": ") })),
    num(g.count), known(g.last_ts, when)]))];
}

// ---- what the run takes on the disk, and its daily backups (ui/storage.py)

const diskSize = (n) => n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : fileSize(Math.round(n));
const STORAGE_PARTS = { archive: "Archive", vectors: "Search vectors", pictures: "Screens and pictures", "files record": "Recorded files",
  "disk image": "VM disk with its snapshots", copies: "Backups and archive copy", "daily backups": "Backups", "archive copy": "Archive copy",
  "proxy logs": "Connection logs of the VM", "host logs": "Logs" };
const CHECK_WORDS = { passed: "Passed. This copy can be put back.", failed: "FAILED. Do not count on this copy.", unchecked: "Could not be checked." };
const CHECK_PROBLEMS = { "temporary folder": "no room or no access in the PC's temporary folder", publication: "its files changed or are not complete",
  "backup folder": "the folder is not marked as this run's", "backup generation": "its parts are not known to belong together" };

function storageNodes({ disks, measured, checkpoints }) {
  const out = [el("h3", { text: "Free space" }), factsTable(disks.map((d) => [
    (d.own ? "Disk of this run" : "Other disk") + (d.drive ? ` (${d.drive})` : ""),
    `${diskSize(d.free)} free of ${diskSize(d.total)}` + (d.days == null ? "" : `, full in about ${counted(Math.round(d.days), "day")} at the present rate`)]))];
  out.push(el("h3", { text: "What this run takes" }));
  const saved = checkpoints && [counted(checkpoints.count, "checkpoint"), (checkpoints.partial ? "at least " : "") + diskSize(checkpoints.bytes), "–"];
  if (!measured) {
    out.push(el("p", { text: "Nothing measured yet. The harness measures about every half hour while it runs." }));
    return saved ? [...out, table(["part", "size", "a day"], [saved])] : out;
  }
  const { parts } = measured, name = (p) => STORAGE_PARTS[p.name] || named(p.name);
  const fastest = parts.reduce((most, p) => p.per_day > (most?.per_day || 0) ? p : most, null);
  const some = parts.some((p) => p.partial);
  out.push(el("p", { class: "small muted", text: `Measured ${when(measured.ts)}.` + (measured.old ? " This is old: the harness has not measured since." : "") +
      (some ? " “At least” means that not everything was counted in time." : "") }),
    el("p", { text: fastest ? `Grows fastest: ${name(fastest)}, ${diskSize(fastest.per_day)} a day.`
      : measured.rate_seconds ? "No growth seen." : "What grows fastest is not known yet." }),
    table(["part", "size", "a day"], [...parts].sort((a, b) => b.bytes - a.bytes).map((p) => [name(p), (p.partial ? "at least " : "") + diskSize(p.bytes),
      p.per_day == null ? "–" : p.per_day ? "+" + diskSize(p.per_day) : "0"]).concat(saved ? [saved] : [])));
  return out;
}

function backupRows(b) {
  const { newest, check, rule } = b, problems = (check?.problems || []).map((p) => CHECK_PROBLEMS[p] || p).join(", ");
  const rows = [["Newest backup", !newest ? (b.partial ? "not known: the backup folder could not be read whole" : "none yet")
    : `made ${when(newest.ts)}, ${diskSize(newest.bytes)}`]];
  rows.push(["Last checked", !check ? "never" : [`${when(check.ts)}. ${CHECK_WORDS[check.outcome]}` + (problems ? ` Not in order: ${problems}.` : ""),
    !check.of_newest && newest && check.outcome !== "unchecked" ? el("div", { class: "problem", text: "That was not the newest backup as it is now, which is not checked yet." }) : ""]]);
  if (b.where) rows.push(["Kept on", [`${b.where.drive || "?"}${b.where.same_drive ? ", the same drive as the run. If that drive fails, both are gone." : ""}`,
    b.where.problem ? el("div", { class: "problem", text: `No backup can be made there now: ${b.where.problem}. It is tried again every half hour while the run works.` }) : ""]]);
  if (newest) rows.push(["With it", [b.memory ? "the model's memory files" : "no memory files", b.bookmarks ? "your bookmarks" : "no bookmarks"].join(", ")]);
  const wrong = [b.failing_ts && `The last try failed, ${when(b.failing_ts)}.`, b.overdue && "A backup is overdue.",
    b.memory_failing && "The model's memory files could not be copied.", b.bookmarks_failing && "Your bookmarks could not be copied."].filter(Boolean);
  if (wrong.length) rows.push(["Problems", el("span", { class: "problem", text: wrong.join(" ") })]);
  rows.push(["Kept now", b.kept == null ? "not known" : counted(b.kept, "copy", "copies") + (b.kept > 1 && b.oldest_day ? `, the oldest of ${b.oldest_day}` : "")],
    ["Rule", `One every ${counted(b.every_hours, "hour")}. Kept: the newest ${rule.daily} days, then one a week for ${rule.weekly} weeks and one a month for ${rule.monthly} months. Older ones are deleted. The rule is fixed.`]);
  return rows;
}

function backupNodes(first) {
  const facts = el("div"), said = el("p", { id: "backup-status", role: "status", class: "small" });
  const verify = el("button", { id: "backup-verify", type: "button", text: "Verify newest backup", hidden: !first.can_check, onclick: ask });
  const page = el("section", {}, el("h3", {}, "Backups", infoButton("the check of a backup", "It puts a private copy of the newest backup into the PC's temporary folder, checks it there as a start would read it, and removes it. " +
    "The backup and the run are only read. It can take some minutes.")), facts, verify, said);
  let checking = false, result = "";
  // (aria-disabled keeps the focus on the button while the check runs)
  function show(b) {
    checking = b.checking_since != null;
    result = b.check && b.check.of_newest ? CHECK_WORDS[b.check.outcome] : CHECK_WORDS.unchecked;
    facts.replaceChildren(factsTable(backupRows(b)));
    verify.setAttribute("aria-disabled", String(checking || !!b.before_start));
  }
  async function follow() {
    said.textContent = "Checking the newest backup…";
    while (checking) {
      await pause(2000);
      if (!page.isConnected || !detailVisible("storage")) return;
      try { show(await api("/api/backups", 10000)); } catch { /* asked again: the check goes on without this page */ }
    }
    said.textContent = `Check ended. ${result}`;
  }
  async function ask() {
    if (checking || first.before_start) return;
    checking = true;
    verify.setAttribute("aria-disabled", "true");
    said.textContent = "Checking the newest backup…";
    try { show(await post("/api/backups/verify", {}, 10000)); }
    catch (e) {
      checking = false;
      verify.setAttribute("aria-disabled", "false");
      said.textContent = `The check was not confirmed: ${e.message}`;
      return;
    }
    await follow();
  }
  show(first);
  if (first.before_start && first.can_check) said.textContent = "There is no backup before the first start.";
  if (checking) follow();
  return page;
}

// Where the backups of the runs go (ui/copies.py). Only in the application, and only at its PC.
const COPY_HOLDS = "A backup holds the run's whole archive, the model's memory files and your bookmarks. It does not hold the disk of the run's own computer, pictures, messages still waiting, or checkpoints. " +
  "A run that is lost can be brought back from it. If it had a computer of its own, it gets a new, clean one.";

function copiesRow(run, d, act) {
  const lines = [el("div", { class: "any-wrap", text: run.folder }), run.same_drive && el("div", { class: "small muted", text: "The same drive as the run." }),
    run.open && el("div", { class: "small muted", text: "Not closed: everyone who uses this PC, or has the drive, can read and change them." }),
    run.problem && el("div", { class: "problem", text: `Not usable now: ${run.problem}.` }),
    run.earlier?.length && el("div", { class: "small muted any-wrap", text: `Older backups are still in ${run.earlier.join(" and ")}.` })];
  const offered = d.new_runs && !run.fixed && (!run.given || run.problem);
  const change = offered && el("button", { type: "button", text: "Use the folder for new runs", disabled: run.working || d.problems.length > 0, onclick: async () => {
    if (await askFirst(`Make the next backups of “${run.name}” in ${d.new_runs}? The first one is made when the run works again. The ones it has stay where they are.`, "Use it")) act("/api/app/backups/run", { run_id: run.run_id });
  } });
  if (run.unread) return [run.name, "Its settings could not be read.", "–"];
  return [run.name, el("div", {}, ...lines.filter(Boolean), change || "", offered && run.working ? el("div", { class: "small muted", text: "Stop the run to change this." }) : ""),
    [run.made_ts ? when(run.made_ts) : "none yet", run.failing && el("div", { class: "problem", text: "The last try failed." })].filter(Boolean)];
}

function copiesNodes(first) {
  const box = el("section", { id: "copies-group" }), said = el("p", { id: "copies-said", role: "status", class: "small" });
  const say = (words, problem) => sayAt(said, words, problem);
  let busy = false;
  async function act(path, body, most = 30000) {
    if (busy) return;
    busy = true;
    say("Working…");
    try {
      let d = await post(path, body, most);
      if (d.ask) {  // (a drive that cannot close a folder: nothing is saved yet)
        if (!await askFirst(d.ask, "Use it")) { say("Nothing was changed."); busy = false; return; }
        d = await post(path, { ...body, open: true }, most);
      }
      show(d);
      say(d.made ? `“${d.made.name}” is made from the backup of ${d.made.day} and is in the list of runs. It is not started.` +
        (d.made.left_out ? ` ${counted(d.made.left_out, "memory file")} could not be brought back: the backup does not have ${d.made.left_out > 1 ? "them" : "it"} whole.` : "") : "Saved.");
    } catch (e) { say(e.refused ? e.message : "Not confirmed. Open Storage again to see how it stands.", true); }
    busy = false;
  }
  function show(d) {
    const input = el("input", { id: "copies-folder", type: "text", autocomplete: "off", spellcheck: "false", placeholder: "E:\\Backups", value: d.new_runs });
    const form = el("form", { class: "row", onsubmit: (e) => { e.preventDefault(); act("/api/app/backups", { folder: input.value.trim() }); } },
      el("label", { for: "copies-folder", text: "Folder for the backups of new runs" }), input, el("button", { type: "submit", text: "Save" }));
    const about = !d.new_runs ? "Empty: each new run keeps them in its own folder, on the same drive. Another drive is safer."
      : d.problems.length ? d.problems.join(" ") : d.same_drive ? "This is the same drive as the runs. If that drive fails, both are gone." : "Each new run gets a folder of its own there.";
    box.replaceChildren(el("h3", { class: "with-info" }, "Where backups go", infoButton("what a backup holds", COPY_HOLDS)), form,
      el("p", { class: d.problems.length ? "problem" : "small muted", text: about }),
      d.open && !d.problems.length ? el("p", { id: "copies-open", class: "problem", text: "This drive cannot close a folder to other people. Everyone who uses this PC, or has the drive, can read the backups there and change them." }) : "",
      el("p", { id: "copies-limit", text: "From a backup a run comes back with its archive and its memory. A run with its own computer gets a new, clean one: every other file and program on the old one is lost." }),
      table(["run", "backups go to", "last good one"], d.runs.map((run) => copiesRow(run, d, act))),
      ...(d.locked?.length ? [el("div", { id: "copies-locked", class: "problem" }, el("p", { text: `There ${d.locked.length > 1 ? "are" : "is"} ${counted(d.locked.length, "folder")} of backups that this Windows account may not open. That is so after a new installation of Windows. ` +
        `Nothing is lost. To open ${d.locked.length > 1 ? "them" : "it"}, start PowerShell as administrator, run ${d.locked.length > 1 ? "these lines" : "this line"}, then open Storage again:` }),
        ...d.locked.map((one) => el("pre", { class: "any-wrap", text: one.line })))] : []),
      ...(d.lost.length ? [el("h3", { text: "Runs found only in the backups" }), el("p", { class: "small muted", text: "The folders of these runs are not on this PC any more." }),
        table(["run", "newest backup", ""], d.lost.map((run) => [run.name, run.newest, el("button", { type: "button", text: "Bring back", onclick: async () => {
          if (await askFirst(`Make “${run.name}” again from its newest good backup? It comes into the list of runs and is not started. What it did after that backup is lost. It goes on with the engine that is set up now, and reads its context again.` +
            (run.machine ? " It gets a new, clean computer. Its archive and memory come back. Every other file, program and setting on the old one is lost, and the model is told so. The machine has to be off while this is done." : ""), "Bring back")) act("/api/app/backups/return", { key: run.key }, 900000);
        } })]))] : []), said);
  }
  show(first);
  return box;
}

const PANELS = {
  async storage() {
    // (an added device is refused here: the answer names folders of the PC)
    const where = S.info.app ? api("/api/app/backups", 20000).then(copiesNodes, () => el("p", { class: "small muted", text: "Where backups go is shown and changed only at the PC itself." })) : null;
    const [sizes, backups, plan, places] = await Promise.all([api("/api/storage", 20000), api("/api/backups", 20000), checkPlanNodes(), where]);
    return [...storageNodes(sizes), backupNodes(backups), ...(places ? [places] : []), ...plan];
  },
  async help() {
    const box = el("div");
    if (!window.Help) return [el("p", { class: "problem", text: "The help could not be read. Load the page again." })];
    Help.show(box);
    return [box];
  },
  approval: approvalPage,
  access: accessPage,
  automation: automationPage,
  machine: machinePage,
  remote: remotePage,
  async bookmarks() {
    const [first] = await Promise.all([api("/api/bookmarks", 10000), loadMarks().catch(() => {})]);
    return pagedList(first, "/api/bookmarks?", "Earlier bookmarks", (page) => page.bookmarks.map(markRow),
      "No bookmarks yet. Each item of the stream has a bookmark button at its right.");
  },
  checkpoints: checkpointPage,
  async operations() {
    const help = "Start runs in the background. Closing this browser leaves the run active." +
      (S.info.world === "vm" ? " Closing a manually opened launch window requests a virtual machine shutdown." : "");
    const previous = [];
    if (S.info.live && !S.operations?.length) {
      // This read-only progress route belongs to the viewer, so it survives a page reload.
      try {
        const result = await post("/api/power/stop-progress", {}, 4000);
        const text = operationText(result.lines);
        if (text && !text.startsWith("No stop was started from this window.")) {
          previous.push(el("h3", { text: "Last stop from this viewer" }), el("pre", { class: "block", text }));
        }
      } catch {
        previous.push(el("p", { class: "muted", text: "Previous stop report unavailable." }));
      }
    }
    return [el("p", { class: "muted", text: help }),
      ...(S.operations || []).flatMap((op) => [
        el("h3", { text: when(op.time) + " · " + op.summary }),
        el("pre", { class: "block", text: op.text }),
      ]), ...previous];
  },

  async state() {
    const st = S.status, info = S.info, f = st.facts;
    const rows = [["State", stateWords(st) + (st.state === "starting" && st.waits_for ? `, waiting for ${st.waits_for}` : "")], ["Doing", (st.doing.words || "–") + (st.doing.tool ? `: ${st.doing.tool}` : "")]];
    for (const [key, label] of [["thinking", "Thinking"], ["machine", "Machine"], ["internet", "Internet"]])
      rows.push([label, !info.live ? "–" : !f ? "being looked at" : f.error ? `not known: ${f.error}`
        : f[key].value + (f[key].detail ? ` (${f[key].detail})` : "")]);
    rows.push(["Messages", messagesDisabled() ? "Disabled for this run" : st.door_problem || (info.no_door ? "no way in" : "in order")],
      ["Context", $("ctx-bar").getAttribute("aria-label")]);
    if (st.pc.on) {
      const resume = $("pc-continue");
      rows.push(["PC mode", el("button", { id: "pc-resume-details", type: "button",
        text: resume.textContent, disabled: !canReleasePc(st), onclick: () => resume.click() })]);
    }
    // (a user of the application has no project folder and types no command; `help`: the application says it)
    return [factsTable(rows), ...(info.help ? [] : [
      el("h3", { text: "The same as a command" }), el("div", { class: "small muted", text: IN_POWERSHELL }),
      copyLine(info.commands.status, "the status command")])];
  },

  async alerts() {
    const history = await api("/api/alerts", 10000);
    const again = !S.info.help ? [el("h3", { text: "If the harness stopped the run" }),
      el("div", { class: "small muted", text: `Once the cause is fixed; it also empties the alerts. ${IN_POWERSHELL}` }),
      copyLine(S.info.commands.clear_alert, "the command to clear a stop")]
      : S.status?.state !== "stopped_by_harness" ? [] : allowNodes(S.status.self_stop);
    return S.status?.state === "stopped_by_harness" ? [...again, ...historyNodes(history, 0)] : [...historyNodes(history, 0), ...again];
  },

  async away() {
    if (S.away) return [...awayNodes(S.away), el("h3", { text: "In order" }), readWhenOpened("Events since then", () => eventsSince(S.away.since))];
    if (S.awayLoading) return [el("p", { text: "Still loading history…" })];
    // With no intervening item, history can span multiple visits. Offer
    // it here without announcing old lines as new on each reload.
    const since = S.unchangedItem;
    if (since == null) return [el("p", { text: "No previous archive position available." })];
    const history = await api(`/api/alerts?since=${since}`, 10000);
    const label = since ? `History from item ${since}. This may include earlier visits.` : "Available history.";
    return [el("p", { text: `No new archive items at opening. ${label}` }), ...historyNodes(history, since)];
  },

  async notes() {
    const { versions } = await api("/api/notes");
    if (!versions.length) return [el("p", { text: "No notes yet." })];
    const out = [];
    const newest = versions[versions.length - 1];
    const textBox = el("pre", { class: "block" });
    const pick = { a: versions.length > 1 ? versions[versions.length - 2].id : newest.id, b: newest.id };
    let request = 0;
    const select = (side, id) => { pick[side] = id; request++; textBox.replaceChildren(); };
    const rows = [...versions].reverse().map((v) => [
      el("input", { type: "radio", name: "va", "aria-label": `compare from version ${v.id}`, checked: v.id === pick.a, onchange: () => select("a", v.id) }),
      el("input", { type: "radio", name: "vb", "aria-label": `compare to version ${v.id}`, checked: v.id === pick.b, onchange: () => select("b", v.id) }),
      el("button", { type: "button", class: "linkish", text: `version ${v.id}`, onclick: () => showVersion(v.id) }),
      when(v.ts), v.context_no ?? "–", `${num(v.chars)} (+${num(v.added)} / -${num(v.removed)})${v.large_deletion ? ", large deletion" : ""}`, v.who]);
    async function show(path, render) {
      const asked = ++request;
      textBox.textContent = "Loading…";
      try {
        const result = await api(path, 10000);
        if (asked === request) textBox.replaceChildren(...render(result));
      } catch (e) { if (asked === request) textBox.textContent = e.message; }
    }
    function showVersion(id) {
      return show(`/api/notes/text?id=${id}`, (t) => [
        el("div", { class: "small muted", text: `version ${t.id}, ${when(t.ts)}, ${num(t.chars)} characters` }), t.text || "(empty)"]);
    }
    function compare() {
      const { a, b } = pick;
      return show(`/api/notes/diff?a=${a}&b=${b}`, (d) => [
        el("div", { class: "small muted", text: `from version ${a} to version ${b}: added lines are marked +, removed lines -` }),
        ...d.lines.map(([m, t]) => el("div", { class: m === "+" ? "diff-add" : m === "-" ? "diff-del" : "", text: `${m} ${t}` }))]);
    }
    out.push(el("div", { class: "row" }, el("button", { type: "button", text: "Compare the two picked", onclick: compare })),
      table(["from", "to", "", "when", "context", "characters", "who changed it"], rows),
      el("h3", { text: "The text" }), textBox,
      ...(S.info.help ? [] : [el("h3", { text: "Restore an earlier version" }),
        el("p", { class: "small", text: "Only by command, and only while the model is stopped. Put the version number in place of N:" }),
        copyLine(S.info.commands.restore)]));
    await showVersion(newest.id);
    return out;
  },

  async journal() {
    const { entries } = await api("/api/journal");
    if (!entries.length) return [el("p", { text: "No journal entries yet (one is written when a context ends)." })];
    return entries.map((e) => el("details", {},
      el("summary", { text: `${when(e.ts)}: context ${e.context_no ?? "–"}${e.edit_of ? ` (the model's edit of entry ${e.edit_of})` : ""}, item ${e.item_id ?? "–"}` }),
      el("pre", { class: "block", text: e.text })));
  },

  async alarms() {
    const { alarms } = await api("/api/alarms");
    if (!alarms.length) return [el("p", { text: "The model has not set any alarms." })];
    return [table(["due", "the model's note", "set at", "came due"],
      alarms.map((a) => [when(a.due_ts), a.note, when(a.set_ts), a.fired_ts ? when(a.fired_ts) : "not yet"]))];
  },

  async health() {
    const h = await api("/api/health"), c = h.coverage;
    if (!c.samples) return [el("p", { text: c.damaged ? "No readable health samples." : "No health samples recorded yet." })];
    const readings = Object.entries(READINGS).map(([key, [label, words]]) => {
      const r = h.readings[key], none = r.state === "not recorded";
      return [label, none ? "–" : words(r.value, r.unit), none ? "Not recorded" : `${r.state === "current" ? "Current" : "Earlier"}, ${when(r.ts)}`];
    });
    const out = [table(["reading", "value", "sampled"], readings)];
    const missing = [];
    for (const [group, keys] of CHARTS) {
      const shown = keys.filter((key) => h.series[key].length);
      missing.push(...keys.filter((key) => !shown.includes(key)).map((key) => h.words[key].replace(/ \(.*\)$/, "")));
      if (shown.length) out.push(el("h3", { text: group }));
      for (const key of shown) {
        const unit = !key.endsWith("_mib") ? null : group === "Storage" ? "MB" : "GB";
        const scale = unit === "GB" ? 1048576 / 1e9 : unit ? 1048576 / 1e6 : 1;
        const points = h.series[key].map(([ts, value]) => [ts, value * scale]);
        const label = h.words[key].replace("(MiB)", `(${unit})`), values = points.map((p) => p[1]);
        const canvas = el("canvas", { class: "chart", role: "img", "aria-label": `${label}: lowest ${figure(Math.min(...values))}, ` +
          `highest ${figure(Math.max(...values))}, latest ${figure(values.at(-1))}` });
        out.push(el("div", { class: "chart-title", text: label }), canvas);
        requestAnimationFrame(() => chart(canvas, points, (from, to) => to - from > h.gap_after ||
          h.long_intervals.some((gap) => gap.from >= from && gap.to <= to)));
      }
    }
    if (missing.length) out.push(el("p", { class: "small muted", text: `Not recorded: ${missing.join(", ")}.` }));
    out.push(el("h3", {}, "Gaps", infoButton("gaps", "Stretches with no health sample, and breaks in a chart's line, mean nothing was recorded. The cause is not known from this alone.")));
    if (!c.long_intervals) out.push(el("p", { text: "No long stretch without a sample." }));
    else out.push(el("details", {}, el("summary", { text: `${counted(c.long_intervals, "stretch", "stretches")} without a sample, the longest ${span(h.long_intervals[0].to - h.long_intervals[0].from)}` }),
      c.long_intervals > h.long_intervals.length ? el("p", { class: "small muted", text: `The ${h.long_intervals.length} longest are listed.` }) : null,
      eventList(h.long_intervals.map((gap) => eventRow(span(gap.to - gap.from),
        `${when(gap.from)} to ${when(gap.to)}`, gap.restarted === null ? "Whether the harness restarted is not recorded" : gap.restarted ? "The harness restarted in between" : "Same run of the harness")))));
    const notes = [`${counted(c.samples, "sample")}, ${when(c.first_ts)} to ${when(c.last_ts)}.`,
      c.damaged && `${counted(c.damaged, "damaged line")} left out.`, c.incomplete && `${counted(c.incomplete, "sample")} with an unreadable number.`,
      c.copies && `${counted(c.copies, "repeated line")} counted once.`, c.marked_gaps && `${counted(c.marked_gaps, "sample")} marked incomplete by the harness.`,
      c.log_rotated && "Older samples may no longer be kept.", c.thinned && "Charts keep the lowest and highest of each stretch."];
    out.push(el("p", { class: "small muted", text: notes.filter(Boolean).join(" ") }),
      el("details", {}, el("summary", { text: "Full summary, in the log's own units" }), el("pre", { class: "block", text: h.summary })));
    return out;
  },

  async contexts() {
    const first = await api("/api/contexts", 20000);
    if (first.waiting) return [el("p", { text: NOTHING_YET })];
    const unplaced = first.archive_alarms_unplaced;
    return [...notKept(first.unavailable),
      unplaced ? el("p", { class: "small muted", text: `${counted(unplaced, "alarm")} of the whole archive cannot be placed in one context.` }) : null,
      ...pagedList(first, "/api/contexts?", "Earlier contexts", (page) => page.contexts.map((c) => el("li", {}, contextNode(c))), "No contexts recorded.")].filter(Boolean);
  },

  timeline: () => timelineNodes(),

  async diagnostics() {
    const d = await api("/api/diagnostics", 30000);
    if (d.waiting) return [el("p", { text: NOTHING_YET })];
    const { now, build, began_with: began } = d, not = (what) => el("p", { text: `${what} not recorded.` });
    const out = [...notKept(d.unavailable)];
    out.push(el("h3", { text: "Last recorded state" }), factsTable([
      ["Marked as running", known(now.marked_running, (on) => on ? "yes" : "no")], ["Last sign of activity", known(now.last_beat_ts, when)],
      ...(now.stopped_itself_ts ? [["Harness stopped it", when(now.stopped_itself_ts)]] : []),
      ...(now.ended_by_model_ts ? [["Model ended its running", when(now.ended_by_model_ts)]] : []),
      ["Machine started", known(now.machine_started_ts, when)]]));
    out.push(el("h3", { text: "How runs ended" }), ...(d.runs.runs ? pagedList(d.runs, "/api/diagnostics/runs?", "Earlier runs", (page) => page.runs.map(runRow), "No runs recorded.") : [not("Runs are")]));
    out.push(el("h3", { text: "Problems" }), ...problemNodes(d.problems));
    out.push(el("h3", {}, "Model and settings", infoButton("model and settings", "An entry for each time another model, engine or setting answered than for the reply before.")),
      ...(d.setups.setups ? pagedList(d.setups, "/api/diagnostics/setups?", "Earlier setups", (page) => page.setups.map(setupRow), "No replies recorded.") : [not("Setups are")]));
    out.push(began ? el("details", {}, el("summary", { text: "Settings at the first start" }),
      ...[["Settings", began.settings], ["Context plan", began.context_plan], ["Locked for this run", began.locked]].flatMap(([label, values]) =>
        [el("h3", { text: label }), values ? valuesTable(Object.entries(values)) : not("These are")]), withheldNote(began.withheld)) : not("Settings at the first start are"));
    out.push(el("h3", { text: "Build" }), build ? factsTable([["Version", known(build.commit, String)], ["Made", known(build.commit_ts, when)],
      ["Last started", known(build.started_ts, when)], ...(build.unmarked_since ? [["Later start of an unnamed build", when(build.unmarked_since)]] : [])]) : not("The build is"));
    out.push(el("h3", {}, "Private export", infoButton("the private export", "One file with the health, contexts, timeline and diagnostics of this run: times, counts, settings and item numbers. " +
      "It holds no text of messages, thoughts, notes or results. It reads the whole archive, so it can take a moment to begin.")),
    el("p", { text: "Private: for you only, not for sharing." }),
    S.info.afar ? el("p", { class: "muted", text: "It can only be downloaded at the PC." })
      : el("a", { class: "button", href: `/api/private-export?${fromHere()}`, download: true, text: "Download private export" }));
    return out;
  },

  async stats() {
    const box = el("pre", { class: "block", text: "Working it out (it reads the whole archive)…" });
    const btn = el("button", { type: "button", text: "Refresh" });
    const load = async (fresh) => { const s = await api(`/api/stats${fresh ? "?fresh=1" : ""}`); box.textContent = s.text; };
    btn.addEventListener("click", () => load(true));
    load(false).catch((e) => { box.textContent = e.message; });
    return [el("div", { class: "row" }, btn), box];
  },

  async hostlog() {
    const { lines } = await api("/api/hostlog");
    return [
      // One element per line, wrapped rows indented (style.css .entries): text that wraps can
      // never start a row at the left edge, where only a real entry starts.
      lines.length ? el("pre", { class: "block entries" }, ...lines.map((l) => el("div", { text: l || " " })))
        : el("pre", { class: "block", text: "(empty)" })];
  },

  async egress() {
    if (!S.info.live) return [el("p", { text: "Connections are unavailable in a finished life." })];
    if (S.info.world !== "vm") return [el("p", { text: "This run has no machine, so it has no connections." })];
    const filter = el("input", { type: "search", placeholder: "Filter by host", "aria-label": "filter by host" });
    const box = el("div");
    let revision = 0;
    const load = async (asked, before) => {
      const path = `/api/egress?host=${encodeURIComponent(filter.value)}&paged=1`;
      let r;
      try { r = await api(path + (before ? "&before=" + encodeURIComponent(before) : ""), 15000); }
      catch (e) {
        if (asked !== revision) return;
        if (before) throw e;
        box.textContent = e.message;
        return;
      }
      if (asked !== revision) return;
      if (!before) box.replaceChildren();
      if (r.records.length) box.append(table(["time", "host and port", "result", "sent", "received"], r.records.map((c) => [
        el("span", { class: "no-wrap", title: c.time, text: c.time ? String(c.time).slice(5, 19).replace("T", " ") : "–" }),
        el("span", { class: "any-wrap", text: c.host ?? "–" }, el("wbr"), c.port != null ? `:${c.port}` : ""),
        el("div", {}, el("span", { class: c.allowed ? "" : "refused", text: c.allowed ? "allowed" : "refused" }), c.why ? el("div", { class: "small muted", text: c.why }) : null),
        c.bytes_out ?? "", c.bytes_in ?? ""])));
      else box.append(el("p", { text: r.nothing_yet ? "Nothing has been recorded yet: this run has not been started."
        : before || r.before ? "No matches in this period." : "No matches." }));
      if (r.note) box.append(el("p", { class: "small muted", text: r.note }));
      if (r.before) box.append(historyButton("Earlier connections", r.before, (cursor) => load(asked, cursor)));
    };
    filter.addEventListener("input", () => {
      const asked = ++revision;
      box.textContent = "Loading…";
      clearTimeout(filter._t);
      filter._t = setTimeout(() => load(asked), 300);
    });
    await load(revision);
    return [filter, box];
  },

  async settings() {
    const info = S.info, limits = info.limits, mib = (n) => `${num(Math.round(n / 1048576 * 10) / 10)} MB`;
    const sections = [];
    sections.push(el("button", { id: "approval-open", type: "button", class: "settings-link", hidden: !S.approval, onclick: openApproval },
      icon("alerts"), "Review pending tool approval", icon("down")));
    function section(id, label, symbol, type, onclick) {
      // (the pages behind it stay under its name; one that is a page of its own, openDrawer names itself)
      const open = () => { setText("drawer-title", label); $("drawer-info").replaceChildren(); return onclick(); };
      sections.push(el("button", { id, type: "button", class: "settings-link", onclick: open }, icon(symbol), label,
        el("span", { id: type + "-indicator", class: "small muted", text: editIndicator(type) }), icon("down")));
    }
    if (info.run_drafts === true || info.run_library === true || runChoicesEnabled()) {
      section("run-management", "Run Management", "operations", "draft",
        () => info.run_drafts === true && !S.metadataEditor ? showDrafts() : showRunLibrary());
    }
    if (info.model_preferences === true) section("manage-models", "Manage Models", "health", "model", manageModels);
    if (info.prompt_library === true) section("prompt-library", "Prompt Library", "journal", "prompt", () => showPrompts());
    if (checkpointsEnabled()) section("checkpoint-settings", "Save checkpoint", "checkpoint", "checkpoint", openCheckpoints);
    if (info.live) section("automation-settings", "Automation", "alarms", "planned", () => openDrawer("automation"));
    if (info.live && info.world === "vm") section("machine-settings", "Environment", "storage", "machine", () => openDrawer("machine"));
    section("access-settings", "Access", "access", "access", () => openDrawer("access"));
    if (info.app) section("remote-settings", "Remote Access", "egress", "remote", () => openDrawer("remote"));
    if (S.observation) {
      const toggle = el("input", { id: "observation-toggle", type: "checkbox", role: "switch", onchange: changeObservation,
        "aria-describedby": "observation-scope observation-status" });
      const status = el("div", { id: "observation-status", role: "status", class: "small" });
      showObservation(toggle, status);
      sections.push(setting(el("label", { for: toggle.id, text: "Observation mode" }), toggle,
        el("div", { id: "observation-scope", class: "small muted",
          text: "Blocks sending, Start, Load model, switching runs, and restoring or deleting checkpoints in all tabs of this viewer. Work in progress continues. Stop and Emergency stop stay available. Turn off here." + (info.automation ? " Planned messages due meanwhile are put on hold." : "") }), status));
    }
    return [...sections, ...(info.app ? [appNodes()] : []),
      ...(info.app_version ? [el("p", { class: "small muted", text: `Application: version ${info.app_version}. Its settings are on the PC.` })] : []), ...(info.help ? window.Phone?.nodes() || [] : []), ...deviceNodes(),
      el("div", { class: "read-only" }, el("h3", { text: info.live ? "Current run (read only)" : "Finished run (read only)" }), factsTable([
        ["Name", info.name], ["Folder", info.folder], ["Model", info.model], ["Machine", info.world === "vm" ? "its own, sealed" : "none"],
        ["Context", [`${num(info.context?.window)} tokens`, info.context?.ends].filter(Boolean).join(" · ")],
        ["Stop everything", `waits at most ${stopWaits()}`],
        ...(messagesDisabled() ? [["Communication", "Disabled for this run"]] : [
          ...(info.communication === "start" || info.communication === "first_message"
            ? [["Communication", info.communication === "start" ? "From the start" : "After the first message"]] : []),
          ["Your messages", info.no_door ? "no way in: kept, not delivered" : seenWhen()],
          ["Message length", `at most ${num(limits.message_chars)} characters, a text file included`],
          ["Attachments", `one text file (at most ${mib(limits.text_file_bytes)})` + (info.pictures ? `, ${limits.pictures} PNG or JPEG pictures (at most ${mib(limits.picture_bytes)} each)` : "; no pictures yet")]])]))];
  },
};

const setting = (name, control, ...more) => el("div", { class: "setting" }, el("div", {}, name, ...more), control);

// ---------------------------------------------------------------- only in the application
// "Help": the how-to, from the application's own files (help.js). Its entry stands above Settings.
// The application says it in /api/life (`app`, and `help` on an added device too): every other viewer sends no such
// thing, and none of this shows.

function setupHelp() {
  document.head.append(el("link", { rel: "stylesheet", href: "/help/help.css" }), el("script", { src: "/help/help.js" }));
  const entry = el("button", { id: "sidebar-help", type: "button", "data-tab": "help" }, icon("info"), "Help");
  $("sidebar-settings").before(entry);
}

const APP_WORDS = { keep_awake: ["Keep the PC awake", "While a run works, the PC does not go to sleep. The screen may turn off."],
  start_with_windows: ["Start with Windows", "Opens the program when you sign in. A run is never started by itself."] };
const APP_QUIT_MS = 310_000;                                      // (a stop with the machine takes minutes)

// (the program reads its place at its start, so it closes the run's page and may start again itself)
async function addOrRepair(say) {
  if (!await askFirst("Open “Add or repair”? It takes the place of this page until you come back. The run and its machine have to be stopped.", "Open")) return;
  say("Opening…");
  try {
    if ((await post("/api/app/add", {}, 60000))?.open !== true) throw new Error();
    location.replace("/");
  } catch (e) { say(e.refused ? e.message : "Not confirmed. Load this page again to see how it stands.", true); }
}

function appNodes() {
  const box = el("div", { id: "app-group" }), said = el("div", { id: "app-said", role: "status" });
  box.append(el("h3", { text: "Application" }), said);
  const say = (words, problem, by) => sayAt(said, words, problem, by);
  const show = (now) => {
    const toggle = (key) => {
      const [words, about] = APP_WORDS[key];
      const input = el("input", { id: "app-" + key, type: "checkbox", role: "switch", onchange: async () => {
        const wanted = input.checked;
        input.disabled = true;
        try {
          const saved = await post("/api/app", { [key]: wanted }, 10000);
          if (saved?.[key] !== wanted) throw new Error();
          say("", false);
        } catch { input.checked = !wanted; say("Not confirmed. Open Settings again to see how it stands.", true, input.closest(".setting")); }
        finally { input.disabled = false; }
      } });
      input.checked = now[key] === true;
      return setting(el("span", { class: "with-info" }, el("label", { for: input.id, text: words }), infoButton(words.toLowerCase(), about)), input);
    };
    const quit = el("button", { id: "app-quit", type: "button", text: "Quit the program", onclick: async () => {
      if (!await askFirst("Quit the program? A working run is stopped, with its machine.", "Quit") || quit.disabled) return;
      quit.disabled = true;
      say("Stopping. This can take a few minutes…", false, quit.parentNode);
      try {
        const out = await post("/api/app/quit", {}, APP_QUIT_MS);
        if (out?.gone === true) return say("The program has ended. You can close this page.");
        if (out?.gone !== false || !Array.isArray(out.still)) throw new Error();
        say(`Not ended. Still there: ${out.still.join(", ")}. Use Emergency stop, then try again.`, true);
      } catch { say("Quit not confirmed. Check the icon beside the clock.", true); }
      quit.disabled = false;
    } });
    box.replaceChildren(el("h3", { text: "Application" }),
      factsTable([["Version", now.version], ...(now.places || []).map(({ name, path }) => [name, path])]),
      toggle("keep_awake"), toggle("start_with_windows"), ...(now.notes || []).map((text) => el("p", { class: "small muted", text })),
      el("div", { class: "row with-info" }, el("button", { id: "app-add", type: "button", text: "Add or repair", onclick: () => addOrRepair((words, problem) => say(words, problem)) }),
        infoButton("adding or repairing", "Puts back a part that is missing, or adds another model or the AI's own computer. Your runs stay as they are.")),
      el("div", { class: "row with-info" }, quit, infoButton("quitting", "Stops the run with its machine, then closes the program. Closing the window leaves both working.")), said);
  };
  api("/api/app", 10000).then(show, () => say("The application's settings could not be read.", true));
  return box;
}

// Another run's machine is still on: a start of this one needs it off (`status.other_machine`).
function showOtherMachine(st) {
  const other = S.info.app && st.other_machine, card = $("other-machine");
  if (S.machineOff) return;                                           // (what its shutdown says stays)
  if (!other?.run_id) { card.hidden = true; card._event = null; return; }
  if (card._event === other.run_id) return;
  card._event = other.run_id;
  card.replaceChildren(el("span", { text: `The machine of “${other.name}” is still on. This run cannot start until it is shut down.` }),
    el("button", { type: "button", class: "small-button", text: "Shut down its machine", onclick: () => shutOtherMachine(other) }));
  card.hidden = false;
}

// Not a stop of this run: its own request, and the stop buttons are not touched.
async function shutOtherMachine({ run_id, name }) {
  if (S.machineOff || !await askFirst(`Shut down the machine of “${name}”? Work in it ends.`, "Shut down")) return;
  S.machineOff = true;
  const card = $("other-machine"), say = (words) => card.replaceChildren(el("span", { text: words }));
  say(`Shutting down the machine of “${name}”…`);
  try {
    let out = await post("/api/app/machine-off", { run_id }, 30000);
    for (;;) {
      if (typeof out?.done !== "boolean" || typeof out.ok !== "boolean") throw new Error();
      if (out.done) break;
      await pause(2000);
      out = await post("/api/app/machine-off-progress", {}, 10000);
    }
    say(out.ok ? `The machine of “${name}” is shut down.` : `The machine of “${name}” was not shut down. ${(out.lines || []).at(-1) || ""}`);
  } catch (e) { say(e.refused ? e.message : `The shutdown of the machine of “${name}” is not confirmed.`); }
  card._event = null;
  setTimeout(() => { S.machineOff = false; }, 15000);
  poll();
}

// "With a machine" or without, for a run draft. null in every other viewer.
function machineChoice(draft) {
  const host = S.info.app?.machine;
  if (!host) return null;
  const first = draft ? draft.machine === true : host.available === true;
  const inputs = [["yes", "With a machine"], ["no", "Without"]].map(([value]) => el("input", { id: "draft-machine-" + value, type: "radio", name: "draft-machine", value }));
  const [yes, no] = inputs;
  yes.checked = first;
  no.checked = !first;
  const lock = () => { yes.disabled = host.available !== true && !first; };
  lock();
  const node = el("div", { id: "draft-machine" },
    el("div", { class: "setting" }, el("span", { class: "with-info" }, el("span", { id: "draft-machine-label", text: "Machine" }),
      infoButton("the machine", "A run with a machine has a virtual machine of its own, sealed off, where it can use a shell, a desktop and the web. Without one it has its memory, notes and messages.")),
      el("div", { role: "radiogroup", "aria-labelledby": "draft-machine-label", class: "segments" },
        ...inputs.map((input, i) => el("label", {}, input, el("span", { text: i ? "Without" : "With a machine" }))))),
    host.available !== true && el("div", { class: "small muted", text: host.reason || "A machine is not available on this PC." }));
  return { node, lock, value: () => yes.checked, changed: () => yes.checked !== first };
}

// An action the application cannot do for this run: greyed out, with its reason behind the "i".
const greyed = (about, words, reason) => el("span", { class: "with-info" },
  el("button", { type: "button", text: words, disabled: true }), infoButton(about, reason));

// Settings, this device: every choice is made at once and kept in this browser (Device, theme.js).
function deviceNodes() {
  const shows = [], status = el("div", { id: "device-status", role: "status", class: "small" });
  const can = "Notification" in window, granted = () => can && Notification.permission === "granted";
  const show = () => { for (const each of shows) each(); };
  const set = (changes, by, words = "") => {
    Device.set(changes);
    sayAt(status, Device.kept ? words : `${words} This browser does not keep it after the page is closed.`.trim(), !Device.kept, by);
  };
  const row = (input) => input.closest(".setting");
  function choice(key, words, options) {
    const inputs = options.map(([value]) => el("input", { type: "radio", name: "device-" + key, value, onchange: (e) => set({ [key]: value }, row(e.currentTarget)) }));
    shows.push(() => { for (const input of inputs) input.checked = Device.values[key] === input.value; });
    return setting(el("div", { id: "device-" + key, text: words }), el("div", { role: "radiogroup", "aria-labelledby": "device-" + key, class: "segments" },
      ...options.map(([, name], i) => el("label", {}, inputs[i], el("span", { text: name })))));
  }
  function toggle(key, words, about, ready = () => true) {
    const input = el("input", { type: "checkbox", role: "switch", id: "device-" + key, onchange: () => set({ [key]: input.checked }, row(input)) });
    shows.push(() => { input.checked = Device.values[key]; input.disabled = !ready(); });
    return setting(el("span", { class: "with-info" }, el("label", { for: input.id, text: words }), about ? infoButton(words.toLowerCase(), about) : null), input);
  }
  const restore = (title, keys) => {
    const button = el("button", { type: "button", class: "small-button device-restore", "aria-label": `Restore defaults for ${title}`, text: "Restore defaults",
      onclick: () => set(Device.defaults(keys), button, `${title}: defaults restored.`) });
    return button;
  };
  // (that the browser blocks them is a state, so it is said openly; what they are for is behind the "i")
  const why = el("div", { id: "why-notify", class: "small muted" });
  const notes = el("input", { type: "checkbox", role: "switch", id: "device-notify", "aria-describedby": "why-notify", disabled: !can });
  notes.addEventListener("change", async () => {
    if (notes.checked && !granted() && await Notification.requestPermission() !== "granted") notes.checked = false;
    set({ notify: notes.checked }, row(notes));
  });
  shows.push(() => {
    notes.checked = Device.values.notify && granted();
    why.textContent = !can ? "This browser has none." : Notification.permission === "denied" ? "Blocked in the browser's own settings for this page." : "";
  });
  const quiet = el("select", { id: "device-quiet", onchange: () => set({ quiet: Number(quiet.value) }, row(quiet)) },
    ...Device.ALLOWED.quiet.map((n) => el("option", { value: n, text: !n ? "Off" : n < 60 ? `${n} minutes` : counted(n / 60, "hour") })));
  shows.push(() => { quiet.value = String(Device.values.quiet); });
  const file = el("input", { type: "file", hidden: true, accept: ".json,application/json", onchange: async () => {
    const [chosen] = file.files;
    file.value = "";
    if (!chosen) return;
    let found = null;
    try { found = chosen.size <= Device.MOST_BYTES ? Device.imported(await chosen.text()) : null; } catch { /* not read: as not valid */ }
    if (!found) return sayAt(status, "Nothing was changed. That is not a preferences file of this page.", true, file.parentNode);
    const off = found.notify && !granted();
    set({ ...found, notify: found.notify && !off }, file.parentNode, "Preferences imported." + (off ? " Desktop notifications stay off until you turn them on here." : ""));
  } });
  function save() {
    const href = URL.createObjectURL(new Blob([Device.exported()], { type: "application/json" }));
    el("a", { href, download: "page-preferences.json" }).click();
    setTimeout(() => URL.revokeObjectURL(href), 0);
  }
  const on = () => Device.values.notify && granted();
  const nodes = [el("p", { id: "device-note", class: "small", text: "Appearance, notifications and activity notices apply to this device only. They are kept in this browser." }),
    el("h3", { text: "Appearance" }),
    choice("theme", "Theme", [["light", "Light"], ["dark", "Dark"], ["system", "System"]]),
    choice("size", "Text size", [["small", "Small"], ["standard", "Standard"], ["large", "Large"], ["largest", "Largest"]]),
    choice("density", "Spacing", [["comfortable", "Comfortable"], ["compact", "Compact"]]),
    restore("Appearance", ["theme", "size", "density"]),
    el("h3", { text: "Notifications" }),
    setting(el("span", { class: "with-info" }, el("label", { for: notes.id, text: "Desktop notifications" }),
      infoButton("desktop notifications", "While this page is open. Alerts always show on the page, whatever is chosen here.")), notes, why),
    toggle("messages", "New messages", "", on), toggle("alerts", "Alerts", "", on),
    restore("Notifications", ["notify", "messages", "alerts"]),
    el("h3", {}, "Activity notices", infoButton("activity notices", "Short notes at the top of the page, for you only. Nothing is done to the run and the model is never told. Pausing is ordinary and is not counted.")),
    setting(el("label", { for: quiet.id, text: "When nothing new came for" }), quiet),
    toggle("repeats", "When a call or text repeats", "The same call, or the same text, at least 5 times in the last 10."),
    restore("Activity notices", ["quiet", "repeats"]),
    el("h3", {}, "Preferences file", infoButton("the preferences file", "Holds only the choices above, to use them on another device. Nothing of the run is in it.")),
    el("div", { class: "row" }, el("button", { type: "button", text: "Export preferences", onclick: save }),
      el("button", { type: "button", text: "Import preferences", onclick: () => file.click() }), file),
    status];
  Device.shown = show;                                                   // (also when they are chosen in another tab)
  show();
  return nodes;
}

function readApproval(id) {
  if (!validDigest(id) || id === S.decidedApproval) id = null;
  if ((S.approval?.id || null) === id) return;
  S.approval = id ? { id } : null;
  $("approval-alert").hidden = !id;
  const link = $("approval-open");
  if (link) link.hidden = !id;
  const settings = $("sidebar-settings");
  settings.classList.toggle("pending", !!id);
  settings.title = id ? "Settings · Tool approval pending" : "Settings";
  settings.setAttribute("aria-label", settings.title);
  nameToggle();
  $("approval-panel")?.syncApproval?.();
}

function openApproval() {
  if (!S.approval || S.switching) return;
  $("approval-alert").hidden = true;
  openDrawer("approval");
}

async function approvalPage() {
  const request = S.approval, path = "/api/approval";
  const status = el("div", { id: "approval-status", role: "status" });
  const back = el("button", { type: "button", class: "quiet", text: "Back to Settings", onclick: () => openDrawer("settings") });
  const view = el("section", { id: "approval-panel", class: "draft-page" }, back, status);
  let item;
  if (request) {
    try { item = (await api(path, 10000)).pending; }
    catch { status.textContent = "Could not load the request. Check Settings for pending approvals."; return [view]; }
  }
  const identifier = (value) => typeof value === "string" && /^[a-zA-Z0-9_-]{1,128}$/.test(value);
  if (!request || request !== S.approval || item?.request_id !== request.id ||
      typeof item.run_id !== "string" || !/^[0-9a-f]{32}$/.test(item.run_id) ||
      !Number.isSafeInteger(item.context) || item.context <= 0 || !identifier(item.call_id) || !identifier(item.tool) ||
      typeof item.inputs_json !== "string" || !/^[ -~]{2,65536}$/.test(item.inputs_json) ||
      !Number.isFinite(item.expires_at) || !Number.isFinite(new Date(item.expires_at * 1000).getTime())) {
    status.textContent = "Request changed or unavailable. Check Settings for pending approvals.";
    return [view];
  }
  const deny = el("button", { id: "approval-deny", type: "button", text: "Deny", onclick: () => decide(false) });
  const opened = performance.now();
  const allow = el("button", { id: "approval-allow", type: "button", text: "Allow once", onclick: (e) => {
    if (!e?.detail || performance.now() - opened >= 500) return decide(true);
  } });
  const actions = el("div", { class: "row" }, deny, allow);
  const inputs = el("pre", { id: "approval-inputs", text: item.inputs_json });
  view.append(el("h3", { text: item.tool }),
    el("div", { class: "small muted", text: `Run ${item.run_id} · Context ${item.context} · Call ${item.call_id}` }),
    el("div", { text: "Expires " + new Date(item.expires_at * 1000).toISOString().slice(11, 19) + " UTC" }), inputs,
    ...(item.tool === "set_watch" ? [el("strong", { text: "A watch can run its shell command repeatedly without asking again." })] : []),
    el("div", { class: "muted", text: "This decision covers one call. Other tools, including shell and desktop access, may still allow the same action." }),
    status, actions);
  let finished = false, busy = false;
  function finish(text) {
    finished = true;
    deny.disabled = allow.disabled = actions.hidden = true;
    status.textContent = text;
  }
  const expired = () => Date.now() >= item.expires_at * 1000;
  function sync() {
    if (finished || busy) return;
    if (request !== S.approval || expired()) return finish("Request expired or no longer pending.");
    deny.disabled = allow.disabled = !!(S.switching || S.choiceUncertain || !S.observation || observationBlocked());
    status.textContent = S.choiceUncertain ? "Run switch unconfirmed. Reopen the viewer before deciding."
      : allow.disabled ? "Decisions are blocked. Check Observation mode in Settings." : "";
  }
  view.syncApproval = sync;
  sync();
  setTimeout(sync, Math.max(0, Math.ceil(item.expires_at * 1000 - Date.now())));
  async function decide(approved) {
    const visible = () => !document.hidden && !$("drawer").hidden && $("panel").contains(view) && !S.switching;
    sync();
    if (finished || busy || allow.disabled || !visible()) return;
    const mode = S.observation;
    busy = deny.disabled = allow.disabled = true;
    status.textContent = "Checking request…";
    try {
      const { pending } = await api(path, 10000);
      if (request !== S.approval || expired() || !visible() || S.choiceUncertain || !mode || mode !== S.observation || observationBlocked() ||
          inputs.textContent !== item.inputs_json || !["request_id", "run_id", "context", "call_id", "tool", "inputs_json", "expires_at"]
            .every((key) => pending?.[key] === item[key])) {
        return finish("Request or viewer changed. No decision sent.");
      }
    } catch { return finish("Could not confirm the request. No decision sent."); }
    // A lost acknowledgement must not resubmit a one-time decision.
    S.decidedApproval = request.id;
    readApproval(null);
    status.textContent = "Recording decision…";
    try {
      const receipt = await post(path, { request_id: request.id, allow: approved }, 10000);
      if (receipt?.recorded !== true || receipt.error) throw new Error();
      finish(approved ? "Permission recorded for this call. Execution is unconfirmed." : "Denial recorded for this call.");
    } catch (e) {
      finish(e.refused ? "Decision refused. The request may have expired or changed." : "Decision unconfirmed. Do not repeat it.");
    }
  }
  return [view];
}

function observationBlocked() {
  const mode = S.observation;
  return !!(mode && (mode.enabled || mode.pending || mode.unknown));
}

function showObservation(toggle, status) {
  const mode = S.observation;
  const wait = !!(mode.pending || mode.unknown);
  toggle.checked = mode.enabled;
  if (wait && document.activeElement === toggle) toggle.focusAgain = holdFocus(toggle.parentNode);
  toggle.disabled = wait;
  if (!wait) { toggle.focusAgain?.(); toggle.focusAgain = null; }
  status.textContent = mode.pending ? "Updating…" : mode.unknown ? "Change or status unconfirmed. Waiting for the viewer." : "";
}

function setObservation(mode) {
  S.observation = mode;
  $("approval-panel")?.syncApproval?.();
  setText("observation-mark", mode.pending ? "Updating mode · " : mode.unknown ? "Mode unconfirmed · " : mode.enabled ? "Observing · " : "");
  const toggle = $("observation-toggle");
  if (toggle) showObservation(toggle, $("observation-status"));
  if (S.status) showPower(S.status);
  if (!observationBlocked() && $("sent-line").textContent.startsWith(NOT_SENT)) setText("sent-line", "");
  messageChanged();
}

// A poll that predates a change can report a newer revision, but cannot clear an uncertain result.
function readObservation(value, atRequest) {
  const mode = S.observation;
  if (typeof value?.enabled !== "boolean" || !Number.isSafeInteger(value.revision) || value.revision < 0) {
    if (mode && mode === atRequest && !mode.unknown) setObservation({ ...mode, unknown: true });
    return;
  }
  const confirmed = mode?.unknown && mode === atRequest && mode.revision === value.revision && mode.enabled === value.enabled;
  if (!mode || value.revision > mode.revision || confirmed) {
    setObservation({ enabled: value.enabled, revision: value.revision, pending: mode?.pending });
  }
}

async function changeObservation() {
  const mode = S.observation;
  if (!mode || mode.pending || mode.unknown || S.switching) return;
  const enabled = !mode.enabled;
  setObservation({ ...mode, pending: true });
  let result;
  try { result = await post("/api/observation", { enabled, revision: mode.revision }, 10000); }
  catch { /* The next regular poll checks the shared state. */ }
  if (S.observation.revision > mode.revision) setObservation({ ...S.observation, pending: false });
  else if (result?.enabled === enabled && result.revision === mode.revision + 1) setObservation({ enabled, revision: result.revision });
  else setObservation({ ...mode, unknown: true });
}

function checkpointsEnabled() {
  return S.info.checkpoints === true && S.info.live === true && ["none", "vm"].includes(S.info.world);
}

function checkpointStopped() {
  if (S.info.world !== "vm") return !S.status?.running;
  return S.status?.running === false && S.status.facts?.all_stopped === true && S.status.facts.machine?.value === "off";
}

function openCheckpoints() {
  if (checkpointsEnabled()) openDrawer("checkpoints");
}

// What a checkpoint contains, by its own record. Its size is what deleting it frees.
const checkpointSize = (about) => Number.isSafeInteger(about?.bytes) ? diskSize(about.bytes) : "size not known";
function checkpointContents(about) {
  if (!about) return null;
  const counts = [["items", "item"], ["contexts", "context"], ["notes", "version of the notes", "versions of the notes"], ["pictures", "picture"]]
    .filter(([key]) => about[key]).map(([key, one, many]) => counted(about[key], one, many));
  return el("span", { class: "muted", text: dotted(about.automatic && "Automatic", checkpointSize(about), counts.join(", ")).join("") });
}

// Rename, delete and the schedule: for any run, also a running one. `run`: the page's binding.
// `say` tells the result; `gone` takes a deleted one out of the page.
function checkpointCare({ run, page, free, say, gone, canDelete }) {
  const shortId = (row) => row.checkpoint_id.slice(0, 8);
  const words = (e) => e.refused || e.status === 503 ? e.message : "The answer was lost. Reopen Checkpoints to see what was done.";
  async function send(path, body) {
    S.checkpointPending = page;
    try { return await post("/api/checkpoints/" + path, { run_id: run(), ...body }, 120000); }
    finally { S.checkpointPending = null; }
  }
  // A small group under what it is about. Escape and Cancel close it, and the focus goes back.
  function group(where, from, title, parts, buttons) {
    if (!free() || page.querySelector(".checkpoint-ask")) return null;
    const said = el("div", { role: "status", class: "problem" });
    const cancel = el("button", { type: "button", text: "Cancel", onclick: () => close() });
    const box = el("form", { class: "checkpoint-ask", "aria-label": title,
      onsubmit: (e) => e.preventDefault(), onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } } },
    ...parts, said, el("div", { class: "row" }, cancel, ...buttons));
    function close() { if (S.checkpointPending) return; box.remove(); from.focus(); }
    where.append(box);
    return { box, said, cancel, close, hold: (on) => { for (const b of box.querySelectorAll("button")) b.disabled = on; } };
  }
  async function remove(row, about, quiet) {
    const result = await send("delete", { checkpoint_id: row.checkpoint_id, name: row.name, bytes: about?.bytes ?? null, confirm: true });
    if (result?.deleted !== row.checkpoint_id) throw new Error();
    gone(row.checkpoint_id, quiet);
    return result.unfinished ? "Some of its files are still there. Reopen Checkpoints to finish." : "";
  }
  function askDelete(row, about, entry, from) {
    const yes = el("button", { type: "button", class: "danger", text: "Delete", onclick: async () => {
      if (!free()) return;
      ask.hold(true);
      ask.said.textContent = "Deleting…";
      try { const more = await remove(row, about); say(`Deleted “${row.name}”, ${checkpointSize(about)}. ${more}`, !!more); }
      catch (e) { ask.hold(false); ask.said.textContent = words(e); ask.cancel.focus(); }
    } });
    const ask = group(entry, from, `Delete ${row.name}`, [
      el("strong", { text: `Delete “${row.name}” · ${shortId(row)}?` }),
      el("div", { text: `Made ${when(row.made_ts)}, ${checkpointSize(about)}. It is deleted for good. The run and other checkpoints stay as they are.` }),
      row.world === "vm" && el("div", { text: "The VM disk snapshot linked to it is not deleted and goes on taking space." })], [yes]);
    ask?.cancel.focus();
  }
  function askName(row, entry, from, changed) {
    const input = el("input", { type: "text", autocomplete: "off", required: true });
    input.value = row.name;
    const save = el("button", { type: "submit", class: "primary", text: "Save name" });
    const ask = group(entry, from, `Rename ${row.name}`, [el("label", {}, "New name", input)], [save]);
    if (!ask) return;
    ask.box.addEventListener("input", () => ask.box.typed?.());
    ask.box.addEventListener("submit", async (e) => {
      e.preventDefault();
      const name = input.value;
      if (!free()) return;
      if (!validCheckpointName(name)) { aboutTyped(ask.box, ask.said, CHECKPOINT_NAME); input.focus(); return; }
      ask.hold(true);
      try {
        const result = await send("rename", { checkpoint_id: row.checkpoint_id, name: row.name, new_name: name });
        if (result?.checkpoint_id !== row.checkpoint_id || result.name !== name) throw new Error();
        changed({ ...row, name });
        say(`Renamed to “${name}”.`);
      } catch (e) { ask.hold(false); ask.said.textContent = words(e); input.focus(); }
    });
    input.focus();
    input.select?.();
  }
  function buttons(row, about, entry, changed) {   // (`entry`: made around these buttons, so asked for later)
    const rename = el("button", { type: "button", class: "small-button checkpoint-rename", text: "Rename", "aria-label": `Rename ${row.name}`, onclick: () => askName(row, entry(), rename, changed) });
    const del = canDelete && el("button", { type: "button", class: "small-button checkpoint-delete", text: "Delete", "aria-label": `Delete ${row.name}`, onclick: () => askDelete(row, about, entry(), del) });
    return el("div", { class: "row" }, rename, del);
  }
  // Deletions cut off: they are in no list any more, and only their files are left.
  function unfinished(ids) {
    return el("div", { class: "problem" }, `${counted(ids.length, "deletion was", "deletions were")} cut off. The files left still take space.`,
      canDelete && el("div", { class: "row" }, el("button", { type: "button", text: "Finish deleting", onclick: async (e) => {
        if (!free()) return;
        const box = e.currentTarget.parentNode.parentNode;
        try {
          for (const id of ids) if (await remove({ checkpoint_id: id, name: "" })) throw Object.assign(new Error("Some files could not be deleted. They may be in use."), { refused: true });
          box.remove();
          say("The deletion is finished.");
        } catch (error) { say(words(error), true); }
      } })));
  }
  function schedule(first) {
    let now = first;
    const choice = (words, options, value) => {
      const select = el("select", {}, ...options.map(([n, text]) => el("option", { value: n, text })));
      select.value = String(value);
      return [select, el("label", {}, words, select)];
    };
    const [every, everyLabel] = choice("Save by itself", [[0, "Off"], [1, "Once a day"], [3, "Every 3 days"], [7, "Once a week"], [14, "Every 2 weeks"], [30, "Every 30 days"]], now.every_days);
    const [keep, keepLabel] = choice("Automatic checkpoints to keep", [[0, "All"], ...[3, 5, 10, 20].map((n) => [n, `The newest ${n}`])], now.keep);
    const save = el("button", { type: "submit", text: "Save schedule" }), over = el("div"), last = el("div", { class: "small" });
    const said = el("div", { role: "status" });
    function show() {
      last.className = now.last && !now.last.saved ? "small problem" : "small";
      last.textContent = !now.last ? "" : `${now.last.saved ? "Last saved by itself" : "The last save by itself failed"}, ${when(now.last.ts)}.`;
      const rows = now.over, size = rows.reduce((sum, r) => sum + (r.bytes || 0), 0);
      const from = el("button", { type: "button", text: "Delete these…", hidden: !canDelete, onclick: () => {
        const yes = el("button", { type: "button", class: "danger", text: `Delete ${counted(rows.length, "checkpoint")}`, onclick: async () => {
          if (!free()) return;
          ask.hold(true);
          let done = 0;
          try {
            for (const r of [...rows]) { ask.said.textContent = `Deleting ${done + 1} of ${rows.length}…`; if (await remove(r, r, true)) throw Object.assign(new Error("Some files of it are still there."), { refused: true }); done++; }
            say(`Deleted ${counted(done, "automatic checkpoint")}, ${diskSize(size)}.`);
          } catch (e) { say(`Deleted ${done}. Then it stopped: ${words(e)}`, true); }
          ask.box.remove();
          show();
          save.focus();
        } });
        const ask = group(over, from, "Delete automatic checkpoints", [el("strong", { text: "Delete exactly these for good?" }),
          el("ul", {}, ...rows.map((r) => el("li", { text: `${r.name} · ${shortId(r)}, ${checkpointSize(r)}` })))], [yes]);
        ask?.cancel.focus();
      } });
      over.replaceChildren(...(rows.length ? [el("div", { text: `${counted(rows.length, "automatic checkpoint")} more than you keep, ${diskSize(size)}. Nothing is deleted until you confirm it.` }), from] : []));
    }
    const form = el("form", { id: "checkpoint-schedule", onsubmit: async (e) => {
      e.preventDefault();
      if (!free()) return;
      save.disabled = true;
      sayAt(said, "Saving…");
      try {
        const wanted = { every_days: Number(every.value), keep: Number(keep.value) };
        const result = await send("schedule", { ...wanted, revision: now.revision });
        if (result?.every_days !== wanted.every_days || result.keep !== wanted.keep || !Array.isArray(result.over)) throw new Error();
        now = result;
        show();
        sayAt(said, now.every_days ? "Schedule saved." : "Schedule saved. No checkpoint is saved by itself.");
      } catch (error) { sayAt(said, words(error), true); }
      finally { save.disabled = false; save.focus(); }
    } }, el("strong", { text: "Schedule" }),
    el("div", { class: "muted", text: "A checkpoint needs a stopped run. Nothing is ever stopped for it. When one is due, it is saved after you have stopped the run yourself and left it for ten minutes, while this viewer runs on the PC. A start can be refused while it saves." }),
    everyLabel, keepLabel, el("div", { class: "row" }, save), said, last, over);
    show();
    return { form, drop: (id) => { now = { ...now, over: now.over.filter((r) => r.checkpoint_id !== id) }; if (!page.querySelector(".checkpoint-ask")) show(); } };
  }
  return { buttons, unfinished, schedule, canDelete };
}

const CHECKPOINT_NAME = "Enter a name with 1 to 80 printable characters.";
const validCheckpointName = (name) => !!name.trim() && [...name].length <= 80 && !/[\p{C}\p{Z}]/u.test(name.replaceAll(" ", ""));

function checkpointEntry(row, branch, source, about, care) {
  if (!/^[0-9a-f]{32}$/.test(row?.checkpoint_id) || typeof row.name !== "string" || !row.name.trim() || !Number.isFinite(row.made_ts) || row.made_ts <= 0 ||
      !Number.isSafeInteger(row.highest_item) || row.highest_item < 0 || row.world !== S.info.world ||
      !["candidate", "omitted"].includes(row.inference_state)) throw new Error();
  const name = el("strong", { text: row.name });
  const button = row.world === "none" && branch && el("button", { type: "button", class: "checkpoint-branch", text: "Branch",
    "aria-label": `Branch from ${row.name}`, onclick: () => branch(row, entry, button) });
  const restore = button && source && el("button", { type: "button", class: "checkpoint-restore", text: "Restore and switch",
    "aria-label": `Restore and switch from ${row.name}`, onclick: () => branch(row, entry, restore, source) });
  const off = row.world === "vm" && S.info.app?.unavailable;
  const entry = el("li", {}, button ? el("div", { class: "draft-heading" }, name,
    el("div", { class: "choice-actions" }, button, restore)) : name,
    off && (off.branch || off.restore) && el("div", { class: "choice-actions" },
      off.branch && greyed("branching", "Branch", off.branch), off.restore && greyed("restoring", "Restore and switch", off.restore)),
    el("span", { class: "muted", text: when(row.made_ts) + (row.highest_item ? ` · Through item ${num(row.highest_item)}` : " · No items") }),
    row.world === "vm" && el("span", { text: "VM disk snapshot linked at capture." }),
    el("span", { text: row.inference_state === "candidate"
      ? "Inference state saved. Engine compatibility unverified." : "Inference state omitted." }),
    checkpointContents(about),
    care && about && care.buttons(row, about, () => entry, (now) => {
      const changed = checkpointEntry(now, branch, source, { ...about, automatic: false }, care);
      entry.replaceWith(changed);
      changed.querySelector(".checkpoint-rename").focus();
    }));
  entry.checkpoint = row.checkpoint_id;
  return entry;
}

async function createBranch(run_id, checkpoint_id) {   // (`again`: the source stands as it was, so the page can go on)
  try {
    const result = await post("/api/checkpoints/branch", { run_id, checkpoint_id, confirm: true }, 120000);
    if (result?.error || typeof result?.branch_id !== "string" || !/^[0-9a-f]{32}$/.test(result.branch_id)) throw new Error();
    if (result.registered === false) return { id: result.branch_id, problem: true,
      text: "Branch created. Registration in the Run Library is unconfirmed. Do not repeat the request." };
    if ("warning" in result) return { id: result.branch_id, problem: true,
      text: "Branch created, but finalization failed. Do not repeat the request." };
    return { id: result.branch_id, again: true, text: "Branch created. Nothing started." + (result.registered === true ? " Listed in the Run Library." : "") };
  } catch (error) {
    const text = {
      409: "The source changed, is active, or is busy. Reopen Checkpoints to check the source.",
      422: S.info.app ? error.message : "This checkpoint is incompatible with a detached branch.",
    }[error.status];
    return { problem: true, again: error.refused && error.status !== 409, text: text || (error.refused ? "The branch request was refused."
      : "Branch creation unconfirmed. A copy may exist. Do not repeat the request.") };
  }
}

async function restoreCheckpoint(run_id, checkpoint_id, { current_id, version, source_revision }) {
  setSwitching(true);
  let id, text, again = false, uncertain = true;
  try {
    const { status, body, why } = await post("/api/checkpoints/restore",
      { run_id, checkpoint_id, current_id, version, source_revision, confirm: true }, 120000);
    if (status === 200) return enterRun(body);
    if ((status === 201 || status === 503) && typeof body?.branch_id === "string" && /^[0-9a-f]{32}$/.test(body.branch_id)) {
      id = body.branch_id;
      if (status === 201 && typeof body.registered === "boolean" && typeof body.warning === "string") {
        uncertain = false;
        text = body.registered ? "Copy saved in the Run Library. The viewer did not switch."
          : "Copy saved. Registration is unconfirmed. The viewer did not switch.";
      }
    } else if ([400, 403, 409, 422].includes(status)) {
      uncertain = false;
      again = status !== 409;
      text = status === 422 ? (S.info.app && body?.error || "This checkpoint is incompatible with restore.") : status === 409
        ? why || "The source changed or is busy. Reopen Checkpoints to check it." : "The restore request was refused.";
    }
  } catch { /* A lost response or invalid ticket leaves the selected run unknown. */ }
  setSwitching(false, uncertain);
  if (uncertain) text = (id ? "Copy saved. " : "") + switchBlocker();
  if (id || uncertain) text += " Do not repeat the request.";
  return { text, id, again, problem: true };
}

function checkpointPage() {
  if (!checkpointsEnabled()) return [];
  if (S.checkpointPending) return [S.checkpointPending];
  const vm = S.info.world === "vm";
  const status = el("div", { id: "checkpoint-status", role: "status", text: "Checking availability…" });
  const list = el("ul", { id: "checkpoint-list", role: "list", "aria-label": "Recent checkpoints" });
  const empty = el("div", { class: "muted", hidden: true, text: "No checkpoints yet." });
  const name = el("input", { id: "checkpoint-name", type: "text", required: true, autocomplete: "off" });
  const save = el("button", { id: "checkpoint-save", type: "submit", class: "primary", text: "Save checkpoint" });
  const form = el("form", { id: "checkpoint-form", hidden: true, onsubmit: submit, oninput: () => form.typed?.() },
    el("label", {}, "Checkpoint name", name), save);
  const page = el("section", { class: "draft-page" },
    el("button", { id: "checkpoint-back", type: "button", class: "quiet", text: "Back to Settings", onclick: () => openDrawer("settings") }),
    el("div", { class: "muted", text: (vm
      ? "The run must be stopped and the VM off. The checkpoint links to a separate VM disk snapshot. Keep both together."
      : "Only stopped runs can be saved. No VM disk is included.") + " Restoring a checkpoint cannot undo external actions." }),
    status, form, el("strong", { text: "Recent checkpoints" }));
  const said = el("div", { id: "checkpoint-said", role: "status" });
  page.append(said, empty, list);
  let run, branches = false, source, care, schedule;
  function gone(id, quiet) {
    const entry = [...list.children].find((n) => n.checkpoint === id);
    if (entry) {
      const next = entry.nextElementSibling || entry.previousElementSibling;
      entry.remove();
      empty.hidden = !!list.firstElementChild;
      if (!quiet) (next?.querySelector(".checkpoint-delete") || $("panel")).focus();
    }
    schedule?.drop(id);
  }
  const visible = () => !document.hidden && !$("drawer").hidden && $("panel").contains(page);
  const current = () => checkpointsEnabled() && checkpointStopped() && !S.checkpointPending && !S.switching && !S.choiceUncertain && visible();
  function showWarning(id) {
    status.append(el("div", { role: "alert", class: "problem" },
      "Checkpoint saved, but finalization failed. Do not repeat this save.",
      el("div", { class: "small" }, "Checkpoint ID ", el("code", { id: "checkpoint-id", text: id }))));
  }
  function lock(locked) {
    name.disabled = save.disabled = locked;
    for (const button of list.querySelectorAll(".checkpoint-branch")) button.disabled = locked;
    for (const button of list.querySelectorAll(".checkpoint-restore")) button.disabled = locked;
  }
  function branchResult(result, action) {
    return el("div", { id: action + "-status", role: result.problem ? "alert" : "status", class: result.problem ? "problem" : "" },
      result.text + (result.again || S.choiceUncertain || /Reopen/.test(result.text) ? "" : " Reopen Checkpoints to go on."), result.id && el("div", { class: "small" }, action === "restore" ? "Copy ID " : "Branch ID ",
        el("code", { id: action + "-id", text: result.id })));
  }
  function askBranch(row, entry, button, restore) {
    if (!branches || !current() || button.disabled || button.hidden || (restore && restore !== source)) return;
    lock(true);
    const action = restore ? "restore" : "branch", opened = performance.now();
    const cancel = el("button", { id: action + "-cancel", type: "button", text: "Cancel", onclick: close });
    const confirm = el("button", { id: action + "-confirm", type: "button", class: "primary",
      text: restore ? "Restore and switch" : "Create branch", onclick: create });
    const warning = el("div", { role: "status", class: "problem" }), engineNow = S.info.app ? " It goes on with the engine that is set up now, and reads its context again." : "";
    const panel = el("div", { id: action + "-panel", role: "group", "aria-labelledby": action + "-title",
      onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } } },
      el("strong", { id: action + "-title", text: restore ? `Restore “${row.name}” · ${row.checkpoint_id.slice(0, 8)} and switch?` : `Create a detached branch from “${row.name}”?` }),
      el("div", { text: restore
        ? `“${restore.name}” (${restore.current_id.slice(0, 8)}) will be archived unchanged after a recovery check. A separate copy opens stopped with the same locked settings, private description and history through this checkpoint. No inference state is restored. External actions are not reversed.${engineNow}`
        : "The original run stays unchanged. The copy keeps the locked settings. Nothing starts and no inference state is restored." + engineNow }),
      warning, el("div", { class: "row" }, cancel, confirm));
    entry.append(panel);
    cancel.focus();
    function close() {
      if (S.checkpointPending) return;
      panel.remove();
      lock(false);
      button.focus();
    }
    async function create(e) {
      if (!branches || !current() || !entry.contains(confirm) || confirm.hidden) return;
      if (restore) {
        if (restore !== source || !runChoicesEnabled() || (e?.detail && performance.now() - opened < 500)) return;
        const blocker = () => switchBlocker() || (!form.hidden && name.value ? "Finish or clear the checkpoint name before switching." : ""), blocked = blocker();
        if (blocked) return sayBlocked(warning, blocker);
      }
      S.checkpointPending = page;
      page.querySelector("#branch-status, #restore-status")?.remove();
      panel.replaceChildren(el("div", { role: "status", text: restore ? "Restoring and switching…" : "Creating branch…" }));
      const result = restore ? await restoreCheckpoint(run, row.checkpoint_id, restore) : await createBranch(run, row.checkpoint_id);
      if (!result) return; // The new viewer is replacing this page.
      S.checkpointPending = null;
      const focused = [document.body, $("panel")].includes(document.activeElement);
      panel.replaceWith(branchResult(result, action));
      if (result.again) {
        lock(false);
        if (focused && visible()) button.focus({ preventScroll: true });
      }
      if (!visible()) S.branchNotice = { run, result, action, sourceId: restore?.current_id };
    }
  }
  async function load(before) {
    const data = await api("/api/checkpoints" + (before ? "?before=" + encodeURIComponent(before) : ""), 10000);
    if (!/^[0-9a-f]{32}$/.test(data.run_id) || (before && data.run_id !== run)) {
      branches = false;
      form.hidden = true;
      throw new Error();
    }
    const ready = !S.choiceUncertain && data.status === "ready" && checkpointStopped();
    branches = !vm && (!before || branches) && ready && data.branch_enabled === true && data.branch_available === true;
    const s = data.restore_source;
    const valid = branches && runChoicesEnabled() && data.restore_available === true &&
      typeof s?.current_id === "string" && /^[0-9a-f]{32}$/.test(s.current_id) && typeof s.name === "string" && s.name.trim() &&
      Number.isSafeInteger(s.version) && s.version > 0 && Number.isSafeInteger(s.source_revision) && s.source_revision > 0;
    if (!before) source = valid ? s : null;
    else if (!valid || source?.current_id !== s.current_id || source.version !== s.version ||
             source.source_revision !== s.source_revision) source = null;
    if (!before && data.schedule) care = checkpointCare({ run: () => run, page, gone, canDelete: data.delete_available === true,
      free: () => !S.checkpointPending && !S.switching && visible(),
      say: (words, problem) => sayAt(said, words, problem, list) });
    list.append(...data.checkpoints.map((row) => checkpointEntry(row, branches && askBranch, source, data.details?.[row.checkpoint_id], care)));
    if (before) lock(save.disabled);
    if (!before) {
      run = data.run_id;
      // Publishing a restore copy rotates the checkpoint view's run ID.
      const notice = S.branchNotice;
      if (!vm && data.branch_enabled === true && (notice?.run === run ||
          (notice?.sourceId && runChoicesEnabled() && notice.sourceId === s?.current_id))) {
        page.insertBefore(branchResult(S.branchNotice.result, S.branchNotice.action), list);
        if (visible()) S.branchNotice = null;
      }
      empty.hidden = !!list.firstElementChild;
      const active = data.status === "active" || S.status?.running;
      form.hidden = !ready || data.save_available !== true;
      status.textContent = S.choiceUncertain ? switchBlocker() : !form.hidden ? S.info.name : active ? "The run is active. Reopen Checkpoints after it stops."
        : data.status === "busy" ? "A checkpoint is being saved." : vm && !checkpointStopped()
        ? "Stop and VM shutdown are not both confirmed." : S.status?.awaiting_archive ? "A checkpoint can be saved once this run has been started and then stopped."
        : "Saving is unavailable for this run.";
      if (S.checkpointWarning?.run === run) {
        showWarning(S.checkpointWarning.id);
        if (visible()) S.checkpointWarning = null;
      }
      if (data.next_before) page.append(historyButton("Earlier checkpoints", data.next_before, load, "Could not load checkpoints"));
      if (care) {
        if (data.unfinished?.length) page.insertBefore(care.unfinished(data.unfinished), said);
        if (!care.canDelete) page.append(el("div", { class: "muted", text: "Checkpoints cannot be deleted here: this window cannot tell whether another run needs one." }));
        schedule = care.schedule(data.schedule);
        page.append(schedule.form);
      }
    }
    return data.next_before;
  }
  async function submit(e) {
    e.preventDefault();
    if (form.hidden || save.disabled || !current()) return;
    const label = name.value;
    if (!validCheckpointName(label)) {
      aboutTyped(form, status, CHECKPOINT_NAME, { after: S.info.name });
      name.focus();
      return;
    }
    S.checkpointPending = page;
    holdFocus(form);                                                  // (the name is not needed again, whatever the answer)
    lock(true);
    status.textContent = "Saving checkpoint…";
    try {
      const saved = await post("/api/checkpoints", { run_id: run, name: label }, 120000);
      if (saved?.error || saved?.name !== label) throw new Error();
      const about = care && (await api("/api/checkpoints", 10000).catch(() => null))?.details?.[saved.checkpoint_id];
      list.prepend(checkpointEntry(saved, branches && askBranch, source, about, care));
      form.hidden = empty.hidden = true;
      if ("warning" in saved) {
        status.textContent = "";
        showWarning(saved.checkpoint_id);
        if (!visible()) S.checkpointWarning = { run, id: saved.checkpoint_id };
        return;
      }
      lock(false);
      status.textContent = "Checkpoint saved. To save another, open Checkpoints again.";
    } catch (error) {
      status.className = "problem";
      status.textContent = error.status === 409 ? "The run changed, is active, or another save is in progress. Reopen Checkpoints to check the run."
        : error.refused ? "The checkpoint request was refused." : "Save unconfirmed. Check recent checkpoints before saving again.";
    } finally { S.checkpointPending = null; }
  }
  load().catch(() => {
    form.hidden = true;
    status.className = "problem";
    status.textContent = "Checkpoint information is unavailable.";
  });
  return [page];
}

// Keep unfinished edits in this tab across drawer changes.
function warnDraft(e) {
  e.preventDefault();
  e.returnValue = true;
}

function editIndicator(type) {
  return S[type + "Editor"] || (type === "draft" && S.metadataEditor) ? "Unsaved changes" : "";
}

const hasEdits = () => S.draftEditor || S.promptEditor || S.metadataEditor || S.modelEditor || S.markEditor || S.plannedEditor || S.machineEditor;

function rememberEdit(form, type = "draft") {
  if (S[type + "Editor"] === form) return;
  S[type + "Editor"] = form;
  if (form) watched.add(form);
  if (hasEdits()) addEventListener("beforeunload", warnDraft);
  else removeEventListener("beforeunload", warnDraft);
  const section = type === "metadata" ? "draft" : type, indicator = $(section + "-indicator");
  if (indicator) indicator.textContent = editIndicator(section);
}

function managementPage(node) {
  const panel = $("panel");
  const focus = document.activeElement === document.body || panel.contains(document.activeElement);
  const own = node.querySelector("h3");
  if (own?.textContent === $("drawer-title").textContent) own.hidden = true;      // (it stands over the page already)
  panel.replaceChildren(node);
  panel.scrollTop = 0;
  if (focus) panel.focus();
}

async function showPrompts(notice = "", inspect = false, choice) {
  if (S.promptEditor && !inspect && !choice) return managementPage(S.promptEditor);
  const list = el("div", { id: "prompt-list" }), status = el("div", { id: "prompt-status", role: "status", text: notice || "Loading prompts…" });
  const retry = el("button", { type: "button", hidden: true, text: "Reload list", onclick: () => showPrompts(notice, inspect, choice) });
  const page = el("section", { class: "draft-page" },
    el("div", { class: "draft-heading" },
      el("button", { id: "prompt-back", type: "button", class: "quiet", text: choice ? "Back to draft" : inspect ? "Back to editing" : "Back to Settings",
        onclick: () => choice ? managementPage(choice.form) : inspect ? showPrompts() : openDrawer("settings") }),
      !choice && !inspect && el("button", { id: "prompt-new", type: "button", class: "primary", text: "New prompt", onclick: () => editPrompt() })),
    el("h3", { text: choice ? "Choose an opening" : "Prompt Library" }),
    el("div", { class: "muted", text: choice ? "Select a saved prompt to review the full text."
      : "Opening text for future runs. Changes here leave existing runs unchanged." }),
    status, retry, list);
  managementPage(page);
  let selected;
  async function open(row) {
    selected = row;
    status.textContent = "Loading prompt…";
    try {
      const item = await api("/api/prompts?prompt_id=" + encodeURIComponent(row.prompt_id), 10000);
      if (selected !== row || !$("panel").contains(page) || $("drawer").hidden) return;
      if (!savedPrompt(item) || item.prompt_id !== row.prompt_id) throw new Error();
      if (choice) {
        if (item.version !== row.version || !validDigest(item.sha256)) throw new Error();
        return choice.review(item);
      }
      if (!inspect) return editPrompt(item);
      status.replaceChildren(el("strong", { text: item.name }), el("pre", { class: "block", text: item.text }));
    } catch {
      if (selected !== row) return;
      sayAt(status, "Could not open this prompt.", true);
      retry.hidden = false;
    }
  }
  async function load(before) {
    const path = "/api/prompts" + (before ? "?before=" + encodeURIComponent(before) : "");
    const data = await api(path, 10000);
    for (const row of data.prompts) {
      list.append(el("button", { type: "button", onclick: () => open(row) },
        el("span", { class: "draft-summary" }, el("strong", { text: row.name }),
          el("span", { class: "small muted", text: `Version ${row.version}` })), icon("down")));
    }
    return data.next_before;
  }
  try {
    const before = await load();
    status.textContent = notice || (list.firstElementChild ? "" : "No saved prompts yet.");
    if (before) page.append(historyButton("Earlier prompts", before, load, "Could not load prompts"));
  } catch {
    status.textContent = (notice ? notice + " " : "") + "Could not load prompts.";
    retry.hidden = false;
  }
}

const PROMPT_BYTES = 64 * 1024;
function validPrompt(text) {
  return text.length <= PROMPT_BYTES && !/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]/u.test(text) &&
    new TextEncoder().encode(text).length <= PROMPT_BYTES;
}

function savedPrompt(item) {
  return typeof item?.prompt_id === "string" && item.prompt_id && Number.isSafeInteger(item.version) && item.version > 0 &&
    typeof item.name === "string" && typeof item.text === "string" && validPrompt(item.text);
}

const validDigest = (value) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);

// A name that another one in the list has comes back with a number (free_name on the PC), and that is said.
const namedAs = (saved, asked) => saved === asked || (typeof saved === "string" && / \(\d+\)$/.test(saved));
const savedAs = (what, saved, asked) => saved === asked ? what + " saved." : `Saved as “${saved}”. Another one is named “${asked}”.`;

function editPrompt(item) {
  const name = el("input", { id: "prompt-name", type: "text", required: true, value: item?.name || "" });
  const text = el("textarea", { id: "prompt-text", rows: 10, spellcheck: "false" });
  const status = el("div", { id: "prompt-status", role: "status", class: "problem" });
  const file = el("input", { id: "prompt-file", type: "file", accept: ".txt", hidden: true, onchange: readFile });
  const save = el("button", { id: "prompt-save", type: "submit", class: "primary", text: "Save prompt" });
  const action = (id, label, onclick) => el("button", { id: "prompt-" + id, type: "button", text: label, onclick });
  const duplicate = action("duplicate", "Save as new", () => write("copy"));
  const hide = action("hide", "Hide", () => write("hide"));
  const check = action("check", "Check saved prompts", () => showPrompts("", true));
  const form = el("form", { class: "draft-page", id: "prompt-form", autocomplete: "off", oninput: () => { form.typed?.(); sync(); },
    onsubmit: (e) => { e.preventDefault(); return write("save"); } },
    el("h3", { text: item ? `Edit prompt · Version ${item.version}` : "New prompt" }),
    el("label", {}, "Prompt name", name),
    el("label", {}, "Opening text", text, el("span", { class: "muted", text: "Plain text · UTF-8 · Up to 64 KiB · May be empty." }, enterHint())),
    file, el("div", { class: "row" }, action("import", "Import .txt", () => file.click()),
      action("export", "Export .txt", download), action("copy", "Copy", (e) => copyFrom(text, e.currentTarget, exact())),
      action("clear", "Clear", async () => { if (text.value && await askFirst("Clear the text in this editor?", "Clear") && !busy && form.isConnected) replace(""); })),
    status, el("div", { class: "row" }, save, item && duplicate, action("cancel", "Cancel", async () => {
      if (busy || (dirty() && (!await askFirst("Discard unsaved changes to this prompt?", "Discard") || busy || !form.isConnected))) return;
      rememberEdit(null, "prompt");
      showPrompts();
    }), item && hide, check));

  // Textareas normalize CR and CRLF to LF. Keep the exact loaded string for unchanged text.
  let raw, shown, busy = false, conflict = false, uncertain = false;
  const exact = () => text.value === shown ? raw : text.value;
  const dirty = () => name.value !== (item?.name || "") || exact() !== (item?.text || "");
  function sync() {
    if (busy) return;
    const changed = dirty();
    save.disabled = !changed || conflict;
    hide.hidden = changed || conflict || uncertain;
    check.hidden = !conflict && !uncertain;
    rememberEdit(changed || !check.hidden ? form : null, "prompt");
  }
  function replace(value) {
    raw = value;
    text.value = raw;
    shown = text.value;
    status.textContent = "";
    sync();
  }
  function lock(on) {
    busy = on;
    for (const field of form.elements) field.disabled = on;
    if (on) rememberEdit(form, "prompt");
    else sync();
  }
  replace(item?.text || "");
  form.idle = item ? sayIdle(form, status)
    : () => { if (!status.textContent) aboutTyped(form, status, "Enter a name for the prompt, then save it.", { kind: "muted" }); };
  managementPage(form);

  async function readFile() {
    const selected = file.files[0];
    file.value = "";
    if (!selected || busy) return;
    lock(true);
    try {
      if (!/\.txt$/i.test(selected.name) || selected.size > PROMPT_BYTES) throw new Error();
      const value = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await selected.arrayBuffer());
      if (!validPrompt(value)) throw new Error();
      if (!form.isConnected || $("drawer").hidden) return;
      // (this question comes by itself, so never beside one about a stop or a start, nor with its focus)
      if (text.value && S.powerKind) aboutTyped(form, status, "Not imported: a question about the run is open. Answer it, then import again.", { kind: "muted" });
      else if (!text.value || (await askFirst("Replace the text in this editor with the file contents?", "Replace") && form.isConnected)) replace(value);
    } catch { aboutTyped(form, status, "Choose a plain UTF-8 .txt file of up to 64 KiB."); }
    finally { lock(false); }
  }
  function download() {
    const value = exact();
    if (!validPrompt(value)) return aboutTyped(form, status, "Use plain UTF-8 text of up to 64 KiB.");
    const href = URL.createObjectURL(new Blob([value], { type: "text/plain;charset=utf-8" }));
    el("a", { href, download: "prompt.txt" }).click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
  async function write(mode) {
    const removing = mode === "hide";
    if (busy || (mode === "save" && save.disabled) || (removing && hide.hidden)) return;
    const data = item && mode !== "copy" ? { prompt_id: item.prompt_id, version: item.version } : {};
    if (removing) {
      if (!await askFirst(`Hide “${item.name}” from the library? All saved versions will remain on disk.`, "Hide") || busy || !form.isConnected) return;
    } else {
      if (!name.value.trim() || [...name.value].length > 120) return aboutTyped(form, status, "Enter a name of up to 120 characters.");
      if (!validPrompt(exact())) return aboutTyped(form, status, "Use plain UTF-8 text of up to 64 KiB.");
      if (uncertain && !data.prompt_id &&
          (!await askFirst("The previous request may have succeeded. Save even if this creates a duplicate?", "Save anyway") || busy || !form.isConnected)) return;
      Object.assign(data, { name: name.value, text: exact() });
    }
    const focusAgain = holdFocus(form);
    let saved;
    lock(true);
    try {
      saved = await post(removing ? "/api/prompts/hide" : "/api/prompts", data, 10000);
      if (removing ? saved?.hidden !== true : !saved?.prompt_id || saved.version !== (data.version || 0) + 1 ||
          (data.prompt_id && saved.prompt_id !== data.prompt_id) || !namedAs(saved.name, data.name) || saved.text !== data.text) throw new Error();
    } catch (e) {
      if (e.status === 409) conflict = true;
      uncertain = !e.refused;
      status.textContent = e.status === 409 ? "This prompt changed or was hidden. Your edits remain here. You can save a new copy."
        : uncertain ? "Result unconfirmed. Check saved prompts before trying again." : "The request was refused. Your text remains here.";
      lock(false);
      focusAgain();
      return;
    }
    rememberEdit(null, "prompt");
    if (form.isConnected && !$("drawer").hidden) showPrompts(removing ? "Prompt hidden. Saved versions retained." : savedAs("Prompt", saved.name, data.name));
  }
}

function libraryButton() {
  return (S.info.run_library === true || runChoicesEnabled()) &&
    el("button", { type: "button", id: "run-library", class: "quiet",
      onclick: () => showRunLibrary($("panel").querySelector("form")) }, "Run Library", icon("down"));
}

function libraryEntry(run) {
  if (run.kind === "current") return currentEntry(run);
  const kind = run.kind === "archived" ? "Archived" : "Unverified";
  const evidence = {
    no_history: "No start recorded",
    database_present: "Database present · History unverified",
    archive_history: "Recorded history found",
    unavailable: "History unavailable",
    changed: "Run files changed · History unverified",
  }[run.evidence] || "History unverified";
  const lost = ["unavailable", "changed"].includes(run.evidence) ? "unavailable" : "not recorded";
  return libraryRow(run.name, kind, el("span", { text: evidence }), run.model || "Model " + lost, run.context_tokens, "Context size " + lost);
}

const libraryRow = (name, kind, history, model, context, none) => el("li", {},
  el("div", { class: "draft-heading" }, el("strong", { class: "any-wrap", text: name }), el("span", { class: "small", text: kind })),
  history, el("span", { class: "muted any-wrap", text: `${model} · ${context ? `${num(context)} context tokens` : none}` }));

// The run this page shows: what is known of it here is what Settings tells. Files that are not those the viewer
// opened are said so, and then nothing here vouches for the model.
function currentEntry(run) {
  const { name, model, context } = S.info, history = el("span", { class: "run-state" });
  if (run.evidence === "changed" || run.evidence === "unavailable") {
    history.textContent = run.evidence === "changed" ? "Run files changed since this viewer opened them · History unverified" : "Run files cannot be read · History unavailable";
    return libraryRow(name, "Current", history, "Model unconfirmed", null, "Context size unconfirmed");
  }
  history.sync = () => {
    const words = S.status?.awaiting_archive ? (run.evidence === "no_history" ? "Never started" : "No history yet") : `${S.status?.running ? "Running" : "Stopped"} · ${S.lastId ? "Recorded history found" : "No history recorded"}`;
    if (history.textContent !== words) history.textContent = words;
  };
  history.sync();
  return libraryRow(name, "Current", history, model || "Model not recorded", context?.window, "Context size not recorded");
}

// Words that follow the state of the run, on the page that is open: heard with every answer of the poll.
function showRunState() {
  for (const node of $("panel").querySelectorAll(".run-state")) node.sync?.();
}

// Why a switch must wait, for as long as it must.
function sayBlocked(node, why) {
  node.className = "problem run-state";
  node.sync = () => { const words = why(); if (node.textContent !== words) node.textContent = words; };
  node.sync();
}

function runChoicesEnabled() {
  // (With a machine only in the installed application: its host switches those runs too.)
  return S.info.run_choices === true && S.info.live === true && (S.info.world === "none" || !!S.info.app) &&
    location.protocol === "http:" && location.hostname === "127.0.0.1";
}

function switchBlocker() {
  if (S.choiceUncertain) return "Switch unconfirmed. Reopen the local viewer to check the current run.";
  if (observationBlocked()) return "Switching is blocked. Check Observation mode in Settings.";
  if (hasEdits()) return "Save or cancel your unsaved edits before switching.";
  if ($("message").value || S.attachment || S.pictures.length || S.sending || S.reading) return "Finish your unsent message before switching.";
  if (S.status?.running !== false || S.status.state === "starting" || S.normal || S.pcBusy || (S.urgent && !S.urgent.finished) ||
      S.checkpointPending || S.trashPending || S.copyPending) {
    return "Switching requires a stopped run with no operation in progress.";
  }
  return "";
}

function setSwitching(active, uncertain = false) {
  S.switching = $("composer").inert = active;
  S.choiceUncertain = uncertain;
  $("approval-panel")?.syncApproval?.();
  showPower(S.status);
}

function enterRun(result) {
  if (typeof result?.start_url !== "string" || Object.keys(result).length !== 1) throw new Error();
  if (S.info?.app) {                                          // (one address for all runs: it leads to the new one)
    if (result.start_url !== `${location.origin}/`) throw new Error();
    return location.replace(result.start_url);
  }
  const match = /^http:\/\/127\.0\.0\.1:([1-9]\d{0,4})\/\?t=([A-Za-z0-9_-]{43})$/.exec(result.start_url);
  if (!match || Number(match[1]) > 65535 || match[1] === (location.port || "80") || match[2] === TOKEN) throw new Error();
  Moved.tell(match[1]);
  location.replace(result.start_url);
}

async function editRunMetadata(run_id, editor) {
  if (!runChoicesEnabled() || S.switching || S.choiceUncertain) return;
  const name = el("input", { id: "metadata-name", type: "text", required: true });
  const description = el("textarea", { id: "metadata-description", rows: 4 });
  const status = el("div", { id: "metadata-status", role: "status" });
  const save = el("button", { id: "metadata-save", type: "submit", class: "primary", text: "Save changes" });
  const copy = S.info.run_copy === true && el("button", { id: "metadata-copy", type: "button", text: "Copy settings", onclick: reviewCopy });
  const reload = el("button", { id: "metadata-reload", type: "button", text: "Reload saved details", onclick: read });
  const cancel = el("button", { id: "metadata-cancel", type: "button", text: "Cancel", onclick: async () => {
    if (busy || (dirty() && (!await askFirst("Discard your unsaved run details?", "Discard") || busy || !form.isConnected))) return;
    rememberEdit(null, "metadata");
    return showRunLibrary(editor);
  } });
  const form = el("form", { id: "metadata-form", class: "draft-page", autocomplete: "off", oninput: () => { form.typed?.(); sync(); }, onsubmit: submit },
    el("h3", { text: "Edit run details" }),
    el("div", { class: "muted", text: `Run ${run_id.slice(0, 8)} · The model does not see these details.` }),
    el("label", {}, "Run name", name), el("label", {}, "Private description (optional)", description),
    status, el("div", { class: "row" }, save, copy, cancel, reload));
  form.idle = sayIdle(form, status);
  let stored, shown, busy = false;
  const dirty = () => stored && (name.value !== stored.name || description.value !== shown);
  function sync() {
    const changed = dirty();
    name.disabled = description.disabled = busy || !stored;
    cancel.disabled = reload.disabled = busy;
    save.disabled = busy || !changed || !reload.hidden;
    if (copy) {
      copy.hidden = busy || !stored || changed || !reload.hidden;
      save.hidden = !copy.hidden;
    }
    if (changed || S.metadataEditor === form) rememberEdit(changed ? form : null, "metadata");
  }
  function progress(words, mode) {
    busy = mode === "working";
    status.className = busy ? "muted" : "problem";
    status.textContent = words;
    reload.hidden = mode !== "reload";
    sync();
  }
  async function read() {
    if (busy || !runChoicesEnabled() ||
        (dirty() && (!await askFirst("Replace your edits with the saved run details?", "Replace") || busy || !form.isConnected))) return;
    progress("Loading…", "working");
    try {
      const data = await api("/api/run-metadata?run_id=" + encodeURIComponent(run_id), 10000);
      if (data.run_id !== run_id || !Number.isSafeInteger(data.revision) || data.revision < 1 ||
          typeof data.name !== "string" || typeof data.description !== "string") throw new Error();
      stored = data;
      name.value = data.name;
      description.value = data.description;
      shown = description.value; // A textarea normalizes line endings.
      progress("");
    } catch { progress("Could not load the saved run details.", "reload"); }
  }
  async function submit(e) {
    e.preventDefault();
    if (save.disabled || !runChoicesEnabled() || S.switching || !$("panel").contains(form) || $("drawer").hidden) return;
    if (!name.value.trim() || [...name.value].length > 120 || [...description.value].length > 4096) {
      return aboutTyped(form, status, "Enter a name of 1 to 120 characters and a description of up to 4,096 characters.");
    }
    const data = { run_id, revision: stored.revision, name: name.value,
      description: description.value === shown ? stored.description : description.value };
    const focusAgain = holdFocus(form);
    progress("Saving…", "working");
    try {
      const saved = await post("/api/run-metadata", data, 10000);
      if (saved?.run_id !== run_id || saved.revision !== data.revision + 1 ||
          saved.name !== data.name || saved.description !== data.description) throw new Error();
    } catch (error) {
      if (error.status === 400) { progress(""); aboutTyped(form, status, "Check the name and description for unsupported characters."); }
      else progress(error.status === 409 ? "The saved details changed or the run is missing. Your edits are still here."
        : error.refused ? "The update was refused. Your edits are still here." : "Save unconfirmed. Your edits are still here.", "reload");
      focusAgain();
      return;
    }
    rememberEdit(null, "metadata");
    if ($("panel").contains(form) && !$("drawer").hidden) return showRunLibrary(editor);
  }
  function reviewCopy() {
    if (!copy || copy.hidden || dirty() || !$("panel").contains(form)) return;
    if (S.draftEditor) return progress("Save or cancel your unfinished draft before copying settings.");
    const modes = draftModes();
    const message = el("div", { id: "copy-status", role: "status" });
    const back = el("button", { id: "copy-cancel", type: "button", text: "Cancel", onclick: leave });
    const create = el("button", { id: "copy-confirm", type: "button", class: "primary", text: "Create draft", onclick: submitCopy });
    const view = el("section", { id: "copy-review", class: "draft-page",
      onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); leave(); } } },
      el("h3", { text: "Copy settings to a new draft?" }),
      el("strong", { class: "any-wrap", text: `${stored.name} · ${run_id.slice(0, 8)}` }),
      el("div", { text: "The draft copies the name, private description, maximum pause" +
        (modes.length ? ", communication" : "") + (S.info.draft_models === true ? ", model choice" : "") +
        (S.info.draft_options === true ? ", advanced model settings" : "") + (S.info.draft_policy === true ? ", tool permissions" : "") +
        " and approved opening. A default opening stays default. A blank opening stays blank." }),
      el("div", { class: "muted", text: "No history is copied. Nothing starts or switches." }),
      message, el("div", { class: "row" }, back, create));
    managementPage(view);
    back.focus();
    function leave() {
      if (back.disabled) return;
      if (create.hidden) return showRunLibrary(S.draftEditor || editor);
      managementPage(form);
      copy.focus();
    }
    async function submitCopy() {
      if (create.disabled || S.copyPending || S.switching || S.choiceUncertain || dirty() || S.draftEditor || S.metadataEditor ||
          !runChoicesEnabled() || S.info.run_copy !== true || !$("panel").contains(view) || $("drawer").hidden || document.hidden) return;
      S.copyPending = view;
      create.disabled = back.disabled = true;
      message.textContent = "Creating draft…";
      let draft;
      try {
        draft = await post("/api/run-copy", { run_id, revision: stored.revision }, 10000);
        if (draft?.error || typeof draft?.draft_id !== "string" || !/^[0-9a-f]{32}$/.test(draft.draft_id) ||
            draft.version !== 1 || !namedAs(draft.name, stored.name) ||
            draft.description !== stored.description || typeof draft.has_opening !== "boolean" ||
            (modes.length && !modes.includes(draft.communication)) ||
            !Number.isInteger(draft.max_sleep_seconds) || draft.max_sleep_seconds % 60 ||
            draft.max_sleep_seconds < 60 || draft.max_sleep_seconds > 3600) throw new Error();
        message.textContent = `Draft created${draft.name === stored.name ? "" : ` as “${draft.name}”`}. It is listed in Run Management.`;
      } catch (error) {
        draft = null;
        message.className = "problem";
        message.textContent = error.status === 409 ? "The run changed or is busy. Reopen its details to check."
          : error.status === 422 ? "The maximum pause, opening or model choice is unsupported or unavailable."
          : error.refused ? "Copying settings is unavailable for this window."
          : "Draft creation unconfirmed. Check saved drafts before trying again.";
      }
      S.copyPending = null;
      create.hidden = true;
      back.disabled = false;
      back.textContent = "Back to library";
      if (!$("panel").contains(view) || $("drawer").hidden) S.libraryNotice = message;
      else if (draft && !S.draftEditor && !S.metadataEditor) editDraft(draft);
    }
  }
  managementPage(form);
  await read();
}

async function runChoices(page, box, editor, trash) {
  const current = el("div", { id: "choice-current", class: "draft-heading" }), list = el("div", { id: "choice-targets" });
  const status = el("div", { id: "choice-status", role: "status", text: "Loading runs…" });
  box.append(current, status, list);
  let source;
  const kinds = { initial: "Original run", prepared: "Prepared run", branch: "Branch" };
  const revision = (row) => Number.isSafeInteger(row.revision) && row.revision > 0;
  const managed = (row) => revision(row) && (row.kind === "prepared" || row.kind === "branch");
  const label = (row) => `${row.name} · ${row.run_id.slice(0, 8)}`;
  const edit = (row) => el("button", { type: "button", class: "choice-edit quiet", text: "Edit",
    "aria-label": "Edit " + label(row), onclick: () => editRunMetadata(row.run_id, editor) });
  const valid = (row) => typeof row?.run_id === "string" && /^[0-9a-f]{32}$/.test(row.run_id) &&
    typeof row.name === "string" && row.name.trim();
  async function load(before) {
    const path = trash ? "/api/run-trash" : "/api/run-choices";
    const data = await api(path + (before ? "?before=" + encodeURIComponent(before) : ""), 10000);
    const selected = data.current;
    const supportsTrash = !S.choiceUncertain && revision(selected || {}) && Object.hasOwn(kinds, selected.kind);
    if (!valid(selected) || !Number.isSafeInteger(selected.version) || selected.version < 1 ||
        (trash && !supportsTrash) ||
        (source && (source.run_id !== selected.run_id || source.version !== selected.version || source.revision !== selected.revision)) ||
        data.targets.some((row) => !valid(row) || row.run_id === selected.run_id || !Object.hasOwn(kinds, row.kind) ||
          typeof row.archived !== "boolean" || (trash && !managed(row)))) {
      throw new Error();
    }
    if (!source) {
      source = selected;
      if (trash) current.textContent = "Runs in Trash keep their history and still use disk space.";
      else {
        current.append(el("div", { class: "draft-summary" },
          el("span", { class: "muted", text: "Current run" }), el("strong", { text: label(source) })), edit(source));
        if (supportsTrash) current.append(el("button", { id: "choice-trash", type: "button", text: "View Trash",
          onclick: () => showRunLibrary(editor, true) }));
      }
    }
    for (const target of data.targets) {
      const button = !trash && el("button", { type: "button", class: "choice-select", text: "Switch",
        "aria-label": "Switch to " + label(target), onclick: () => review(target, button) });
      const move = supportsTrash && managed(target) && el("button", { type: "button", class: trash ? "choice-restore" : "choice-remove quiet",
        text: trash ? "Restore" : "Trash", "aria-label": (trash ? "Restore " : "Move to Trash: ") + label(target),
        onclick: () => reviewMove(target, move) });
      list.append(el("div", { class: "draft-heading" },
        el("div", { class: "draft-summary" }, el("strong", { text: label(target) }),
          el("span", { class: "small muted", text: (target.archived ? "Archived · " : "") + kinds[target.kind] })),
        el("div", { class: "choice-actions" }, !trash && edit(target), button, move)));
    }
    const none = list.firstElementChild || data.next_before ? "" : trash ? "Trash is empty." : "No other runs available.";
    if (trash) status.textContent = none;
    else sayBlocked(status, () => switchBlocker() || none);
    status.className = trash ? "" : "run-state";
    return data.next_before;
  }
  function reviewMove(target, button) {
    if (S.switching || S.choiceUncertain || S.trashPending || !$("panel").contains(page)) return;
    const message = el("div", { id: "trash-status", role: "status" });
    const cancel = el("button", { id: "trash-cancel", type: "button", text: "Cancel", onclick: back });
    const confirm = el("button", { id: "trash-confirm", type: "button", class: trash ? "primary" : "danger",
      text: trash ? "Restore run" : "Move to Trash", onclick: move });
    const view = el("section", { id: "trash-review", class: "draft-page",
      onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); back(); } } },
      el("h3", { text: trash ? "Restore to Run Library?" : "Move to Trash?" }),
      el("strong", { text: label(target) }),
      el("div", { text: trash ? "This returns the run to the library without starting it or rewinding its history."
        : "You can restore this run from Trash. Its files stay on disk and no space is freed." }),
      el("div", { class: "muted", text: `The current run, ${label(source)}, stays unchanged.` }),
      message, el("div", { class: "row" }, cancel, confirm));
    const opened = performance.now();
    managementPage(view);
    cancel.focus();
    function back() {
      if (cancel.disabled) return;
      if (confirm.hidden) return showRunLibrary(S.draftEditor || editor, trash);
      managementPage(page);
      button.focus();
    }
    async function move(e) {
      if (confirm.disabled || S.trashPending || S.switching || S.choiceUncertain || !runChoicesEnabled() ||
          document.hidden || $("drawer").hidden || !$("panel").contains(view) || (e?.detail && performance.now() - opened < 500)) return;
      S.trashPending = view;
      confirm.disabled = cancel.disabled = true;
      message.textContent = trash ? "Restoring…" : "Moving to Trash…";
      let confirmed = false;
      try {
        const result = await post("/api/run-trash", { current_id: source.run_id, version: source.version,
          run_id: target.run_id, revision: target.revision, confirm: true, trashed: !trash }, 10000);
        if (result?.error || result?.run_id !== target.run_id || !revision(result) || result.revision !== target.revision + 1 ||
            result.trashed !== !trash) throw new Error();
        confirmed = true;
        message.textContent = label(target) + (trash ? " restored to the library." : " moved to Trash.");
      } catch (error) {
        message.className = "problem";
        message.textContent = error.status === 409 ? "The run changed or is busy. Check the latest list."
          : error.refused ? "The request was refused." : "Change unconfirmed. Check the library and Trash before trying again.";
      }
      S.trashPending = null;
      const present = $("panel").contains(view) && !$("drawer").hidden;
      if (!present || confirmed) {
        S.libraryNotice = message;
        if (present) return showRunLibrary(S.draftEditor || editor, trash);
      } else {
        confirm.hidden = true;
        cancel.disabled = false;
        cancel.textContent = "Back to list";
        cancel.focus();
      }
    }
  }
  function review(target, button) {
    if (S.switching || !$("panel").contains(page)) return;
    showRunState();
    if (switchBlocker()) return;                                       // (said above the list)
    const message = el("div", { id: "choice-status", role: "status" });
    const cancel = el("button", { id: "choice-cancel", type: "button", text: "Cancel", onclick: back });
    const confirm = el("button", { id: "choice-confirm", type: "button", class: "primary", text: "Archive and switch", onclick: change });
    const title = el("h3", { text: "Archive and switch runs?" });
    const action = el("span", { text: "Archive " });
    const note = el("div", { class: "muted" });
    const discard = managed(source) && revision(target) && target.kind === "prepared" && !target.archived &&
      el("input", { id: "choice-discard", type: "checkbox", autocomplete: "off", onchange: update });
    let discardCurrent = false, selectedAt;
    function update() {
      discardCurrent = discard && discard.checked === true;
      selectedAt = performance.now();
      title.textContent = discardCurrent ? "Discard and switch runs?" : "Archive and switch runs?";
      action.textContent = discardCurrent ? "Discard " : "Archive ";
      confirm.textContent = discardCurrent ? "Discard and switch" : "Archive and switch";
      confirm.className = discardCurrent ? "danger" : "primary";
      note.textContent = (discardCurrent ? "The current run moves to Trash. You can restore it. No disk space is freed." : "The current run is kept.") +
        " If it has started, a recovery checkpoint must be saved and verified first. Nothing starts automatically.";
    }
    update();
    const view = el("section", { id: "choice-review", class: "draft-page",
      onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); back(); } } },
      title, el("div", {}, action, el("strong", { text: label(source) }), " and switch this viewer to ", el("strong", { text: label(target) }), "."),
      discard && el("label", { class: "discard-option" }, discard, "Discard current run to Trash"), note,
      message, el("div", { class: "row" }, cancel, confirm));
    managementPage(view);
    cancel.focus();
    function back() {
      if (S.switching) return;
      managementPage(page);
      showRunState();
      button.focus();
    }
    async function change(e) {
      if (S.switching || S.trashPending || confirm.disabled || !runChoicesEnabled() || document.hidden || $("drawer").hidden || !$("panel").contains(view)) return;
      if (discardCurrent && e?.detail && performance.now() - selectedAt < 500) return;
      if (switchBlocker()) return sayBlocked(message, switchBlocker);
      message.className = "";
      confirm.disabled = cancel.disabled = true;
      setSwitching(true);
      if (discard) discard.disabled = true;
      message.textContent = "Checking recovery and switching runs…";
      try {
        const data = { current_id: source.run_id, version: source.version, target_id: target.run_id, confirm: true };
        if (discardCurrent) Object.assign(data, { discard: true, source_revision: source.revision, target_revision: target.revision });
        const result = await post("/api/run-choices", data, 120000);
        enterRun(result);
      } catch (e) {
        cancel.disabled = false;
        confirm.hidden = true;
        message.className = "problem";
        setSwitching(false, !e.refused);
        message.textContent = S.choiceUncertain ? switchBlocker() : e.status === 409
          ? e.why || "The selection changed or a run is busy. Reopen the Run Library to check." : "The switch request was refused.";
        cancel.textContent = "Back to library";
        cancel.focus();
      }
    }
  }
  try {
    const before = await load();
    if (before) box.append(historyButton("More choices", before, load, "Run choices unavailable"));
  } catch { status.className = ""; status.textContent = "Run choices unavailable."; }
}

async function showRunLibrary(editor, trash = false) {
  if (S.trashPending && runChoicesEnabled()) return managementPage(S.trashPending);
  if (S.copyPending && runChoicesEnabled()) return managementPage(S.copyPending);
  if (S.metadataEditor && runChoicesEnabled()) return managementPage(S.metadataEditor);
  const drafts = S.info.run_drafts === true;
  const choices = runChoicesEnabled() && el("div", { id: "run-choices" });
  const back = el("button", { id: "library-back", type: "button", class: "quiet",
    text: trash ? "Back to library" : editor ? "Back to editing" : drafts ? "Back to drafts" : "Back to Settings",
    onclick: () => trash ? showRunLibrary(editor) : editor ? managementPage(editor) : drafts ? showDrafts() : openDrawer("settings") });
  const list = el("ul", { id: "library-list", role: "list", "aria-label": "Runs" });
  const status = el("div", { id: "library-status", role: "status", text: "Loading runs…" });
  const retry = el("button", { id: "library-retry", type: "button", text: "Retry", hidden: true, onclick: () => showRunLibrary(editor) });
  const page = el("section", { class: "draft-page" }, back,
    el("div", { class: "draft-heading" }, el("h3", {}, trash ? "Trash" : "Run Library",
      !trash && infoButton("Run Library", "Current identifies the selected run. The library does not check whether a run is active or can be restored.")),
      !choices && el("span", { class: "muted", text: "Read only" })), choices);
  managementPage(page);
  if (choices) {
    if (S.libraryNotice) {
      page.insertBefore(S.libraryNotice, choices);
      S.libraryNotice = null;
    }
    if (trash || S.info.run_library !== true) return runChoices(page, choices, editor, trash);
    runChoices(page, choices, editor, false);
    page.append(el("strong", { text: "Run details" }));
  }
  page.append(status, retry, list);
  async function load(offset) {
    const { runs, next_offset: next } = await api(`/api/run-library?offset=${offset}`, 10000);
    if (next !== null && (!Number.isSafeInteger(next) || next <= offset)) throw new Error("Invalid library page");
    list.append(...runs.map(libraryEntry));
    return next;
  }
  try {
    const next = await load(0);
    status.textContent = list.firstElementChild ? "" : "No runs in the library.";
    if (next) page.append(historyButton("More runs", next, load, "Could not load runs"));
  } catch {
    status.className = "problem";
    status.textContent = "Could not load the Run Library.";
    retry.hidden = false;
  }
}

const communicationLabels = { first_message: "After the first message", start: "From the start", none: "Disabled" };
function draftModes() {
  const offered = S.info.draft_communication;
  return Array.isArray(offered) ? Object.keys(communicationLabels).filter((key) => offered.includes(key)) : [];
}

async function showDrafts(notice = "", inspect = false) {
  if (S.draftEditor && !inspect) return managementPage(S.draftEditor);
  const list = el("div", { id: "draft-list" });
  const status = el("div", { id: "draft-status", role: "status", text: notice || "Loading drafts…" });
  const retry = el("button", { type: "button", hidden: true, text: "Retry", onclick: () => showDrafts(notice, inspect) });
  const page = el("section", { class: "draft-page" },
    el("div", { class: "draft-heading" },
      el("button", { id: "draft-back", type: "button", class: "quiet", text: inspect ? "Back to editing" : "Back to Settings",
        onclick: () => inspect ? showDrafts() : openDrawer("settings") }), !inspect && el("div", { class: "draft-heading" }, libraryButton(),
        el("button", { id: "draft-new", type: "button", class: "primary", text: "New draft", onclick: () => editDraft() }))),
    el("h3", { text: inspect ? "Saved drafts" : "Run Management" }),
    el("div", { class: "muted", text: inspect ? "Your edits are still in this tab. Compare them with the saved drafts below."
      : "Drafts are for future runs. Saving one leaves the current run unchanged." }),
    status, retry, list);
  managementPage(page);
  async function load(before) {
    const path = "/api/run-drafts" + (before ? "?before=" + encodeURIComponent(before) : "");
    const result = await api(path, 10000);
    const modes = draftModes();
    for (const draft of result.drafts) {
      const summary = el("span", { class: "draft-summary" }, el("strong", { text: draft.name }),
        draft.description && el("span", { class: "muted", text: draft.description }),
        el("span", { class: "small muted", text: `Maximum pause ${draft.max_sleep_seconds / 60} min · Version ${draft.version}` }),
        modes.includes(draft.communication) && el("span", { class: "small muted", text: "Communication · " + communicationLabels[draft.communication] }));
      list.append(inspect ? summary : el("button", { type: "button", onclick: () => editDraft(draft) }, summary, icon("down")));
    }
    return result.next_before;
  }
  try {
    const before = await load();
    status.textContent = notice || (list.firstElementChild ? "" : "No saved drafts yet.");
    if (before) page.append(historyButton("Earlier drafts", before, load));
  } catch {
    status.textContent = (notice ? notice + " " : "") + "Could not load drafts.";
    status.className = "problem";
    retry.hidden = false;
  }
}

function openingPreview(item, folded = false) {
  if (item === null) return el("span", { text: "Default opening" });
  const title = `${item.name} · Version ${item.version}`;
  const text = item.text === "" ? el("div", { text: "Empty opening · No prompt text" })
    : el("pre", { id: "opening-text", class: "block", tabindex: 0, text: item.text });
  return folded && item.text !== "" ? el("details", {}, el("summary", { text: title }), text)
    : el("div", { class: "opening-preview" }, el("strong", { text: title }), text);
}

// A draft owns a copy of its opening. Never read the current library version in its place.
function setupOpening(draft, form, slot, allowed, loaded) {
  const { draft_id, version } = draft;
  const summary = el("div", { id: "opening-summary", role: "status" });
  const retry = el("button", { id: "opening-retry", type: "button", text: "Retry", onclick: read });
  const choose = el("button", { id: "opening-choose", type: "button", text: "Choose prompt",
    onclick: () => { if (!choose.hidden && allowed()) return showPrompts("", false, { form, review }); } });
  const reset = el("button", { id: "opening-default", type: "button", text: "Use default", onclick: () => review(null) });
  slot.append(el("strong", { text: "Opening" }), summary, el("div", { class: "opening-actions" }, choose, reset, retry));
  let current;
  function sync() {
    choose.hidden = current === undefined || !allowed();
    reset.hidden = choose.hidden || current === null;
  }
  async function read() {
    retry.hidden = true;
    summary.textContent = "Checking saved opening…";
    try {
      const { opening } = await api(`/api/draft-opening?draft_id=${encodeURIComponent(draft_id)}&version=${version}`, 10000);
      if (draft.has_opening !== (opening !== null) ||
          (opening !== null && (!savedPrompt(opening) || !validDigest(opening.sha256)))) throw new Error();
      current = opening;
      summary.replaceChildren(openingPreview(opening, true));
      loaded(opening);
      sync();
    } catch {
      summary.textContent = "Could not verify this draft’s opening. Reopen the draft if its version changed.";
      retry.hidden = false;
    }
  }
  function review(item) {
    if (current === undefined || current === item || !allowed()) return;
    const status = el("div", { id: "opening-status", role: "status", class: "problem" });
    const cancel = el("button", { type: "button", id: "opening-cancel", text: "Cancel", onclick: () => managementPage(form) });
    const apply = el("button", { type: "button", id: "opening-apply", class: "primary", text: item ? "Use this version" : "Restore default",
      onclick: save });
    const page = el("section", { id: "opening-review", class: "draft-page", onkeydown: onEscape(() => page.querySelector(".row").firstElementChild.click()) },
      el("h3", { text: `Opening for “${draft.name}”` }), openingPreview(item),
      el("div", { class: "muted", text: item ? "This saves a copy in the draft. Later library edits won’t change it."
        : "This removes the selected prompt from the draft. The library stays unchanged." }),
      status, el("div", { class: "row" }, cancel, apply));
    managementPage(page);
    async function save() {
      if (apply.disabled || !allowed() || !$("panel").contains(page) || $("drawer").hidden) return;
      apply.disabled = cancel.disabled = true;
      // The digest belongs to the exact UTF-8 text returned with the reviewed revision.
      const opening = item && { prompt_id: item.prompt_id, version: item.version, sha256: item.sha256 };
      try {
        const saved = await post("/api/draft-opening", { draft_id, version, opening }, 10000);
        if (saved?.draft_id !== draft_id || saved.version !== version + 1 || saved.has_opening !== !!item ||
            saved.name !== draft.name || saved.description !== draft.description || saved.max_sleep_seconds !== draft.max_sleep_seconds ||
            saved.communication !== draft.communication || !sameModel(saved, draft) || !sameOptions(saved.options, draft.options) ||
            !sameOptions(saved.tool_policy, draft.tool_policy)) throw new Error();
        if ($("panel").contains(page) && !$("drawer").hidden) editDraft(saved);
      } catch (e) {
        status.textContent = e.status === 409 ? "The draft or prompt changed. Review the saved versions again."
          : e.refused ? "The opening change was refused." : "Save unconfirmed. Reopen the draft to check its opening.";
        apply.hidden = true;
        cancel.replaceWith(el("button", { type: "button", text: "Back to drafts", onclick: () => showDrafts() }));
      }
    }
  }
  sync();
  read();
  return sync;
}

const sameModel = (a, b) => a.model_id === b.model_id && a.model_revision === b.model_revision;

const budgetLabels = {
  context_tokens: "Context window", turnover_tokens: "Start handover at", handover_reserve_tokens: "Handover reserve",
  notes_max_tokens: "Notes", history_entry_tokens: "Previous handover", history_thinking_tokens: "Recent thinking",
  history_mail_tokens: "Messages", history_actions_tokens: "Action history", history_reads_tokens: "Read history",
  compact_repeats: "Group repeated entries",
};
const optionLabels = { temperature: "Temperature", top_p: "Top P", top_k: "Top K",
  thinking_level: "Thinking level", keep_thinking: "Send previous thinking", ...budgetLabels };
const optionText = (value) => typeof value === "boolean" ? (value ? "Yes" : "No") : String(value);
const sameOptions = (a = {}, b = {}) => a && b && typeof a === "object" && typeof b === "object" &&
  !Array.isArray(a) && !Array.isArray(b) && Object.keys(a).length === Object.keys(b).length &&
  Object.keys(a).every((key) => a[key] === b[key]);

function optionSummary(options) {
  return Object.keys(optionLabels).filter((key) => Object.hasOwn(options, key))
    .map((key) => optionLabels[key] + " · " + optionText(options[key])).join("  /  ");
}

function validOption(key, spec, value) {
  if (!spec || !Object.hasOwn(optionLabels, key)) return false;
  if (key === "keep_thinking" || key === "compact_repeats") return spec.type === "boolean" && typeof value === "boolean";
  if (key === "thinking_level") return spec.type === "string" && Array.isArray(spec.enum) &&
    spec.enum.every((v) => ["off", "low", "high", "xhigh"].includes(v)) && spec.enum.includes(value);
  return (key === "top_k" || Object.hasOwn(budgetLabels, key) ? spec.type === "integer" && Number.isSafeInteger(value) : spec.type === "number" && Number.isFinite(value))
    && value <= spec.maximum && (key === "top_p" ? value > spec.exclusiveMinimum : value >= spec.minimum);
}

function checkedBudget({ schema, options, preview }, expected) {
  if (!schema || Array.isArray(schema) || typeof schema !== "object" ||
      !Object.entries(schema).every(([key, spec]) => validOption(key, spec, spec?.default)) ||
      !sameOptions(options, expected) ||
      !Object.entries(options).every(([key, value]) => validOption(key, schema[key], value))) throw new Error();
  const keys = Object.keys(budgetLabels);
  if (!keys.some((key) => schema[key]) && !Object.keys(preview || {}).length) return null;
  if (S.info.draft_options_preview !== true || typeof preview?.compact_repeats !== "boolean" ||
      keys.some((key) => key in options && options[key] !== preview[key]) ||
      ![...keys.filter((key) => key !== "compact_repeats"), "context_safety_tokens", "min_reply_tokens", "handover_second_tokens",
        "handover_gate_tokens", "reply_ceiling_tokens", "last_reply_at"].every((key) => Number.isSafeInteger(preview[key]) && preview[key] >= 0) ||
      !preview.context_tokens) throw new Error();
  return preview;
}

function budgetPreview(plan) {
  const caps = { handover_entry_chars: "Handover", notes_cap_chars: "Notes", carry_thinking_chars: "Thinking",
    carry_mail_chars: "Messages", carry_actions_chars: "Actions", carry_reads_chars: "Reads" };
  const limits = Object.entries(caps).filter(([key]) => Number.isSafeInteger(plan[key]))
    .map(([key, label]) => label + " · " + num(plan[key]));
  return el("div", { id: "budget-preview" },
    el("strong", { text: `Handover starts at ${num(plan.turnover_tokens)} tokens` }),
    el("progress", { max: plan.context_tokens, value: plan.turnover_tokens, "aria-label": "Window used before handover" }),
    el("div", { class: "small", text: `Handover reserve · ${num(plan.handover_reserve_tokens)} tokens. Safety margin · ${num(plan.context_safety_tokens)} tokens.` }),
    el("details", {}, el("summary", { text: "Reply safeguards and limits" }),
      el("div", { class: "small", text: `Second notice at ${num(plan.handover_second_tokens)} tokens. Limited actions from ${num(plan.handover_gate_tokens)}. ` +
        `Ordinary reply ceiling · ${num(plan.reply_ceiling_tokens)}. Minimum reply · ${num(plan.min_reply_tokens)}. Last reply threshold · ${num(plan.last_reply_at)}.` }),
      limits.length > 0 && el("div", { class: "small", text: "Character limits · " + limits.join(" / ") + ". Actual fit may vary." })));
}

function editOptions(draft, schema, back, plan) {
  const original = draft.options || {}, inputs = new Map();
  const status = el("div", { id: "options-status", role: "status", class: "problem" });
  const save = el("button", { id: "options-save", type: "submit", class: "primary", text: "Save settings", disabled: true });
  const defaults = el("button", { id: "options-defaults", type: "button", text: "Restore defaults", onclick: () => {
    for (const input of inputs.values()) input.value = "";
    refresh();
  } });
  const cancel = el("button", { id: "options-cancel", type: "button", text: "Cancel", onclick: async () => {
    if (cancel.disabled || (S.draftEditor === form && (!await askFirst("Discard unsaved model settings?", "Discard") || cancel.disabled || !form.isConnected))) return;
    rememberEdit(null);
    if (save.hidden) showDrafts();
    else managementPage(back);
  } });
  const form = el("form", { id: "options-form", class: "draft-page", autocomplete: "off", oninput: refresh, onsubmit: submit },
    el("h3", { text: "Advanced model settings" }),
    el("div", { class: "muted", text: schema ? "Leave a field blank to use its model default. Entered values stay fixed for this draft."
      : "These settings could not be verified. Restore defaults and save to clear them." }),
    !schema && el("div", { text: optionSummary(original) }));
  const grid = plan && el("div", { id: "budget-fields" }), fixed = new Map();
  const preview = plan && el("button", { id: "options-preview", type: "button", text: "Preview changes", disabled: true, onclick: (e) => { e?.preventDefault(); return review(); } });
  const result = plan && el("div", { role: "status" }, budgetPreview(plan));
  let reviewed = original, pending = false, generation = 0;
  const budgetKeys = plan ? Object.keys(budgetLabels) : [];
  for (const key of Object.keys(optionLabels)) {
    const spec = schema?.[key], budget = budgetKeys.includes(key);
    if (!spec) {
      if (budget) {
        const value = el("span", { class: "muted" });
        fixed.set(key, value);
        grid.append(el("div", { class: "draft-summary" }, el("strong", { text: optionLabels[key] }), value));
      }
      continue;
    }
    const values = spec.type === "boolean" ? [true, false] : spec.type === "string" ? spec.enum : null;
    const id = "option-" + key, hint = "Default · " + optionText(spec.default);
    const input = values ? el("select", { id }, el("option", { value: "", text: hint }),
      ...values.map((v) => el("option", { value: String(v), text: optionText(v) })))
      : el("input", { id, type: "number", step: spec.type === "integer" ? 1 : "any",
        min: spec.minimum ?? spec.exclusiveMinimum, max: spec.maximum, placeholder: "Use default" });
    input.value = String(original[key] ?? "");
    inputs.set(key, input);
    if (budget) {
      grid.append(el("label", {}, optionLabels[key], input));
      continue;
    }
    const help = key === "keep_thinking" ? "Include earlier thinking in later requests."
      : key === "thinking_level" ? "Requested effort for new replies. The server may refuse it."
      : (key === "top_p" ? "Above 0, up to " : spec.minimum + " to ") + spec.maximum + ".";
    form.append(el("label", {}, optionLabels[key], input, el("span", { class: "muted", text: hint + ". " + help })));
  }
  if (plan) form.append(el("h3", { text: "Context and memory" }),
    el("div", { class: "muted", text: "Limits are in tokens. Blank fields adjust automatically. Manual values stay fixed. " +
      (schema.context_tokens ? "Window range · " + num(schema.context_tokens.minimum) + " to " + num(schema.context_tokens.maximum) + "."
        : "For external servers, history counts are estimates.") }),
    grid, preview, result);
  form.append(status, el("div", { class: "row" }, save, defaults, cancel));
  managementPage(form);
  form.idle = () => { if (!pending) sayIdle(form, status)(); };
  const needsPreview = () => budgetKeys.some((key) => inputs.has(key) && (inputs.get(key).validity?.badInput ||
    inputs.get(key).value !== String(reviewed[key] ?? "")));
  if (plan) refresh();
  // The main step, the one Enter presses, is the preview for as long as the limits need one.
  function refresh() {
    generation++;
    form.typed = null;
    const dirty = !schema || [...inputs].some(([key, field]) => field.value !== String(original[key] ?? "") || field.validity?.badInput);
    const changed = needsPreview();
    if (plan) {
      preview.disabled = pending || !changed;
      for (const [button, main] of [[preview, changed], [save, !changed]]) {
        button.type = main ? "submit" : "button";
        button.className = main ? "primary" : "";
      }
      result.hidden = changed;
      for (const [key, field] of fixed) {
        const value = typeof plan[key] === "boolean" ? optionText(plan[key]) : num(plan[key]);
        field.textContent = changed && key !== "context_tokens" ? "Awaiting preview" : "Fixed · " + value;
      }
      for (const key of budgetKeys) {
        const field = inputs.get(key);
        if (!field || key === "compact_repeats") continue;
        field.placeholder = changed ? "Auto" : "Auto · " + num(plan[key]);
        // The host recalculates dependent ranges with the new window and reserves.
        const recalculate = changed && key !== "context_tokens";
        field.min = recalculate ? "" : schema[key].minimum;
        field.max = recalculate ? "" : schema[key].maximum;
      }
    }
    save.disabled = !dirty || changed || pending;
    rememberEdit(dirty ? form : null);
    status.className = changed ? "muted" : "problem";
    status.textContent = !schema ? "Save to restore the model defaults." : pending ? "Checking limits…" : changed ? "Preview the changes before saving them." : "";
  }
  function readOptions() {
    const options = {};
    for (const [key, field] of inputs) {
      if (field.validity?.badInput) { field.reportValidity(); return; }
      if (field.value === "") continue;
      const value = schema[key].type === "boolean" ? field.value === "true" : key === "thinking_level" ? field.value : Number(field.value);
      const derived = needsPreview() && budgetKeys.includes(key) && key !== "context_tokens" && schema[key].type === "integer";
      if (derived ? !Number.isSafeInteger(value) || value < 0 : !validOption(key, schema[key], value)) {
        status.className = "problem";
        status.textContent = "Check the value for " + optionLabels[key] + ".";
        field.focus({ preventScroll: true });
        intoView(status);
        return;
      }
      options[key] = value;
    }
    return options;
  }
  async function review() {
    if (preview.disabled || !form.isConnected || $("drawer").hidden || S.info.draft_options_preview !== true) return;
    const options = readOptions();
    if (!options) return;
    const { draft_id, version } = draft, requested = generation;
    pending = preview.disabled = true;
    status.className = "muted";
    status.textContent = "Checking limits…";
    let issue = "";
    try {
      const data = await post("/api/draft-options/preview", { draft_id, version, options }, 10000);
      if (requested !== generation) return;
      const next = checkedBudget(data, options);
      if (!next || Object.keys(schema).length !== Object.keys(data.schema).length ||
          Object.keys(schema).some((key) => !data.schema[key])) throw new Error();
      result.replaceChildren(budgetPreview(next));
      schema = data.schema;
      for (const key of budgetKeys) if (key in options) inputs.get(key).value = String(options[key]);
      reviewed = options;
      plan = next;
    } catch (error) {
      const changed = budgetKeys.filter((key) => inputs.has(key) && inputs.get(key).value !== String(original[key] ?? ""));
      issue = error.status === 400 ? "These limits do not fit together." + (whatFits(error.fits, options) || (changed.length
        ? ` Check what you changed: ${changed.map((key) => optionLabels[key]).join(", ")}. An empty box is set automatically.`
        : " Adjust them or restore defaults."))
        : error.status === 409 ? "The draft or model changed. Reopen the draft to check." : "Could not verify these limits.";
    } finally {
      pending = false;
      if (S.draftEditor === form || form.isConnected) {
        const current = requested === generation;
        refresh();
        if (current && issue) { status.className = "problem"; status.textContent = issue; }
        if (current) intoView(issue ? status : save.parentNode);
      }
    }
  }
  async function submit(e) {
    e.preventDefault();
    if (save.disabled || save.hidden || !form.isConnected || $("drawer").hidden || S.info.draft_options !== true || needsPreview()) return;
    const options = readOptions();
    if (!options) return;
    holdFocus(form);
    for (const field of form.elements) field.disabled = true;
    const { draft_id, version } = draft;
    try {
      const saved = await post("/api/draft-options", { draft_id, version, options }, 10000);
      if (saved?.draft_id !== draft_id || saved.version !== version + 1 || !sameOptions(saved.options, options) ||
          !sameModel(saved, draft) || saved.name !== draft.name || saved.description !== draft.description ||
          saved.max_sleep_seconds !== draft.max_sleep_seconds || saved.communication !== draft.communication ||
          saved.has_opening !== draft.has_opening || !sameOptions(saved.tool_policy, draft.tool_policy)) throw new Error();
      rememberEdit(null);
      if (form.isConnected && !$("drawer").hidden) editDraft(saved);
    } catch (error) {
      status.className = "problem";
      status.textContent = error.status === 409 ? "The draft or profile changed. Reopen the draft to review it."
        : error.refused ? "The settings were refused." : "Save unconfirmed. Check the saved draft before trying again.";
      save.hidden = defaults.hidden = true;
      cancel.disabled = false;
      cancel.textContent = "Back to drafts";
    }
  }
}

// The PC tries each box alone, with the others as they are: the nearest number it would take (harness/run_prepare.py).
function whatFits(fits, typed) {
  const found = Object.keys(budgetLabels).filter((key) => Number.isSafeInteger(fits?.[key]))
    .map((key) => `${optionLabels[key]}: at ${fits[key] < typed[key] ? "most" : "least"} ${num(fits[key])}`);
  return found.length ? ` With the other boxes as they are, this would fit: ${found.join(", or ")}.` : "";
}

function modelSpecs(profile) {
  const engine = profile.capabilities.strata ? "Managed Strata" : profile.capabilities.managed ? "Managed llama.cpp" : "Local server";
  return `${engine}. Host declares ${num(profile.context_tokens)} context tokens · ${profile.capabilities.vision ? "Vision" : "Text only"}.`;
}

function modelDetails(profile) {
  if (!profile) return S.info.app ? "No model chosen" : "Host default model";
  return `${profile.name} · ${modelSpecs(profile)} Checkpoint branching is unavailable for this model.`;
}

function modelCatalog(models) {
  if (!Array.isArray(models)) throw new Error();
  const choices = new Map();
  for (const item of models) {
    if (typeof item.id !== "string" || !/^[0-9a-f]{32}$/.test(item.id) || choices.has(item.id) || !validDigest(item.revision) ||
        typeof item.name !== "string" || !item.name.trim() || typeof item.capabilities?.managed !== "boolean" ||
        ("strata" in item.capabilities && (item.capabilities.strata !== true || !item.capabilities.managed)) ||
        typeof item.capabilities.vision !== "boolean" || !Number.isSafeInteger(item.context_tokens) || item.context_tokens <= 0 ||
        (item.hidden !== undefined && typeof item.hidden !== "boolean")) throw new Error();
    choices.set(item.id, item);
  }
  return choices;
}

function modelCheckText(managed, result) {
  const { status, loaded_context_tokens: context, tool_streaming: tools, vision } = result;
  if (managed) {
    if (status === "files_present") return "Managed files present. Compatibility unverified.";
    if (status === "files_unavailable") return "Managed files unavailable.";
    throw new Error();
  }
  if (status === "unavailable") return "Server metadata unavailable.";
  if (status === "model_unconfirmed") return "The server did not confirm the selected model.";
  if (!["reported", "incompatible"].includes(status) ||
      (context != null && (!Number.isSafeInteger(context) || context < 1)) ||
      [tools, vision].some((value) => value != null && typeof value !== "boolean")) throw new Error();
  const show = (value) => value == null ? "Unknown" : optionText(value);
  return (status === "incompatible" ? "Server report conflicts with the profile. " : "Server report. ") +
    `Loaded context · ${context == null ? "Unknown" : num(context) + " tokens"}. Tool streaming · ${show(tools)}. Vision · ${show(vision)}.`;
}

async function manageModels() {
  if (S.info.model_preferences !== true) return;
  if (S.modelEditor) return managementPage(S.modelEditor);
  const path = "/api/model-preferences";
  const status = el("div", { id: "models-status", role: "status", text: "Loading models…" });
  const cancel = el("button", { id: "models-cancel", type: "button", class: "quiet", text: "Back to Settings", onclick: () => leave(false) });
  const reload = el("button", { id: "models-reload", type: "button", hidden: true, text: "Reload", onclick: () => leave(true) });
  const form = el("form", { id: "model-preferences", class: "draft-page", autocomplete: "off" }, cancel,
    el("h3", { text: "Manage Models" }),
    el("div", { class: "muted", text: "The default applies to new drafts. Hiding a model removes it from the picker. Existing drafts and runs keep their models." }),
    el("details", {}, el("summary", { text: "How to add a model" }),
      el("p", { text: "Add an approved managed llama.cpp or localhost server profile to models.toml in the host’s storage folder. Reopen the managed viewer to load changes. Keep keys out of the file. A local server can forward data outside this PC." })),
    status, reload);
  managementPage(form);
  async function leave(again) {
    if (cancel.disabled || (S.modelEditor === form && (!await askFirst("Discard unsaved model preferences?", "Discard") || cancel.disabled || !form.isConnected))) return;
    rememberEdit(null, "model");
    return again ? manageModels() : openDrawer("settings");
  }
  let stored, profiles;
  try {
    stored = await api(path, 10000);
    profiles = modelCatalog(stored.models);
    if (!Number.isSafeInteger(stored.version) || stored.version < 1 || typeof stored.stale !== "boolean" ||
        !["ready", "missing", "unavailable"].includes(stored.catalog) || (stored.catalog !== "ready" && profiles.size) ||
        !Array.isArray(stored.hidden) || !stored.hidden.every((id) => typeof id === "string" && /^[0-9a-f]{32}$/.test(id)) ||
        stored.hidden.includes(stored.model_id) ||
        !(stored.model_id === null && stored.model_revision === null ||
          typeof stored.model_id === "string" && /^[0-9a-f]{32}$/.test(stored.model_id) && validDigest(stored.model_revision))) throw new Error();
  } catch {
    status.textContent = "Could not load model preferences.";
    reload.hidden = false;
    return;
  }
  let initial = stored.model_id === null ? "default" :
    profiles.get(stored.model_id)?.revision === stored.model_revision ? stored.model_id : "stale";
  const preferred = el("select", { id: "model-default" }, el("option", { value: "default", text: S.info.app ? "The open run's model" : "Host default" }),
    initial === "stale" && el("option", { value: "stale", text: "Saved model unavailable", disabled: true }));
  const list = el("div", { id: "model-list" }), rows = [];
  const checks = S.info.model_check === true;
  if (checks && profiles.size) list.append(el("p", { id: "model-check-info", class: "small muted",
    text: "Check looks for managed files or requests metadata from the local server. It uses no API keys and does not test generation." }));
  for (const [id, profile] of profiles) {
    const option = el("option", { value: id, text: profile.name });
    const hide = el("input", { type: "checkbox", class: "model-hide", "aria-label": "Hide " + profile.name });
    hide.checked = stored.hidden.includes(id);
    rows.push({ id, option, hide });
    preferred.append(option);
    const report = checks && el("span", { class: "model-check-status small", role: "status" });
    const check = checks && el("button", { type: "button", class: "model-check", text: "Check",
      "aria-label": "Check " + profile.name, "aria-describedby": "model-check-info", onclick: () => checkModel(profile, report) });
    list.append(el("div", { class: "draft-heading" },
      el("div", { class: "draft-summary" }, el("strong", { text: profile.name }), el("span", { class: "small muted", text: modelSpecs(profile) }), report),
      el("div", { class: "choice-actions" }, check, el("label", {}, hide, "Hide"))));
  }
  async function checkModel(profile, report) {
    if (S.info.model_check !== true || S.info.model_preferences !== true || S.switching || !form.isConnected || $("drawer").hidden) return;
    if (S.modelCheckBusy) {
      if (!report.textContent) report.textContent = "Skipped while another check was in progress.";
      return;
    }
    const body = { model_id: profile.id, model_revision: profile.revision };
    S.modelCheckBusy = true;
    const buttons = list.querySelectorAll(".model-check");
    for (const button of buttons) button.disabled = true;
    report.textContent = "Checking…";
    try {
      const result = await post("/api/model-check", body, 10000);
      if (!sameModel(result, body) || result.error) throw new Error();
      report.textContent = modelCheckText(profile.capabilities.managed, result);
    } catch (e) {
      report.textContent = e.status === 409 ? "The profile changed or another check is in progress."
        : e.status === 503 ? "Model catalog unavailable." : e.refused ? "Check refused." : "Check unconfirmed.";
    } finally {
      S.modelCheckBusy = false;
      for (const button of buttons) button.disabled = false;
    }
  }
  preferred.value = initial;
  let reset = false;
  const save = el("button", { id: "models-save", type: "submit", class: "primary", text: "Save preferences", disabled: true });
  const defaults = el("button", { id: "models-defaults", type: "button", text: "Restore defaults", onclick: () => {
    preferred.value = "default";
    for (const { hide } of rows) hide.checked = false;
    reset = true;
    sync();
  } });
  const notice = !profiles.size ? (stored.catalog === "unavailable" ? "Model catalog unavailable." : "No models are configured.") +
    (stored.model_id || stored.hidden.length ? " Restore defaults to clear saved preferences." : "")
    : initial === "stale" ? "The saved default changed or is missing. Choose a default before creating a new draft."
    : stored.stale ? "Some saved choices are unavailable. Review the default before saving. Missing entries will be removed." : "";
  status.textContent = notice;
  if (profiles.size) form.append(el("label", {}, "Default for new drafts", preferred));
  if (!profiles.size && !stored.model_id && !stored.hidden.length) return;
  form.append(el("div", { class: "row" }, save, defaults), status, reload, list);
  form.addEventListener("input", sync);
  form.addEventListener("submit", submit);
  sync();
  function sync() {
    for (const { id, option, hide } of rows) {
      option.disabled = hide.checked;
      hide.disabled = preferred.value === id;
    }
    const missing = stored.hidden.some((id) => !profiles.has(id));
    const dirty = preferred.value !== initial || rows.some(({ id, hide }) => hide.checked !== stored.hidden.includes(id)) || (reset && missing);
    save.disabled = !dirty || preferred.value === "stale" || !reload.hidden;
    defaults.disabled = preferred.value === "default" && !rows.some(({ hide }) => hide.checked) && (reset || !missing);
    status.textContent = dirty && defaults.disabled ? `Save to use ${S.info.app ? "the open run's model" : "the host default"} and show all models.` : stored.stale ? notice : "";
    cancel.textContent = dirty ? "Cancel" : "Back to Settings";
    if (dirty || S.modelEditor === form) rememberEdit(dirty ? form : null, "model");
  }
  async function submit(e) {
    e.preventDefault();
    if (save.disabled || S.info.model_preferences !== true || S.switching || !form.isConnected || $("drawer").hidden) return;
    const selected = profiles.get(preferred.value), hidden = rows.filter(({ hide }) => hide.checked).map(({ id }) => id);
    if (preferred.value !== "default" && (!selected || hidden.includes(selected.id))) return;
    const body = { version: stored.version, model_id: selected?.id ?? null, model_revision: selected?.revision ?? null, hidden };
    for (const field of [save, defaults, preferred, cancel, ...rows.map((row) => row.hide)]) field.disabled = true;
    status.textContent = "Saving…";
    try {
      const result = await post(path, body, 10000);
      if (result?.version !== stored.version + 1 || !sameModel(result, body) || !Array.isArray(result.hidden) ||
          result.hidden.length !== hidden.length || !hidden.every((id) => result.hidden.includes(id))) throw new Error();
      stored = result;
      initial = preferred.value;
      reset = false;
      rememberEdit(null, "model");
      preferred.disabled = cancel.disabled = false;
      sync();
      sayAt(status, "Model preferences saved.");
    } catch (e) {
      cancel.disabled = reload.disabled = reload.hidden = false;
      sayAt(status, e.status === 409 ? "The saved preferences or catalog changed. Your edits are still here."
        : e.refused ? "Changes refused. Your edits are still here." : "Save unconfirmed. Reload to check saved preferences.", true);
    }
  }
}

const toolLabels = { search: "Search memory", read: "Read memory", notes_add: "Add notes", notes_replace: "Replace notes",
  read_mail: "Read messages", send_mail: "Send messages" };
const permissionLabels = { allow: "Allow", ask: "Ask", disabled: "Disabled" };

function policySummary(policy) {
  if (!policy) return "Tool permissions · Allow all listed calls";
  return Object.entries(policy).map(([key, mode]) => toolLabels[key] + " · " + permissionLabels[mode]).join(" / ");
}

function editPolicy(draft, table, back) {
  const choices = new Map(), status = el("div", { id: "policy-status", role: "status" });
  const save = el("button", { id: "policy-save", type: "submit", class: "primary", disabled: true, text: "Save permissions" });
  const cancel = el("button", { id: "policy-cancel", type: "button", text: "Cancel", onclick: async () => {
    if (cancel.disabled || (S.draftEditor === form && (!await askFirst("Discard unsaved tool permissions?", "Discard") || cancel.disabled || !form.isConnected))) return;
    rememberEdit(null);
    if (save.hidden) showDrafts();
    else managementPage(back);
  } });
  const form = el("form", { id: "policy-form", class: "draft-page", autocomplete: "off", oninput: sync, onsubmit: submit },
    el("h3", { text: "Tool permissions" }),
    el("div", { class: "muted", text: "These rules cover only the listed direct calls. Other routes such as shell or desktop access can do similar work. Scheduled actions may repeat without another prompt." }),
    el("div", { text: "Ask requires owner approval for each call. Without the managed viewer or approval within 60 seconds, the call is denied." }),
    !table && el("div", { text: "Saved restrictions are unavailable for this profile. " + policySummary(draft.tool_policy) }));
  const preset = (mode, text) => el("button", { id: "policy-" + mode, type: "button", text, onclick: () => {
    for (const field of choices.values()) field.value = mode;
    sync();
  } });
  let askAll;
  if (table) {
    askAll = preset("ask", "Ask for all");
    form.append(el("div", { class: "row" }, askAll, preset("disabled", "Disable all")));
    for (const [key, value] of Object.entries(table)) {
      const select = el("select", { id: "policy-" + key },
        ...Object.entries(permissionLabels).map(([mode, text]) => el("option", { value: mode, text })));
      select.value = value;
      choices.set(key, select);
      form.append(el("label", { class: "policy-choice" }, el("span", { class: "draft-summary" },
        el("strong", { text: toolLabels[key] }), el("code", { class: "small muted", text: key })), select));
    }
  }
  form.append(status, el("div", { class: "row" }, save, preset("allow", "Restore defaults"), cancel));
  const noAsk = S.info.app && draft.machine && S.info.app.unavailable?.approval;
  if (noAsk) {
    for (const field of choices.values()) for (const option of field.children) if (option.value === "ask") option.disabled = true;
    askAll?.replaceWith(greyed("asking for approval", "Ask for all", noAsk));
  }
  managementPage(form);
  function sync() {
    const dirty = !table || [...choices].some(([key, field]) => field.value !== table[key]);
    save.disabled = !dirty;
    rememberEdit(dirty ? form : null);
    status.textContent = dirty && [...choices.values()].every((field) => field.value === "allow")
      ? "Saving will remove all draft restrictions. Host rules still apply." : "";
  }
  async function submit(e) {
    e.preventDefault();
    if (save.disabled || save.hidden || S.info.draft_policy !== true || $("drawer").hidden || !form.isConnected) return;
    const full = {}, rules = {};
    for (const [key, field] of choices) {
      if (!Object.hasOwn(permissionLabels, field.value)) return;
      full[key] = field.value;
      if (field.value !== "allow") rules[key] = field.value;
    }
    for (const field of form.elements) field.disabled = true;
    status.textContent = "Saving…";
    const { draft_id, version } = draft;
    try {
      const saved = await post("/api/draft-policy", { draft_id, version, tool_policy: Object.keys(rules).length ? full : null }, 10000);
      if (saved?.draft_id !== draft_id || saved.version !== version + 1 || !sameOptions(saved.tool_policy, rules) ||
          !sameModel(saved, draft) || !sameOptions(saved.options, draft.options) || saved.has_opening !== draft.has_opening ||
          saved.name !== draft.name || saved.description !== draft.description || saved.max_sleep_seconds !== draft.max_sleep_seconds ||
          saved.communication !== draft.communication) throw new Error();
      rememberEdit(null);
      if (form.isConnected && !$("drawer").hidden) editDraft(saved);
    } catch (error) {
      status.className = "problem";
      status.textContent = error.status === 409 ? "The draft or available tools changed. Reopen the draft to review it."
        : error.refused ? "The permission change was refused." : "Save unconfirmed. Check the saved draft before trying again.";
      save.hidden = true;
      cancel.disabled = false;
      cancel.textContent = "Back to drafts";
    }
  }
}

// Remember recent requests across drawer changes, including ones still awaiting a response.
const preparations = new Map();

async function prepareRun({ draft_id, version, model_id, model_revision, options, tool_policy }, opening) {
  try {
    const data = { draft_id, version };
    if (model_id) Object.assign(data, { model_id, model_revision });
    if (options) data.options = options;
    if (tool_policy) data.tool_policy = tool_policy;
    if (opening) data.opening_sha256 = opening.sha256;
    const result = await post("/api/run-prepare", data, 30000);
    if (result?.error || typeof result?.run_id !== "string" || !/^[0-9a-f]{32}$/.test(result.run_id)) throw new Error();
    if (result.registered === false) return { problem: true,
      text: "Separate folder created. Registration in the Run Library is unconfirmed. Do not repeat preparation." };
    if ("warning" in result) return { problem: true,
      text: "The separate folder was created, but finalization failed. Do not repeat preparation." };
    return { text: "Separate folder created. The new run has not started. The current run is unchanged." +
      (result.registered === true ? " Listed in the Run Library." : "") };
  } catch (e) {
    if (e.status === 409) return { problem: true,
      text: "The draft or model changed or is missing, or this version already has a folder." };
    if (e.status === 400 || e.status === 403) return { problem: true, text: "The preparation request was refused." };
    return { problem: true, text: "Preparation unconfirmed. A folder may already exist. Do not repeat preparation." };
  }
}

function setupPreparation(draft, form, fields, approvedOpening, model, policy) {
  const key = draft.draft_id + ":" + draft.version;
  const button = el("button", { id: "draft-prepare", type: "button", class: "primary", text: "Prepare run", onclick: ask });
  const status = el("div", { id: "prepare-status", role: "status", tabindex: -1, hidden: true });
  form.querySelector(".row").prepend(button);
  form.append(status);
  function sync() { button.hidden = approvedOpening() === undefined || preparations.has(key); }
  function lockFields(on) {
    for (const field of fields) {
      if (field.id === "draft-model") field.disabled = on || !field.value || !!draft.options;
      else if (field.id === "draft-communication") field.disabled = on;
      else field.readOnly = on;
    }
  }
  async function report(request) {
    status.hidden = false;
    status.textContent = "Creating a separate folder…";
    lockFields(true);
    const result = await request;
    lockFields(false);
    status.className = result.problem ? "problem" : "";
    status.setAttribute("role", result.problem ? "alert" : "status");
    status.textContent = `Version ${draft.version} · ${result.text}`;
  }
  function ask() {
    const opening = approvedOpening();
    if (opening === undefined || preparations.has(key)) return;
    const cancel = el("button", { id: "prepare-cancel", type: "button", text: "Cancel",
      onclick: () => { managementPage(form); button.focus(); } });
    const panel = el("section", { id: "prepare-panel", class: "draft-page", "aria-labelledby": "prepare-title",
      onkeydown: (e) => {
        if (e.key === "Escape") { e.stopPropagation(); cancel.click(); }
      } },
      el("h3", { id: "prepare-title", text: `Prepare “${draft.name}”?` }),
      el("div", { class: "muted", text: `Saved version ${draft.version} · Maximum pause ${draft.max_sleep_seconds / 60} min` }),
      draftModes().includes(draft.communication) && el("div", { text: "Communication · " + communicationLabels[draft.communication] }),
      model && el("div", { class: "any-wrap", text: model.textContent }),
      draft.options && el("div", { text: optionSummary(draft.options) }),
      policy && el("div", { text: policy.textContent }),
      S.info.draft_openings === true && openingPreview(opening),
      el("div", { text: "This creates a separate folder for the new run. It won’t start the run or switch away from the current one." }),
      el("div", { class: "row" }, cancel,
        el("button", { id: "prepare-confirm", type: "button", class: "primary", text: "Create folder", onclick: confirmPreparation })));
    managementPage(panel);
    cancel.focus();
    function confirmPreparation() {
      if (!panel.isConnected || $("drawer").hidden || approvedOpening() !== opening || preparations.has(key)) return;
      const request = prepareRun(draft, opening);
      if (preparations.size >= 64) preparations.delete(preparations.keys().next().value);
      preparations.set(key, request);
      sync();
      managementPage(form);
      const done = report(request);
      status.focus();
      return done;
    }
  }
  sync();
  if (preparations.has(key)) report(preparations.get(key));
  return sync;
}

function editDraft(draft) {
  const modes = draftModes(), machine = machineChoice(draft);
  // "After the first message" needs a machine: a new run with one gets it, and without one it is not offered.
  const late = "first_message", withMachine = () => machine ? machine.value() : draft?.machine === true;
  const usual = () => modes.includes(late) && withMachine() ? late : modes.find((value) => value !== late);
  const mode = draft ? draft.communication : usual();
  if (modes.length && !modes.includes(mode)) {
    return managementPage(el("div", { class: "draft-page" }, "The saved communication setting is unavailable.",
      el("button", { type: "button", text: "Back to drafts", onclick: () => showDrafts() })));
  }
  const communication = modes.length ? el("select", { id: "draft-communication" },
    ...modes.filter((value) => value !== late).map(value => el("option", { value, text: communicationLabels[value] }))) : null;
  const lateOption = modes.includes(late) ? el("option", { value: late, text: communicationLabels[late] }) : null;
  let chosen = !!draft, moved = false;
  function fitCommunication() {
    if (!lateOption || withMachine() === [...communication.children].includes(lateOption)) return;
    const was = communication.value;
    if (withMachine()) communication.prepend(lateOption);
    else lateOption.remove();
    communication.value = withMachine() ? (moved || !chosen ? late : was) : was === late ? usual() : was;
    moved = !withMachine() && was === late;
  }
  if (communication) {
    fitCommunication();
    communication.value = mode;
    communication.addEventListener("change", () => { chosen = true; moved = false; });
  }
  const savedDraft = S.info.run_drafts === true && draft?.draft_id && Number.isSafeInteger(draft.version) && draft.version > 0;
  const restricted = !!draft?.tool_policy, policies = savedDraft && S.info.draft_policy === true;
  const mailRules = draft?.tool_policy?.read_mail || draft?.tool_policy?.send_mail;
  const summary = (policies || restricted) && el("span", { id: "policy-summary", role: "status",
    text: policies ? "Checking tool permissions…" : "Saved tool permissions unavailable in this viewer." });
  const policy = summary && el("div", { class: "draft-heading muted" }, summary);
  const preparable = savedDraft && S.info.run_prepare === true;
  const selectable = savedDraft && S.info.draft_openings === true && S.info.prompt_library === true;
  const slot = selectable && el("div", { id: "draft-opening" });
  const bound = draft && ("model_id" in draft || "model_revision" in draft);
  const model = savedDraft && S.info.draft_models === true && el("select", { id: "draft-model", disabled: true });
  const custom = !!draft?.options, advanced = savedDraft && S.info.draft_options === true;
  const options = (advanced || custom) && el("div", { class: "draft-heading muted", role: "status",
    text: advanced ? "Checking model settings…" : "Saved model settings are unavailable in this viewer." });
  const details = (model || bound) && el("span", { id: "model-summary", role: "status", class: "muted any-wrap",
    text: model ? "Checking model choices…" : "The saved model is unavailable in this viewer." });
  const name = el("input", { id: "draft-name", type: "text", required: true, value: draft?.name || "" });
  const description = el("textarea", { id: "draft-description", rows: 3 });
  description.value = draft?.description || "";
  const minutes = el("input", { id: "draft-minutes", type: "number", inputmode: "numeric", required: true,
    min: 1, max: 60, step: 1, value: draft ? draft.max_sleep_seconds / 60 : S.info.app?.pause_minutes ?? 1 });
  const status = el("div", { id: "draft-status", role: "status", tabindex: -1, class: "problem" });
  let saving = false, uncertain = false;
  const save = el("button", { id: "draft-save", type: "submit", class: "primary", text: "Save draft", disabled: !!draft });
  const check = el("button", { id: "draft-check", type: "button", hidden: true, text: "Check saved drafts",
    onclick: () => showDrafts("", true) });
  const copy = el("button", { id: "draft-copy", type: "button", class: "primary", text: "Save as new draft", hidden: true,
    onclick: () => submit(true) });
  const cancel = el("button", { id: "draft-cancel", type: "button", text: preparable ? "Back to drafts" : "Cancel", onclick: async () => {
    if (saving || (changed() && (!await askFirst("Discard unsaved changes to this draft?", "Discard") || saving || !form.isConnected))) return;
    rememberEdit(null);
    showDrafts();
  } });
  const form = el("form", { class: "draft-page", id: "draft-form", autocomplete: "off",
    onsubmit: (e) => { e.preventDefault(); return submit(false); },
    oninput: () => {
      form.typed?.();
      fitCommunication();
      const dirty = changed();
      if (model && initialModel) {
        const choosing = modelChanged();
        model.disabled = custom || (!choosing && dirty) || !check.hidden;
        for (const field of fields) field.disabled = choosing;
        save.textContent = choosing ? "Save model" : "Save draft";
        showModel();
      }
      if (preparable) cancel.textContent = dirty ? "Cancel" : "Back to drafts";
      save.disabled = !!draft && !dirty;
      rememberEdit(dirty || !check.hidden ? form : null);
      if (options) options.hidden = !clean();
      if (policy) policy.hidden = !clean();
      syncOpening?.();
      syncPreparation?.();
    } },
    el("div", { class: "draft-heading" }, el("h3", { text: draft ? "Edit run draft" : "New run draft" }), libraryButton()),
    el("label", {}, "Run name", name),
    el("label", {}, "Description (optional)", description, el("span", { class: "muted", text: "Not shown to the model." }, enterHint())),
    el("div", { class: "with-info" }, el("label", {}, "Maximum pause (minutes)", minutes,
      el("span", { class: "muted", text: "1 to 60 whole minutes. The model may wake earlier." })),
    infoButton("the maximum pause", "The longest pause the model may take. It is told this limit. It is fixed at the first start. The other timing settings are not offered: most would change words the model reads.")),
    machine ? machine.node : el("div", { id: "draft-machine", class: "with-info" }, el("span", { text: "Machine: none" }), infoButton("the machine",
      "A run prepared here has no virtual machine, only its own memory files. This page cannot give it one.")),
    communication && el("label", {}, "Communication", communication,
      el("span", { class: "muted", text: mailRules ? "To switch messages off, first remove the message restrictions in Tool permissions." : "Messaging is fixed at first start." })),
    policy,
    details && el("label", {}, "Model", model, details),
    options, slot, status, el("div", { class: "row" }, save, copy, cancel, check));
  const fields = [name, description, minutes, communication].filter(Boolean), original = fields.map((field) => field.value);
  let profiles, initialModel;
  const modelChanged = () => initialModel && model.value !== initialModel;
  const edited = () => !!machine?.changed() || fields.some((field, i) => field.value !== original[i]);
  const changed = () => modelChanged() || edited();
  const clean = () => !saving && check.hidden && !changed();
  // Undefined blocks preparation until verified. Null is the explicit default opening.
  let opening = S.info.draft_openings === true || draft?.has_opening ? undefined : null;
  let verified = !options, policyReady = !policy;
  const approved = () => clean() && verified && policyReady && (!details || (initialModel && initialModel !== "stale")) ? opening : undefined;
  const syncPreparation = preparable ? setupPreparation(draft, form, model ? [...fields, model] : fields, approved, details, summary) : null;
  const syncOpening = selectable ? setupOpening(draft, form, slot, clean, (item) => {
    opening = item;
    syncPreparation?.();
  }) : null;
  form.idle = sayIdle(form, status);
  managementPage(form);
  if (model) loadModels();
  if (advanced) loadOptions();
  if (policies) loadPolicy();

  async function loadPolicy() {
    let table;
    try {
      const { tools, tool_policy } = await api(`/api/draft-policy?draft_id=${encodeURIComponent(draft.draft_id)}&version=${draft.version}`, 10000);
      if (!Array.isArray(tools) || !tool_policy || new Set(tools).size !== tools.length ||
          tools.some((key) => typeof key !== "string" || !Object.hasOwn(toolLabels, key) || !Object.hasOwn(permissionLabels, tool_policy[key])) ||
          !sameOptions(tool_policy, Object.fromEntries(tools.map((key) => [key, draft.tool_policy?.[key] ?? "allow"]))) ||
          Object.keys(draft.tool_policy || {}).some((key) => !tools.includes(key))) throw new Error();
      table = tool_policy;
      summary.textContent = tools.length ? policySummary(draft.tool_policy) : "The host controls tool permissions.";
      policyReady = true;
      syncPreparation?.();
      if (!tools.length) return;
    } catch (error) {
      summary.textContent = error.why || "Could not verify tool permissions. Reopen the draft to check.";
      if (!restricted || error.status !== 409) return;
    }
    policy.prepend(el("button", { id: "draft-policy", type: "button", text: "Tool permissions", onclick: () => {
      if (clean() && !name.readOnly && form.isConnected && S.info.draft_policy === true) editPolicy(draft, table, form);
    } }));
  }

  async function loadOptions() {
    let schema, plan;
    try {
      const data = await api(`/api/draft-options?draft_id=${encodeURIComponent(draft.draft_id)}&version=${draft.version}`, 10000);
      plan = checkedBudget(data, draft.options);
      schema = data.schema;
      verified = true;
      syncPreparation?.();
      options.textContent = custom ? optionSummary(draft.options) + ". Restore defaults before changing the model." : "";
      if (!Object.keys(schema).length) { options.remove(); return; }
    } catch {
      options.textContent = (custom ? optionSummary(draft.options) + ". " : "") +
        "Could not verify model settings. Reopen the draft to check again.";
      if (!custom) return;
    }
    options.prepend(el("button", { id: "draft-options", type: "button", text: "Advanced model settings", onclick: () => {
      if (clean() && !name.readOnly && form.isConnected && S.info.draft_options === true) editOptions(draft, schema, form, plan);
    } }));
  }

  function showModel() {
    details.textContent = model.value === "stale" ? (bound ? "Saved profile changed or is missing. " : "") + (S.info.app ? "Choose a model." : "Choose a model or use the host default.")
      : model.disabled && edited() ? "Save your other edits before changing the model." : modelDetails(profiles.get(model.value));
  }

  async function loadModels() {
    try {
      profiles = modelCatalog((await api("/api/models", 10000)).models);
      const current = profiles.get(draft.model_id);
      // The host's own values fit one PC, so the application's runs always name a model of the list.
      initialModel = !bound ? S.info.app ? "stale" : "default" : current && current.revision === draft.model_revision ? current.id : "stale";
      if (!S.info.app) model.append(el("option", { value: "default", text: "Host default" }));
      if (initialModel === "stale") model.append(el("option", { value: "stale", text: bound ? "Saved model unavailable" : "No model chosen", disabled: true }));
      for (const { id, name, hidden } of profiles.values()) {
        if (!hidden || id === initialModel) model.append(el("option", { value: id, text: hidden ? name + " (hidden)" : name }));
      }
      model.value = initialModel;
      model.disabled = custom || !clean() || name.readOnly;
      showModel();
      syncPreparation?.();
    } catch {
      details.textContent = "Model choices unavailable. Reopen this draft to check again.";
    }
  }

  async function submit(asCopy) {
    if (saving || (asCopy ? copy.hidden : save.hidden || save.disabled) || !form.reportValidity()) return;
    if (asCopy && (restricted || (S.info.draft_policy === true &&
        (!await askFirst("Create a new draft with default tool permissions? Restrictions saved in another tab will not be copied.", "Create draft") ||
          saving || !form.isConnected)))) return;
    if (mailRules && communication && communication.value !== mode) {
      aboutTyped(form, status, "Keep communication enabled or remove message restrictions in Tool permissions first.");
      return;
    }
    const choosing = modelChanged(), selected = choosing && profiles.get(model.value);
    if (choosing && (custom || asCopy || edited() || S.info.draft_models !== true || model.disabled || selected?.hidden ||
        (!selected && model.value !== "default"))) return;
    if (!name.value.trim() || [...name.value].length > 120) {
      aboutTyped(form, status, "Enter a run name of up to 120 characters.");
      name.focus();
      return;
    }
    if ([...description.value].length > 4096) {
      aboutTyped(form, status, "The description can contain up to 4,096 characters.");
      description.focus();
      return;
    }
    const data = { name: name.value, description: description.value, max_sleep_seconds: Number(minutes.value) * 60 };
    if (machine) data.machine = machine.value();
    if (communication) {
      if (!modes.includes(communication.value)) return;
      data.communication = communication.value;
    }
    if (draft && !asCopy) Object.assign(data, { draft_id: draft.draft_id, version: draft.version });
    if (uncertain && !data.draft_id &&
        (!await askFirst("The last save may have succeeded. Save again even if this creates a duplicate?", "Save anyway") || saving || !form.isConnected)) return;
    saving = true;
    rememberEdit(form);
    const focus = document.activeElement;
    for (const control of form.elements) control.disabled = true;
    status.className = "muted";
    status.textContent = "Saving…";
    let saved;
    try {
      if (choosing) {
        const selection = selected ? { model_id: selected.id, model_revision: selected.revision } : {};
        const saved = await post("/api/draft-model", { draft_id: draft.draft_id, version: draft.version,
          ...(selected ? selection : { restore_default: true }) }, 10000);
        if (saved?.draft_id !== draft.draft_id || saved.version !== draft.version + 1 || !sameModel(saved, selection) || saved.options ||
            saved.name !== draft.name || saved.description !== draft.description || saved.max_sleep_seconds !== draft.max_sleep_seconds ||
            saved.communication !== draft.communication || saved.has_opening !== draft.has_opening ||
            !sameOptions(saved.tool_policy, draft.tool_policy)) throw new Error();
        rememberEdit(null);
        if (form.isConnected && !$("drawer").hidden) editDraft(saved);
        return;
      }
      saved = await post("/api/run-drafts", data, 10000);
      if (!saved?.draft_id || saved.version !== (data.version || 0) + 1 ||
          !namedAs(saved.name, data.name) || saved.description !== data.description || saved.max_sleep_seconds !== data.max_sleep_seconds ||
          (communication && saved.communication !== data.communication) || (machine && (saved.machine === true) !== data.machine) ||
          (data.draft_id && (data.draft_id !== saved.draft_id || !sameModel(saved, draft) || !sameOptions(saved.options, draft.options) ||
            !sameOptions(saved.tool_policy, draft.tool_policy)))) throw new Error();
    } catch (e) {
      saving = false;
      for (const control of form.elements) control.disabled = false;
      machine?.lock();
      status.className = "problem";
      uncertain = !e.refused;
      check.hidden = !uncertain && e.status !== 409;
      if (model) model.disabled = true;
      if (choosing) {
        status.textContent = e.status === 409 ? "The draft or model changed. Reopen the draft to review the choices."
          : e.refused ? "The model choice was refused." : "Save unconfirmed. Reopen the draft to check its model.";
        save.hidden = true;
        check.hidden = false;
        for (const field of fields) field.disabled = true;
      } else if (e.status === 409 && !data.draft_id && S.info.model_preferences === true) {
        status.textContent = "The preferred model changed or is unavailable. Check Manage Models in Settings, then save again.";
        check.hidden = true;
      } else if (e.status === 409) {
        status.textContent = "The saved draft changed or is missing. Your edits are still here.";
        save.hidden = true;
        copy.hidden = restricted;
        if (restricted) status.textContent += " Copying would lose tool restrictions. Reopen the saved draft to review them.";
        else {
          status.textContent += " A new copy uses default tool permissions. Restrictions saved elsewhere will not carry over.";
          if (draft?.has_opening) status.textContent += " A new copy will use the default opening.";
          if (bound) status.textContent += " A new copy will use the default for new drafts.";
          if (custom) status.textContent += " A new copy will use default model settings.";
        }
      } else if (e.refused) aboutTyped(form, status, e.message);
      else status.textContent = "Save unconfirmed. Check saved drafts before trying again.";
      const active = document.activeElement;
      if (form.isConnected && !$("drawer").hidden && $("sidebar-backdrop").hidden && !sidebarPreview() &&
          (active === document.body || (active === focus && form.contains(active)))) {
        status.focus();
      }
      return;
    }
    rememberEdit(null);
    if (form.isConnected && !$("drawer").hidden) showDrafts(savedAs("Draft", saved.name, data.name));
  }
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

function historyNodes(res, since) {
  const alerts = el("div"), notices = el("div"), warning = el("div", { class: "small problem" });
  function add(page) {
    if (page.history_note) warning.textContent = page.history_note;
    alerts.append(...alertNodes(page.alerts));
    notices.append(...noticeNodes(page.notices));
  }
  add(res);
  const more = historyButton("Earlier alerts and notices", res.before, async (before) => {
    const page = await api(`/api/alerts?since=${since}&before=${before}`, 10000);
    add(page);
    return page.before;
  });
  return [warning, el("h3", { text: "Alerts" }), alerts,
    el("h3", {}, "Notices", infoButton("notices", "Worth knowing, but nothing stopped and there is nothing to do.")),
    notices, more];
}

function awayNodes(res) {
  const words = S.info.groups;
  const out = [el("p", { text: `Since item ${res.since} (${when(res.since_ts)}), up to item ${res.last}:` })];
  const go = itemLink;
  const rows = Object.entries(res.counts).map(([g, c]) => [words[g] || g, num(c.n), go(c.first, "go to the first")]);
  if (rows.length) out.push(table(["what", "how many", ""], rows));
  if (res.contexts.length) out.push(el("h3", { text: "New contexts" }),
    el("div", {}, ...res.contexts.map((c) => el("div", {}, go(c.first_item, `context ${c.no}`), ` began ${when(c.started_ts)}`))));
  if (res.guard.n) out.push(el("h3", { text: "Loop guard" }), el("div", {}, `The harness stopped the model repeating itself ${res.guard.n} time${res.guard.n === 1 ? "" : "s"}. `,
    res.guard.first ? go(res.guard.first, "go to the first") : ""));
  if (res.stops.length) {
    const rows = (stops) => stops.map((s) => el("div", {}, go(s.id, when(s.ts)), `: ${s.text}`));
    const list = el("div", {}, ...rows(res.stops));
    out.push(el("h3", { text: "Stops" }), historyButton("Earlier stops", res.before, async (before) => {
      const page = await api(`/api/away?since=${res.since}&before=${before}`, 10000);
      list.prepend(...rows(page.stops));
      return page.before;
    }), list);
  }
  out.push(...historyNodes({ ...res, before: res.alerts_before }, res.since));
  return out;
}

// `missing(from, to)`: whether readings are missing between these two times. The line is broken there.
function chart(canvas, points, missing) {
  const ratio = window.devicePixelRatio || 1;
  const w = canvas.clientWidth, h = canvas.clientHeight;
  canvas.width = w * ratio; canvas.height = h * ratio;
  const g = canvas.getContext("2d");
  g.scale(ratio, ratio);
  const css = getComputedStyle(document.documentElement);
  const xs = points.map((p) => p[0]), ys = points.map((p) => p[1]);
  const x0 = Math.min(...xs), x1 = Math.max(...xs), y0 = Math.min(...ys), y1 = Math.max(...ys);
  const left = 4, right = w - 70, top = 6, bottom = h - 16;
  const X = (x) => left + (x1 === x0 ? 0 : (x - x0) / (x1 - x0)) * (right - left);
  const Y = (y) => bottom - (y1 === y0 ? 0.5 : (y - y0) / (y1 - y0)) * (bottom - top);
  g.strokeStyle = css.getPropertyValue("--line"); g.lineWidth = 1;
  g.beginPath(); g.moveTo(left, bottom); g.lineTo(right, bottom); g.stroke();
  g.strokeStyle = css.getPropertyValue("--accent"); g.lineWidth = 1.5;
  const broken = points.map((p, i) => !i || missing(points[i - 1][0], p[0]));
  g.beginPath(); points.forEach((p, i) => (broken[i] ? g.moveTo(X(p[0]), Y(p[1])) : g.lineTo(X(p[0]), Y(p[1])))); g.stroke();
  // (a reading with a gap on both sides has no line, so it is a dot)
  g.fillStyle = css.getPropertyValue("--accent");
  points.forEach((p, i) => { if (broken[i] && broken[i + 1] !== false) g.fillRect(X(p[0]) - 1.5, Y(p[1]) - 1.5, 3, 3); });
  g.fillStyle = css.getPropertyValue("--muted"); g.font = "11px system-ui";
  g.fillText(`max ${figure(y1)}`, right + 4, top + 8);
  g.fillText(`min ${figure(y0)}`, right + 4, bottom);
  g.fillText(`${day(x0)} – ${day(x1)}`, left, h - 3);
}

// ---------------------------------------------------------------- notifications

function notify(title, body, key, kind) {
  if (!Device.values.notify || !Device.values[kind] || !("Notification" in window) || Notification.permission !== "granted") return;
  if (S.notified.has(key) || !S.ready || S.left) return;
  S.notified.add(key);
  try { new Notification(title, { body, tag: key }); } catch { /* not allowed here */ }
}

// ---------------------------------------------------------------- start

const FILTER_INFO = {
  mail: "Messages exchanged between you and the model.",
  thinking: "Reasoning the model generated while preparing a reply.",
  wrote: "Reply text the model wrote without sending you a message.",
  journal: "Handover accounts saved for the next context.",
  notes: "Changes to the model’s persistent memory.",
  did: "Tools the model called, such as a search or a command.",
  came_back: "What a tool returned, including errors.",
  shown: "Information the harness gave the model, such as the time or a wake-up notice.",
  records: "Events the harness logged without showing them to the model.",
};

function setupFilters() {
  const box = $("filters");
  const chosen = store.get("groups", null);
  S.groups = chosen ? new Set(chosen) : null;
  const labels = { wrote: "Said", shown: "Shown by harness" };
  const keys = new Set([...Object.keys(FILTER_INFO), ...Object.keys(S.info.groups)]);
  for (const key of keys) {
    if (!Object.hasOwn(S.info.groups, key)) continue;
    const words = labels[key] || S.info.groups[key];
    const cb = el("input", { type: "checkbox", checked: !S.groups || S.groups.has(key) });
    cb.addEventListener("change", () => {
      const all = [...box.querySelectorAll("input")];
      const on = all.filter((c) => c.checked).map((c) => c.dataset.group);
      S.groups = on.length === all.length ? null : new Set(on);
      store.set("groups", S.groups ? [...S.groups] : null);
      filterWords();
      if (S.mode === "search") search(S.navigation.query); else loadNewest();
    });
    cb.dataset.group = key;
    box.append(el("div", { class: "with-info" }, el("label", {}, cb, ` ${words}`), FILTER_INFO[key] ? infoButton(words, FILTER_INFO[key]) : null));
  }
  filterWords();
}

// Something left out is said on the button itself: the choice is remembered, and easily forgotten.
function filterWords() {
  setText("filter-count", S.groups ? ` (${S.groups.size} of ${Object.keys(S.info.groups).length})` : "");
  $("filter-box").classList.toggle("on", !!S.groups);
}

async function initialRead(path, warn) {
  for (;;) {
    try { return await api(path, 10000); }
    catch (e) { warn(e); await pause(3000); }
  }
}

// ---------------------------------------------------------------- when the PC cannot be reached

// After a switch each run has a page of its own, and the address of the old one goes silent. The tab that switched
// leaves word for the others of this browser; elsewhere the last clear answer, "moved on", is remembered.
const Moved = {
  KEY: "window:moved",
  tell(port) { try { localStorage.setItem(this.KEY, JSON.stringify({ start: Page.start, port })); } catch { /* full or off */ } },
  port() {
    try {
      const { start, port } = JSON.parse(localStorage.getItem(this.KEY));
      return start === Page.start && /^[1-9]\d{0,4}$/.test(port) ? port : "";
    } catch { return ""; }
  },
  trouble(error) {
    if (S.info?.help) return null;                            // (the application's address goes on with every run)
    const port = this.port();
    if (error.status === 409) S.movedOn = true;
    if (!port && (error.status || !S.movedOn)) return null;
    return { port, title: "The viewer moved to another run", words: "This page stays with the old run. "
      + (port ? "Go on in the page that opened then, or open it here." : "Go on in the page that opened then. If it is closed, open the viewer the way you usually do.")
      + (unsentHere() ? " Your unsent message stays in the box below. Copy it to keep it." : "") };
  },
};

const OPENED = "window:opened";              // (written by every page of the viewer as it opens, for the others)

function showConnection(error) {
  if (error?.access === "device") window.Phone?.ended();
  const moved = error && Moved.trouble(error), trouble = moved || (error && troubleToShow(error, S.failures));
  if (!error) S.movedOn = false;
  $("connection-open").hidden = !moved?.port;
  if (!trouble) { if (!error) $("connection").hidden = true; return; }
  setText("connection-title", trouble.title);
  setText("connection-words", trouble.words);
  setText("connection-last", S.heard ? `Last update ${clock(S.heard)}.` : "");
  $("connection").hidden = false;
}

async function loadAway(lastSeen) {
  const banner = $("away-banner");
  S.awayLoading = true;
  S.away = await initialRead(`/api/away?since=${lastSeen}`, () => {
    showCard("away-banner", "retry", "history warning", "Away history unavailable. Trying again…");
  });
  S.awayLoading = false;
  store.set("lastSeen", S.lastId);
  const total = Object.values(S.away.counts).reduce((a, c) => a + c.n, 0);
  const many = (n, word) => `${num(n)} ${word}${n === 1 ? "" : "s"}`;
  banner.hidden = false;
  banner.replaceChildren(el("span", { text: `While away: ${many(total, "item")}, ${many(S.away.contexts.length, "new context")}, ` +
    `${many(S.away.counts.mail ? S.away.counts.mail.n : 0, "mail item")}, ` +
    (S.away.history_note || S.away.alerts_before ? "see alert history" : many(S.away.alerts.length, "alert")) }),
    el("button", { type: "button", class: "small-button", text: "Show", onclick: () => openDrawer("away") }),
    iconButton("close", "Hide (it stays under While you were away)", () => { banner.hidden = true; }, "small-button"));
}

// ---------------------------------------------------------------- the page loads itself again

// The viewer shows another run: nothing of the old one goes on, and the page loads itself again as soon as
// the viewer hands out a page. `back`: the same run, its archive put back to an earlier state.
async function leaveRun(back = false) {
  if (S.left) return;
  S.left = true;
  const said = Page.heard, what = back ? "The archive of this run was put back to an earlier state." : "The viewer shows another run now.";
  sayChanged(`${what} This page loads again.`);
  S.elsewhere = !back;
  sayStopTarget();
  S.goneFrom?.(null);
  for (let wait = 3000; !S.loading; wait = Math.min(30000, wait * 2)) {
    const there = await served();
    // (this page's own run again, from the very start that named another one: they disagree, so no load.
    // From a later start the viewer has come back to it.)
    if (there && (back || !sameRun(Page.run, there.run) || there.start !== said)) {
      if (Tab.mayLoad(Date.now())) await loadPage();
      else sayChanged(`${what} Load this page again to see it.`);
      return;
    }
    await pause(wait);
  }
}

// An open question about a stop always says where the stop goes now.
function sayStopTarget() {
  if (S.powerKind !== "stop") return;
  setText("power-details", POWER.stop.what());
  offerModel();
  if ($("power-work").textContent !== "Current work unknown") previewWork("stop");
}

// Every answer names the run the viewer shows: another one, still another one, or this page's own again.
function hearElsewhere(r) {
  const run = r.headers?.get("X-Window-Run");
  if (!run) return;
  S.elsewhere = sameRun(Page.run, run) ? false : nameHeard(r) || true;
  sayStopTarget();
}

// A page that has left its run goes on with its poll only while a question about a stop is open, and takes
// nothing from the answer but the run it is of.
async function pollElsewhere() {
  if (S.powerKind !== "stop" || S.polling) return;
  S.polling = true;
  try {
    hearElsewhere(await fetch(`/api/poll?after=${S.lastId}&${fromHere()}`,
      { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(10000) }));
  } catch {
    if (S.elsewhere) S.elsewhere = true;
    sayStopTarget();
  } finally { S.polling = false; }
}

// The viewer was started again, perhaps with other files: the page goes on until a calm moment.
function pageChanged() {
  if (S.outdated === Page.heard || S.left) return;
  S.outdated = Page.heard;
  sayChanged("Viewer updated or restarted. This page reloads at a calm moment.");
}

// Looked at after a poll only. One try for each start: a page and answers that disagree are left to the owner.
async function loadWhenCalm() {
  if (S.loading || S.tried === S.outdated || S.asking || !calm()) return;
  S.asking = true;
  const there = await served();
  S.asking = false;
  if (!there || S.left || !calm()) return;
  S.tried = S.outdated;
  if (there.start === S.outdated && sameRun(Page.run, there.run) && Tab.mayLoad(Date.now())) await loadPage();
  else sayChanged("Viewer updated or restarted. Reload this page when it suits you.");
}

function sayChanged(words) { setText("changed-words", words); $("changed").hidden = false; }

const showing = (node) => node.getClientRects().length > 0;
function calm() {
  const at = document.activeElement;
  return !(S.powerKind || S.markOpen || hasEdits() || S.sending || S.reading || S.switching || S.choiceUncertain || S.normal ||
    (S.urgent && !S.urgent.finished) || S.pcBusy || S.checkpointPending || S.trashPending || S.copyPending || unsentHere() ||
    !$("overlay").hidden || (at?.matches("input[type=text], input[type=search], textarea") && at.value) || typedElsewhere().length ||
    [...document.querySelectorAll("[id$='-confirm'], .checkpoint-ask, #approval-panel")].some(showing) ||
    performance.now() - S.touched < 3000);
}
const unsentHere = () => !!($("message").value.trim() || S.attachment || S.pictures.length);

// What the viewer's page is loaded with now; null while the viewer is away or something else answers.
async function served(signal = AbortSignal.timeout(10000)) {
  try {
    const r = await fetch("/", { credentials: "same-origin", cache: "no-store", redirect: "error", signal });
    const html = r.ok ? await r.text() : "", of = (name) => new RegExp(`<meta name="window-${name}" content="([^"]*)">`).exec(html)?.[1];
    return of("token") && of("run") ? { token: of("token"), run: of("run"), start: of("start") } : null;
  } catch { return null; }
}

async function newKey(signal) {
  const there = await served(signal);
  if (!there || there.token === TOKEN) return false;
  TOKEN = there.token;
  return true;
}

// A question about a stop, or a stop not yet answered for: a change of the run takes neither away.
const stopOpen = () => ["stop", "emergency"].includes(S.powerKind) || S.normal?.kind === "stop" || !!(S.urgent && !S.urgent.finished);
const busyHere = () => stopOpen() || performance.now() - S.touched < 1500;

// Loads the page again, by itself never under the owner's hands. What was not sent or saved is kept in this tab.
// The old page lives until the new one answers, seconds on a slow line: so the words are taken once more as it
// goes, and whatever the owner does before that calls the load off (`S.callOff`).
async function loadPage(asked = false) {
  if (S.loading) return;
  S.loading = true;
  const later = () => { S.loading = false; S.tried = null; };           // (still this run: at the next calm moment)
  for (;; asked = false) {
    if (!asked && (busyHere() || !await served())) {
      if (!S.left) return later();
      await pause(1000);
      continue;
    }
    await Promise.race([Promise.allSettled([...S.unanswered]), pause(5000)]);
    await pause(0);                                                     // (an answer that came is dealt with first)
    const pictures = await picturesRead(), others = Tab.get("kept", []), message = $("message");
    if (!asked && S.left && busyHere()) continue;
    const keep = () => keepUnsent(pictures, others);
    if (!keep() && !S.notKept) {
      S.notKept = true;
      S.loading = false;
      return sayChanged("This browser could not keep your unsent text. Copy it, then load the page again.");
    }
    const going = () => { if (keep()) message.value = ""; };            // (and no browser puts it back into the new page)
    removeEventListener("beforeunload", warnDraft);
    addEventListener("pagehide", going);
    const calledOff = new Promise((done) => { S.callOff = () => {
      S.callOff = null;
      stop();
      removeEventListener("pagehide", going);
      if (hasEdits()) addEventListener("beforeunload", warnDraft);
      Tab.set("kept", others);
      Tab.take("place");
      done();
    }; });
    location.reload();
    await calledOff;
    if (!S.left) return later();
  }
}

async function loadByHand() {
  if (await served()) await loadPage(true);
  else sayChanged("No answer from the PC. Nothing was reloaded.");
}

async function picturesRead() {
  return Promise.all(S.pictures.map(async (p) => ({ name: p.name, type: p.type, data: await toBase64(p.file).catch(() => "") })));
}

// What was typed into a field of no editor that watches its own changes (rememberEdit), and is still there.
const typedInto = new Set(), watched = new WeakSet();
function typedElsewhere() {
  const gone = (n) => { for (let p = n; p && p !== $("panel"); p = p.parentNode) if (p.hidden || watched.has(p)) return true; return false; };
  return [...typedInto].filter((n) => n.isConnected && n.value.trim() && !gone(n));
}

function fieldName(n) {
  const words = [...(n.labels?.[0]?.childNodes || [])].filter((c) => c !== n).map((c) => c.textContent.trim()).find(Boolean);  // (what follows explains it)
  return words || n.getAttribute("aria-label") || "Text";
}

// (nothing is waited for in here: it runs once more as the page goes)
function keepUnsent(pictures, others) {
  const unread = pictures.filter((p) => !p.data).map((p) => p.name);
  const open = [S.draftEditor, S.promptEditor, S.metadataEditor, S.modelEditor, S.markEditor, S.plannedEditor, S.machineEditor].filter(Boolean);
  const fields = open.flatMap((form) => [...form.querySelectorAll("textarea, input[type=text], input[type=number], input[type=datetime-local], select")]);
  const notes = [...new Set([...fields, ...typedElsewhere().filter((n) => n.type !== "search")])].filter((n) => n.value.trim())
    .map((n) => ({ what: fieldName(n), text: n.selectedOptions?.[0]?.textContent || n.value }));
  Tab.set("place", { run: Page.run, view: S.view, mail: !$("mail").hidden, operations: S.operations,
    page: $("drawer").hidden ? null : detailVisible(S.tab) ? S.tab : "settings",
    item: S.stay && !(S.stay.on && atNewest()) ? topNode()?.parentNode._item?.id : null });
  if (!(unsentHere() || notes.length)) { Tab.set("kept", others); return true; }
  return Tab.keep(unsentNow(pictures.filter((p) => p.data), unread, notes), others);
}

const unsentNow = (pictures, lost, notes) => ({ run: Page.run, name: S.info?.name || "", text: $("message").value,
  attachment: S.attachment, pictures, lost, notes, maybeSent: !!S.unconfirmed || (S.sending && S.unanswered.size > 0) });

// However else the page goes, a reload by the owner above all, his unsent message is kept in this tab. (A picture
// cannot be read in that moment: it is named, to be attached again.)
function keepMessage() {
  let before = null;
  addEventListener("pagehide", () => {
    if (S.callOff || !canWrite() || !unsentHere()) return;               // (loadPage keeps it itself)
    before = Tab.get("kept", []);
    Tab.keep(unsentNow([], S.pictures.map((p) => p.name), []), before);
  });
  // (the very same page comes back, with the message still in its box)
  addEventListener("pageshow", (e) => { if (e.persisted && before) Tab.set("kept", before); before = null; });
}

// After the load: the same view and page, and in the same run the same place. What a start or stop said stays
// in Run controls with the name of its run, and at the top only if it was about the run shown here.
function resumePlace(place) {
  if (!place) return loadNewest();
  const same = sameRun(place.run, Page.run), here = (o) => o.run === S.info.name && (same || o.other);
  // (a stop that failed, had no answer or went to another run is said on the page of any run)
  const told = (o) => here(o) || (o.kind !== "start" && (!o.done || o.problem || o.other));
  if (same && place.item) jumpTo(place.item); else loadNewest();
  S.operations = (place.operations || []).map((o) => ({ ...o, ...(!o.done && { problem: true, summary: `${o.summary} Outcome unknown` }) }))
    .map((o) => (here(o) || o.summary.includes(o.run) ? o : { ...o, summary: `${o.summary} · ${o.run}` }));
  const last = S.operations.find(told);
  if (last && Date.now() / 1000 - last.time < 120) setPowerLine(last, last.problem, last.summary, true);
  const page = place.page && document.querySelector(`#sidebar [data-tab="${place.page}"]`);
  if (page && !page.hidden) openDrawer(place.page);
  else if (place.mail && !$("toggle-mail").hidden) showMail(true);
}

const canWrite = () => S.info.live && !messagesDisabled();
function showKept() {
  const all = Tab.get("kept", []), mine = all.filter((k) => sameRun(k.run, Page.run)), own = mine.length === 1 && mine[0];
  // (only the page was loaded again: the message goes on where it was)
  if (own && !own.maybeSent && !own.notes.length && canWrite() && !unsentHere()) return useKept(own);
  $("kept").hidden = !all.length;
  if (messagesDisabled()) $("dock").hidden = !all.length && !$("message").value;
  $("kept").replaceChildren(...all.map((kept) => {
    const files = [kept.attachment, ...kept.pictures].filter(Boolean).map((f) => f.name);
    const title = sameRun(kept.run, Page.run) ? "Not sent before this page was loaded again" : `Written for ${kept.name ? `“${kept.name}”` : "another run"}, not for this run`;
    return el("div", { class: "kept" }, el("strong", { text: title }),
      kept.maybeSent && el("div", { class: "problem", text: "It is not known whether this was sent there." }),
      kept.text.trim() && el("pre", { text: kept.text }),
      files.length > 0 && el("div", { text: `Attached: ${files.join(", ")}` }),
      kept.lost.length > 0 && el("div", { class: "problem", text: `Could not be kept, attach again: ${kept.lost.join(", ")}` }),
      ...kept.notes.map((n) => el("div", {}, `Not saved: ${n.what}`, el("pre", { text: n.text }))),
      el("div", { class: "row" },
        canWrite() && (kept.text.trim() || files.length > 0) && el("button", { type: "button", text: "Put in message box", onclick: () => useKept(kept) }),
        el("button", { type: "button", text: "Discard", onclick: async () => { if (await askFirst("Discard this unsent text?", "Discard")) dropKept(kept); } })));
  }));
}

function dropKept(kept, rest = []) {
  const same = JSON.stringify(kept);
  Tab.set("kept", Tab.get("kept", []).flatMap((k) => (JSON.stringify(k) === same ? rest : [k])));
  showKept();
}

// Only fills the message box. Sending stays the owner's own step.
function useKept(kept) {
  const box = $("message"), problems = kept.lost.map((name) => `${name} could not be kept. Attach it again.`);
  box.value = [box.value, kept.text].filter((t) => t.trim()).join("\n\n");
  if (kept.attachment && S.attachment) problems.push(`One text file goes in a message: ${kept.attachment.name} left out.`);
  else S.attachment = kept.attachment || S.attachment;
  for (const { name, type, data } of kept.pictures) {
    const file = new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], name, { type });
    if (S.pictures.length < S.info.limits.pictures) S.pictures.push({ file, type, url: URL.createObjectURL(file), name });
    else problems.push(`At most ${S.info.limits.pictures} pictures in one message: ${name} left out.`);
  }
  S.problems = problems;
  dropKept(kept, kept.notes.length ? [{ ...kept, text: "", attachment: null, pictures: [], lost: [] }] : []);   // (those stay to be copied)
  showAttached();
  composePreview();
}

async function start() {
  for (const kind of ["mousedown", "click"]) document.addEventListener(kind, dropSecondClick, true);
  $("changed-load").addEventListener("click", loadByHand);
  for (const kind of ["pointerdown", "keydown", "input", "click"]) addEventListener(kind, () => { S.touched = performance.now(); S.callOff?.(); }, true);
  addEventListener("input", (e) => { if (e.target.id !== "message" && e.target.matches("textarea, input:not([type]), input[type=text], input[type=number], input[type=search]")) typedInto.add(e.target); }, true);
  const place = Tab.take("place"), dismissSidebar = setupSidebar();
  for (const b of document.querySelectorAll("#views button")) b.addEventListener("click", () => onceReady(() => showView(b.dataset.view)));
  const warn = (e) => { setText("state", "No answer from the PC. Trying again…"); S.failures += 1; showConnection(e); };
  $("connection-info").append(infoButton("stopping without this page", loadedWith("app")
    ? "On the PC, “Stop the run” and “Emergency stop” at the program's icon beside the clock work without this page. Emergency stop is in the Start menu too."
    : "On the PC, “Stop the model” and “Emergency stop” in the program's folder work without this page."));
  $("connection-try").addEventListener("click", poll);
  // A page whose key has ended asks once more when there is a reason to: a page of the viewer was opened in this
  // browser, which gave it the new key, or the owner comes back to this one.
  addEventListener("storage", (e) => { if (e.key === OPENED && S.shut) poll(); });
  addEventListener("focus", () => { if (S.shut) poll(); });
  try { localStorage.setItem(OPENED, `${Page.start} ${Date.now()}`); } catch { /* full or off */ }
  // (in a tab of its own: this one may hold a message)
  $("connection-open").addEventListener("click", () => window.open(`http://127.0.0.1:${Moved.port()}/`, "_blank", "noopener"));
  S.info = await initialRead("/api/life", warn);
  readObservation(S.info.observation);
  $("approval-review").addEventListener("click", openApproval);
  $("approval-hide").addEventListener("click", () => {
    $("approval-alert").hidden = true;
    (showing($("sidebar-settings")) ? $("sidebar-settings") : $("sidebar-toggle")).focus();
  });
  readApproval(S.info.approval_pending);
  setupPower();
  showName();
  S.stay = follower($("stream"), $("newer"), (on) => { if (on) S.pendingNewer = 0; newerButton(); }, atNewest);
  S.mailStay = follower($("conversation"), $("mail-newest"), () => {}, () => true);
  Device.around = keepReading;
  if (!Object.hasOwn(Device.saved, "notify") && store.get("notify", false)) Device.set({ notify: true });       // (it was kept for each run before)
  if (!S.info.live) {
    $("tab-screen").hidden = true;
    $("sidebar-live").querySelector("span").textContent = "Archive view";
    document.querySelector('#tabs [data-tab="egress"]').hidden = true;
  }
  document.querySelector('#tabs [data-tab="bookmarks"]').hidden = !S.info.bookmarks;
  if (S.info.bookmarks) loadMarks().catch(() => {});       // (a bookmark's own editor and page say what is wrong)
  showView(place?.view || store.get("view", "stream"));
  setupContext();
  setupFilters();
  setupTips();
  if (S.info.help) setupHelp();
  if (S.info.help) window.Phone?.register();       // (`help`: the application says it, on an added device too)
  setupMail();
  setupComposer();
  showKept();
  keepMessage();
  setupPc();
  const lastSeen = store.get("lastSeen", null);
  const observation = S.observation;
  const first = await initialRead(`/api/poll?after=999999999999&${fromHere()}`, warn);
  readObservation(first.observation, observation);
  readApproval(first.approval_pending);
  S.lastId = first.last;
  showStatus(first.status);
  if (lastSeen !== null && lastSeen < S.lastId) loadAway(lastSeen);
  else {
    if (lastSeen === S.lastId) S.unchangedItem = lastSeen;
    store.set("lastSeen", S.lastId);
  }
  S.ready = true;
  S.failures = 0;
  showConnection(null);
  schedule();
  screenLoop();
  liveLoop();

  $("skip-stream").addEventListener("click", () => {
    if (!S.info.live || messagesDisabled()) showMail(true);
    else $("message").focus();
  });
  $("stream").addEventListener("scroll", () => {
    const st = $("stream");
    if (st.scrollTop < 200) loadOlder();
    if (S.mode === "stream" && !S.atEnd && st.scrollHeight - st.scrollTop - st.clientHeight < 40) loadNewerPage();
  });
  $("newer").addEventListener("click", () => { $("search").value = ""; if (atNewest()) S.stay.set(true); else loadNewest(); });
  $("mail-older").addEventListener("click", () => loadMail(true));
  $("mail-newest").addEventListener("click", () => S.mailStay.set(true));
  const searchButton = $("search-open");
  const closeSearch = () => {
    if (searchButton.getAttribute("aria-expanded") !== "true") return;
    searchButton.setAttribute("aria-expanded", "false");
    searchButton.focus();
  };
  searchButton.addEventListener("click", () => {
    searchButton.setAttribute("aria-expanded", "true");
    $("search").focus();
  });
  $("search-close").addEventListener("click", closeSearch);
  $("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    closeSearch();
    search($("search").value);
  });
  $("stream-tools").addEventListener("focusout", (e) => {
    if (e.relatedTarget && !$("stream-tools").contains(e.relatedTarget)) searchButton.setAttribute("aria-expanded", "false");
  });
  $("search").addEventListener("input", () => { if (!$("search").value && S.mode === "search") loadNewest(); });      // (emptied: back to the stream)
  if (checkpointsEnabled()) {
    $("checkpoint-open").hidden = false;
    $("checkpoint-open").addEventListener("click", openCheckpoints);
  }
  // (the charts are drawn in the colours of the moment)
  document.addEventListener("appearance", () => { if (detailVisible("health")) showTab("health", true); });
  $("drawer-close").addEventListener("click", closeDrawer);
  arrows("views", (b) => showView(b.dataset.view));
  // The filter closes at a click elsewhere, as a menu does.
  document.addEventListener("click", (e) => { if (!$("filter-box").contains(e.target)) $("filter-box").open = false; });
  $("overlay").addEventListener("click", closeLarge);
  $("overlay").addEventListener("keydown", (e) => { if (e.key === "Tab") e.preventDefault(); });        // (nothing else to go to)
  $("screen-img").addEventListener("click", () => enlarge($("screen-img").src, true));
  $("screen-img").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); enlarge($("screen-img").src, true); } });
  // Notices take no room: they lie under the row of tabs, centred over what is read (style.css).
  const position = () => {
    const strip = $("strip").getBoundingClientRect(), row = $("views-row").getBoundingClientRect(), news = $("news");
    news.style.setProperty("--news-top", Math.ceil(row.height ? Math.max(strip.bottom, row.bottom) : strip.bottom) + 4 + "px");
    const half = Math.min(440, innerWidth - 24) / 2 + 12;
    news.style.setProperty("--news-mid", row.width ? Math.round(Math.min(Math.max(row.left + row.width / 2, half), innerWidth - half)) + "px" : "50%");
    $("ask").style.setProperty("--news-top", Math.ceil(strip.bottom) + 8 + "px");
    lookForSeen();
    placeLarge();
  };
  const said = () => { for (const n of $("news").children) settleNews(n); position(); };
  const placing = new ResizeObserver(position);
  placing.observe($("views-row"));
  placing.observe($("news")); placing.observe($("strip"));
  // (a card can change what it is without changing the size of the area)
  if (globalThis.MutationObserver) {
    new MutationObserver(said).observe($("news"), { subtree: true, childList: true, characterData: true, attributeFilter: ["class", "hidden"] });
  }
  for (const id of ["changed", "connection"]) $(`${id}-hide`).addEventListener("click", () => { $(id).dataset.gone = ""; });
  said();
  addEventListener("resize", position);
  addEventListener("resize", placeLarge);
  addEventListener("scroll", placeLarge, { passive: true });
  addEventListener("scroll", position, { passive: true });
  $("conversation").addEventListener("scroll", lookForSeen, { passive: true });
  addEventListener("resize", lookForSeen);
  addEventListener("scroll", lookForSeen, { passive: true });          // (the page itself, on a small screen)
  addEventListener("blur", () => seenEdges.clear());
  document.addEventListener("visibilitychange", () => seenEdges.clear());
  document.addEventListener("visibilitychange", lookForSeen);
  addEventListener("focus", lookForSeen);
  document.addEventListener("keydown", confirmByEnter, true);
  document.addEventListener("click", askElsewhere, true);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (S.powerKind) closeConfirm();
    else if (answerAsk) answerAsk(false);
    else if (Tip.from) Tip.hide();
    else if (!$("overlay").hidden) closeLarge();
    else if (dismissSidebar()) return;
    else if (searchButton.getAttribute("aria-expanded") === "true") closeSearch();
    else if ($("filter-box").open) { $("filter-box").open = false; $("filter-box").firstElementChild.focus(); }
    else if (!$("drawer").hidden) escapeQuestion() || closeDrawer();
    else if (!$("mail").hidden) showMail(false);
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  resumePlace(place);
  S.early?.();
}

// The arrow keys, Home and End between the tabs of one row.
function arrows(id, go) {
  $(id).addEventListener("keydown", (e) => {
    const tabs = [...document.querySelectorAll(`#${id} button`)].filter((b) => !b.hidden), i = tabs.indexOf(document.activeElement);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1 + tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
    if (to === undefined || i < 0) return;
    e.preventDefault();
    const next = tabs[to % tabs.length];
    next.focus(); go(next);
  });
}

start().catch((e) => { setText("state", `The window could not start: ${e.message}`); });

// When the model sees a message sent now: with the door as a program, once it fetches it; else by default (mail_delivery "notice") the model's time line only
// counts it as unread until the model's read_mail opens it; with "shown", the time line shows it.
function seenWhen() {
  if (S.info?.no_door) return "kept, not delivered";
  if (S.info?.post) return "pending messages wait to be listed in ~/Post/inbox, sometimes until the next context. The model fetches the text with post read";
  return (S.info && S.info.mail_delivery === "shown")
    ? "the model sees it at the model's next time line"
    : "the model's next time line counts it as unread, and the model sees it when the model opens it with read_mail";
}
