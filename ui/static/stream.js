// Live view, Messages: the one stream of what is said, thought and done, newest at the bottom.
"use strict";

// ---------------------------------------------------------------- staying at the newest, or not

const AT_END = 40;             // pixels from the end that still count as being there
const SWING_MS = 500;          // how long a wheel, a trackpad or the browser goes on by itself
const KEYS_UP = ["ArrowUp", "PageUp", "Home", " ", "Tab"];

// A box that follows its newest line only while the reader is there (Stay, flow.js), with a
// button to go back. `live()`: whether the box shows the newest at all just now.
function follower(box, button, changed, live) {
  const stay = new Stay();
  let up = -Infinity, held = -1, finger = 0, pinned = -Infinity, again = 0, opened = false, finds = false;
  const left = () => box.scrollHeight - box.scrollTop - box.clientHeight;
  // (macOS lets a box spring past its end: that is no place to come back up from)
  const place = () => Math.min(box.scrollTop, box.scrollHeight - box.clientHeight);
  const lately = (when) => performance.now() - when < SWING_MS;
  // Only the reader leaves the newest. A move up right after new text, with no hand at work, is the
  // browser's: the box got shorter for a moment, or a place from before the text was put back.
  const readers = () => lately(up) || held >= 0 || finds || !lately(pinned);
  const f = {
    get on() { return stay.on; },
    set(on) { stay.on = on; if (on) { up = -Infinity; f.pin(); } f.show(); },
    pin() {
      if (!stay.on || !live()) return;
      if (lately(up)) { again ||= setTimeout(() => { again = 0; f.pin(); }, SWING_MS); return; }     // (not against the hand)
      if (left() > 0) box.scrollTop = box.scrollHeight;
      stay.last = place();
      pinned = performance.now();
    },
    // The page itself moves the box, not the reader.
    move(top) { box.scrollTop = top; stay.last = place(); },
    show() { button.hidden = stay.on && live(); changed(stay.on); },
  };
  const heard = (was) => { if (was !== stay.on) f.show(); };
  box.addEventListener("scroll", () => {
    const was = stay.on, top = place(), down = top > stay.last;
    if (was && live() && top < stay.last && !readers()) return f.pin();
    if (live()) stay.scrolled(top, box.scrollHeight, box.clientHeight); else stay.last = top;
    // (the end moves on while the reader comes down to it)
    if (!was && live() && (stay.on || (down && left() < AT_END))) f.set(true); else { heard(was); f.pin(); }
  });
  box.addEventListener("wheel", (e) => {
    if (e.ctrlKey || Math.abs(e.deltaY) <= Math.abs(e.deltaX)) return;       // (zoom, or sideways)
    up = e.deltaY < 0 ? performance.now() : -Infinity;
    // (at the end already the box does not move, and no scroll is heard)
    if (!stay.on && e.deltaY > 0 && live() && left() < AT_END) f.set(true);
  }, { passive: true });
  box.addEventListener("touchstart", (e) => { finger = e.touches[0].clientY; }, { passive: true });
  box.addEventListener("touchmove", (e) => {
    const y = e.touches[0].clientY;
    if (y !== finger) up = y > finger ? performance.now() : -Infinity;
    finger = y;
  }, { passive: true });
  document.addEventListener("keydown", (e) => { if (KEYS_UP.includes(e.key) && !e.target.closest?.("input, textarea")) up = performance.now(); }, true);
  // (the browser's own search moves the box to what it finds, for as long as the reader is in its field and not in the page)
  document.addEventListener("keydown", (e) => { finds = e.key === "F3" || ((e.ctrlKey || e.metaKey) && ["f", "g"].includes(e.key.toLowerCase())); }, true);
  for (const kind of ["pointerdown", "focus"]) addEventListener(kind, (e) => { if (e.type !== "focus" || e.target === window) finds = false; }, true);
  // (the scroll bar; the middle button goes on after it is let go, until the next press)
  document.addEventListener("pointerdown", (e) => { held = box.contains(e.target) ? e.button : -1; }, true);
  for (const kind of ["pointerup", "pointercancel", "pointermove"])
    document.addEventListener(kind, (e) => { if (!e.buttons && held !== 1) held = -1; }, true);
  // Text being marked in the box stays under the pointer.
  document.addEventListener("selectionchange", () => {
    const s = document.getSelection();
    if (stay.on && s && !s.isCollapsed && s.anchorNode && box.contains(s.anchorNode)) { stay.on = false; f.show(); }
  });
  box.addEventListener("load", () => f.pin(), true);            // (a picture that takes its room late)
  new ResizeObserver(() => f.pin()).observe(box);
  // What stands in the box grows in place too. What the reader opened there stays under the pointer.
  box.addEventListener("click", () => { opened = true; }, true);
  const inside = new ResizeObserver(() => { if (!opened) f.pin(); opened = false; });
  for (const node of box.children) inside.observe(node);
  return f;
}

