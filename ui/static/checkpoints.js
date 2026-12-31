// Checkpoints of the open run (ui/checkpoints.py): saving one, also while it works, and taking the run back to one,
// its mind and its computer. The PC does the work; the page asks how far it is.
"use strict";

const checkpointsEnabled = () => S.info.checkpoints === true && S.info.live === true;
const readCheckpoints = (before) => api(`/api/checkpoints${before ? `?before=${encodeURIComponent(before)}` : ""}`, 10000);
const CHECKPOINT_NAME = "A name has 1 to 80 letters.";
const validCheckpointName = (name) => !!name.trim() && [...name].length <= 80 && !/[\p{C}\p{Z}]/u.test(name.replaceAll(" ", ""));
const checkpointNow = () => { const now = Date.now() / 1000; return `${day(now)} ${minute(now)}`.replace(/[\p{Z}]+/gu, " "); };

// How it went stands under the row of buttons in the Live view, and goes by itself unless it went wrong.
let checkpointLine = 0;
function checkpointSaid(words) {
  clearTimeout(checkpointLine);
  setText("checkpoint-line", words);
  if (/^Checkpoint (saved|loaded)/.test(words)) checkpointLine = setTimeout(() => setText("checkpoint-line", ""), 8000);
}

// The page loads itself again after a checkpoint was loaded: it is said in the view it comes back to.
function sayLoaded() {
  if (Tab.get("loaded") !== its()) return;
  Tab.take("loaded");
  checkpointSaid("Checkpoint loaded.");
}

const workWords = (work) => `${work.step}${work.of ? ` ${diskSize(work.done || 0)} of ${diskSize(work.of)}` : ""}`;
// Asks until what is under way has ended; gives back the last answer, which says how.
async function followCheckpoint(say) {
  for (;;) {
    await pause(1000);
    let now;
    try { now = await readCheckpoints(); } catch { continue; }          // (asked again: it goes on without this page)
    if (!now.work) return now;
    say(workWords(now.work), now.work);
  }
}

// Saves one now, stopped or at work. `say` tells how far it is and how it went. Gives back whether it is saved.
async function saveCheckpoint(say, name = checkpointNow()) {
  if (!checkpointsEnabled()) return say("This run cannot save checkpoints.");
  if (S.checkpointBusy) return say("A checkpoint is being worked on already.");
  if (S.status?.awaiting_archive) return say("There is nothing to save before the first start.");
  const button = $("checkpoint-open");
  S.checkpointBusy = button.disabled = true;
  say("Saving a checkpoint…");
  try {
    const { run_id } = await readCheckpoints(), saved = await post("/api/checkpoints", { run_id, name }, 120000);
    const result = saved.work ? (await followCheckpoint(say)).result : { ok: true };
    say(!result?.ok ? result?.words || "It is not known how it ended. Look at the checkpoints of the run." : "warning" in saved ? "Saved, but its last step failed. The checkpoints of the run show it." : `Checkpoint saved, ${minute(Date.now() / 1000)}.`);
    return !!result?.ok;
  } catch (e) { return say(e.refused || e.answer ? e.message : "No answer. Look at the checkpoints of the run before you save again."); }
  finally { S.checkpointBusy = button.disabled = false; }
}

// ---- on the page of the run: whether they are saved by themselves, and the way to the list

const EVERY = { 0: "Off", 1: "Every day", 3: "Every 3 days", 7: "Every week", 14: "Every 2 weeks", 30: "Every 30 days" };
function checkpointRows() {
  const saves = el("span", { class: "value row", text: "…" }), said = el("div", { class: "row-said problem", role: "alert" });
  const select = (id, label, words) => el("select", { id, "aria-label": label, disabled: true, onchange: save }, ...words.map(([n, text]) => el("option", { value: n, text })));
  const every = select("schedule-every", "Automatic checkpoints", Object.entries(EVERY)), keep = select("schedule-keep", "Automatic checkpoints to keep", [3, 5, 7, 10, 20].map((n) => [n, `Keep the newest ${n}`]));
  const schedule = el("div", { class: "setting run-row", id: "row-schedule" }, el("span", { class: "with-info" }, el("label", { for: every.id, text: "Automatic checkpoints" }),
    infoButton("automatic checkpoints", "Also while the run works: it holds still for a moment and is told nothing. Only while the program is open. Older automatic ones are deleted then, those you saved or named never.")), el("span", { class: "row" }, every, keep), said);
  const load = el("div", { class: "setting run-row", id: "row-load" }, el("span", { text: "Load checkpoint" }), saves);
  let now = null, others = null;                                       // (of two models: one choice for both, and the list of each)
  const show = () => { every.value = String(now.schedule.every_days); keep.value = String(now.schedule.keep || 7); keep.hidden = !now.schedule.every_days; every.disabled = keep.disabled = false; };
  async function read() {
    try {
      now = await readCheckpoints();
      if (now.schedule) show(); else schedule.hidden = true;
      const button = (half, id, now) => el("button", { id, type: "button", text: `Checkpoints${half.Half.whose && ` of ${half.Half.label}`} (${now.checkpoints.length}${now.next_before ? "+" : ""})`, onclick: () => half.showCheckpoints() });
      saves.replaceChildren(button(live(), "run-checkpoints", now));
      others = Half.other && await Half.other.readCheckpoints();
      if (others) saves.append(button(Half.other, "run-checkpoints-other", others));
    } catch (e) { saves.textContent = "Not available"; said.textContent = e.message; }
  }
  async function save() {
    every.disabled = keep.disabled = true;
    try {
      const set = (one, half) => half.post("/api/checkpoints/schedule", { run_id: one.run_id, every_days: Number(every.value), keep: Number(keep.value), revision: one.schedule.revision }, 20000);
      now.schedule = await set(now, live());
      if (others?.schedule) others.schedule = await set(others, Half.other);
      said.textContent = "";
    } catch (e) { said.textContent = refusal(e); }
    show();
  }
  read();
  return { schedule, load, read };
}

