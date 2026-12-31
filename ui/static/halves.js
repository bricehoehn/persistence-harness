// The Live view of a run with two models: all that belongs to one model stands there twice, one half for each, beside
// each other or one at a time. The files of the Live view work for one half: the one `Half` names. With one model there
// is only this one, it is the whole page, and nothing of `Halves` shows. The other half is second.js.
"use strict";

// `whose`: as it is called in a sentence. `label`: as it stands alone. Both only on the owner's screen.
const Half = { run: "", whose: "", label: "", place: 0, hidden: false, root: null, boxes: [], twin: null, other: null,
  find: (id) => document.getElementById(id) };

// The notices that tell of one of the two.
const HALF_CARDS = ["power-said", "alert", "pc-error", "fact-note", "door-problem", "planned-note", "quiet-note", "repeat-note"];

// Both halves have the same ids inside: a half finds its own first, then what the page has once, never what is the other's.
function finderOf(half) {
  return (id) => {
    const name = `#${CSS.escape(id)}`;
    for (const box of half.boxes) { const found = box.id === id ? box : box.querySelector(name); if (found) return found; }
    const found = document.getElementById(id), theirs = (node) => half.twin.boxes.some((box) => box.contains(node));
    return !found || !theirs(found) ? found : [...document.querySelectorAll(name)].find((node) => !theirs(node)) || null;
  };
}

// What an element names by an id is meant in its own half.
function tieInside(root) {
  for (const [name, property] of [["aria-controls", "ariaControlsElements"], ["aria-describedby", "ariaDescribedByElements"]]) {
    for (const node of root.querySelectorAll(`[${name}]`)) {
      const inside = node.getAttribute(name).split(" ").map((id) => root.querySelector(`#${CSS.escape(id)}`)).filter(Boolean);
      if (!inside.length) continue;
      node.removeAttribute(name);
      if (property in node) node[property] = inside;
    }
  }
}

