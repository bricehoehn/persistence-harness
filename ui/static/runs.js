// Run Management, Runs: the list, a run's name, starting one or changing over to it, and the trash (ui/runs.py).
// One run's own page is run.js.
"use strict";

// (the application keeps the list, for this PC and every added device alike)
const hasRuns = () => !!S.info.app && S.info.live === true;
const readRuns = () => api("/api/runs", 20000);
const RUN_WORDS = { "not started": "Not started yet", stopped: "Stopped", running: "Running", starting: "Starting", stopping: "Stopping", "needs attention": "Needs attention" };
const RUN_DOTS = { running: "work", starting: "rest", stopping: "rest", "needs attention": "wrong" };
// What a refusal, or no answer at all, says to the user.
const refusal = (e) => (e.refused || e.answer ? e.message : "No answer from the PC. Check here before you try again.");
// (red is for what went wrong: not for what is so already, or has to wait for something else)
const isFault = (e) => !e.answer?.calm;

// ---- the name, large at the top left: a click changes it, also while the run works. The model is not told.

const canRename = () => hasRuns() && !noRun();
async function renameRun(name) {
  const wanted = name.trim();
  if (!wanted || [...wanted].length > 120) return "A name has 1 to 120 characters.";
  try {
    const { id, revision } = (await readRuns()).runs.find((row) => row.open);
    const saved = await post("/api/runs/save", { id, revision, settings: { name: wanted } }, 20000);
    (S.info.pair || S.info).name = saved.settings.name.value;         // (with a number, where another run has the name)
    showName();
    return `Renamed to ${runName()}.`;
  } catch (e) { return refusal(e); }
}
function setupName() {
  const button = $("life-name");
  button.addEventListener("click", () => {
    if (!canRename() || button.hidden) return;
    const input = el("input", { id: "name-field", type: "text", maxlength: 120, autocomplete: "off", "aria-label": "Run name", value: runName() });
    const said = el("div", { id: "name-said", class: "small problem", role: "alert" }), before = runName();
    let done = false;
    const close = (refocus) => { if (done) return; done = true; form.remove(); button.hidden = false; if (refocus) button.focus(); };
    const save = async (refocus) => {
      if (done || input.readOnly) return;
      if (input.value.trim() === before || !input.value.trim()) return close(refocus);
      input.readOnly = true;
      const words = await renameRun(input.value);
      input.readOnly = false;
      if (runName() !== before) return close(refocus);
      said.textContent = words;
      input.focus();
    };
    const form = el("form", { id: "name-form", onsubmit: (e) => { e.preventDefault(); return save(true); }, onkeydown: onEscape(() => close(true)) },
      input, el("button", { type: "submit", class: "primary small-button", text: "Save" }), said);
    input.value = runName();
    button.hidden = true;
    button.parentNode.insertBefore(form, button);
    input.focus();
    input.select();
    form.addEventListener("focusout", (e) => { if (!form.contains(e.relatedTarget) && !input.readOnly && !said.textContent) close(false); });
  });
}

// ---- the list

function lastUsed(ts) {
  if (!ts) return "";
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(ts * 1000).setHours(0, 0, 0, 0)) / 86400000);
  return `last used ${days <= 0 ? "today" : days === 1 ? "yesterday" : day(ts)}`;
}
const contextWords = (used, size) => (!size ? "" : used ? `${thousands(used)} of ${thousands(size)}` : `context ${thousands(size)}`);

// Start, or Switch where that leaves the open run for one that was started before.
const startWord = (row) => (row.open || !row.started || noRun() ? "Start" : "Switch");
// Why a button of this run is grey. What the page says already is not said twice.
const whyNot = (row) => [...new Set([row.cannot?.start, row.cannot?.trash])].filter((words) => words && words !== row.note).join(" ");
const TRASH_ABOUT = "It stays in Trash for 7 days, then it is permanently deleted.";

