// The state of the run at a glance, and the few notices.
"use strict";

// ---------------------------------------------------------------- state at a glance

const SLOW_START = 300;                   // seconds after which a start is called long (a model loads in one or two minutes)
const CHECKING = 90;                      // seconds a stop may still be looked at before it is called not confirmed
const its = () => Half.whose || S.info.name;
// (what counts for the page: of both, where there are two models)
const inAll = (of) => Halves.parts().reduce((sum, half) => sum + (of(half) || 0), 0);

// What it does now, in the few words under the name. (`tool`: the name of the tool under way.)
const TOOL_NOW = { shell: "Running a command", read_page: "Reading a page", web_search: "Searching the web", desktop: "Using its computer", search: "Searching its memory",
  read: "Reading in its memory", notes_add: "Writing a note", send_mail: "Writing to you", send_message: "Writing to the other model", read_mail: "Reading a message", set_alarm: "Setting an alarm" };
const DOING = { thinking: "Thinking", writing: "Writing", processing: "Reading the context", waiting: "Waiting", paused: "Pausing", between: "Thinking", starting: "Starting",
  model_down: "Waiting for the model", machine_down: "Waiting for its computer", pc_in_use: "Thinking is stopped", ended: "Ended by the model" };
const doingNow = (d) => (d.what === "tool" ? theOther(TOOL_NOW[SAME_STEP[d.tool] || d.tool] || "Using a tool")
  : d.what === "writing" && d.call ? "Working on its next step" : d.words === "thinking or writing a reply" ? "Thinking" : DOING[d.what] || d.words || "Working");
// What a start waits for (ui/life.py _waits_for), in the few words there is room for.
const startWaits = (what) => /start failed/.test(what) ? "the start failed, its computer is being shut down"
  : /still starting up/.test(what) ? "its computer is starting up" : "waiting for its computer";

// The state in words, with the colour of the dot beside it: working, resting, still, or something is wrong.
// (its last step says no more than "Starting…" does)
const startOnly = () => S.starting.steps.some((one) => one.step === "start" && one.state === "now");
const startsHere = () => S.starting.name === S.info.name || (!!S.info.pair && S.starting.name === S.info.pair.name);
function headline(st) {
  const d = st.doing || {}, asked = S.urgent && !S.urgent.done ? S.urgent : S.normal && !S.normal.done ? S.normal : null;
  const say = (words, dot = "still", more = "", why = "") => ({ words, dot, more, why }), late = stopLookedAt(st);
  if (asked?.kind === "emergency") return say("Emergency stop…", "wrong");
  if (asked?.kind === "stop" && st.running) return say("Stopping…", "rest");
  if (noRun()) return startingNow() ? say(startStep(), "rest") : say("Choose a run");
  if (startingNow() && S.starting.what === "trash" && startsHere()) return say(S.starting.steps.some((one) => one.step === "stop" && one.state === "now") ? "Stopping…" : "Closing…", "rest");
  if (startingNow() && !st.running && S.starting.what !== "trash") return startsHere() ? say("Starting…", "rest", startOnly() ? "" : startStep()) : say("Stopped", "still", `${S.starting.name} is being started`);
  if (asked?.kind === "start" && !st.running) return starting(st);          // (also the one that ends an emergency stop)
  if (st.power?.emergency) {
    if (st.running) return say("Emergency stop in effect", "wrong");
    // (for a minute after it the PC leaves its computer alone, so how that stands is not read yet: no fault. The stop looked by itself.)
    return stopKnown(st) ? say("Stopped by Emergency stop") : late || wrongFacts(st).length ? say("Stopped by Emergency stop", "wrong") : say("Stopped by Emergency stop", "rest", "making sure…");
  }
  switch (st.state) {
    case "running": return d.what === "starting" ? starting(st, d.since)
      : say(doingNow(d) + (d.until ? ` until ${d.until - st.now < 86400 ? clock(d.until) : when(d.until)}` : d.what === "tool" && d.since ? ` · ${span(st.now - d.since)}` : ""), ["paused", "waiting", "reply_turn"].includes(d.what) ? "rest" : /_down$/.test(d.what) ? "wrong" : "work");
    case "starting": return starting(st, st.starting_since);
    case "ending": return say("Stopping…", "rest");
    case "never_started": return say(st.awaiting_archive ? "Ready to start" : "Not started yet");
    case "stopped_by_harness": return say("Stopped by the harness", "wrong", "", "Health says why and how to go on.");
    case "ended_by_him": return say("Ended by the model");
    case "finished": return say("A finished test run");
    case "crashed": return say("Stopped without a proper end", "wrong");
    case "pc_in_use": return st.pc?.held ? say("Thinking is stopped", "still", st.facts?.machine?.value === "running" ? "its computer is on" : "") : say("Stopping…", "rest");
    case "model_down": case "machine_down": return say(DOING[st.state], "wrong");
    case "unknown": return say("Looking at its state…", "rest");
    default: return stopped(st);
  }
  function starting(now, since) {
    const waits = !now.running && now.waits_for || "", long = since && now.now - since > SLOW_START;
    return say(`Starting…${since ? ` ${span(now.now - since)}` : ""}`, "rest", long ? `longer than usual. You can press ${now.running ? "Stop" : "Emergency stop"}.` : waits && startWaits(waits),
      [waits && `Waiting for ${waits}.`, long && "Health, Technical details can say more."].filter(Boolean).join(" "));
  }
  // (each of the three is looked at apart: "stopped" alone is said only when nothing of it is on)
  function stopped(now) {
    const f = now.facts;
    if (f?.all_stopped) return say("Stopped");
    if (stopGoesOn(now)) return say("Stopping…", "rest");
    // (its computer and its internet go off after its thinking: what is still on for a moment is no fault yet)
    if (now.now - S.stopSeen < FACTS_WAIT) return say("Stopped", "rest", "making sure…");
    if (f?.thinking?.value === "stopped" && f.machine?.value === "running") return say("Computer still on", "wrong", "", "The run is stopped, but its computer was found still on.");
    if (f?.thinking?.value === "stopped" && ["open", "down"].includes(f.internet?.value)) return say("Internet still on", "wrong", "", "The run is stopped, but its internet was found still on.");
    return late ? say("Stop not confirmed", "wrong") : say("Stopped", "rest", "making sure…");
  }
}
const stopKnown = (st) => !!st.facts?.all_stopped;
// Whether the Stop pressed here is still at work on this run. (Not for ever: what is on after the fair time is said.)
const stopGoesOn = (st) => S.normal?.kind === "stop" && !S.normal.done && !S.normal.problem && !S.normal.other && !stopLookedAt(st);
// Whether a stop has been looked at long enough to say that it cannot be confirmed: the page looks again by itself.
function stopLookedAt(st) {
  if (st.running || stopKnown(st) || !/stopped|crashed/.test(st.state)) { S.stopSeen = null; return false; }
  S.stopSeen ??= st.now;
  return st.now - S.stopSeen > CHECKING;
}

