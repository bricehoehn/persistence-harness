// Settings, Automation: messages with a chosen time, and what the harness does by itself after a fault. The
// backup check schedule stands under Details, Storage. The PC decides and sends (ui/automation.py); this only
// shows it and asks. Read when the page is opened, and again when the ordinary poll says the list changed.
"use strict";

const PLANNED_STATES = { waiting: "Waiting", sending: "Being sent", sent: "Sent", held: "On hold", cancelled: "Cancelled" };
const HELD_BACK = { stopped: "You stopped the run.", emergency: "An emergency stop is in force.", stop_unconfirmed: "A stop could not be confirmed.",
  ended: "The model ended the run.", halted: "The harness stopped the run. Alerts has the cause.", unreadable: "The run's archive cannot be read, so this is not known in full." };
const CHECK_EVERY = { 0: "Off", 1: "Once a day", 7: "Once a week", 14: "Every 2 weeks", 30: "Every 30 days" };
const deviceZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone || "";
// (with the name of the zone: when summer time ends, one time comes twice)
const plannedTime = (ts) => new Date(ts * 1000).toLocaleString(undefined, { weekday: "short", year: "numeric", month: "short", day: "numeric",
  hour: "2-digit", minute: "2-digit", timeZoneName: "short" });
function localInput(ts) {
  const d = new Date(ts * 1000);
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
const newMessageId = () => [...crypto.getRandomValues(new Uint8Array(16))].map((n) => n.toString(16).padStart(2, "0")).join("");

// From the poll: a line at the top for what is on hold, and the open page reads its list again.
function readAutomation(now) {
  if (!now) return;
  const words = now.problem ? `Planned messages: ${now.problem}` : !now.held ? ""
    : now.held === 1 ? `A planned message is on hold. ${now.reason}` : `${num(now.held)} planned messages are on hold.`;
  showCard("planned-note", words && `${now.problem || ""}${now.key}`, "planned messages", words, "", () => openDrawer("automation"));
  S.plannedRevision = now.revision;
  $("automation-page")?.changed?.(now.revision);
}

async function automationPage() {
  const first = await api(`/api/automation?${fromHere()}`, 10000);
  const page = el("div", { id: "automation-page" });
  page.append(el("button", { type: "button", class: "quiet", text: "Back to Settings", onclick: () => openDrawer("settings") }));
  if (first.planned) page.append(...plannedNodes(first.planned, page));
  page.append(...recoveryNodes(first.recovery));
  return [page];
}

function plannedNodes(first, page) {
  const list = el("ul", { id: "planned-list", class: "event-list" }), past = el("ul", { class: "event-list" });
  const older = el("details", {}, el("summary", { text: "Sent and cancelled" }), past), problem = el("div", { class: "problem", role: "alert" });
  const said = el("div", { id: "automation-said", role: "status" });      // (of the list; the form has its own)
  const form = S.plannedEditor || plannedForm(first.limit);
  let busy = false, revision = S.plannedRevision, shown = first, undrawn = false;

  function show(now) {
    problem.textContent = now.problem || "";
    const open = now.messages.filter((m) => m.state !== "sent" && m.state !== "cancelled"), done = now.messages.filter((m) => !open.includes(m));
    shown = now;
    undrawn = !!list.querySelector(".checkpoint-ask");     // (a question asked there stays, and the list is drawn after it)
    if (!undrawn) {
      const focus = list.contains(document.activeElement);
      list.replaceChildren(...(open.length || now.problem ? open.map(row) : [el("li", { class: "muted", text: "None waiting." })]));
      if (focus) $("panel").focus({ preventScroll: true });
    }
    past.replaceChildren(...done.map((m) => el("li", {}, `${PLANNED_STATES[m.state]}${m.state === "sent" ? `, ${plannedTime(m.sent_ts)}` : ""}`,
      m.state === "cancelled" && el("div", { class: "small muted", text: `Was planned for ${plannedTime(m.due_ts)}` }))));
    older.hidden = !done.length;
  }
  function row(m) {
    const held = m.state === "held", name = `the message for ${plannedTime(m.due_ts)}`;
    const button = (text, act, words) => el("button", { type: "button", class: "small-button", text, "aria-label": `${words}: ${name}`, onclick: (e) => act(e.currentTarget) });
    const entry = el("li", {}, el("div", {}, el("strong", { text: PLANNED_STATES[m.state] || m.state }), ` · ${plannedTime(m.due_ts)}`),
      held && el("div", { class: "problem", text: m.reason }),
      m.state === "waiting" && !m.own && el("div", { class: "muted", text: "Written for another run. It goes only if that run is shown here then." }), plannedText(m.text),
      el("div", { class: "row" }, held && canWrite() && button("Put in message box", () => intoBox(m), "Put in message box"),
        m.can_change && canWrite() && button(held ? "Choose a new time" : "Change", () => form.edit(m), held ? "Choose a new time" : "Change"),
        m.state !== "sending" && button(held ? "Remove" : "Cancel", (from) => ask(entry, from, m), held ? "Remove" : "Cancel")));
    return entry;
  }
  function ask(entry, from, m) {
    page.querySelector(".checkpoint-ask")?.remove();
    const held = m.state === "held";
    const close = () => { box.remove(); if (undrawn) { show(shown); $("panel").focus({ preventScroll: true }); } else from.focus(); };
    const keep = el("button", { type: "button", text: "Keep it", onclick: close });
    const box = el("div", { class: "checkpoint-ask", role: "group", "aria-label": held ? "Remove this message" : "Cancel this message",
      onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } } },
    el("strong", { text: held ? "Remove this message?" : "Cancel this message?" }), el("div", { text: `Its text is deleted. ${m.unsure ? "It may already have been sent." : "It will not be sent."}` }),
    el("div", { class: "row" }, keep, el("button", { type: "button", class: "danger", text: held ? "Remove it" : "Cancel it", onclick: () => {
      box.remove();
      if (undrawn) show(shown);
      $("panel").focus({ preventScroll: true });
      write("cancel", { message_id: m.message_id, revision: m.revision }, held ? "Removed." : "Cancelled. It will not be sent.");
    } })));
    entry.append(box);
    keep.focus();
  }

  // One change at a time. The answer holds the list as it is then.
  async function write(what, body, done) {
    if (busy) return "busy";
    const say = what === "cancel" ? (words, wrong) => sayAt(said, words, wrong, list) : form.say;
    busy = true;
    say("Saving…");
    try {
      show(await post(`/api/automation/${what}`, body, 10000));
      say(done);
      return "";
    } catch (e) {
      if (e.status === 422) { say(""); return "twice"; }
      const known = e.refused || e.status === 503;
      say(known ? e.message : "Not confirmed. The list below shows how it stands.", true);
      if (known && e.status !== 409 || !await reread()) return "failed";
      const there = shown.messages.find((m) => m.message_id === body.message_id), other = there?.revision !== body.revision;
      if (known) return other ? "changed" : "failed";
      if (!there || !other || (what === "cancel" ? there.state !== "cancelled" : there.text !== body.text.replace(/^\n+|\n+$/g, ""))) return "failed";
      say(done);                                             // (only the answer was lost)
      return "";
    } finally { busy = false; }
  }
  async function reread() {
    try { show((await api(`/api/automation?${fromHere()}`, 10000)).planned); return true; }
    catch { problem.textContent = "The list could not be read again. It may be out of date."; return false; }
  }
  page.changed = (now) => {
    if (now === revision || busy) return;
    revision = now;
    reread();
  };
  form.write = write;
  show(first);
  return [el("h3", {}, "Planned messages", infoButton("planned messages", "Sent once at its time, exactly like a message you send yourself. The viewer on the PC must be open and the run running then. " +
      `If something is in the way, or the time is missed by more than ${first.late_minutes} minutes, the message is put on hold and never sent by itself.`)),
  problem, list, said, older, !first.begun ? el("p", { class: "muted", text: "New messages can be planned once this run has been started." }) : canWrite() ? form : el("p", { class: "muted", text: "Messages are disabled for this run." })];
}