// ---------------------------------------------------------------- the stream

const minute = (ts) => clock(ts).slice(0, 5);

// What an entry is, in the words of the page.
function labelOf(item) {
  if (item.kind === "cut_reply") return "reply cut short";
  switch (item.group) {
    case "thinking": return "thinking";
    case "wrote": return "said to self";
    case "did": return "action";
    case "came_back": return item.error ? "a step went wrong" : "result";
    case "shown": return item.kind === "recall" ? "came up from memory" : "shown by harness";
    case "notes": return item.source === "self" ? "notes changed" : "notes changed from outside the run";
    case "journal": return "journal";
    case "records": return "harness record";
    case "mail": return item.kind === "mail_in" ? "your message" : "message from the model";
    default: return item.kind === "picture" ? "a picture with your message" : theOther(item.label || item.group);
  }
}

function headNode(item) {
  return el("div", { class: "head" },
    el("span", { class: "time", title: when(item.ts), text: minute(item.ts) }), el("span", { class: "label", title: writerOf(item) ? labelOf(item) : null, text: labelOf(item) }),
    item.group === "mail" && el("span", { class: "mail-words" }, mailWords(item)),
    el("span", { class: "num", text: item.id ? `item ${item.id}` : "now" }),
    S.info?.bookmarks && (item.id ? markButton(item.id) : el("span", { class: "mark" })));
}

const RESULT_LINES = 6;                    // of a result, before a click shows the whole of it
function toolPreview(node, item) {
  const action = item.group === "did", [said, about] = action ? stepSaid(item) : [];
  const label = action ? "exact request" : "whole result";
  const rows = item.text.split(/\r\n?|\n/), partial = action || item.cut || rows.length > RESULT_LINES;
  const line = el("div", { class: action ? "line said-step" : "line" },
    ...(action ? [el("span", { text: about ? `${said}: ` : said }), about && el("span", { class: item.tool === "shell" ? "code" : "about", text: about })] : [rows.slice(0, RESULT_LINES).join("\n") + (partial ? "\n…" : "")]));
  const btn = el("button", { class: action ? "more exact" : "more", type: "button", text: label,
    hidden: !partial, "aria-expanded": "false" });
  const full = el("pre", { class: "body", hidden: true });
  node.append(line, btn, full);
  btn.addEventListener("click", async () => {
    const open = full.hidden;
    btn.disabled = true;
    try {
      if (open) await expandText(item);
      full.textContent = open ? item.text : "";
      full.hidden = !open;
      line.hidden = open && !action;                    // (the request stands under its plain words, a result in place of its beginning)
      btn.setAttribute("aria-expanded", String(open));
      btn.textContent = open ? "hide" : label;
    } catch (e) { btn.textContent = `${label}: ${e.message}. Retry`; }
    finally { btn.disabled = false; }
  });
}