function showHead(st = S.status) {
  if (!st) return "";
  const { words, dot, more, why } = headline(st);
  setText("state", words);
  setText("doing", more ? ` · ${more}` : "");
  $("dot").className = dot;
  $("status-line").title = [words, more, why].filter(Boolean).join("\n");
  return words;
}

function showStatus(st) {
  const runningChanged = S.status?.running !== st.running;
  if (S.info.live && !messagesDisabled() && S.status?.awaiting_archive !== st.awaiting_archive) {
    for (const id of ["message", "attach"]) $(id).disabled = !!st.awaiting_archive;
    writeTo(st);
  }
  S.status = st;
  showRunState();
  showOtherMachine(st);
  S.head = showHead(st);
  showComing();
  showRunning(st.doing || {}, st.now);

  showContext(st.context || {});
  setText("speed", st.speed ? ` · ${st.speed} tok/s` : "");
  if (detailVisible("health")) followState();
  if (detailVisible("alerts")) followAlerts();
  showPower(st);
  showAlert(st);
  showFacts(st);
  showActivity(st);
  if (runningChanged && st.running && !S.checkpointBusy) checkpointSaid("");       // (what went wrong with one before is over)
  checkDeliveries(st.pending_out);
  // The inbox can stay unchanged while the model starts or stops.
  if (runningChanged && S.pending.length) showWaiting();
  if (S.mailMark !== st.mail_mark) { S.mailMark = st.mail_mark; loadMail(); }
  lookForSeen();                                    // (and one not noted yet is noted again)
  showTitle();
}
// What is new, at the tab and in the window's title.
function showTitle() {
  if (Half.run) return Half.other.showTitle();
  const unread = inAll((half) => half.S.status?.unread), [head, other = head] = Halves.parts().map((half) => half.S.head);
  $("mail-count").hidden = !unread;
  setText("mail-count", unread > 99 ? "99+" : String(unread || ""));
  $("tab-stream").setAttribute("aria-label", unread ? `Messages, ${unread} new` : "Messages");
  // Added to a Dock, a home screen or as an app, the page keeps its own name: the window's title may be taken
  // for the app's. In a browser's tab the run and what it does say more. (The run's name is in the page.)
  const installed = navigator.standalone === true || matchMedia("(display-mode: standalone), (display-mode: minimal-ui)").matches;
  document.title = (Halves.parts().every((half) => half.$("alert").hidden) ? "" : "ALERT ") + (unread ? `(${unread}) ` : "") + (installed || noRun() ? document.querySelector('meta[name="application-name"]')?.content || "Persistence Harness" : runName() + (head === other ? `: ${head}` : ""));
}

