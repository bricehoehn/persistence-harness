// Start, Stop and Emergency stop.
"use strict";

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
    if (result?.on !== on) throw new Error("It was not confirmed that it goes on. Look at the state under the name, then press Start again.");
    S.pcBusy = "refresh";
  } catch (e) {
    showCard("pc-error", e.message, "the start", e.message);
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

// ---------------------------------------------------------------- start, stop gently, emergency stop

const stopWaits = () => span(S.info.stop_seconds).replace(/m 0s$/, " min");

// The run a stop reaches now, as far as this page knows: "" when only known to be another one.
const stopTarget = () => (typeof S.elsewhere === "string" ? S.elsewhere : S.elsewhere ? "" : S.info.name);
const whereTo = (name) => (!S.elsewhere ? "" : name !== S.info.name
  ? ` The program shows ${name} now, not ${S.info.name}. This stop goes to ${name}.`
  : " The program shows another run now. This stop goes to that run.");

// Start asks only after an emergency stop. A stop says what it does, calmly; only the emergency stop is red.
const POWER = {
  start: {
    what: (both = false) => {
      const [run, its, go] = both ? ["both", "their computers and their", "they go"] : ["this run", "its computer and its", "it goes"];
      return `An emergency stop is in effect. Start ends it for ${run}${S.info.world === "vm" ? `: ${its} internet come back` : ""}, and ${go} on.`;
    },
    yes: "Start", path: "/api/power/start",
  },
  stop: {
    what: () => {
      const name = stopTarget() || S.info.name, computer = S.elsewhere || S.info.world === "vm";
      return `Stop ${name === S.info.name ? its() : name}? The reply being written may end first, for at most ${stopWaits()}. Then everything is saved` +
        (computer ? " and its computer is shut down. What stands unsaved in a program there is lost." : ".") + ` You can go on later with Start.${whereTo(name)}`;
    },
    yes: "Stop", path: "/api/power/stop",
  },
  emergency: {
    what: () => "Stop all runs on this PC at once? Their internet is cut and their computers are frozen, or shut down by force. What is not saved can be lost.",
    yes: "Stop all now", path: "/api/power/emergency",
  },
};

// Going on after only the thinking was stopped. It never starts a run that is stopped.
function canReleasePc(st) {
  return S.info.live && !observationBlocked() && !startingNow() && st?.pc?.on && !st.power?.emergency && !(st.running && st.power?.stop)
    && !S.pcBusy && !S.powerKind && !S.failures && !(S.normal && S.normal.kind !== "start") && !(S.urgent && !S.urgent.finished);
}

function syncPcButton(st = S.status) {
  const disabled = !canReleasePc(st);
  $("pc-continue").disabled = disabled;
}

function showPower(st) {
  const live = S.info.live, p = st.power || {}, under = st.running && p.stop;
  const changing = startingNow() || observationBlocked();
  const box = $("power-confirm");
  if (S.powerKind && (!live || (changing && S.powerKind === "start") || box.dataset.running !== String(!!st.running) ||
      (S.powerKind !== "emergency" && (p.emergency !== S.powerMark ||
        Math.abs((st.uptime_since || 0) - (S.powerSince || 0)) > 1 || p.stop !== S.stopMark)))) closeConfirm(false);
  const busy = !!S.normal || !!(S.urgent && !S.urgent.finished);
  const held = live && st.running && st.pc?.on && !p.emergency;
  // (one button in one place: Start while it is stopped, Stop while it works)
  if (live && !st.running && $("power-start").hidden !== false) S.startShown = performance.now();
  $("power-start").hidden = !live || !!st.running || noRun();
  $("power-start").disabled = !live || st.running || st.state === "starting" || busy || changing;
  $("power-start").title = p.emergency && !st.running ? "Ends the emergency stop and starts this run" : `Starts ${its()}`;
  $("pc-continue").hidden = !held;
  syncPcButton(st);
  $("power-stop").hidden = !live || !st.running;
  $("power-stop").disabled = !live || !st.running;
  $("power-stop").title = under ? "It is stopping" : "";
  $("power-emergency").disabled = !live;
  Halves.power();
}
// What follows from Watch only.
function observed() {
  if (S.status) showPower(S.status);
  if (!observationBlocked() && $("sent-line").textContent.startsWith(NOT_SENT)) setText("sent-line", "");
  messageChanged();
}

// Keep diagnostic text in this page only. Progress updates replace the same entry.
function setPowerLine(request, problem, summary) {
  if (S.powerRequest === request && $("power-summary").textContent === summary) return;
  S.powerRequest = request;
  if (Half.whose) $("power-said").dataset.whose = request.kind === "emergency" ? "" : Half.label;
  setText("power-summary", summary);
  // (what goes as asked is seen at the button and under the name, but a stop of another run is seen nowhere here)
  $("power-said").hidden = !summary || !(problem || request.calm || (request.other && request.done && request.kind !== "start"));
  $("power-said").classList.toggle("problem", !request.calm || problem);
  $("power-more").hidden = !!request.calledOff;
  showHead();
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
  if (lines.includes("QEMU was ended during cleanup.")) return "Its computer was switched off by force. Unsaved work may be lost.";
  if (lines.includes("QEMU exited after a quit request.")) return "Its computer went off only when it was forced to.";
  if (lines.includes("QEMU exited after the guest shut itself down.")) return "";
  if (lines.includes("QEMU exited. Clean shutdown was not verified.") ||
      lines.includes("The quit request was not confirmed.") ||
      lines.includes("QEMU identity could not be confirmed after the wait. No quit was requested.") ||
      lines.includes("The original QEMU is no longer confirmed.")) return "Its computer is off. Whether it shut down properly is not known.";
  return "";
}

// Emergency output, including its final result, stays until explicitly
// hidden or replaced by another emergency. Never repeat a command.
async function followPower(kind, machine) {
  const emergency = kind === "emergency", request = { kind };
  const channel = emergency ? "urgent" : "normal";
  if (S[channel] && !S[channel].finished) S[channel].summary = "Replaced by the next one. How it ended is not known";
  if (emergency && S.normal) {
    S.normal.summary = "Interrupted. How it ended is not known";
    S.normal = null;
  }
  S[channel] = request;
  const current = () => S[channel] === request;
  const asked = kind === "stop" ? stopTarget() : S.info.name;              // (what the question named)
  const model = machine === "model", releasing = model && S.releasing;
  const name = kind === "start" ? "Start" : emergency ? "Emergency stop" : model ? "Only stop thinking" : "Stop";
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
      reports.filter((r) => r.problem).map((r) => r.summary).join(" · ") || summary);
  };
  const pending = kind === "start" ? "Starting…" : emergency ? "Emergency stop…" : model ? "Stopping…" : "Stopping…";
  report(`${name} requested.`, false, pending);
  // (a start that was stopped on purpose is no fault, and its words go by themselves)
  const calledOff = (words) => { request.calm = request.calledOff = true; report(words, false, words, true); };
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
        // A Start that lets it think again, still under way at the press, may have been taken after this stop: so it is sent once more.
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
        + (reached && asked && request.run !== asked && asked !== S.info.name ? `The question named ${asked}.\n` : "") + (operationText(out.lines) || `${name}: ${out.done ? "done, without a word" : "no word yet"}.`);
      if (uncertain) text += `\n${name}: how it ended is not known. The lines above may be from another request.`;
      const warning = !uncertain && kind === "stop" && machine === true && out.done && out.ok && shutdownWarning(text);
      const summary = uncertain ? name + ": how it ended is not known" : !out.done ? pending :
        out.running === false ? (out.held ? "It is not running. Its thinking stays stopped until Start" : "It is not running") :
        !out.ok ? (kind === "start" && typeof out.plain === "string" ? `Start failed. ${out.plain}` : name + " failed") : warning ? warning : model ? "Thinking is stopped" :
        emergency ? "Emergency stop completed" : kind === "start" ? "Run started" : "Run stopped";
      request.see = out.see;                               // (where Details leads)
      if (out.done && out.called_off) { calledOff(out.plain); break; }
      report(text, uncertain || !!warning || (out.done && !out.ok), summary + where(), out.done);
      if (out.done) break;
    } catch (e) {
      if (!current()) return;
      if (first && e.answer?.called_off) { calledOff(e.message); break; }
      if (first && e.refused) {
        if (e.access === "key" && macHarnessWindow()) {
          report(reconnectMac, true, name + " was not accepted. Reconnect with ⌘R.", true);
          break;
        }
        request.calm = !!e.answer?.calm;
        report(e.message, !request.calm, request.calm ? appWords(e.message) : name + " declined", true);
        break;
      }
      if (model) {                                            // (its answer is the whole of it: no progress to ask for)
        const lost = unanswered(e) && stopUnanswered(name, e);
        report(lost || "No usable answer. It is not known whether its thinking stopped.", true, lost || "Its thinking may not have stopped: no usable answer", true);
        break;
      }
      if (first) uncertain = true;
      // (nothing came back at all: a page left behind after a switch waits here for good)
      const lost = kind !== "start" && unanswered(e) && stopUnanswered(name, e);
      report(lost || `${name}: no answer yet. Looking again…`, true, lost || name + ": no answer yet. Looking again…");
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
  output.hidden = kind !== "stop";                       // (an emergency stop waits for nothing)
  if (output.hidden) return;
  if (S.left) { output.textContent = "What it does now is not known"; return; }         // (this page has let go of its run)
  output.textContent = "";                               // (what it does stands under its name anyway)
  try {
    const { now, work, more } = await api("/api/stop-work", 3000);
    if (S.preview !== asked || !work.length) return;
    const lines = work.map((item) => {
      const name = item.command ? `The command ${item.command}` : TOOL_NOW[SAME_STEP[item.name] || item.name] || `The tool ${item.name}`;
      if (item.until > now) return `A pause, for up to ${span(item.until - now)}`;
      if (item.limit > now) return `${name}, for up to ${span(item.limit - now)}`;
      return name;
    });
    if (more) lines.push("and more");
    output.textContent = `Still going on:\n${lines.join("\n")}`;
  } catch {
    /* without the list the question is whole */
  }
}