function plannedText(text) {
  const [line] = text.trimStart().split("\n"), whole = el("pre", { class: "planned-text", text });
  return text.length < 200 && text.split("\n").length < 5 ? whole : el("details", {}, el("summary", { text: line.length > 80 ? `${line.slice(0, 80)}…` : line }), whole);
}

// Only fills the message box, as text to look at. The held one stays in the list until it is removed.
function intoBox(m) {
  const box = $("message");
  box.value = [box.value, m.text].filter((t) => t.trim()).join("\n\n");
  closeDrawer();
  showAttached();
  $("sent-line").className = "small muted";
  setText("sent-line", "Not sent yet. The message on hold stays under Settings, Automation until you remove it.");
  box.focus();
}

// Kept while it holds something unsaved, also when another page is looked at. `write` is the open page's.
function plannedForm(limit) {
  let old = null, id = newMessageId();
  const inAnHour = () => localInput(Math.ceil(Date.now() / 3600000 + 0.5) * 3600);
  const title = el("strong"), text = el("textarea", { id: "planned-text", rows: 3 }), at = el("input", { id: "planned-at", type: "datetime-local", required: true });
  const save = el("button", { type: "submit", class: "primary" }), cancel = el("button", { type: "button", text: "Discard", onclick: async () => { if (!dirty() || await askFirst("Discard this text?", "Discard")) { form.say(""); reset(); } } });
  const twice = el("div"), said = el("div", { id: "planned-said", role: "status" });
  const form = el("form", { id: "planned-form", class: "draft-page", autocomplete: "off", oninput: () => { form.say(""); changed(); }, onsubmit: (e) => { e.preventDefault(); return submit(); } },
    title, el("label", {}, "Message", text), el("label", {}, "Date and time", at, el("span", { class: "muted", text: `In the time zone of this device${deviceZone() ? `, ${deviceZone()}` : ""}.` })),
    twice, el("div", { class: "row" }, save, cancel), said);
  form.say = (words, problem) => sayAt(said, words, problem);
  const dirty = () => (old ? text.value !== old.text || at.value !== localInput(old.due_ts) : !!text.value.trim());
  function changed() {
    twice.replaceChildren();
    cancel.hidden = !old && !dirty();
    rememberEdit(dirty() ? form : null, "planned");
  }
  function name() {
    title.textContent = old ? "Change the message" : "New message";
    save.textContent = old ? "Save changes" : "Plan message";
  }
  function fill(message) {
    old = message;
    name();
    text.value = old?.text || "";
    at.value = old && old.due_ts * 1000 > Date.now() ? localInput(old.due_ts) : inAnHour();
    changed();
  }
  function reset() { id = newMessageId(); fill(null); }
  form.edit = async (message) => {
    if (dirty() && !await askFirst("Discard the text you have not saved?", "Discard")) return;
    form.say("");
    fill(message);
    form.scrollIntoView({ block: "nearest" });
    text.focus();
  };
  async function submit(second) {
    if (save.disabled) return;
    const missing = !text.value.trim() ? "Write a message first." : [...text.value].length > limit ? `A message can have at most ${num(limit)} characters.` : "";
    if (missing) { text.focus(); return form.say(missing, true); }
    const body = { message_id: old ? old.message_id : id, text: text.value, local: at.value.slice(0, 16), zone: deviceZone() };
    if (old) body.revision = old.revision;
    if (typeof second === "boolean") body.second = second;
    for (const field of [text, at, save]) field.disabled = true;
    const result = await form.write(old ? "change" : "create", body, old ? "Changes saved." : "Message planned.");
    for (const field of [text, at, save]) field.disabled = false;
    if (!result) { reset(); save.focus(); return; }
    if (result === "twice") return askWhich();
    // (changed, sent or cancelled meanwhile: what is typed here can only be saved as a new message)
    if (result === "changed") { old = null; id = newMessageId(); name(); changed(); }
    save.focus();
  }
  function askWhich() {
    const which = (words, second) => el("button", { type: "button", text: words, onclick: () => { twice.replaceChildren(); submit(second); } });
    const one = which("The first", false);
    twice.replaceChildren(el("div", { class: "checkpoint-ask", role: "group", "aria-label": "Which of the two times", onkeydown: onEscape(() => { twice.replaceChildren(); at.focus(); }) },
      el("strong", { text: "This time comes twice that day." }), el("div", { text: "Summer time ends then and the clock goes back." }), el("div", { class: "row" }, one, which("The second", true))));
    one.focus();
  }
  fill(null);
  return form;
}

