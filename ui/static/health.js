// Health: whether all is well, alerts, the load of the PC, space, and technical details.
"use strict";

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
    el("p", { class: "small", text: "Look first at the newest alert below. The Harness log, under Technical details, says more." }),
    el("div", { class: "row" }, button), said];
}

// name: [how it is called, its value in words]. PC memory and graphics card memory are apart.
const measured = (value, unit) => `${figure(value)} ${unit}`, READINGS = {
  cpu_busy: ["Processor", measured],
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

const RUN_STARTS = { started: "Started", restarted: "Restarted after an unfinished stop", again: "Started again by you", no_record: "Began with the archive" };
const RUN_ENDS = { by_hand: "Stopped by hand", at_once: "Stopped at once", self: "Stopped by the harness", ended_by_model: "Ended by the model",
  unclean: "Ended without a recorded stop", running: "Still marked as running", no_record: "No record of how it ended" };
const RUN_PARTS = { pc: "PC use", outage: "model server", machine: "computer", files: "memory files" };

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
  if (!alerts.firstElementChild && !notices.firstElementChild && !res.before) return [warning, el("p", { class: "muted", text: "Nothing to report." })];
  return [warning, el("h3", { text: "Alerts" }), alerts.firstElementChild ? alerts : el("div", {}, alerts, el("p", { class: "muted", text: "None." })),
    el("h3", {}, "Notices", infoButton("notices", "Worth knowing, but nothing stopped and there is nothing to do.")),
    notices.firstElementChild ? notices : el("div", {}, notices, el("p", { class: "muted", text: "None." })), more];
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

// ---- is all well? What stands at the top, in the PC's own words and with what to do

// Backups and disks change slowly: read at most twice a minute, also when the page is drawn every second.
const SLOW_MS = 30000;
let slowRead = null;
function slowFacts() {
  if (!slowRead || performance.now() - slowRead.at > SLOW_MS) {
    slowRead = { at: performance.now(), facts: Promise.all(["/api/backups", "/api/storage"].map((path) => api(path, 10000).catch(() => null))) };
  }
  return slowRead.facts;
}

async function wellNodes() {
  const st = S.status, { words, more, dot, why } = headline(st), wrong = [];
  const say = (text, button = null) => wrong.push(el("li", {}, el("div", {}, text), button));
  const go = (page, text = "Details") => el("button", { type: "button", class: "small-button", text, onclick: () => (typeof page === "function" ? page() : openDrawer(page)) });
  if (S.failures && macHarnessWindow()) say(`The app lost its connection to the local service. The status below may be out of date.${S.heard ? ` Last update ${clock(S.heard)}.` : ""}`);
  else if (S.failures) say(`No answer from the PC${S.heard ? ` since ${clock(S.heard)}` : ""}. What stands below may be old.`);
  if (dot === "wrong" && !wrongFacts(st).length) say([words, more].filter(Boolean).join(", ") + "." + (why ? ` ${why}` : ""), st.state === "stopped_by_harness" ? go("alerts") : null);
  for (const text of wrongFacts(st)) say(text);
  if (S.unread) say(`${counted(S.unread, "unread alert")}.`, go("alerts", "Show"));
  if (st.door_problem) say(`Your messages do not reach the model. They are kept. ${st.door_problem}`);
  if (S.approval) say("Tool approval pending.", go("approval", "Review"));
  const [backups, sizes] = await slowFacts();
  if (!S.failures && (!backups || !sizes)) say(`${!backups && !sizes ? "The backups and the disks" : backups ? "The disks" : "The backups"} could not be looked at.`);
  if (backups?.failing_ts || backups?.overdue) say(backups.overdue ? "A backup is overdue." : `The last backup failed, ${when(backups.failing_ts)}.`, go(showOpenRun));
  for (const d of sizes?.disks || []) if (d.free < 10 * 2 ** 30 || (d.days != null && d.days < 14)) say(`The disk ${d.drive || ""} has ${diskSize(d.free)} free.`, go("storage"));
  const f = st.facts, about = [["Now", [words, more].filter(Boolean).join(", ")]];
  if (S.info.live) for (const [key, name] of FACTS) about.push([name, !f || f.error || !f[key] ? "being looked at" : factWords(key, f[key]).replace(/^is /, "")]);
  about.push(["Messages", messagesDisabled() ? "off for this run" : S.info.no_door ? "not available" : "on"],
    ["Context", $("ctx-bar").getAttribute("aria-label")], ...(st.speed ? [["Speed", `${st.speed} tok/s`]] : []),
    ...(st.uptime_since ? [["Running for", span(st.now - st.uptime_since)]] : []));
  return [el("p", { id: "well", class: wrong.length ? "problem" : "", text: wrong.length ? (`${counted(wrong.length, "item needs", "items need")} attention.`) : "No problems found." }),
    ...(wrong.length ? [el("ul", { class: "event-list" }, ...wrong)] : []), factsTable(about)];
}

// While that page is open it is drawn again when something in it changed.
async function followState() {
  if (S.followed || noRun()) return;
  S.followed = true;
  try {
    const nodes = await wellNodes(), panel = $("panel"), text = (all) => [...all].map((n) => n.textContent).join("|");
    // (the panel itself has the focus when the page was opened from the list: nothing in it is being used then)
    const at = document.activeElement, free = at === panel || !panel.contains(at);
    if (detailVisible("health") && free && text(panel.children) !== text(nodes)) panel.replaceChildren(...nodes);
  } finally { S.followed = false; }
}

// The page of the alerts too, as soon as something new belongs on it, but not under what is being read out or answered there.
const alertsNow = (st = S.status) => JSON.stringify([st?.state === "stopped_by_harness", st?.self_stop, st?.alert?.key]);
function followAlerts() {
  const panel = $("panel"), at = document.activeElement;
  if (S.alertsShown === alertsNow() || !$("ask").hidden || $("allow-said")?.textContent || (panel !== at && panel.contains(at))) return;
  showTab("alerts", true);
}

// ---- the load of the PC, from the samples the run writes down while it works

async function loadNodes() {
  const h = await api("/api/health"), c = h.coverage;
  if (!c.samples) return [el("p", { class: "muted", text: "Nothing yet. It is measured while the run works." })];
  const readings = Object.entries(READINGS).filter(([key]) => h.readings[key]).map(([key, [label, words]]) => {
    const r = h.readings[key], none = r.state === "not recorded";
    return [label, none ? "–" : words(r.value, r.unit), none ? "Not recorded" : `${r.state === "current" ? "Current" : "Earlier"}, ${when(r.ts)}`];
  });
  return [table(["", "", "measured"], readings), el("p", { class: "small muted", text: "Measured by the run while it works, not at this moment. Earlier measurements are under Technical details." })];
}

// ---- technical details, each read when it is opened

async function measuredNodes() {
  const h = await api("/api/health"), c = h.coverage;
  if (!c.samples) return [el("p", { text: c.damaged ? "No readable health samples." : "No health samples recorded yet." })];
  const out = [];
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
      `${when(gap.from)} to ${when(gap.to)}`, gap.restarted === null ? "Whether the run was started again is not recorded" : gap.restarted ? "The run was started again in between" : "The run went on")))));
  const notes = [`${counted(c.samples, "sample")}, ${when(c.first_ts)} to ${when(c.last_ts)}.`,
    c.damaged && `${counted(c.damaged, "damaged line")} left out.`, c.incomplete && `${counted(c.incomplete, "sample")} with an unreadable number.`,
    c.copies && `${counted(c.copies, "repeated line")} counted once.`, c.marked_gaps && `${counted(c.marked_gaps, "sample")} marked incomplete.`,
    c.log_rotated && "Older samples may no longer be kept.", c.thinned && "Charts keep the lowest and highest of each stretch."];
  out.push(el("p", { class: "small muted", text: notes.filter(Boolean).join(" ") }),
    el("details", {}, el("summary", { text: "Full summary, in the log's own units" }), el("pre", { class: "block", text: h.summary })));
  return out;
}