function itemNode(item) {
  // The item may have been pending when an older page was sampled.
  if (item.kind === "mail_out" && item.delivery === "pending") pendingMail.add(item.id);
  if (item.group === "mail" && !mailKnown.has(item.id)) wantMail(item.id);
  const node = el("div", { class: `item g-${item.group} k-${item.kind}` + (item.error ? " error" : "") + writerOf(item),
                           "data-id": item.id });
  const action = item.group === "did";
  if (item.group === "mail") node._mail = item;
  if (writerOf(item)) node._between = item;
  node.append(headNode(item));
  if (action || item.group === "came_back") {
    toolPreview(node, item);
  } else if (item.kind === "picture" && item.pictures) {
    // (the picture itself says it all)
  } else if (item.group === "shown") {
    node.append(folded(item, item.fold ? 1 : 3));
  } else {
    node.append(folded(item, item.group === "thinking" ? 14 : item.group === "notes" ? 3 : item.group === "mail" ? 400 : 24, item.kind === "mail_in" && "bubble"));
  }
  if (item.cut_off) node.append(el("div", { class: "small muted", text: "Interrupted here" }));
  if (item.pictures) node.append(thumbs(item));
  if (item.group === "mail" && S.info?.files) node.append(el("div", { class: "mail-files" }, ...messageFiles(item)));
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
  if (signs(item)) return signEntry(prev, item);
  if (isStep(item) && !stepsAlone()) return stepsEntry(prev, item);
  const entry = el("div", { class: "entry" }, ...dividers(prev, item), itemNode(item));
  entry._item = entry._end = item;
  return entry;
}

// A fault, a stop and a message are never left out without a sign: what the filter hides of them stands in one line at
// its place, however many come one after the other, and a press shows them.
const SIGNS = ["faults", "stops", "mail"];
const signs = (item) => !shows(item) && SIGNS.includes(item.sort);
function signWords(items) {
  const many = (test, one, more) => { const n = items.filter(test).length; return n > 1 ? more(num(n)) : n ? one : ""; };
  const stop = items.findLast((item) => item.sort === "stops");
  return [many((i) => i.kind === "mail_in", "Your message", (n) => `${n} messages from you`), many((i) => i.kind === "mail_out", "A message to you", (n) => `${n} messages to you`),
    many((i) => i.group === "other_model", theOther("A message to or from the other model"), (n) => theOther(`${n} messages to or from the other model`)),
    many((i) => i.sort === "faults", "A step went wrong", (n) => `${n} steps went wrong`), stop && (stop.event ? eventWords(stop.event) : "A stop")].filter(Boolean).join(" · ");
}
function signEntry(prev, item) {
  const words = el("span", {}), time = el("span", { class: "time" });
  const entry = el("div", { class: "entry" }, ...dividers(prev, item), el("div", { class: "sign" }, time, words, el("span", { text: "Left out by the filter" }),
    el("button", { type: "button", class: "small-button quiet", text: "Show", onclick: () => jumpTo(entry._end.id) })));
  entry._signs = { items: [], words, time };
  addSigns(entry, [item]);
  return entry;
}
function addSigns(entry, items, before = false) {
  const { words, time } = entry._signs, all = entry._signs.items = before ? [...items, ...entry._signs.items] : [...entry._signs.items, ...items];
  entry._item = all[0];
  entry._end = all.at(-1);
  words.textContent = signWords(all);
  time.textContent = minute(entry._end.ts);
}

function entries() { return $("entries"); }

// The entries of the archive in the stream, each with its first and its last item; one still being written
// (`_live`) has none yet.
function firstEntry() { let n = entries().firstElementChild; while (n && !n._item) n = n.nextElementSibling; return n; }
function lastEntry() { let n = entries().lastElementChild; while (n && !n._item) n = n.previousElementSibling; return n; }
function firstLive() {
  let found = null;
  for (let n = entries().lastElementChild; n && n._live; n = n.previousElementSibling) found = n;
  return found;
}