// ---- the list

function showCheckpoints(notice = "") {
  underTab("runs");
  const list = el("ul", { id: "checkpoint-list", class: "cards", "aria-label": "Checkpoints" }), status = el("div", { id: "checkpoint-status", role: "status", text: "…" }), said = el("div", { id: "checkpoint-said", role: "status", class: "answer", text: notice });
  const name = el("input", { id: "checkpoint-name", type: "text", autocomplete: "off", maxlength: 80, placeholder: "Checkpoint name", "aria-label": "Checkpoint name" });
  const save = el("button", { id: "checkpoint-save", type: "submit", class: "primary", text: "Save checkpoint" });
  const whyNot = el("p", { id: "checkpoint-why", class: "muted" });       // (nothing can be loaded now: beside what is loaded, not beside Save)
  const size = el("span", { id: "checkpoint-size", class: "muted" });       // (what one more takes, and what is free for it)
  const form = el("form", { id: "checkpoint-form", hidden: true, onsubmit: async (e) => {
    e.preventDefault();
    if (name.value.trim() && !validCheckpointName(name.value)) return say(CHECKPOINT_NAME, true);
    busy(true);
    const done = await saveCheckpoint((words) => say(words), name.value.trim() || undefined);
    if (done) name.value = "";
    else said.className = "answer problem";
    busy(false);
    return read();
  } }, name, save, size), extra = el("div", { id: "checkpoint-extra" });
  const page = el("section", { id: "checkpoint-page", class: "wide-page" }, backButton("Settings of the run", async () => showRun({ id: (await readRuns()).runs.find((row) => row.open).id })), el("h3", { text: `Checkpoints${Half.whose && ` of ${Half.label}`}` }),
    el("p", { class: "muted", text: `A checkpoint holds ${Half.whose || "the whole run"} as it was at that moment${S.info.world === "vm" ? ", with its computer" : ""}. Loading one takes ${Half.whose || "the run"} back to it. How it is now is saved first, so you can always return.${Half.whose && " The other model stays as it is."}` }),
    form, status, said, whyNot, list, extra);
  let now = null, running = S.status?.running;
  const say = (words, problem) => sayAt(said, words, problem);
  const busy = (on) => { for (const button of page.querySelectorAll("button")) if (!button.closest(".back")) button.disabled = on; name.disabled = on; };
  const send = (path, body) => post(`/api/checkpoints/${path}`, { run_id: now.run_id, ...body }, 120000);

  // What is under way, also when it was begun elsewhere: how far it is, and the way out of it for as long as there is one.
  async function follow(work) {
    busy(true);
    const show = (words, at) => status.replaceChildren(el("span", { text: `${words} ` }), at.can_cancel ? el("button", { type: "button", class: "small-button", text: "Cancel", onclick: async (e) => {
      e.currentTarget.disabled = true;
      try { if (!(await send("cancel", {})).cancelled) say("It is too late to cancel: it goes on to its end."); } catch (error) { say(refusal(error), true); }
    } }) : "");
    show(workWords(work), work);
    const { result } = await followCheckpoint(show);
    if (result?.what === "load" && result.ok) { Tab.set("loaded", its()); if (page.isConnected) closeDrawer(); return leaveRun(true); }        // (the numbers of the entries have gone back)
    busy(false);
    say(result?.words || "", result && !result.ok);
    return read();
  }
  async function load(row) {
    if (!await askFirst(`Take ${its()} back to “${row.name}”, ${when(row.made_ts)}? ${now.load_says || "As it is now it is saved first."} What it did on the internet stays done.${Half.whose && " The other model stays as it is."}`, "Load checkpoint")) return;
    checkpointSaid("");
    try { follow((await send("load", { checkpoint_id: row.checkpoint_id, name: row.name, confirm: true })).work); }
    catch (e) { say(refusal(e), true); read(); }
  }
  const sizes = (about) => { const inside = about.disk?.own_bytes; return [about.automatic && "automatic", Number.isSafeInteger(about.bytes) && diskSize(about.bytes), inside ? `${diskSize(inside)} in the disk of its computer` : ""].filter(Boolean).join(" · "); };
  function card(row) {
    const about = now.details?.[row.checkpoint_id] || {}, box = el("div"), id = { checkpoint_id: row.checkpoint_id, name: row.name };
    const half = about.disk?.there === false, why = half ? "The part of its computer is missing, so it cannot be loaded." : now.load_available ? "" : now.load_refused;
    const rename = el("button", { type: "button", class: "checkpoint-rename", text: "Rename", "aria-label": `Rename ${row.name}`, onclick: () => askWord(box, rename, { label: "Checkpoint name", value: row.name, yes: "Save" }, async (wanted) => {
      if (!validCheckpointName(wanted)) return CHECKPOINT_NAME;
      try { await send("rename", { ...id, new_name: wanted }); read(); return ""; } catch (e) { return refusal(e); }
    }) });
    return el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: row.name }), el("span", { class: "card-actions" }, rename,
      now.delete_available && el("button", { type: "button", class: "checkpoint-delete", text: "Delete", "aria-label": `Delete ${row.name}`, onclick: () => remove([row], `Delete the checkpoint “${row.name}”, ${sizes(about) || "size not known"}? Nothing brings it back. The run stays as it is.`) }),
      el("button", { type: "button", class: "checkpoint-load", text: "Load", "aria-label": `Load ${row.name}`, disabled: !!why, title: why, onclick: () => load(row) }))),
    el("div", { class: "muted", text: [when(row.made_ts), sizes(about)].filter(Boolean).join(" · ") }), half && el("div", { class: "problem", text: why }), about.note && el("div", { class: "notice", text: about.note }), box);
  }
  async function remove(rows, words) {
    if (!await askFirst(words, "Delete")) return;
    busy(true);
    let done = 0;
    const left = [];
    try {
      for (const row of rows) {
        say(rows.length > 1 ? `Deleting ${done + 1} of ${rows.length}…` : "Deleting…");
        const result = await send("delete", { checkpoint_id: row.checkpoint_id, name: row.name, bytes: (row.bytes ?? now.details?.[row.checkpoint_id]?.bytes) ?? null, confirm: true });
        if (result.unfinished) left.push(result.words);
        done += 1;
      }
      say(left[0] || (rows.length > 1 ? `${counted(done, "checkpoint")} deleted.` : `“${rows[0].name}” is deleted.`));
    } catch (e) { say(refusal(e), true); }
    busy(false);
    read();
  }
  // What takes room and belongs to no checkpoint in the list. Nothing of it goes without a yes.
  function rest() {
    const over = now.schedule?.clears === false ? now.schedule.over : [], loose = now.leftovers || [], bytes = (rows, key) => diskSize(rows.reduce((sum, row) => sum + (row[key] || 0), 0));
    return [now.unfinished?.length && el("p", { class: "muted", text: `${counted(now.unfinished.length, "deleted checkpoint")} still ${now.unfinished.length > 1 ? "have" : "has"} files in use. They go by themselves later.` }),
      over.length && el("div", { class: "row" }, el("span", { text: `${counted(over.length, "automatic checkpoint")} more than you keep, ${bytes(over, "bytes")}.` }), el("button", { id: "checkpoint-over", type: "button", text: "Delete them", onclick: () => remove(over, `Delete exactly these? ${over.map((row) => row.name).join(", ")}. Nothing brings them back.`) })),
      loose.length && el("div", { class: "row" }, el("span", { text: `The disk of its computer still holds copies of ${counted(loose.length, "deleted checkpoint")}, ${bytes(loose, "own_bytes")}.` }), el("button", { id: "checkpoint-loose", type: "button", text: "Delete them", onclick: async () => {
        if (!await askFirst(`Delete these copies? ${loose.map((row) => `${row.name || "without a name"}, ${when(row.made_ts)}`).join("; ")}. The disk file does not get smaller, but the room in it is used again.`, "Delete")) return;
        try { await send("leftovers", { snapshots: loose.map((row) => row.snapshot), confirm: true }); say("Deleted."); } catch (e) { say(refusal(e), true); }
        read();
      } }))].filter(Boolean);
  }
  const more = async (before) => {
    const next = await readCheckpoints(before);
    now.details = { ...now.details, ...next.details };
    list.append(...next.checkpoints.map(card));
    return next.next_before;
  };
  async function read() {
    try { now = await readCheckpoints(); }
    catch (e) { status.className = "problem"; status.textContent = e.message; return; }
    form.hidden = now.save_available !== true;
    size.textContent = now.next ? `About ${diskSize(now.next.bytes)}, ${diskSize(now.next.free)} free` : "";
    status.className = "muted";
    status.textContent = S.status?.awaiting_archive ? "There is nothing to save before the first start." : "";
    whyNot.textContent = now.checkpoints.length && !now.load_available ? now.load_refused : "";
    whyNot.hidden = !whyNot.textContent;
    list.replaceChildren(...(now.checkpoints.length ? now.checkpoints.map(card) : [el("li", { class: "muted", text: "No checkpoints yet." })]));
    extra.replaceChildren(...(now.next_before ? [historyButton("Earlier checkpoints", now.next_before, more)] : []), ...rest());
    if (now.work) follow(now.work);
  }
  page.follow = () => { if (running !== S.status?.running) { running = S.status?.running; read(); } };
  managementPage(page);
  return read();
}