async function reportNodes() {
  const previous = [];
  if (S.info.live && !S.operations?.length) {
    // This read-only progress route belongs to the viewer, so it survives a page reload.
    try {
      const result = await post("/api/power/stop-progress", {}, 4000);
      const text = operationText(result.lines);
      if (text && !text.startsWith("No stop was started from this window.")) {
        previous.push(el("h3", { text: "Last stop from this page" }), el("pre", { class: "block", text }));
      }
    } catch {
      previous.push(el("p", { class: "muted", text: "Previous stop report unavailable." }));
    }
  }
  const nodes = [...(S.operations || []).flatMap((op) => [
      el("h3", { text: when(op.time) + " · " + op.summary }),
      el("pre", { class: "block", text: op.text }),
    ]), ...previous];
  return nodes.length ? nodes : [el("p", { class: "muted", text: "Nothing was started or stopped from this page." })];
}

async function statsNodes() {
  const box = el("pre", { class: "block", text: "Working it out (it reads the whole archive)…" });
  const btn = el("button", { type: "button", text: "Refresh" });
  const load = async (fresh) => { const s = await api(`/api/stats${fresh ? "?fresh=1" : ""}`); box.textContent = s.text; };
  btn.addEventListener("click", () => load(true));
  load(false).catch((e) => { box.textContent = e.message; });
  return [el("div", { class: "row" }, btn), box];
}

async function logNodes() {
  const { lines } = await api("/api/hostlog");
  return [
    el("p", { class: "with-info small muted" }, "What the harness writes down for you, newest at the bottom.",
      infoButton("the harness log", "It is never shown to the model. Codes like \\x0a or \\u2028 can stand for hidden characters or be literal text.")),
    // One element per line, wrapped rows indented (style.css .entries): text that wraps can
    // never start a row at the left edge, where only a real entry starts.
    lines.length ? el("pre", { class: "block entries" }, ...lines.map((l) => el("div", { text: l || " " })))
      : el("pre", { class: "block", text: "(empty)" })];
}