const STEP_SORTS = new Set(["did", "came_back", "web", "screen"]);
// (a step being written is not known by its kind yet)
const shows = (item) => !S.sorts || (item.kind === "call" ? [...S.sorts].some((sort) => STEP_SORTS.has(sort)) : S.sorts.has(item.sort || item.group));
// Steps chosen alone are what one wants to read: each stands open, without a line over it.
const stepsAlone = () => !!S.sorts?.size && [...S.sorts].every((sort) => STEP_SORTS.has(sort));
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
  if (part > 0 && !(S.stay.on && atNewest())) S.stay.move(n.offsetTop + part * n.offsetHeight);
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
  if (mark && mark.isConnected) S.stay.move(before + mark.offsetTop);
  return mark;
}

function bounds() {
  const first = firstEntry(), last = lastEntry();
  if (first) S.loadedMin = first._item.id;
  if (last) S.loadedMax = last._end.id;
}

// The items in the stream now, folded ones too. What is far from the reader goes when there are too many entries or items.
const MAX_ITEMS = 8000, here = new Set();
function dropEntry(entry) {
  for (const item of (entry._steps || entry._signs)?.items || [entry._item]) if (item) here.delete(item.id);
  entry.remove();
}

// (into the line before it: a step to steps, a sign to signs)
const joins = (last, item) => (last?._signs ? signs(item) : last?._steps && !signs(item) && goesWithSteps(item)) && together(last._end, item);
function appendItems(items) {
  const box = entries();
  keepPlace(() => {
    for (const item of items) {
      if (here.has(item.id)) continue;
      if (adopted(item)) { here.add(item.id); continue; }
      if (!shows(item) && !signs(item)) continue;
      here.add(item.id);
      const last = lastEntry(), next = last?.nextElementSibling;
      if (joins(last, item) && (!next || next._live)) { (last._signs ? addSigns : addSteps)(last, [item]); continue; }
      box.insertBefore(entryNode(last ? last._end : null, item), firstLive());
      if (!S.stay.on) S.pendingNewer += 1;
    }
    while (S.stay.on && box.childElementCount > 1 && (box.childElementCount > MAX_ENTRIES || here.size > MAX_ITEMS)) { dropEntry(box.firstElementChild); S.atStart = false; }
  });
  bounds();
  showComing();
  // (read far back for a long time: what is new waits behind the button)
  if (!S.stay.on && atNewest() && tooMany()) { S.atEnd = false; dropLiveNodes(); }
  topLine();
  newerButton();
}
const tooMany = () => entries().childElementCount > 2 * MAX_ENTRIES || here.size > 2 * MAX_ITEMS;

function prependItems(items) {
  const box = entries();
  keepPlace(() => {
    const oldFirst = firstEntry(), frag = document.createDocumentFragment();
    let last = null;
    for (const item of items) {
      if (here.has(item.id)) continue;
      here.add(item.id);
      if (joins(last, item)) (last._signs ? addSigns : addSteps)(last, [item]);
      else { last = entryNode(last ? last._end : null, item); frag.append(last); }
    }
    box.prepend(frag);
    if (oldFirst && last) joinEntries(last, oldFirst);
    if (tooMany()) {
      dropLiveNodes();
      while (tooMany() && box.childElementCount > 1) dropEntry(box.lastElementChild);
      S.atEnd = false;
    }
  });
  bounds();
  topLine();
  newerButton();
}

const NOTHING_CHOSEN = "Nothing is chosen to be shown. Only a message, a fault or a stop has its line.";
function topLine() {
  const begins = S.atStart && ($("coming").hidden || entries().childElementCount);
  setText("stream-top", S.sorts?.size === 0 ? NOTHING_CHOSEN : begins ? "Beginning of the run" : (S.loadedMin ? "Scroll up for more." : ""));
}

// What there is to say while nothing new can come yet: that a run is being started, or was not, and of one with
// nothing in it how it stands.
function coming() {
  const at = S.starting, st = S.status, name = Half.whose ? Half.whose[0].toUpperCase() + Half.whose.slice(1) : S.info.name;
  if (S.mode === "search" || !st) return null;
  // (one that did not start is no news any more once it works)
  if (at && at.what !== "trash" && (at.state === "working" || !(st.running && startsHere())))
    return { title: ["working", "done"].includes(at.state) ? `${at.name} is starting` : `${at.name} did not start`, start: at };
  if (noRun() || S.mode !== "stream" || !S.atStart || entries().childElementCount) return null;
  const { words, why } = headline(st);
  if (words.startsWith("Starting")) return { title: `${name} is starting`, words: "What it thinks and does appears here." };
  if (st.running) return null;
  return { title: st.state === "never_started" ? `${name} has not been started yet` : name, words: st.state === "never_started" ? "" : `${words}. ${why}` };
}