// Every run has the same buttons at the same places, whatever it does. One that cannot be used now is grey.
function runCard(row) {
  const dot = el("span", { class: "dot", "aria-hidden": "true" }), state = el("span", {}), steps = el("div");
  const facts = [row.model?.name, (row.pair || row.models === 2) && "2 models", contextWords(row.context_used, row.context_tokens), !row.open && lastUsed(row.last_used)].filter(Boolean);
  // (it goes on beside the open one: it can be opened, not started. While a start takes hold of it, it can be neither.)
  const works = !row.open && row.state === "running" && !!row.cannot?.start && !row.cannot.trash;
  const word = works ? "Open" : startWord(row), why = el("div", { class: row.state === "needs attention" ? "notice" : "small muted", text: works ? "" : whyNot(row) });
  const start = el("button", { type: "button", class: word === "Start" ? "run-start primary" : "run-switch", text: word, "aria-label": `${word === "Switch" ? "Switch to" : word} ${row.name}`,
    disabled: !works && !!row.cannot?.start, title: works ? "Shows it" : row.cannot?.start, onclick: () => startRun(row, works ? { start: false } : {}) });
  const trash = el("button", { type: "button", class: "run-to-trash", text: "Move to Trash", "aria-label": `Move ${row.name} to Trash`, disabled: !!row.cannot?.trash, title: row.cannot?.trash || TRASH_ABOUT, onclick: () => trashRun(row) });
  const note = row.note && el("div", { class: "small muted", text: row.note });
  const card = el("li", { class: `card run-card${row.open ? " open" : ""}` },
    el("div", { class: "card-head" }, dot, el("button", { type: "button", class: "card-name", text: row.name, title: "Its settings", onclick: () => showRun({ id: row.id }) }), row.open && el("span", { class: "tag", text: "Open" }),
      el("span", { class: "card-actions" }, el("button", { type: "button", text: "Settings", "aria-label": `Settings of ${row.name}`, onclick: () => showRun({ id: row.id }) }), start, trash)),
    el("div", { class: "muted" }, state, facts.map((words) => ` · ${words}`).join("")),
    note, why, steps);
  let drawn = "";
  // (the open one says what the head of the page says, except of two models: their state is that of both)
  card.sync = () => {
    const head = row.open && row.started && S.status && !row.pair ? headline(S.status) : { words: RUN_WORDS[row.state] || named(row.state), dot: RUN_DOTS[row.state] || "still" };
    if (state.textContent !== head.words) state.textContent = head.words;
    if (note) note.hidden = head.words === "Stopping…" || row.note === `${head.words}.`;
    dot.className = `dot ${head.dot}`;
    const now = startOf(row.id), is = JSON.stringify(now && [now.state, now.steps, now.problem]);
    if (drawn === is) return;
    drawn = is;
    const under = now?.state === "working";
    start.disabled = under || !works && !!row.cannot?.start;
    trash.disabled = under || !!row.cannot?.trash;
    why.hidden = under;                                              // (the steps say it)
    steps.replaceChildren(...(now ? [startSteps(now)] : []));
  };
  card.sync();
  return card;
}

// Every page of the runs that stands open hears each answer of the poll.
function showRunState() { $("panel").firstElementChild?.follow?.(); }

const SHOWN = { working: Infinity, failed: 600, stopped: 60 };      // seconds
const inTrash = (name) => `${name} is in Trash.`;