const Halves = {
  both: [Half], pages: Half, ready: null, choice: "both", last: 1, share: 0.5, startShown: 0,

  // The halves at work, each with what live() of app.js gives. (The other one counts once it is ready.)
  parts: () => (Half.other?.S.ready ? [live(), Half.other].sort((a, b) => a.Half.place - b.Half.place) : [live()]),
  of: (node) => (Half.other && Half.twin.boxes.some((box) => box.contains(node)) ? Half.other : live()),
  at: (half) => (Half.other?.Half === half ? Half.other : live()),
  kept: (name) => `two:${S.info.pair.id}:${name}`,

  // ---- once, before anything is wired

  build() {
    const { pair } = S.info, own = pair.members.find((one) => one.run === pair.here) || pair.members[0], other = pair.members.find((one) => one !== own);
    const twin = Half.twin = { ...Half, run: other.run, place: other.place, twin: Half };
    Half.place = own.place;
    this.both = own.place < other.place ? [Half, twin] : [twin, Half];
    this.choice = ["1", "2", "both"].includes(store.get(this.kept("shown"), "both")) ? store.get(this.kept("shown"), "both") : "both";
    this.last = store.get(this.kept("last"), 1) === 2 ? 2 : 1;
    const share = store.get(this.kept("share"), 0.5);
    this.share = share > 0 && share < 1 ? share : 0.5;
    document.body.classList.add("two");

    const strip = document.querySelector("#strip .power"), confirm = $("power-confirm");
    document.querySelector("#strip .who").append(el("div", { class: "small muted" }, $("observation-mark")));
    const power = el("div", { class: "cell power" }, $("power-start"), $("pc-continue"), $("power-stop"), confirm);
    const root = Half.root = el("section", { class: "half" }, el("div", { class: "half-head" },
      el("div", { class: "half-who" }, el("strong", { class: "half-name" }), $("status-line")), $("ctx"), power, $("checkpoint-open")),
    ...["cloud-line", "checkpoint-line", "away-banner", "screen-time", "view-box", "dock"].map((id) => $(id)));
    twin.root = root.cloneNode(true);
    for (const box of twin.root.querySelectorAll("textarea")) box.value = "";      // (text the browser put back is the first one's)
    const news = $("news"), cards = HALF_CARDS.map((id) => $(id)), theirs = cards.map((card) => card.cloneNode(true));
    // (Emergency stop and the notice about the connection are there once: the other half has its own out of sight)
    twin.root.append(el("div", { hidden: true }, $("connection").cloneNode(true), $("power-emergency").cloneNode(true)));
    news.append(...theirs);
    Half.boxes = [root]; twin.boxes = [twin.root, ...theirs];
    Half.cards = cards; twin.cards = theirs;
    tieInside(root); tieInside(twin.root);
    for (const half of this.both) half.find = finderOf(half);

    // (the question about the emergency stop stands at its button, those of one model in its half)
    document.addEventListener("click", (e) => {
      const from = e.target.closest?.("#power-emergency, #power-start, #power-stop");
      if (from?.id === "power-emergency") strip.append(confirm); else if (from && power.contains(from)) power.append(confirm);
    }, true);
    strip.prepend(el("button", { id: "both-start", type: "button", class: "primary", hidden: true, onclick: (e) => this.startAll(e) }),
      el("button", { id: "both-stop", type: "button", hidden: true, onclick: () => this.stopAll() }));
    this.frame = el("div", { class: "halves" }, this.both[0].root, this.splitter(), this.both[1].root);
    $("views-row").after(this.frame);
    $("filter-box").after(this.chooser());
    this.switch = segments("page-of", "Which of the two", [["1", ""], ["2", ""]], "1", (place) => this.turn(Number(place)));
    this.switch.hidden = true;
    $("drawer-info").after(this.switch);
    this.name(pair);
    this.show();
    addEventListener("resize", () => this.show());
  },

  // The files of the Live view once more, for the other half.
  async load() {
    await new Promise((done) => document.head.append(el("script", { src: "/static/second.js", onload: done })));      // (one that does not come: whole.js)
    Half.twin.other = live();
    Half.other = secondHalf(Half.twin);
    await Half.other.startOther().catch((e) => Half.other.setText("state", `This half could not start: ${e.message}`));
  },

  // The names are the owner's own, and can be given at any time.
  name(pair) {
    for (const half of this.both) {
      const { name } = pair.members.find((one) => one.place === half.place);
      half.label = name || String(half.place);
      half.whose = name || `model ${half.place}`;
      half.root.querySelector(".half-name").textContent = half.label;
      half.root.setAttribute("aria-label", half.label);
      for (const card of half.cards) card.dataset.whose = half.label;
      for (const node of document.querySelectorAll(`[data-half="${half.place}"]`)) node.textContent = half.label;
      this.switch.children[half.place - 1].querySelector("span").textContent = half.label;
    }
    for (const half of this.parts()) { half.S.info.pair = pair; if (half.S.ready) { half.writeTo(); half.sayNames(); } }
    this.words();
  },
  async nameAgain() {
    if (!Half.twin) return;
    try { const { pair } = await api("/api/life", 10000); if (pair) { this.name(pair); showName(); showTitle(); } } catch { /* the names stay as they were */ }
  },

  // ---- which of the two is seen

  // The choice stays "both" in a narrow window, where one is seen at a time: with room again both are there.
  shown() { return this.choice !== "both" ? [Number(this.choice)] : narrow() ? [this.last] : [1, 2]; },
  show(choice) {
    if (choice) {
      if (choice !== "both") this.last = Number(choice);
      if (choice === "both" || this.choice !== "both" || !narrow()) this.choice = String(choice);
      store.set(this.kept("shown"), this.choice);
      store.set(this.kept("last"), this.last);
    }
    const shown = this.shown(), is = shown.join();
    if (this.drawn === is) return;
    const first = this.drawn === undefined;
    this.drawn = is;
    this.steady(() => {
      this.frame.classList.toggle("one", shown.length < 2);
      for (const half of this.both) {
        half.hidden = !shown.includes(half.place);
        half.root.classList.toggle("off", half.hidden);
        half.root.inert = half.hidden;
      }
    });
    this.words();
    if (first) return;
    for (const half of this.parts()) {
      half.closeConfirm(false);
      half.seenEdges.clear();
      if (half.Half.hidden) continue;
      half.S.screenNow?.();
      half.writeTo();
      half.messageRoom();
      half.S.stay?.pin();
      half.lookForSeen();
    }
  },
  bring(half) { if (Half.twin && half.hidden) this.show(half.place); },

  // Changes the page without moving what is being read, in either half.
  steady(change, marks) {
    let go = change;
    for (const half of this.parts()) {
      if (!half.S.stay) continue;
      const inner = go;
      go = marks ? () => { marks.set(half, half.keepPlace(inner, marks.get(half))); } : () => half.keepReading(inner);
    }
    go();
  },
  around: (change) => (Half.other?.S.stay ? () => Half.other.keepPlace(change) : change),

  chooser() {
    const row = (value, words) => el("label", { class: value === "both" ? "both" : null }, el("input", { type: "radio", name: "shown", value, onchange: () => this.show(value) }),
      el("span", value === "both" ? { text: words } : { "data-half": value }));
    const box = el("details", { id: "chooser" }, el("summary", { class: "button" }, el("span", { id: "chosen" })),
      el("div", { id: "choices", role: "radiogroup", "aria-label": "Which model is shown" }, row("1"), row("2"), row("both", "Both")));
    // (a press on one closes the menu, the arrow keys go through them with it open)
    box.lastElementChild.addEventListener("click", (e) => { if (e.detail && e.target.closest("label")) box.open = false; });
    box.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.target.matches("input")) { e.preventDefault(); this.closeMenu(); } });
    box.addEventListener("toggle", () => { if (box.open) box.querySelector("input:checked")?.focus(); });
    document.addEventListener("click", (e) => { if (!box.contains(e.target)) box.open = false; });
    return box;
  },
  closeMenu() {
    const box = $("chooser");
    if (!box?.open) return false;
    box.open = false;
    box.firstElementChild.focus();
    return true;
  },
  words() {
    const box = $("chooser"), shown = this.shown(), words = shown.length > 1 ? "Both" : this.both[shown[0] - 1].label;
    if (!box) return;
    setText("chosen", words);
    box.firstElementChild.title = `Shown: ${words}`;
    box.firstElementChild.setAttribute("aria-label", `Shown: ${words}`);
    for (const input of box.querySelectorAll("input")) input.checked = input.value === (shown.length > 1 ? "both" : String(shown[0]));
  },

  splitter() {
    const handle = el("div", { id: "halves-resize", role: "separator", tabindex: "0", "aria-orientation": "vertical", "aria-label": "Width of the two halves",
      "aria-valuemin": 0, "aria-valuemax": 100, title: "Drag or use the arrow keys to resize. Double-click for the middle." });
    let drag = null;
    const least = () => Math.min(0.5, 300 / Math.max(1, this.frame.clientWidth - handle.offsetWidth));
    const draw = (share, marks) => {
      this.share = Math.max(least(), Math.min(1 - least(), share));
      const change = () => this.frame.style.setProperty("--share", String(this.share));
      if (marks) this.steady(change, marks); else this.steady(change);
      handle.setAttribute("aria-valuenow", String(Math.round(this.share * 100)));
      for (const half of this.parts()) half.writeTo();
    };
    const save = (share) => { draw(share); store.set(this.kept("share"), this.share); };
    handle.addEventListener("keydown", (e) => {
      const next = { ArrowLeft: this.share - 0.02, ArrowRight: this.share + 0.02, Home: 0, End: 1 }[e.key];
      if (next === undefined || drag) return;
      e.preventDefault();
      save(next);
    });
    handle.addEventListener("dblclick", () => save(0.5));
    handle.addEventListener("pointerdown", (e) => {
      if (drag || e.button !== 0) return;
      handle.setPointerCapture(e.pointerId);
      handle.dataset.dragging = "true";
      drag = { id: e.pointerId, x: e.clientX, share: this.share, frame: 0, marks: new Map() };
    });
    handle.addEventListener("pointermove", (e) => {
      if (drag?.id !== e.pointerId) return;
      drag.next = drag.share + (e.clientX - drag.x) / (this.frame.clientWidth - handle.offsetWidth);
      drag.frame ||= requestAnimationFrame(() => { if (drag) { drag.frame = 0; draw(drag.next, drag.marks); } });
    });
    for (const kind of ["pointerup", "pointercancel", "lostpointercapture"]) handle.addEventListener(kind, (e) => {
      if (drag?.id !== e.pointerId) return;
      const { share, next, frame } = drag;
      cancelAnimationFrame(frame);
      drag = null;
      delete handle.dataset.dragging;
      if (next !== undefined) { if (kind === "pointerup") save(next); else draw(share); }
    });
    handle.setAttribute("aria-valuenow", String(Math.round(this.share * 100)));
    requestAnimationFrame(() => this.frame.style.setProperty("--share", String(this.share)));
    return handle;
  },

  // ---- the pages that tell of one of the two: of the one that is chosen, with a switch over them

  aboutOne: (tab) => OF_THE_RUN.has(tab),
  open: (tab, half) => openDrawer(tab, half),
  shows(tab, half) { return !$("drawer").hidden && S.tab === tab && (!Half.twin || !this.aboutOne(tab) || this.pages === half); },
  panels(tab) { return Half.twin && this.aboutOne(tab) ? this.at(this.pages).PANELS : PANELS; },
  // (with both in view the first; Health the one that has something to say)
  chosen(place) {
    const shown = this.shown();
    if (!Half.twin) return Half;
    if (place === "health" && shown.length > 1 && !this.at(this.both[0]).S.unread && this.at(this.both[1]).S.unread) return this.both[1];
    return this.both[shown[0] - 1];
  },
  over(tab) {
    if (!Half.twin) return;
    this.switch.hidden = !this.aboutOne(tab);
    this.switch.choose(String(this.pages.place));
  },
  turn(place) {
    this.pages = this.both[place - 1];
    if (this.choice !== "both" || narrow()) this.show(place);
    showTab(S.tab);
  },

  // ---- both at once, at the top: one button while both stand alike, else one for each

  power() {
    if (!Half.twin || !$("both-start")) return;
    const halves = this.parts(), start = $("both-start"), stop = $("both-stop"), off = halves.filter((one) => !one.$("power-start").hidden), on = halves.filter((one) => !one.$("power-stop").hidden);
    const words = (what, some) => (some.length > 1 ? `${what} both` : some.length ? `${what} ${some[0].Half.label}` : what);
    if (start.hidden && off.length) this.startShown = performance.now();
    // (one that is only a moment behind the other needs no button of its own)
    start.hidden = !off.length || (!!on.length && off.every((one) => one.S.normal?.kind === "start" || one.S.status?.state === "starting" || startingNow()));
    stop.hidden = !on.length;
    start.disabled = off.some((one) => one.$("power-start").disabled);
    start.textContent = start.title = words("Start", off); stop.textContent = stop.title = words("Stop", on);
    this.off = off; this.on = on;
  },
  async startAll(e) {
    // (it comes where Stop stood: a press that was meant for that one starts nothing)
    if (e?.detail && performance.now() - this.startShown < 1500) return null;
    const halves = this.off;
    if (halves.some((one) => one.S.status?.awaiting_archive) && hasRuns()) return startOpen();
    if (halves.some((one) => one.S.status?.power?.emergency) && !await askFirst(halves[0].POWER.start.what(halves.length > 1), POWER.start.yes)) return null;
    return halves.forEach((one) => { one.followPower("start"); one.showPower(one.S.status); });
  },
  async stopAll() {
    const halves = this.on, computer = halves.some((one) => one.S.info.world === "vm");
    const what = halves.length < 2 ? halves[0].POWER.stop.what() : `Stop both? What they are writing may end first, for at most ${stopWaits()}. Then everything is saved`
      + `${computer ? " and their computers are shut down. What stands unsaved in a program there is lost." : "."} You can go on later with Start.`;
    if (!await askFirst(what, "", false, halves.length < 2 ? "Stop" : "Stop both")) return null;
    return halves.forEach((one) => { one.followPower("stop", true); one.showPower(one.S.status); });
  },
};
