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

// ---- the name, large at the top left: a click changes it, also while the run works. The model is not told.

const canRename = hasRuns;
async function renameRun(name) {
  const wanted = name.trim();
  if (!wanted || [...wanted].length > 120) return "A name has 1 to 120 characters.";
  try {
    const { id, revision } = (await readRuns()).runs.find((row) => row.open);
    const saved = await post("/api/runs/save", { id, revision, settings: { name: wanted } }, 20000);
    S.info.name = saved.settings.name.value;                          // (with a number, where another run has the name)
    showName();
    return `Renamed to ${S.info.name}.`;
  } catch (e) { return refusal(e); }
}
function setupName() {
  const button = $("life-name");
  button.addEventListener("click", () => {
    if (!canRename() || button.hidden) return;
    const input = el("input", { id: "name-field", type: "text", maxlength: 120, autocomplete: "off", "aria-label": "Run name", value: S.info.name });
    const said = el("div", { id: "name-said", class: "small problem", role: "alert" }), before = S.info.name;
    let done = false;
    const close = (refocus) => { if (done) return; done = true; form.remove(); button.hidden = false; if (refocus) button.focus(); };
    const save = async (refocus) => {
      if (done || input.readOnly) return;
      if (input.value.trim() === before || !input.value.trim()) return close(refocus);
      input.readOnly = true;
      const words = await renameRun(input.value);
      input.readOnly = false;
      if (S.info.name !== before) return close(refocus);
      said.textContent = words;
      input.focus();
    };
    const form = el("form", { id: "name-form", onsubmit: (e) => { e.preventDefault(); return save(true); }, onkeydown: onEscape(() => close(true)) },
      input, el("button", { type: "submit", class: "primary small-button", text: "Save" }), said);
    input.value = S.info.name;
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

function runCard(row) {
  const dot = el("span", { class: "dot", "aria-hidden": "true" }), state = el("span", {}), steps = el("div");
  const facts = [row.model?.name, contextWords(row.context_used, row.context_tokens), !row.open && lastUsed(row.last_used)].filter(Boolean);
  const start = el("button", { type: "button", class: row.started ? "run-switch" : "run-start primary", text: row.started ? "Switch" : "Start", "aria-label": `${row.started ? "Switch to" : "Start"} ${row.name}`,
    disabled: !!row.cannot?.start, title: row.cannot?.start, onclick: () => startRun(row) });
  const card = el("li", { class: `card run-card${row.open ? " open" : ""}` },
    el("div", { class: "card-head" }, dot, el("button", { type: "button", class: "card-name", text: row.name, title: "Its settings", onclick: () => showRun({ id: row.id }) }), row.open && el("span", { class: "tag", text: "Open" }),
      el("span", { class: "card-actions" }, el("button", { type: "button", text: "Settings", "aria-label": `Settings of ${row.name}`, onclick: () => showRun({ id: row.id }) }), (!row.open || !row.started) && start)),
    el("div", { class: "muted" }, state, facts.map((words) => ` · ${words}`).join("")),
    row.note && el("div", { class: "small muted", text: row.note }), (!row.open || !row.started) && row.cannot?.start && el("div", { class: "notice", text: row.cannot.start }), steps);
  let drawn = "";
  // (the open one says what the head of the page says)
  card.sync = () => {
    const head = row.open && row.started && S.status ? headline(S.status) : { words: RUN_WORDS[row.state] || named(row.state), dot: RUN_DOTS[row.state] || "still" };
    if (state.textContent !== head.words) state.textContent = head.words;
    dot.className = `dot ${head.dot}`;
    const now = startOf(row.id), is = JSON.stringify(now && [now.state, now.steps, now.problem]);
    if (drawn === is) return;
    drawn = is;
    start.hidden = now?.state === "working";
    steps.replaceChildren(...(now ? [startSteps(now)] : []));
  };
  card.sync();
  return card;
}

// Every page of the runs that stands open hears each answer of the poll.
function showRunState() { $("panel").firstElementChild?.follow?.(); }

async function showRuns(notice = "") {
  underTab("runs");
  if (S.runEditor) return managementPage(S.runEditor);
  const list = el("ul", { id: "run-list", class: "cards", "aria-label": "Your runs" }), said = el("div", { id: "runs-said", role: "status", class: "answer", text: notice || "…" });
  const unread = el("p", { id: "runs-unread", class: "problem" });
  const trash = el("button", { id: "runs-trash", type: "button", hidden: true, onclick: () => showTrash() });
  const page = el("section", { id: "runs-page", class: "wide-page" },
    el("div", { class: "page-head" }, el("p", { class: "muted", text: "All your runs. Click one to see its settings." }), el("span", { class: "row" }, trash, el("button", { id: "run-new", type: "button", class: "primary", text: "New run", onclick: () => showRun({ new: 1 }) }))),
    said, list, unread, part("", lostRuns));
  let running = S.status?.running;
  page.read = async () => {
    try {
      const now = await readRuns();
      // (one that failed is shown for ten minutes, then the state of the run says all there is to say)
      if (S.starting?.state !== "working") {
        S.starting = now.start?.state === "working" || (now.start?.state === "failed" && now.now - now.start.since < 600) ? now.start : null;
        if (S.starting?.state === "working") followStart(S.starting);
      }
      list.replaceChildren(...now.runs.map(runCard));
      unread.textContent = now.unread || "";
      trash.hidden = !now.trash.length;
      trash.textContent = `Trash (${now.trash.length})`;
      if (said.textContent === "…" || !notice) said.textContent = "";
    } catch (e) { sayAt(said, e.message, true); }
  };
  page.follow = () => {
    for (const card of list.children) card.sync?.();
    if (running !== S.status?.running) { running = S.status?.running; page.read(); }
  };
  page.showStarts = () => { for (const card of list.children) card.sync?.(); if (!startingNow()) page.read(); };
  managementPage(page);
  await page.read();
}

// ---- starting a run, and changing over to it: one request, and the PC does the rest by itself

const startingNow = () => S.starting?.state === "working";
const startStep = () => S.starting.steps.find((step) => step.state === "now")?.words || "";
// The steps of a start, as the page of the run and its card show them.
function startSteps(now) {
  const failed = now.state === "failed";
  return el("div", { class: "start-steps", role: failed ? "alert" : "status" },
    el("ol", {}, ...now.steps.map((step) => el("li", { class: `step-${failed && step.state === "now" ? "failed" : step.state}`, text: step.words }))),
    now.problem && el("div", { class: "problem" }, el("strong", { text: now.problem.words }), ` ${now.problem.do}`));
}

// (a run that was never started is given another id on the way)
const startOf = (id) => (S.starting && S.starting.state !== "done" && (S.starting.id === id || S.startAsked === id) ? S.starting : null);

// The one question before a start: whether the run that works now may be stopped. The PC says when it is needed.
async function startRun(row, { start = true, say = sayStart } = {}) {
  if (startingNow()) return say(`${S.starting.name} is being started already.`);
  if (observationBlocked()) return say("Watch only is on: it is switched off on the page of the open run.");
  const body = { id: row.id, revision: row.revision, stop: null, ...(start ? {} : { start }) };
  for (;;) {
    try {
      const now = await post("/api/runs/start", body, 20000);
      S.startAsked = row.id;
      return followStart(now);
    }
    catch (e) {
      const stops = e.answer?.stops;
      if (!stops || body.stop === stops.id) return say(refusal(e));
      if (!await askFirst(`Are you sure? ${stops.name} is stopped and saved first.`, row.started ? "Switch" : "Start")) return null;
      body.stop = stops.id;
    }
  }
}
// (said where the start was asked, else as a notice over the page)
function sayStart(words) {
  const said = detailVisible("runs") && $("runs-said");
  if (said) sayAt(said, words, true); else showCard("start-note", `${words}${Date.now()}`, "the start", words);
}

async function followStart(now) {
  const own = S.starting = now;
  showStart();
  while (S.starting.state === "working") {
    await pause(1000);
    if (S.starting !== own && S.starting.since !== own.since) return;
    // (while the page changes over an answer can be missing: it is asked again)
    try { S.starting = await api("/api/runs/start", 5000) || { ...S.starting, state: "gone" }; } catch { continue; }
    showStart();
  }
  const { state, problem } = S.starting;
  if (state === "failed" && !detailVisible("runs")) showCard("start-note", String(own.since), "the start", `${problem.words} ${problem.do}`, "", () => openDrawer("runs"));
  if (state === "gone") { S.starting = null; showStart(); }                    // (the PC knows of no start any more)
  if (state === "done") {
    S.starting = null;
    S.runEditor = null;
    if (detailVisible("runs")) closeDrawer();
  }
  poll();
}
function showStart() {
  const page = $("panel").firstElementChild;
  (page?.showStart || page?.showStarts)?.();
  if (S.status) { showHead(); showPower(S.status); }
}

// A start goes on without the page: one that was loaded meanwhile shows it again.
async function resumeStart() {
  const now = await api("/api/runs/start", 10000);
  if (now?.state === "working" && !S.starting) await followStart(now);
}

// The open run, from the head of the page. One that was never started is made first, with all that was chosen for it.
async function startOpen() {
  try { await startRun((await readRuns()).runs.find((row) => row.open)); }
  catch (e) { sayStart(refusal(e)); }
}

// ---- the trash

async function showTrash(notice = "") {
  underTab("runs");
  const list = el("ul", { id: "trash-list", class: "cards" }), said = el("div", { id: "runs-said", role: "status", class: "answer", text: notice });
  const page = el("section", { id: "trash-page", class: "wide-page" }, backButton("All runs", () => showRuns()), el("h3", { text: "Trash" }),
    el("p", { class: "muted", text: "Runs stay here for 7 days, then they are permanently deleted." }), said, list);
  const act = async (path, row, more, words) => {
    try { show(await post(path, { id: row.id, revision: row.revision, ...more }, 60000)); sayAt(said, words); }
    catch (e) { sayAt(said, refusal(e), true); page.read(); }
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
    if (await askFirst([`Delete “${row.name}” for good${size ? `, ${diskSize(size.bytes)}` : ""}? The run, its computer and its checkpoints are gone then, and nothing brings them back.`, ...(size?.stays || [])].join(" "), "Delete for good")) {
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
  if (!hasRuns()) return;
  try { await showRun({ id: (await readRuns()).runs.find((row) => row.open).id }); }
  catch (e) { sayStart(refusal(e)); }
}

Object.assign(PANELS, {
  runs: () => (hasRuns() ? showRuns() : onlyRun()),
});