// How full its context is: one number. Where it can end and does end stands behind the "i".
const thousands = (n) => (n < 1000 ? num(n) : n < 999500 ? `${Math.round(n / 1000)}K` : `${Math.round(n / 100000) / 10}M`);
function showContext(c) {
  const size = S.info.context, tokens = c.tokens || 0;
  $("ctx-fill").style.width = `${Math.min(100, tokens / size.window * 100)}%`;
  setText("ctx-words", `${thousands(tokens)} of ${thousands(size.window)}`);
  $("ctx-bar").setAttribute("aria-label", `${c.no ? `number ${c.no}` : c.last ? `none open, the last was number ${c.last}` : "none yet"}, ${num(tokens)} of ${num(size.window)} tokens`);
}
function aboutContext() {
  const st = S.status || {}, size = S.info.context, at = (m) => `${m.words} ${m.after ? "past" : "at"} ${num(m.at)}`;
  return `The bar shows how much the model has in view at once, its context: ${$("ctx-bar").getAttribute("aria-label")}. A context ${size.marks.map(at).join(" and ")}. Then a new one begins with what it kept.`
    + (st.speed ? ` It writes ${st.speed} tokens a second.` : "") + (st.uptime_since ? ` It has been running for ${span(st.now - st.uptime_since)}.` : "");
}

// The few notices (#news): only what needs the user or went wrong, one for each event, and it stays until it is closed.
// What the user did himself shows at its button and under the name. An alert closed there leaves its number at Health
// until it is read. Only the two notices about activity, which the user asked for in Settings, go by themselves, and the
// one that says that he stopped a start.
const NEWS_MS = 5000;
const newsLeaves = (n) => n === $("quiet-note") || n === $("repeat-note") || (n === $("power-said") && !!S.powerRequest?.calledOff);

function settleNews(n) {
  const now = n.hidden || !newsLeaves(n) ? "" : n.textContent;
  if (n._news === now) return;
  n._news = now;
  clearTimeout(n._newsTimer);
  delete n.dataset.gone;
  if (!now) return;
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

// Stopped or not, as three separate facts (harness/stopfacts.py): its thinking, its computer, its internet.
const FACTS = [["thinking", "Thinking"], ["machine", "Computer"], ["internet", "Internet"]];
const AS_IT_SHOULD = {
  runs: { thinking: ["running"], machine: ["running", "none"], internet: ["open", "none"] },
  stopped: { thinking: ["stopped"], machine: ["frozen", "off", "none"], internet: ["cut", "none"] },
};
const FACT_WORDS = {
  thinking: { running: "is on", stopping: "is stopping", stopped: "is stopped" },
  machine: { running: "is on", frozen: "is frozen", off: "is off", none: "has none" },
  internet: { open: "is on", cut: "is cut", down: "does not work", none: "has none" },
};
const factWords = (key, fact) => FACT_WORDS[key][fact.value] || (fact.value === "unknown" ? "is not known yet" : `is ${fact.value}`);

// What is not as it should be, in sentences. What is only not known yet is not among it while the page still looks.
function wrongFacts(st) {
  const f = st.facts, stopped = /stopped|crashed|never|ended/.test(st.state), should = AS_IT_SHOULD[stopped ? "stopped" : "runs"];
  // (while a start is under way the three are only not up yet; a stop asked for before it may stand for a moment)
  const starting = !st.power?.emergency && !(st.running && st.power?.stop) && (st.state === "starting" ||
    (st.state === "running" && st.doing?.what === "starting") || (st.state === "never_started" && S.normal?.kind === "start") ||
    (S.normal?.kind === "start" && !S.normal.done && !S.normal.problem && !runsAgain(st)));
  if (!S.info.live || starting || st.state === "ending" || (stopped && stopGoesOn(st)) || !f || f.error) return [];
  return FACTS.filter(([key]) => f[key] && !should[key].includes(f[key].value) && !(key === "thinking" && st.pc?.on) &&
    (f[key].value !== "unknown" || (stopped && stopLookedAt(st))))
    .map(([key, name]) => `Its ${name.toLowerCase()} ${factWords(key, f[key]).replace(/^is on$/, stopped ? "is still on" : "$&")}.`);
}

const FACTS_WAIT = 15;                    // seconds something has to be so before it is said
function showFacts(st) {
  // (one event, one notice: what is still on after a stop belongs to what the stop, or the alert about it, says already)
  const told = $("power-said").hidden === false || ($("alert").hidden === false && /stopped|emergency stop/i.test(S.alertShown));
  const wrong = told ? [] : wrongFacts(st), words = wrong.join(" ");
  if (S.wrongWords !== words) { S.wrongWords = words; S.wrongSince = st.now; }
  showCard("fact-note", words && st.now - S.wrongSince >= FACTS_WAIT ? words : $("fact-note")._event === words ? words : "", "the state of the run", words,
    FACTS.map(([key]) => st.facts?.[key]?.detail).filter(Boolean).join("\n"), "health");
  showCard("door-problem", st.door_problem, "message warning",
    /could not be entered/.test(st.door_problem) ? "The message folder could not be checked." : "Your messages do not reach the model. They are kept.", st.door_problem, "health");
}

// For the owner alone, from what was read anyway. Said once for each quiet stretch or repeated thing.
function showActivity(st) {
  // (words being written are heard only while the page is looked at, so it is first heard for a moment)
  if (document.hidden) { S.lookedAt = 0; return; }
  S.lookedAt ||= st.now;
  if (st.now - S.lookedAt < 15) return;
  const { quiet, repeats } = Device.values, since = quiet ? Activity.quietSince(st, S.wroteAt) : null;
  const long = since && st.now - since >= quiet * 60;
  showCard("quiet-note", long ? String(since) : null, "quiet notice", long ? `No new activity from ${its()} since ${cardTime({ ts: since })}.` : "");
  const call = repeats && st.running ? Activity.repeated(Activity.did) : null, found = call || (repeats && st.running ? Activity.repeated(Activity.said) : null);
  const what = call ? `call (${String(call.tool).slice(0, 40)})` : "text";
  showCard("repeat-note", found?.key, "repeat notice", found ? `Same ${what} ${Activity.SAME} times or more in the last ${Activity.LAST}.` : "", "",
    () => { if (!$("drawer").hidden) closeDrawer(); $("stream").focus(); jumpTo(found.id); });
}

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
  $("power-said").hidden = true;
}

