// What a run takes on the disk, and its backups (ui/storage.py, ui/copies.py).
"use strict";

// ---- what the run takes on the disk, and its daily backups (ui/storage.py)

const diskSize = (n) => n >= 2 ** 30 ? `${(n / 2 ** 30).toFixed(1)} GB` : fileSize(Math.round(n));
const STORAGE_PARTS = { archive: "Archive", vectors: "Search index", pictures: "Screens and pictures", "files record": "Recorded files",
  "disk image": "Disk of the computer, with checkpoints", copies: "Backups and archive copy", "daily backups": "Backups", "archive copy": "Archive copy",
  "proxy logs": "Website logs", "host logs": "Logs", "message files": "Message files" };
const CHECK_WORDS = { passed: "Passed. This copy can be put back.", failed: "FAILED. Do not count on this copy.", unchecked: "Could not be checked." };
const CHECK_PROBLEMS = { "temporary folder": "no room or no access in the PC's temporary folder", publication: "its files changed or are not complete",
  "backup folder": "the folder is not marked as this run's", "backup generation": "its parts are not known to belong together" };

function storageNodes({ disks, measured, checkpoints }) {
  const out = [el("h3", { text: "Free space" }), factsTable(disks.map((d) => [
    (d.own ? "Disk of this run" : "Other disk") + (d.drive ? ` (${d.drive})` : ""),
    `${diskSize(d.free)} free of ${diskSize(d.total)}` + (d.days == null ? "" : `, full in about ${counted(Math.round(d.days), "day")} at the present rate`)]))];
  out.push(el("h3", { text: "Used by this run" }));
  const saved = checkpoints && [counted(checkpoints.count, "checkpoint"), (checkpoints.partial ? "at least " : "") + diskSize(checkpoints.bytes), "–"];
  if (!measured) {
    out.push(el("p", { class: "muted", text: "Nothing measured yet. The harness measures about every half hour while it runs." }));
    return saved ? [...out, table(["part", "size", "a day"], [saved])] : out;
  }
  const { parts } = measured, name = (p) => STORAGE_PARTS[p.name] || named(p.name);
  const fastest = parts.reduce((most, p) => p.per_day > (most?.per_day || 0) ? p : most, null);
  const some = parts.some((p) => p.partial);
  out.push(el("p", { class: "small muted", text: `Measured ${when(measured.ts)}.` + (measured.old ? " This is old: the harness has not measured since." : "") +
      (some ? " “At least” means that not everything was counted in time." : "") }),
    el("p", { text: fastest ? `Grows fastest: ${name(fastest)}, ${diskSize(fastest.per_day)} a day.`
      : measured.rate_seconds ? "No growth seen." : "What grows fastest is not known yet." }),
    table(["part", "size", "a day"], [...parts].sort((a, b) => b.bytes - a.bytes).map((p) => [name(p), (p.partial ? "at least " : "") + diskSize(p.bytes),
      p.per_day == null ? "–" : p.per_day ? "+" + diskSize(p.per_day) : "0"]).concat(saved ? [saved] : [])));
  return out;
}

function backupRows(b) {
  const { newest, check, rule } = b, problems = (check?.problems || []).map((p) => CHECK_PROBLEMS[p] || p).join(", ");
  const rows = [["Newest backup", !newest ? (b.partial ? "not known: the backup folder could not be read whole" : "none yet")
    : `made ${when(newest.ts)}, ${diskSize(newest.bytes)}`]];
  rows.push(["Last checked", !check ? "never" : [`${when(check.ts)}. ${CHECK_WORDS[check.outcome]}` + (problems ? ` Not in order: ${problems}.` : ""),
    !check.of_newest && newest && check.outcome !== "unchecked" ? el("div", { class: "problem", text: "That was not the newest backup as it is now, which is not checked yet." }) : ""]]);
  if (b.where) rows.push(["Kept on", [`${b.where.drive || "?"}${b.where.same_drive ? ", the same drive as the run. If that drive fails, both are gone." : ""}`,
    b.where.problem ? el("div", { class: "problem", text: `No backup can be made there now: ${b.where.problem}. It is tried again every half hour while the run works.` }) : ""]]);
  if (newest) rows.push(["With it", [b.memory ? "the model's memory files" : "no memory files", b.bookmarks ? "your bookmarks" : "no bookmarks"].join(", ")]);
  const wrong = [b.failing_ts && `The last try failed, ${when(b.failing_ts)}.`, b.overdue && "A backup is overdue.",
    b.memory_failing && "The model's memory files could not be copied.", b.bookmarks_failing && "Your bookmarks could not be copied."].filter(Boolean);
  if (wrong.length) rows.push(["Problems", el("span", { class: "problem", text: wrong.join(" ") })]);
  rows.push(["Kept now", b.kept == null ? "not known" : counted(b.kept, "copy", "copies") + (b.kept > 1 && b.oldest_day ? `, the oldest of ${b.oldest_day}` : "")],
    ["Rule", `One every ${counted(b.every_hours, "hour")}. Kept: the newest ${rule.daily} days, then one a week for ${rule.weekly} weeks and one a month for ${rule.monthly} months. Older ones are deleted. The rule is fixed.`]);
  return rows;
}

