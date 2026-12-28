// Where one is: the list on the left, the pages behind it and what is unfinished on one of them.
"use strict";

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
  const handle = $("sidebar-resize"), edge = $("sidebar-edge"), initial = 236, min = 180;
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
  const edge = $("sidebar-edge"), dock = $("dock");
  // (Help keeps its place at the bottom, whether the text box is there or not)
  new ResizeObserver(() => document.documentElement.style.setProperty("--dock", `${dock.offsetHeight}px`)).observe(dock);
  new ResizeObserver(() => document.documentElement.style.setProperty("--strip", `${$("strip").offsetHeight}px`)).observe($("strip"));
  let desktopOpen = store.get("sidebar", true) !== false, hover;
  const cancelDrag = setupSidebarResize(compact, pin, display);
  function display(open, peek = false) {
    clearTimeout(hover);
    sidebar.className = peek ? "peek" : "";
    sidebar.hidden = !open;
    backdrop.hidden = !open || !compact.matches;
    toggle.setAttribute("aria-expanded", String(open));
    nameToggle();
    if (!backdrop.hidden || peek) seenEdges.clear();
    else lookForSeen();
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
        display(false);
    if (restore) toggle.focus();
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
  toggle.addEventListener("click", () => {
    cancelDrag();
    const open = sidebar.hidden || sidebarPreview();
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
      if (sidebarPreview() || !backdrop.hidden) display(false);
      openPlace(button.dataset.place);
      if (button.dataset.place === "live") $(`tab-${S.view}`).focus();
    });
  });
  return dismiss;
}

// The six places of the list on the left and the pages inside each, in their order. A page that this run or this
// program does not have is not offered.
const PLACES = {
  live: { title: "Live view", pages: {} },
  runs: { title: "Run Management", pages: { runs: "Runs", prompts: "Prompts", templates: "Templates", models: "Models", peer: "Other AI" } },
  history: { title: "History", pages: { timeline: "Timeline", notes: "Notes", journal: "Journal", bookmarks: "Bookmarks", egress: "Websites", alarms: "Alarms", training: "Training data" } },
  health: { title: "Health", pages: { health: "Overview", alerts: "Alerts", load: "PC load", storage: "Storage", details: "Technical details" } },
  statistics: { title: "Statistics", pages: { statistics: "This run", compare: "All runs" } },
  settings: { title: "Settings", pages: { look: "Appearance", notices: "Notifications", devices: "Devices", dictation: "Dictation", folder: "Storage folder", program: "Application" } },
  help: { title: "Help", pages: { help: "Help" } },
};
const OFFERED = {
  prompts: () => hasRuns(),
  templates: () => hasRuns(),
  models: () => hasRuns(),
  bookmarks: () => !!S.info.bookmarks,
  egress: () => S.info.live && S.info.world === "vm",
  // (only at the PC: the PC gives it to no other device)
  training: () => !S.info.afar,
  compare: () => hasRuns(),
  peer: () => S.info.live,
  folder: () => !!S.info.app,
  help: () => !!S.info.help,
  dictation: () => !!S.dictation,
};
// These tell of the open run only.
const OF_THE_RUN = new Set(["peer", ...["history", "health"].flatMap((place) => Object.keys(PLACES[place].pages))]);
// (the question about a tool call has a page of its own and no tab: it is there only while one waits)
const placeOf = (page) => Object.keys(PLACES).find((place) => Object.hasOwn(PLACES[place].pages, page)) || "runs";
const offered = (page) => !OFFERED[page] || OFFERED[page]();
const pagesOf = (place) => Object.keys(PLACES[place].pages).filter(offered);

function detailVisible(tab) {
  return !$("drawer").hidden && S.tab === tab;
}

function currentPage(button) {
  const previous = document.querySelector("#sidebar [aria-current]");
  if (previous === button) return;
  previous?.removeAttribute("aria-current");
  button.setAttribute("aria-current", "true");
  if (!$("sidebar").hidden) button.scrollIntoView({ block: "nearest" });
}

// Health opens at what is not read yet, every other place at its first page.
function openPlace(place) {
  if (place === "live") return $("drawer").hidden ? null : closeDrawer();
  return openDrawer(place === "health" && S.unread ? "alerts" : pagesOf(place)[0]);
}

// One page over the Live view, which goes on behind it and keeps its place.
function openDrawer(tab) {
  const from = document.activeElement;                                 // (closing it goes back there)
  if (!$("drawer").contains(from)) S.drawerFrom = from?.matches("button") && !$("sidebar").contains(from) ? from : null;
  $("drawer").hidden = false;
  $("large").inert = true;
  showTab(tab || S.tab);
  $("panel").focus();
}
function closeDrawer() {
  $("drawer").hidden = true;
  $("large").inert = false;
  currentPage($("sidebar-live"));
  // (back to what opened it, else to the list's first entry, else, the list being closed, to what opens it)
  const from = S.drawerFrom?.isConnected && !S.drawerFrom.disabled && showing(S.drawerFrom) ? S.drawerFrom : null;
  (from || (showing($("sidebar-live")) ? $("sidebar-live") : $("sidebar-toggle"))).focus();
  S.stay?.pin();
  lookForSeen();
}