// Whether the reader has that before them now.
const comingSeen = () => $("drawer").hidden && !Half.hidden && !!coming() && (noRun() || S.view === "stream" && S.stay.on && atNewest());

function showComing() {
  const box = noRun() ? document.querySelector("#large > .no-run-words") : $("coming"), say = coming(), is = JSON.stringify(say);
  if (!box || box._is === is) return;
  box._is = is;
  const nodes = say ? [el("h3", { text: say.title }), say.start && startSteps(say.start), say.words && el("p", { class: "muted", text: say.words })].filter(Boolean) : noRun() ? [...noRunNodes()[0].children] : [];
  keepPlace(() => { box.hidden = !nodes.length; box.replaceChildren(...nodes); });
  if (S.mode === "stream") topLine();
}

function newerButton() {
  const n = S.pendingNewer;
  setText("newer-words", n ? `${num(n)} new` : "Newest");
  $("newer").hidden = S.mode === "stream" ? S.atEnd && S.stay.on : !n;
}

function groupsParam() { return S.sorts ? `&groups=${[...new Set([...S.sorts, ...SIGNS])].join(",")}` : ""; }

// Every replacement owns its continuations, including scroll pages. A newest
// request covers a fixed interval. Keep arrivals beyond that interval until it returns.
function beginView(query = "") {
  const view = S.navigation = { query };
  dropLiveNodes();
  S.mode = "loading";
  S.loadedMin = S.loadedMax = null;
  S.pendingNewer = 0;
  entries().replaceChildren();
  here.clear();
  setText("stream-top", "Loading…");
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
      page = await api(`/api/items?before=${through + 1}${groupsParam()}`, 10000);
    } catch {
      if (view !== S.navigation) return;
      setText("stream-top", "No answer yet. Trying again…");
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
    if (nearTop()) loadOlder();
    return;
  }
}

// A page of a hundred items can fold into a few lines: pages are read until there is something to scroll through,
// but only so many in a row.
const PAGES_IN_A_ROW = 20;
const nearTop = () => $("stream").scrollTop < 200;
const nearEnd = () => $("stream").scrollHeight - $("stream").scrollTop - $("stream").clientHeight < AT_END;

async function loadOlder() {
  const view = S.navigation;
  if (view.older || S.atStart || S.loadedMin === null || S.mode !== "stream") return;
  view.older = true;
  try {
    for (let pages = 0; pages < PAGES_IN_A_ROW; pages++) {
      const before = S.loadedMin, page = await api(`/api/items?before=${before}${groupsParam()}`, 10000);
      if (view !== S.navigation || before !== S.loadedMin) return;
      if (page.items.length < 100) S.atStart = true;
      prependItems(page.items);
      if (S.atStart || !nearTop()) return;
    }
  } catch (e) { if (view === S.navigation) setText("stream-top", e.message); }
  finally { view.older = false; }
}

// `reader`: the reader came down to the end, so where nothing newer is left the stream follows again.
async function loadNewerPage(reader) {
  const view = S.navigation;
  if (S.atEnd || S.loadedMax === null || view.newer || S.mode !== "stream") return;
  view.newer = true;
  try {
    for (let pages = 0; pages < PAGES_IN_A_ROW; pages++) {
      const through = S.lastId, after = S.loadedMax, page = await api(`/api/items?after=${after}${groupsParam()}`, 10000);
      if (view !== S.navigation || after !== S.loadedMax || S.atEnd) return;
      S.stay.set(false);
      appendItems(page.items);
      S.pendingNewer = 0;
      if ((!page.items.length && through === S.lastId) || S.loadedMax >= S.lastId) { S.atEnd = true; drawLive(); }
      if (reader && S.atEnd && nearEnd()) S.stay.set(true);
      newerButton();
      if (S.atEnd || !nearEnd()) return;
    }
  } catch (e) { if (view === S.navigation) setText("newer-words", "Update failed · Newest"); }
  finally { view.newer = false; }
}