function backupNodes(first) {
  const facts = el("div"), said = el("p", { id: "backup-status", role: "status", class: "small" });
  const verify = el("button", { id: "backup-verify", type: "button", text: "Verify newest backup", hidden: !first.can_check, onclick: ask });
  const page = el("section", {}, el("h3", {}, "Backups", infoButton("the check of a backup", "It puts a private copy of the newest backup into the PC's temporary folder, checks it there as a start would read it, and removes it. " +
    "The backup and the run are only read. It can take some minutes.")), facts, verify, said);
  let checking = false, result = "";
  // (aria-disabled keeps the focus on the button while the check runs)
  function show(b) {
    checking = b.checking_since != null;
    result = b.check && b.check.of_newest ? CHECK_WORDS[b.check.outcome] : CHECK_WORDS.unchecked;
    facts.replaceChildren(factsTable(backupRows(b)));
    verify.setAttribute("aria-disabled", String(checking || !!b.before_start));
  }
  async function follow() {
    said.textContent = "Checking the newest backup…";
    while (checking) {
      await pause(2000);
      if (!page.isConnected || !detailVisible("runs")) return;
      try { show(await api("/api/backups", 10000)); } catch { /* asked again: the check goes on without this page */ }
    }
    said.textContent = `Check ended. ${result}`;
  }
  async function ask() {
    if (checking || first.before_start) return;
    checking = true;
    verify.setAttribute("aria-disabled", "true");
    said.textContent = "Checking the newest backup…";
    try { show(await post("/api/backups/verify", {}, 10000)); }
    catch (e) {
      checking = false;
      verify.setAttribute("aria-disabled", "false");
      said.textContent = `The check was not confirmed: ${e.message}`;
      return;
    }
    await follow();
  }
  show(first);
  if (first.before_start && first.can_check) said.textContent = "There is no backup before the first start.";
  if (checking) follow();
  return page;
}

// Where the backups of the runs go (ui/copies.py). Only in the application, and only at its PC.
const COPY_HOLDS = "A backup holds the run's whole archive, the model's memory files and your bookmarks. It does not hold the disk of the run's own computer, pictures, messages still waiting, or checkpoints. " +
  "A run that is lost can be brought back from it. If it had a computer of its own, it gets a new, clean one.";

function copiesRow(run, d, act) {
  const lines = [el("div", { class: "any-wrap", text: run.folder }), run.same_drive && el("div", { class: "small muted", text: "The same drive as the run." }),
    run.open && el("div", { class: "small muted", text: "Not closed: everyone who uses this PC, or has the drive, can read and change them." }),
    run.problem && el("div", { class: "problem", text: `Not usable now: ${run.problem}.` }),
    run.earlier?.length && el("div", { class: "small muted any-wrap", text: `Older backups are still in ${run.earlier.join(" and ")}.` })];
  const offered = d.new_runs && !run.fixed && (!run.given || run.problem);
  const change = offered && el("button", { type: "button", text: "Use the folder for new runs", disabled: run.working || d.problems.length > 0, onclick: async () => {
    if (await askFirst(`Make the next backups of ${run.model ? `${run.model} in ` : ""}“${run.name}” in ${d.new_runs}? The first one is made when the run works again. The ones it has stay where they are.`, "Use it")) act("/api/app/backups/run", { run_id: run.run_id });
  } });
  const name = run.model ? el("div", {}, run.name, el("div", { class: "small muted", text: run.model })) : run.name;
  if (run.unread) return [name, "Its settings could not be read.", "–"];
  return [name, el("div", {}, ...lines.filter(Boolean), change || "", offered && run.working ? el("div", { class: "small muted", text: "Stop the run to change this." }) : ""),
    el("div", {}, run.made_ts ? when(run.made_ts) : "none yet", run.failing && el("div", { class: "problem", text: "The last try failed." }))];
}