function recoveryNodes(facts) {
  const head = el("h3", {}, "After a fault", infoButton("what happens after a fault", "What the harness does by itself. There is nothing to set. " +
    "A run ended by you, by an emergency stop or by the model is started again only by you."));
  if (!facts) return S.info.live ? [head, el("p", { class: "problem", text: "This could not be read now." })] : [];
  const wait = (n) => (n % 60 ? `${num(n)} seconds` : counted(n / 60, "minute"));
  const rows = facts.automatic.filter((f) => f.what !== "machine" || S.info.world === "vm").map((f) => {
    if (f.what === "harness") return ["Harness ends", `It is started again after ${wait(f.first_wait_seconds)}, each time later, up to ${wait(f.longest_wait_seconds)}. After ${num(f.most_per_hour)} restarts in an hour it gives up and alerts you.`];
    if (f.what === "machine") return ["VM does not answer", `The harness looks again every ${wait(f.wait_seconds)} and alerts you after ${wait(f.alert_after_seconds)}. The VM is not restarted.`];
    return ["Model does not answer", [`The harness tries again after ${wait(f.first_wait_seconds)}, each time later, up to ${wait(f.longest_wait_seconds)}. It alerts you after ${counted(f.alert_after_failures, "failure")}. `,
      f.restarted_after_failures ? `A server that runs but fails ${num(f.restarted_after_failures)} times in a row is restarted at once.` : "The server is not restarted, as it is not the harness's own.",
      f.restarted_after_failures && infoButton("repeated failures", "If the same request fails as often again after the restart, its context is ended. Several contexts in a row ended this way stop the run.")]];
  });
  const held = facts.held_back_by.map((key) => HELD_BACK[key] || named(key));
  rows.push(["Holds a restart back now", held.length ? el("div", { class: "problem", text: held.join(" ") }) : "Nothing, by its records."]);
  return [head, factsTable(rows)];
}