// The newest alert stands at the top until it is closed, and is counted at Health until Alerts was opened. A stop that
// the user asked for and that its own check found complete is neither: it is no news.
function showAlert(st) {
  endPastStop(st);
  const { alert } = st, box = $("alert"), seen = store.get("seenAlert", null);
  const card = alert && alert.key !== seen && alert.key !== S.pastAlert ? cardAlert(alert, seen) : null;
  box.hidden = !card;
  if (card && S.shownAlertKey !== alert.key) {
    S.shownAlertKey = alert.key;
    S.alertShown = card.line;
    box.className = card.urgent ? "alert urgent" : "alert";
    setText("alert-text", card.text);
    setText("alert-time", cardTime(card));
    const hide = () => { store.set("seenAlert", alert.key); box.hidden = true; };
    $("alert-seen").onclick = hide;
    $("alert-more").onclick = () => { hide(); openDrawer("alerts"); };
    notify("Alert", card.text, "alert" + alert.key, "alerts");
  }
  // (one event, one notice: what the emergency stop said here gives way to the alert about that same stop)
  if (card && S.urgent?.done && /emergency stop /.test(S.alertShown)) $("power-said").hidden = true;
  showUnread(alert);
}

function showUnread(alert = S.status?.alert) {
  S.unread = alert && alert.key !== S.pastAlert ? newsIn(alert, store.get("readAlert", null)).count : 0;
  const unread = inAll((half) => half.S.unread);
  $("health-count").hidden = !unread;
  setText("health-count", unread > 99 ? "99+" : String(unread || ""));
  $("sidebar-health").setAttribute("aria-label", unread ? `Health, ${counted(unread, "alert")} not read` : "Health");
}
function alertsRead() {
  const { alert } = S.status || {};
  if (!alert) return;
  store.set("readAlert", alert.key);
  store.set("seenAlert", alert.key);
  $("alert").hidden = true;
  showUnread();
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

// ---------------------------------------------------------------- notifications

function notify(title, body, key, kind) {
  if (S.info.help) return;                                               // (the program tells it, also with the page closed)
  if (!Device.values.notify || !Device.values[kind] || !("Notification" in window) || Notification.permission !== "granted") return;
  if (Half.whose) title = `${title}, ${Half.label}`;
  key += Half.run;
  if (S.notified.has(key) || !S.ready || S.left) return;
  S.notified.add(key);
  try { new Notification(title, { body, tag: key }); } catch { /* not allowed here */ }
}