async function showRuns(notice = "") {
  underTab("runs");
  if (S.runEditor) return managementPage(S.runEditor);
  const list = el("ul", { id: "run-list", class: "cards", "aria-label": "Your runs" }), said = el("div", { id: "runs-said", role: "status", class: "answer", text: notice || "…" });
  const unread = el("p", { id: "runs-unread", class: "problem" });
  const trash = el("button", { id: "runs-trash", type: "button", hidden: true, onclick: () => showTrash() });
  const about = el("p", { class: "muted", text: "All your runs. Click one to see its settings." });
  const page = el("section", { id: "runs-page", class: "wide-page" },
    el("div", { class: "page-head" }, about, el("span", { class: "row" }, trash, el("button", { id: "run-new", type: "button", class: "primary", text: "New run", onclick: () => showRun({ new: 1 }) }))),
    said, list, unread, part("", lostRuns));
  let running = S.status?.running, under = startingNow(), looked = 0, pairs = "", stood = "", told = 0;
  const ofPairs = (rows) => JSON.stringify(rows.filter((row) => row.pair).map((row) => [row.id, row.state, row.note, row.cannot]));
  page.read = async (quiet = false) => {
    looked = Date.now();
    try {
      const now = await readRuns();
      if (quiet && pairs === ofPairs(now.runs)) return;
      pairs = ofPairs(now.runs);
      // (how one ended is shown for a while, then the state of the run says all there is to say)
      if (S.starting?.state !== "working") {
        S.starting = now.start && now.now - now.start.since < (SHOWN[now.start.state] ?? 0) ? now.start : null;
        if (S.starting?.state === "working") followStart(S.starting);
      }
      list.replaceChildren(...now.runs.map(runCard));
      about.textContent = now.runs.length || now.unread ? "All your runs. Click one to see its settings." : now.trash.length ? "All your runs are in Trash." : "No runs yet.";
      // (a run that is made as it is started gets another place in the list: it is kept in view)
      const at = now.runs.findIndex((row) => startOf(row.id)), stands = at < 0 ? "" : `${now.runs[at].id} ${at}`;
      if (stands && stands !== stood) intoView(list.children[at]);
      stood = stands;
      unread.textContent = now.unread || "";
      trash.hidden = !now.trash.length;
      trash.textContent = `Trash (${now.trash.length})`;
      if (said.textContent === "…" || !notice) sayAt(said, "");
      // (the page has loaded itself again when the open run went. It is said on one visit of the list)
      const { what, state, since, id, name } = now.start || {};
      if (what === "trash" && state === "done" && now.now - since < 60 && now.trash.some((row) => row.id === id) && (told === since || Tab.get("trashTold") !== since)) {
        told = since;
        Tab.set("trashTold", since);
        sayAt(said, inTrash(name));
      }
    } catch (e) {
      sayAt(said, e.message, true);
      readLater(e, () => { if (page.isConnected) { notice = ""; page.read(); } });
    }
  };
  page.follow = () => {
    for (const card of list.children) card.sync?.();
    if (running !== S.status?.running) { running = S.status?.running; page.read(); }
    // (the head of the page knows the state of one model alone, so with two the list is asked now and then)
    else if (pairs.length > 2 && Date.now() - looked > 5000) page.read(true);
  };
  page.showStarts = () => {
    for (const card of list.children) card.sync?.();
    if (!startingNow() || !under) page.read();                        // (what the others can do changes as one begins and ends)
    under = startingNow();
  };
  managementPage(page);
  await page.read();
}

// ---- starting a run, and changing over to it: one request, and the PC does the rest by itself

const startingNow = () => S.starting?.state === "working";
const startStep = () => S.starting.steps.find((step) => step.state === "now")?.words || "";
// The steps of a start, as the page of the run and its card show them.
function startSteps(now) {
  const over = now.state === "failed" || now.state === "stopped", failed = over && !now.problem?.calm;
  return el("div", { class: "start-steps", role: failed ? "alert" : "status" },
    el("ol", {}, ...now.steps.map((step) => el("li", { class: `step-${over && step.state === "now" ? (failed ? "failed" : "stopped") : step.state}`, text: step.words }))),
    now.problem && el("div", { class: failed ? "problem" : "" }, el("strong", { text: now.problem.words }), now.problem.do && ` ${now.problem.do}`,
      now.problem.details && el("details", { open: true }, el("summary", { text: "Details" }), el("pre", { class: "block", text: now.problem.details }))));
}

// (a run that was never started is given another id on the way)
const startOf = (id) => (S.starting && S.starting.state !== "done" && (S.starting.id === id || S.startAsked === id) ? S.starting : null);

