// The few plain words the top of the page has for a line of ALERT.txt. The whole line stays under
// Health, Alerts. A stop counts as confirmed only when its own check says so.
"use strict";

const UNCONFIRMED = [[/model is not known to be stopped|process whose command line could not be read/, "model"],
  [/machine is not known to be frozen/, "computer"], [/internet is not known to be cut/, "internet"],
  [/life was not stopped or checked/, "run"], [/could not be counted|its marks could not be written|count or mark could not be confirmed/, "protection against a new start"],
  [/where the model's machine is could not be verified/, "which computer belongs to the run could not be checked"],
  [/a machine that nothing named to this stop was on/, "another computer was on or may still be on"]];
// (Alone, these two come under "NOT EVERYTHING IS KNOWN TO BE STOPPED".)
const VM_UNSURE = new RegExp(UNCONFIRMED.slice(-2).map(([found]) => found.source).join("|"));

function emergencyWords(text) {
  if (/NOT EVERYTHING IS STOPPED/.test(text) || VM_UNSURE.test(text)) {
    const open = UNCONFIRMED.filter(([found]) => found.test(text)).map(([, words]) => words);
    return { urgent: true, text: "Emergency stop: NOT everything stopped" + (open.length ? ` (${open.join(", ")}).` : ".") };
  }
  const confirmed = /Checked afterwards: everything is stopped, as checked/.test(text) ||
    /FALLBACK RESULT: the model's way out is cut, the model is not running, and the model's machine is (frozen|gone)/.test(text);
  if (!confirmed || /NOT (EVERYTHING|KNOWN|FROZEN|CHECKED)|STILL RUNNING/.test(text)) {
    return { urgent: true, text: "Emergency stop NOT confirmed. Something may still be running." };
  }
  if (/NOT ALL STEPS WORKED/.test(text)) return { urgent: true, text: "Emergency stop: a step failed. The check afterwards found everything stopped." };
  return { text: "Emergency stop done. The check found everything stopped." };
}

const ALERTS = [
  [/^the life is stopped: /, () => "The harness stopped the run. Details has the cause and how to go on."],
  [/^the model's window was closed, but .*could NOT be started/, () => "A stop could NOT be started. The computer of the run may still be on.", true],
  [/^the harness ended on an unexpected error/, () => "The harness ended on an unexpected error."],
  [/^the harness ended unexpectedly \d+ times/, () => "The harness kept ending, so it was not started again."],
  [/^the supervisor ended after its harness ended/, () => "The harness ended and was not started again."],
  [/^the model itself ended it at /, () => "The model ended the run itself."],
  [/^no good backup of life\.db for more than (\S+) hours/, (m) => `No good backup for more than ${m[1]} hours.`],
  [/^the .*backup of life\.db failed/, () => "A backup failed."],
  [/^the .*backup was not started/, () => "A backup was skipped. Another one was still being checked."],
  [/^\/memory could not be copied with the backup/, () => "A backup was made without the model's memory files."],
  [/^(\d+) file\(s\) of \/memory were not copied/, (m) => `A backup left out memory files: ${m[1]}.`],
  [/^the owner's bookmarks could not be copied with the backup/, () => "A backup was made without your bookmarks."],
  [/^the model's machine's disk is (\S+)% full/, (m) => `The disk of the run's computer is ${m[1]}% full.`],
  [/^the disk of the archive has /, () => "The PC disk is almost full. New replies are on hold."],
  [/^the model server (did not answer|could not be started)/, () => "The model server does not answer. The harness keeps trying."],
  [/^the (machine could not be reached|memory files could not be read) for /, () => "The run's computer does not answer. The harness keeps waiting."],
  [/^the harness has waited \S+ seconds at start/, () => "The start is waiting for the run's computer."],
  [/^context (\S+) was ended: the model server rejected/, (m) => `Context ${m[1]} ended early. The run goes on.`],
  [/ could not be read: it is not an ordinary, readable file .*the model goes on/, () => "The model's notes file cannot be read. The run goes on."],
  [/^the harness's own account .*NOT as built/, () => "The check of the harness's account in the run's computer did not pass."],
  [/^(what holds )?the web proxy's port /, () => "The web connection of the run's computer is not as it should be."],
  [/^a version of the model's notes added text the model was shown/, () => "The model's notes took over text from the web."],
  [/^more notes versions added text/, () => "The model's notes took over more text from the web."],
  [/^whether text the model was shown from a web page/, () => "Notes are now checked for text from the web."],
  [/^first connection from the model's machine to a mail port: .* opened a connection to (\S{1,60}), port (\d+)/, (m) => `First connection to a mail port: ${m[1]}, port ${m[2]}.`],
  [/^first connection from the model's machine to a mail provider's site: .* opened a connection to (\S{1,60}), /, (m) => `First connection to a mail site: ${m[1]}.`],
  [/^first connection from the model's machine to a mail port: /, () => "First connection to a mail port."],
  [/^first connection from the model's machine to a mail provider's site: /, () => "First connection to a mail site."],
];

function plainAlert(text) {
  if (/^(\(this life's harness was found running.*?\) )?emergency stop /.test(text)) return emergencyWords(text);
  for (const [found, words, urgent] of ALERTS) {
    const m = found.exec(text);
    if (m) return { text: words(m), urgent: !!urgent };
  }
  return { text: "New alert. Details has its text.", unknown: true };
}

// How many came since the one last seen (its key begins with the count of then; a cleared file counts anew).
function unseenLines(head, seen) {
  const before = parseInt(seen, 10) || 0;
  return head.lines > before ? head.lines - before : head.lines;
}

// Whether every unseen line is an emergency stop that its own check found complete, made before the run that
// has since come up: then nothing of it is still true. Lines that are not at hand count as true.
function stopsArePast(alert, seen, since) {
  const unseen = unseenLines(alert, seen), rows = [alert, ...(alert.earlier || []).slice(0, unseen - 1)];
  return rows.length === unseen && rows.every((r) => r.ts < since && /^(\([^)]*\) )?emergency stop at /.test(r.text) && !plainAlert(r.text).urgent);
}

// An emergency stop that its own check found complete: the user asked for it, so it is told only on the page Alerts.
const doneStop = (text) => /^(\([^)]*\) )?emergency stop /.test(text) && !plainAlert(text).urgent;

// What is new in the alerts since the one with the key `seen`: how many, and those of them at hand, newest first.
function newsIn(alert, seen) {
  if (alert.key === seen) return { count: 0, rows: [] };
  const unseen = unseenLines(alert, seen), at = [alert, ...(alert.earlier || []).slice(0, unseen - 1)], rows = at.filter((r) => !doneStop(r.text));
  return { count: unseen - at.length + rows.length, rows };
}

// The alert the card shows: the newest, unless a more urgent one not seen yet lies under it. None where all of them
// are stops that were asked for and are complete.
function cardAlert(alert, seen) {
  const { count, rows } = newsIn(alert, seen);
  if (!rows.length) return null;
  const row = rows.find((r) => plainAlert(r.text).urgent) || rows[0];
  return { ...plainAlert(row.text), line: row.text, ts: row.ts, more: count - 1 };
}

// What the page has read anyway, for the owner's two notices about activity (Settings, Notifications).
// They only tell. Pauses are ordinary: a pause under way is not quiet, and pauses never count as repeating.
const watchActivity = () => ({
  LAST: 10, SAME: 5,
  through: 0, ts: 0, did: [], said: [],
  take(items) {
    for (const item of items) {
      if (item.id <= this.through) continue;
      this.through = item.id;
      if (["did", "came_back", "thinking", "wrote", "journal", "notes"].includes(item.group) || item.kind === "mail_out") this.ts = Math.max(this.ts, item.ts);
      const list = item.group === "did" ? this.did : item.group === "thinking" || item.group === "wrote" ? this.said : null;
      if (!list || !item.text.trim() || (list === this.did && item.tool === "pause")) continue;
      list.push({ id: item.id, tool: item.tool, key: `${item.length ?? item.text.length} ${item.text}` });
      if (list.length > this.LAST) list.shift();
    }
  },
  // The call or text that makes up at least SAME of the LAST newest, if any.
  repeated(list) {
    for (const { key } of list) {
      const same = list.filter((x) => x.key === key);
      if (same.length >= this.SAME) return same.at(-1);
    }
    return null;
  },
  // Since when nothing new came from the model, or null while that is not a question (it is not running,
  // it is starting, or it waits for a time that is known).
  quietSince(st, wrote = 0) {
    const d = st.doing || {}, now = st.now;
    if (!st.running || st.state !== "running" || st.pc?.on || st.power?.stop || st.power?.emergency || d.what === "starting") return null;
    if (d.until > now || (d.what === "paused" && !d.until)) return null;
    return Math.max(this.ts, wrote, st.last_reply_ts || 0, st.uptime_since || 0, d.since || 0, d.until || 0) || null;
  },
});
const Activity = watchActivity();