// (whether another run has its model stopped already is not known here)
function offerModel() {
  $("power-model").hidden = S.powerKind !== "stop" || (!S.elsewhere && !!S.status?.pc?.on);
}

// A stop that got no answer at all, as from a tab the viewer has left: said as not confirmed, with what
// still works. The request may have arrived all the same.
function stopUnanswered(name, error) {
  const moved = S.left || !!Moved.trouble(error);
  return `${name} NOT confirmed: no answer to this page. `
    + (moved ? "The program shows another run now. Look there" : "The program may be closed, or shows another run. Open it and look")
    + `, or use “${name === "Emergency stop" ? name : S.info?.help ? "Stop the run" : "Stop the model"}” ${S.info?.help ? "at the program's icon beside the clock" : "in the program's folder"} on the PC${name === "Only stop thinking" ? ", which stops the whole run" : ""}.`;
}

function setupPower() {
  const box = $("power-confirm");
  box.hidden = true;
  for (const kind of Object.keys(POWER)) {
    const from = $(`power-${kind}`);
    from.addEventListener("click", (e) => {
      if (!S.info.live || from.disabled) return;
      // (it comes where Stop stood: a press that was meant for that one starts nothing)
      if (kind === "start" && e?.detail && performance.now() - S.startShown < 1500) return;
      if (kind === "start" && !S.status?.power?.emergency) { closeConfirm(false); return act(kind); }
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
      setText("power-what", POWER[kind].what());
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
    const all = ["power-yes", "power-model", "power-no"].map($).filter((b) => !b.hidden), at = all.indexOf(e.target);
    if (e.key !== "Tab" || at < 0) return;
    e.preventDefault();
    all[(at + (e.shiftKey ? all.length - 1 : 1)) % all.length].focus();
  });
  document.addEventListener("click", (e) => {
    if (S.powerKind && !box.contains(e.target) && !$(`power-${S.powerKind}`).contains(e.target)) closeConfirm(false);
  });
  document.addEventListener("visibilitychange", () => { if (document.hidden) closeConfirm(false); });
  $("power-hide").addEventListener("click", () => {
    if (S.urgent?.finished) S.urgent = null;
    $("power-said").hidden = true;
  });
  $("power-more").addEventListener("click", () => {
    $("power-said").hidden = true;
    openDrawer(S.powerRequest?.see === "alerts" ? "alerts" : "details");
  });
  $("power-emergency").disabled = !S.info.live;
  const go = (e) => {
    const kind = S.powerKind;
    if (!kind || box.hidden || !S.info.live || $(`power-${kind}`).disabled) return;
    // An involuntary second tap must not confirm the first one.
    if (kind !== "stop" && e?.detail && performance.now() - S.armedAt < 500) return $("power-no").focus({ preventScroll: true });
    closeConfirm();
    return act(kind);
  };
  function act(kind) {
    if (kind === "start" && S.status?.awaiting_archive && hasRuns()) return startOpen();
    const result = followPower(kind, kind === "stop");        // (the PC knows whether the run has a computer)
    if (S.status) showPower(S.status);
    return result;
  }
  $("power-yes").addEventListener("click", go);
}