async function jumpTo(id) {
  Halves.bring(Half);
  showView("stream");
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
  const node = findItem(id);
  if (!node && S.sorts && await alsoShow(id)) return jumpTo(id);
  // (an entry taller than the stream begins at its top, so that its time, kind and number are seen)
  if (node) { node.classList.add("hit"); node.scrollIntoView({ block: node.offsetHeight > $("stream").clientHeight ? "start" : "center" }); }
  if (nearTop()) loadOlder();
  if (nearEnd()) loadNewerPage();
}

// One that the filter leaves out is wanted after all: its group is ticked again.
async function alsoShow(id) {
  let item;
  try { item = await api(`/api/item?id=${id}`, 10000); } catch { return false; }
  if (shows(item)) return false;
  chooseSorts([...S.sorts, item.sort || item.group]);
  Half.other?.filterBy([...filtersOf(S.sorts)]);                         // (one filter for both)
  return true;
}

function onNewItems(items) {
  if (!items.length) return;
  if (S.navigation?.arrivals) S.navigation.arrivals.push(...items);
  else if (atNewest()) {
    // Playback can release a whole poll after Newest has already loaded the
    // tail of that interval. Its earlier rows belong on the Older page.
    const covered = Math.max(S.navigation.through || 0, S.loadedMax || 0);
    appendItems(items.filter((item) => item.id > covered));
  } else { items.forEach(adopted); S.pendingNewer += items.filter((item) => signs(item) || (shows(item) && !goesWithSteps(item))).length; newerButton(); }
  for (const item of items) if (["mail_out", "peer_out"].includes(item.kind)) deliveryChanged(item);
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
    const node = entries().querySelector(`.item[data-id="${Number(item.id)}"]`), mail = node?._mail;
    if (mail) { mail.delivery = item.delivery; showMailWords(item.id); }
    const label = item.kind === "peer_out" && node?.querySelector(".label");
    if (label) { if (node._between) Object.assign(node._between, { delivery: item.delivery, label: item.label }); label.textContent = label.title = labelOf(item); }
  }
  if (item.delivery === "sent" && item.kind === "mail_out") notify("New message", item.text.slice(0, 140), "mail" + item.id, "messages");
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
  let count = 0, left = 0, before;
  const more = historyButton("Earlier results", true, async () => {
    await page();
    return before;
  });
  async function page() {
    const res = await api(`/api/search?q=${encodeURIComponent(q)}${before ? "&before=" + before : ""}`, 10000);
    if (view !== S.navigation) return;
    count += res.items.length;
    before = res.more && res.items.at(-1)?.id;
    const asked = `“${q.length > 80 ? q.slice(0, 80) + "…" : q}”`;
    label.textContent = (count ? `${count} shown${before ? " (more available)" : ""} for ${asked}, newest first` : `Nothing found for ${asked}`) +
      (res.words_cut ? " · only the first 16 words searched" : "") + ((left += res.items.filter((item) => !shows(item)).length) ? ` · ${num(left)} of them the filter leaves out` : "");
    for (const item of res.items) {
      const node = itemNode(item);
      if (!shows(item)) node.append(el("div", { class: "small muted", text: `Left out by the filter now: ${filterOf(item.sort || item.group)}` }));
      node.prepend(el("div", { class: "hit-day small muted" }, Half.whose && el("span", { class: "tag", text: Half.label }), el("span", { text: day(item.ts) })));
      node.append(el("div", {}, el("button", { class: "more", type: "button", text: "Show in Messages", onclick: () => jumpTo(item.id) })));
      box.insertBefore(node, more);
    }
    more.hidden = !before;
    setText("stream-top", "");
  }
  box.replaceChildren(label, el("button", { type: "button", text: "Back to Messages", onclick: endSearch }), more);
  $("stream").scrollTop = 0;
  more.hidden = true;
  try { await page(); }
  catch (e) { if (view === S.navigation) setText("stream-top", e.message); }
}
// (one search for both of two models)
const searchAll = (q) => { for (const half of Halves.parts()) half.search(q); };
function endSearch() {
  $("search").value = "";
  loadNewest();
  if (Half.other?.S.mode === "search") Half.other.loadNewest();
}