// What has to end before a start, or before the way into the trash.
const stoppedFirst = (stops) => stops.words || `${stops.name} ${stops.many ? "are" : "is"} stopped and saved first.`;
// The one question before a start: whether the run that works now may be stopped. The PC says when it is needed.
function startQuestion(row, stops, beside) {
  const also = beside && `${beside.name} ${beside.many ? "work" : "works"} already and can go on at the same time. They share this PC, so each can be slower.`;
  const first = stops && stoppedFirst(stops);
  if (!beside) return [`Are you sure? ${first}`, startWord(row)];
  if (!stops) return [also, `Stop ${beside.name}`, false, "Start both"];
  return [`Are you sure? ${first} ${also}`, startWord(row)];
}
async function startRun(row, { start = true, say = sayStart } = {}) {
  if (startingNow()) return say(S.starting.what === "trash" ? `${startStep()}. Try again when that is done.` : `${S.starting.name} is being started already.`, false);
  if (observationBlocked()) return say("Watch only is on: it is switched off on the page of the open run.", false);
  // (as the Start at the head of the page asks)
  if (start && row.open && S.status?.power?.emergency && !await askFirst(POWER.start.what(!!row.pair), POWER.start.yes)) return null;
  const body = { id: row.id, revision: row.revision, stop: null, ...(start ? {} : { start }) };
  for (;;) {
    try {
      const now = await post("/api/runs/start", body, 20000);
      S.startAsked = row.id;
      return followStart(now);
    }
    catch (e) {
      const { stops, beside } = e.answer || {}, need = stops?.id || null, can = beside?.id || null;
      if (!need && !can || (body.stop === need && (body.beside || null) === can)) return say(refusal(e), isFault(e));
      const chosen = await askFirst(...startQuestion(row, stops, beside));
      if (!chosen) return null;
      // (what works beside it is stopped only when that button is pressed)
      Object.assign(body, chosen === "other" || need ? { stop: need, beside: can } : { stop: can, beside: null });
    }
  }
}
// Into the trash at any time. One that works is stopped first, and the open one is closed: the PC does that by itself,
// and the steps show it. Gives what to say once it is there, else nothing.
async function trashRun(row, say = sayStart) {
  const body = { id: row.id, revision: row.revision };
  for (;;) {
    try {
      const { start } = await post("/api/runs/trash", body, 20000);
      if (start?.what === "trash" && start.id === row.id && start.state !== "done") { followStart(start); return ""; }
      if ($("panel").firstElementChild?.id === "runs-page") await showRuns(inTrash(row.name));
      return inTrash(row.name);
    } catch (e) {
      const stops = e.answer?.stops;
      if (!stops || body.stop) { say(refusal(e), isFault(e)); return ""; }
      if (!await askFirst(`Are you sure? ${stoppedFirst(stops)}`, "Stop and move to Trash")) return "";
      body.stop = stops.id;
    }
  }
}
// (said where it was asked, else as a notice over the page)
function sayStart(words, fault = true, page = "") {
  const said = !page && detailVisible("runs") && $("runs-said");
  if (said) return sayAt(said, words, fault);
  $("start-note").classList.toggle("problem", fault);
  return showCard("start-note", `${words}${Date.now()}`, "the start", words, "", page);
}

// (one start is followed once, however often this page hears of it)
function followStart(now) {
  if (!S.follower || S.follower.since !== now.since) S.follower = { since: now.since, over: followOne(now) };
  return S.follower.over;
}
async function followOne(now) {
  const own = S.starting = now;
  showStart();
  while (S.starting.state === "working") {
    await pause(1000);
    if (S.starting?.since !== own.since) return;
    // (while the page changes over an answer can be missing: it is asked again)
    try { S.starting = await api("/api/runs/start", 5000) || { ...S.starting, state: "gone" }; } catch { continue; }
    if (startingNow() && S.starting.since !== own.since) return followStart(S.starting);          // (the next one began meanwhile)
    showStart();
  }
  S.follower = null;
  const { state, problem, what, name } = S.starting;
  if (state === "failed" && !detailVisible("runs") && !Halves.parts().some((half) => half.comingSeen())) sayStart(`${problem.words} ${problem.do}`, !problem.calm, () => openDrawer("runs"));
  if (state === "gone") { S.starting = null; showStart(); }                    // (the PC knows of no start any more)
  if (state === "done") {
    await poll();                                            // (what the page says next goes by the run at work)
    S.starting = null;
    S.runEditor = null;
    if (what === "trash" && detailVisible("runs")) await showRuns(inTrash(name));
    else showStart();
  }
  poll();
}
function showStart() {
  const page = $("panel").firstElementChild;
  (page?.showStart || page?.showStarts)?.();
  if (S.status) { showHead(); showPower(S.status); }
  for (const half of Halves.parts()) half.showComing();
}

// A start goes on without the page, and one can be begun on another device: this page shows it too, and for a while how it ended.
async function resumeStart() {
  const now = await api("/api/runs/start", 10000);
  if (!now || startingNow() || S.starting?.since === now.since) return;
  if (now.state === "working") followStart(now);
  else if (S.status.now - now.since < (SHOWN[now.state] ?? 0)) { S.starting = now; showStart(); }
}