// The pages of one place, as tabs.
function showPages(place, tab) {
  const row = $("pages"), pages = pagesOf(place);
  if (S.pagesOf !== place) {
    S.pagesOf = place;
    row.replaceChildren(...pages.map((page) => el("button", { role: "tab", type: "button", id: `page-${page}`, "data-page": page, "aria-controls": "panel",
      onclick: () => showTab(page) }, PLACES[place].pages[page], el("span", { id: `${page}-unsaved`, class: "unsaved" }))));
    showUnsaved();
  }
  row.hidden = pages.length < 2;
  for (const button of row.children) {
    const on = button.dataset.page === tab;
    button.setAttribute("aria-selected", String(on));
    button.tabIndex = on || (!pages.includes(tab) && button === row.firstElementChild) ? 0 : -1;
    if (on && showing(button)) button.scrollIntoView({ block: "nearest", inline: "nearest" });
  }
}

// Where a page stands: its place in the list on the left, that place's title, and its tab.
function standsAt(tab) {
  const place = placeOf(tab);
  S.tab = tab;
  currentPage(document.querySelector(`#sidebar [data-place="${place}"]`));
  setText("drawer-title", PLACES[place].title);
  showPages(place, tab);
  $("drawer-info").replaceChildren(...(PAGE_INFO[tab] ? [infoButton(PLACES[place].pages[tab] || PLACES[place].title, PAGE_INFO[tab])] : []));
  return S.tabAsked = {};                           // (a slow answer for a page left since is not shown)
}
// A page that puts itself there from elsewhere stands under its own tab.
function underTab(tab) { if (S.tab !== tab) standsAt(tab); }

async function showTab(tab, refresh = false) {
  const panel = $("panel"), at = refresh ? panel.scrollTop : 0, asked = standsAt(tab);
  Tip.hide();
  if (!refresh) panel.replaceChildren(el("div", { class: "muted", text: "…" }));
  let nodes;
  try { nodes = noRun() && OF_THE_RUN.has(tab) ? noRunNodes() : await PANELS[tab](); }
  catch (e) { nodes = [el("div", { class: "problem", text: e.message })]; }
  if (asked === S.tabAsked && nodes) { panel.replaceChildren(...nodes); panel.scrollTop = at; }      // (no nodes: it has put itself there)
}

// A part of a page that is read by itself, so that one that cannot be read leaves the others standing.
function part(title, read) {
  const body = el("div", {}, el("p", { class: "muted", text: "…" }));
  read().then((nodes) => body.replaceChildren(...nodes), (e) => body.replaceChildren(el("p", { class: "problem", text: e.message })));
  return el("section", { class: "part" }, title && el("h3", {}, ...[title].flat()), body);
}

// Keep unfinished edits in this tab across drawer changes.
function warnDraft(e) {
  e.preventDefault();
  e.returnValue = true;
}

const EDITORS = ["runEditor", "promptEditor", "markEditor", "plannedEditor"];
const openEditors = () => EDITORS.map((name) => S[name]).filter(Boolean);
const hasEdits = () => openEditors().length > 0;

function rememberEdit(form, type) {
  if (S[type + "Editor"] === form) return;
  S[type + "Editor"] = form;
  if (form) watched.add(form);
  if (hasEdits()) addEventListener("beforeunload", warnDraft);
  else removeEventListener("beforeunload", warnDraft);
  showUnsaved();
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

// A tab says that something on its page is typed and not saved.
const UNSAVED = { runs: ["runEditor", "plannedEditor"], prompts: ["promptEditor"] };
function showUnsaved() {
  for (const [page, editors] of Object.entries(UNSAVED)) {
    const mark = $(`${page}-unsaved`);
    if (mark) mark.textContent = editors.some((name) => S[name]) ? " · not saved" : "";
  }
}

// What a page is, where its name does not say it: behind the "i" beside its title.
const PAGE_INFO = {
  health: "What the harness and the PC say about this run now, in plain words.",
  load: "Now: from the latest samples of the run. Earlier: the last one recorded, now old. Power is for all graphics cards together, temperature is the hottest one.",
  journal: "One entry for each context, newest first: the text the model saved for the next one. Open one to read it. A count that was not recorded is said to be so, never given as zero.",
  timeline: "Main events in their order, newest first. Open one to see it at its place in the Live view.",
  bookmarks: "Your bookmarks and private notes, newest first. They are kept with this run, are in no export, and the model is never told of them.",
  details: "For finding faults. It shows only what was recorded: a process ended by force can leave the same record as one that ended by itself.",
  notes: "The model's own notes file, every version of it.",
  statistics: "Counted from what was recorded of the open run, in the time zone of this device. A run made from a copy counts what it took over too. Replies that were cut off are not counted.",
  compare: "Every run that was started and is not in the trash.",
  storage: "Sizes are the ones measured last while the run worked. Nothing is measured when this page is opened.",
  training: "The text of this run as files. It is made and downloaded at this PC only, and the model is never told of it. It works while the run goes on.",
  peer: "Lets the AI of the open run write to an AI in another harness, and shows all that both wrote. It is off until both owners have said yes.",
  egress: "Every connection made from the model's computer, and every refused attempt that names where it was going, newest first.",
  look: "For this device only. It is kept in this browser.",
  notices: "For this device only.",
};

// What each page shows: every part of the page adds its own. One that places itself gives no nodes.
const PANELS = {};