// What is shown, in seven groups over the kinds the PC knows, and quick picks over them. Kept in this browser, as kinds: a
// choice of single kinds from before turns on the whole group of each.
const FILTERS = [
  ["Messages", "Messages between you and the model, and the files sent with them.", ["mail", "files"]],
  ["Thinking", "What the model thinks while it prepares a reply.", ["thinking"]],
  ["Said to self", "What the model wrote without sending it to you.", ["wrote"]],
  ["Notes", "Changes to the model's notes.", ["notes"]],
  ["Journal", "The text the model saves for its next context.", ["journal"]],
  ["Actions", "What the model did and what came back: commands, web pages, its screen.", ["did", "came_back", "web", "screen"]],
  ["Harness records", "What the harness told the model or recorded: the time, stops and starts, faults.", ["shown", "records", "faults", "stops"]],
];
// (a kind this page does not know is one of the harness's)
const filterOf = (sort) => (FILTERS.find(([, , sorts]) => sorts.includes(sort)) || FILTERS.at(-1))[0];
const filtersOf = (sorts) => new Set([...(sorts || S.info.sorts)].map(filterOf));
// (the choice is made; what stands in the stream is read again by who asked)
function chooseSorts(sorts) {
  const all = S.info.sorts, chosen = filtersOf(sorts.filter((sort) => all.includes(sort)));
  S.sorts = all.every((sort) => chosen.has(filterOf(sort))) ? null : new Set(all.filter((sort) => chosen.has(filterOf(sort))));
  store.set("sorts", S.sorts && [...S.sorts]);
  filterWords();
}

function filterBy(names) {
  chooseSorts(S.info.sorts.filter((sort) => names.includes(filterOf(sort))));
  if (S.mode === "search") search(S.navigation.query); else loadNewest();
}

function setupFilters() {
  const box = $("filters"), all = S.info.sorts, there = filtersOf(all), shown = [], picks = [["All", [...there]], ["Messages only", ["Messages"]]];
  const draw = (names) => { for (const half of Halves.parts()) half.filterBy(names); };
  const tick = ([name, about]) => {
    const input = el("input", { type: "checkbox", onchange: () => draw([...there].filter((one) => (one === name ? input.checked : filtersOf(S.sorts).has(one)))) });
    shown.push((now) => { input.checked = now.has(name); });
    return el("div", { class: "with-info" }, el("label", {}, input, ` ${name}`), infoButton(name, name === "Messages" && Half.twin ? "Messages between you and the model or between the two models, and the files sent with them." : about));
  };
  box.append(el("div", { class: "picks" }, ...picks.map(([words, names]) => {
    const button = el("button", { type: "button", class: "small-button", text: words, onclick: () => draw(names) });
    shown.push((now) => button.setAttribute("aria-pressed", String(names.length === now.size && names.every((name) => now.has(name)))));
    return button;
  })), ...FILTERS.filter(([name]) => there.has(name)).map(tick));
  S.showFilters = () => { const now = filtersOf(S.sorts); for (const show of shown) show(now); };
  chooseSorts(store.get("sorts", null) || all);
}

// Something left out is said on the button itself: the choice is remembered, and easily forgotten.
function filterWords() {
  S.showFilters?.();
  const some = S.sorts ? `${filtersOf(S.sorts).size} of ${filtersOf().size}` : "";
  setText("filter-count", some);
  $("filter-box").classList.toggle("on", !!some);
  $("filter-box").firstElementChild?.setAttribute("aria-label", some ? `Filter: ${some} shown` : "Filter");
}