// The open run, from the head of the page. One that was never started is made first, with all that was chosen for it.
async function startOpen() {
  try { await startRun((await readRuns()).runs.find((row) => row.open)); }
  catch (e) { sayStart(refusal(e), isFault(e)); }
}

// What stands in the place of the Live view, and of each page about a run, while none is open.
const noRunNodes = () => [el("section", { class: "no-run-words" }, el("h3", { text: "No run is open" }), el("p", { class: "muted", text: "Start one, or open one to look at it." }),
  el("button", { type: "button", class: "primary", text: "Show the runs", onclick: () => openDrawer("runs") }))];

// ---- the trash

async function showTrash(notice = "") {
  underTab("runs");
  const list = el("ul", { id: "trash-list", class: "cards" }), said = el("div", { id: "runs-said", role: "status", class: "answer", text: notice });
  const page = el("section", { id: "trash-page", class: "wide-page" }, backButton("All runs", () => showRuns()), el("h3", { text: "Trash" }),
    el("p", { class: "muted", text: "Runs stay here for 7 days, then they are permanently deleted." }), said, list);
  const act = async (path, row, more, words) => {
    try { show(await post(path, { id: row.id, revision: row.revision, ...more }, 60000)); sayAt(said, words); }
    catch (e) { sayAt(said, refusal(e), isFault(e)); page.read(); }
  };
  function show({ trash }) {
    list.replaceChildren(...(trash.length ? trash.map((row) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: row.name }),
      !row.trash.deleting && el("span", { class: "card-actions" }, el("button", { type: "button", class: "trash-restore", text: "Restore", "aria-label": `Restore ${row.name}`, disabled: !!row.cannot?.restore, title: row.cannot?.restore, onclick: () => act("/api/runs/restore", row, {}, `${row.name} is in the list again.`) }),
        el("button", { type: "button", class: "trash-delete danger", text: "Delete now", "aria-label": `Delete ${row.name} now`, disabled: !!row.cannot?.delete, title: row.cannot?.delete, onclick: () => remove(row) }))),
    el("div", { class: "muted", text: row.trash.deleting ? "It is being deleted…" : row.trash.until ? `Will be permanently deleted ${row.trash.until * 1000 > Date.now() ? `on ${day(row.trash.until)}` : "soon"}.` : "It stays until you delete it." }),
    ...[...new Set([row.trash.problem, ...(row.trash.deleting ? [] : [row.cannot?.restore, row.cannot?.delete])])].filter(Boolean).map((text) => el("div", { class: "problem", text })))) : [el("li", { class: "muted", text: "Trash is empty." })]));
    clearTimeout(page.later);
    if (trash.some((row) => row.trash.deleting)) page.later = setTimeout(() => { if (page.isConnected) page.read(); }, 3000);
  }
  async function remove(row) {
    let size = null;
    sayAt(said, `Measuring ${row.name}…`);
    try { size = await api(`/api/runs/size?id=${encodeURIComponent(row.id)}`, 120000); } catch { /* asked without it */ }
    sayAt(said, "");
    if (await askFirst([`Delete “${row.name}” for good${size?.bytes ? `, ${diskSize(size.bytes)}` : ""}? The run, its computer and its checkpoints are gone then, and nothing brings them back.`, ...(size?.stays || [])].join(" "), "Delete for good")) {
      act("/api/runs/delete", row, { name: row.name }, "");
    }
  }
  page.read = async () => { try { show(await readRuns()); } catch (e) { sayAt(said, e.message, true); } };
  managementPage(page);
  await page.read();
}

const backButton = (words, onclick) => el("button", { type: "button", class: "back quiet", onclick }, `← ${words}`);

// Runs that are only in the backups any more can be brought back from there.
const lostRuns = async () => [copiesNodes(await api("/api/app/backups", 20000), true)];

// The page of the open run, from anywhere. The plain viewer keeps no list: it has this run alone.
async function showOpenRun() {
  openDrawer("runs");
  if (!hasRuns() || noRun()) return;
  const asked = S.tabAsked;
  try {
    const { id } = (await readRuns()).runs.find((row) => row.open);
    if (asked === S.tabAsked && !$("drawer").hidden) await showRun({ id });          // (another page was opened meanwhile)
  }
  catch (e) { sayStart(refusal(e), isFault(e)); }
}

Object.assign(PANELS, {
  runs: () => (hasRuns() ? showRuns() : onlyRun()),
});