// Details, Storage: the check of the newest backup by itself.
async function checkPlanNodes() {
  if (!S.info.automation) return [];
  // (before the first start the program refuses the question: it is not asked)
  if (S.status?.awaiting_archive) return [el("p", { class: "small muted", text: "Automatic check: This is available once the run has been started." })];
  let now;
  const said = el("div", { id: "check-plan-said", role: "status", class: "small" });
  try { now = await api(`/api/automation/checks?${fromHere()}`, 10000); }
  catch (e) { return [el("p", { class: "small muted", text: `Automatic check: ${e.message}` })]; }
  const every = el("select", { id: "check-plan", onchange: save }, ...now.choices.map((n) => el("option", { value: n, text: CHECK_EVERY[n] || counted(n, "day") })));
  every.value = String(now.every_days);
  async function save() {
    every.disabled = true;
    said.className = "small";
    said.textContent = "Saving…";
    try {
      now = await post("/api/automation/checks", { every_days: Number(every.value), revision: now.revision }, 10000);
      said.textContent = now.every_days ? "Saved." : "Saved. No backup is checked by itself.";
    } catch (e) {
      said.className = "small problem";
      said.textContent = e.refused || e.status === 503 ? e.message : "Not confirmed.";
      try { now = await api(`/api/automation/checks?${fromHere()}`, 10000); } catch { said.textContent += " Open this page again to see how it stands."; }
    }
    every.value = String(now.every_days);
    every.disabled = false;
    every.focus();
  }
  return [setting(el("span", { class: "with-info" }, el("label", { for: "check-plan", text: "Check by itself" }),
    infoButton("the automatic check", "The same check as the button makes, only while the viewer on the PC is open. A check that could not be made is tried again after 6 hours.")), every), said];
}