// Two parts of one answer: the folder for the backups (Settings), and the runs found only there (Run Management).
function copiesNodes(first, lostOnly = false) {
  const box = el("section", { id: lostOnly ? "copies-lost" : "copies-group" }), said = el("p", { id: "copies-said", role: "status", class: "small" });
  const say = (words, problem) => sayAt(said, words, problem);
  let busy = false;
  async function act(path, body, most = 30000) {
    if (busy) return;
    busy = true;
    say("Working…");
    try {
      let d = await post(path, body, most);
      if (d.ask) {  // (a drive that cannot close a folder: nothing is saved yet)
        if (!await askFirst(d.ask, "Use it")) { say("Nothing was changed."); busy = false; return; }
        d = await post(path, { ...body, open: true }, most);
      }
      show(d);
      say(d.made ? `“${d.made.name}” is made from the backup of ${d.made.day} and is in the list of runs. It is not started.` +
        (d.made.left_out ? ` ${counted(d.made.left_out, "memory file")} could not be brought back: the backup does not have ${d.made.left_out > 1 ? "them" : "it"} whole.` : "") + (d.made.internet ? ` ${d.made.internet}` : "") : "Saved.");
    } catch (e) { say(e.refused ? e.message : "Not confirmed. Open this page again to see how it stands.", true); }
    busy = false;
  }
  const lostNodes = (d) => d.lost.length ? [el("h3", { text: "Runs found only in the backups" }), el("p", { class: "small muted", text: "The folders of these runs are not on this PC any more." }),
      table(["run", "newest backup", ""], d.lost.map((run) => [run.name, run.newest, el("button", { type: "button", text: "Bring back", onclick: async () => {
        if (await askFirst(`Make “${run.name}” again from its newest good backup? It comes into the list of runs and is not started. What it did after that backup is lost. It goes on with the engine that is set up now, and reads its context again.` +
          (run.machine ? " It gets a new, clean computer. Its archive and memory come back. Every other file, program and setting on the old one is lost, and the model is told so. Its computer has to be off while this is done." : ""), "Bring back")) act("/api/app/backups/return", { key: run.key }, 900000);
      } })]))] : [];
  function show(d) {
    if (lostOnly) return box.replaceChildren(...lostNodes(d), said);
    const input = el("input", { id: "copies-folder", type: "text", autocomplete: "off", spellcheck: "false", placeholder: "Folder path", value: d.new_runs });
    const form = el("form", { class: "row", onsubmit: (e) => { e.preventDefault(); act("/api/app/backups", { folder: input.value.trim() }); } },
      el("label", { for: "copies-folder", text: "Folder for the backups of new runs" }), input, el("button", { type: "submit", text: "Save" }));
    const about = !d.new_runs ? "Empty: each new run keeps them in its own folder, on the same drive. Another drive is safer."
      : d.problems.length ? d.problems.join(" ") : d.same_drive ? "This is the same drive as the runs. If that drive fails, both are gone." : "Each new run gets a folder of its own there.";
    box.replaceChildren(el("h3", { class: "with-info" }, "Where backups go", infoButton("what a backup holds", COPY_HOLDS)), form,
      el("p", { class: d.problems.length ? "problem" : "small muted", text: about }),
      d.open && !d.problems.length ? el("p", { id: "copies-open", class: "problem", text: "This drive cannot close a folder to other people. Everyone who uses this PC, or has the drive, can read the backups there and change them." }) : "",
      el("p", { id: "copies-limit", text: "From a backup a run comes back with its archive and its memory. A run with its own computer gets a new, clean one: every other file and program on the old one is lost." }),
      table(["run", "backups go to", "last good one"], d.runs.map((run) => copiesRow(run, d, act))),
      ...(d.locked?.length ? [el("div", { id: "copies-locked", class: "problem" }, el("p", { text: `There ${d.locked.length > 1 ? "are" : "is"} ${counted(d.locked.length, "folder")} of backups that this Windows account may not open. That is so after a new installation of Windows. ` +
        `Nothing is lost. To open ${d.locked.length > 1 ? "them" : "it"}, start PowerShell as administrator, run ${d.locked.length > 1 ? "these lines" : "this line"}, then open this page again:` }),
        ...d.locked.map((one) => el("pre", { class: "any-wrap", text: one.line })))] : []),
      said);
  }
  show(first);
  return box;
}

Object.assign(PANELS, {
  storage: async () => {
    const [found, life] = await Promise.all([api("/api/storage", 20000), S.info.files?.out ? api("/api/life", 10000).catch(() => null) : null]), { kept_bytes: kept, kept_limit_bytes: most } = life?.files || {};
    return [...storageNodes(found), kept > 0 && el("p", { id: "files-kept", class: "small muted", text: `Files from the model: ${diskSize(kept)} of ${diskSize(most)}. They are part of every checkpoint. Each can be deleted under its message.` })].filter(Boolean);
  },
  folder: async () => [copiesNodes(await api("/api/app/backups", 20000))],
});