async function recordNodes() {
  const d = await api("/api/diagnostics", 30000);
  if (d.waiting) return [el("p", { text: NOTHING_YET })];
  const { now, build, began_with: began } = d, not = (what) => el("p", { text: `${what} not recorded.` });
  const out = [...notKept(d.unavailable)];
  out.push(el("h3", { text: "Last recorded state" }), factsTable([
    ["Marked as running", known(now.marked_running, (on) => on ? "yes" : "no")], ["Last sign of activity", known(now.last_beat_ts, when)],
    ...(now.stopped_itself_ts ? [["Harness stopped it", when(now.stopped_itself_ts)]] : []),
    ...(now.ended_by_model_ts ? [["Model ended its running", when(now.ended_by_model_ts)]] : []),
    ["Computer started", known(now.machine_started_ts, when)]]));
  out.push(el("h3", { text: "How runs ended" }), ...(d.runs.runs ? pagedList(d.runs, "/api/diagnostics/runs?", "Earlier runs", (page) => page.runs.map(runRow), "No runs recorded.") : [not("Runs are")]));
  out.push(el("h3", { text: "Problems" }), ...problemNodes(d.problems));
  out.push(el("h3", {}, "Model and settings", infoButton("model and settings", "An entry for each time another model, engine or setting answered than for the reply before.")),
    ...(d.setups.setups ? pagedList(d.setups, "/api/diagnostics/setups?", "Earlier setups", (page) => page.setups.map(setupRow), "No replies recorded.") : [not("Setups are")]));
  out.push(began ? el("details", {}, el("summary", { text: "Settings at the first start" }),
    ...[["Settings", began.settings], ["Context plan", began.context_plan], ["Locked for this run", began.locked]].flatMap(([label, values]) =>
      [el("h3", { text: label }), values ? valuesTable(Object.entries(values)) : not("These are")]), withheldNote(began.withheld)) : not("Settings at the first start are"));
  out.push(el("h3", { text: "Build" }), build ? factsTable([["Version", known(build.commit, String)], ["Made", known(build.commit_ts, when)],
    ["Last started", known(build.started_ts, when)], ...(build.unmarked_since ? [["Later start of an unnamed build", when(build.unmarked_since)]] : [])]) : not("The build is"));
  // (the PC does not give it to another device yet, so it is not offered there)
  out.push(el("h3", {}, "Private export", infoButton("the private export", "One file with the health, contexts, timeline and diagnostics of this run: times, counts, settings and item numbers. " +
    "It holds no text of messages, thoughts, notes or results. It reads the whole archive, so it can take a moment to begin.")),
  el("p", { text: "Private: for you only, not for sharing." }), el("a", { class: "button", href: `/api/private-export?${fromHere()}`, download: true, text: "Download private export" }));
  return out;
}

// This run as it was set up, and the limits of a message.
async function runFacts() {
  // (the run itself has only the name that its engine knows the model by)
  const row = hasRuns() && (await readRuns().catch(() => null))?.runs.find((one) => one.open);
  const info = S.info, limits = info.limits, mib = (n) => `${num(Math.round(n / 1048576 * 10) / 10)} MB`;
  return [factsTable([["Name", info.name], ["Folder", info.folder], ["Model", (row && row.model?.name) || info.model], ["Computer", info.world === "vm" ? "its own" : "none"],
    ["Context", [`${num(info.context?.window)} tokens`, info.context?.ends].filter(Boolean).join(" · ")],
    ["Stop", `waits at most ${stopWaits()} for a reply`],
    ...(messagesDisabled() ? [["Messages", "never"]] : [
      ["Messages", info.no_door ? "no way in" : info.communication === "first_message" ? "after the first message" : "from the start"],
      ["Message length", `at most ${num(limits.message_chars)} characters, a text file included`],
      ["Attachments", `one text file (at most ${mib(limits.text_file_bytes)})` + (info.pictures ? `, ${limits.pictures} PNG or JPEG pictures (at most ${mib(limits.picture_bytes)} each)` : "")]])])];
}

Object.assign(PANELS, {
  health: () => wellNodes(),
  load: () => loadNodes(),

  async alerts() {
    S.alertsShown = alertsNow();
    const history = await api("/api/alerts", 10000);
    alertsRead();
    const again = !S.info.help ? [el("h3", { text: "If the harness stopped the run" }),
      el("div", { class: "small muted", text: `Once the cause is fixed; it also empties the alerts. ${IN_POWERSHELL}` }),
      copyLine(S.info.commands.clear_alert, "the command to clear a stop")]
      : S.status?.state !== "stopped_by_harness" ? [] : allowNodes(S.status.self_stop);
    return S.status?.state === "stopped_by_harness" ? [...again, ...historyNodes(history, 0)] : [...historyNodes(history, 0), ...again];
  },

  details: () => [["About this run", async () => runFacts()], ["Starts and stops", reportNodes], ["Diagnostics", recordNodes],
    ["Measurements", measuredNodes], ["Statistics", statsNodes], ...(S.info.live ? [["After a fault", faultNodes]] : []), ["Harness log", logNodes],
    ...(S.info.help ? [] : [["Status as a command", async () => [el("div", { class: "small muted", text: IN_POWERSHELL }), copyLine(S.info.commands.status, "the status command")]]])]
    .map(([title, read]) => readWhenOpened(title, read)),
});
