// History: events, notes, journal, bookmarks, websites and alarms.
"use strict";

// ---- the reports of a run (harness/details), each read when its page is opened

const figure = (n) => num(Math.round(n * 100) / 100);
const counted = (n, one, many = one + "s") => `${num(n)} ${n === 1 ? one : many}`;
const known = (value, words = num) => value === null || value === undefined ? "not recorded" : words(value);
const named = (key) => key.replaceAll("_", " ").replace(/ gb$/, " (GB)");
const NOTHING_YET = "Nothing recorded yet.";

// name: [how it is called, its value in words]. PC memory and graphics card memory are apart.

const itemLink = (id, text) => el("button", { type: "button", class: "linkish", text, onclick: () => { closeDrawer(); jumpTo(id); } });
const eventList = (rows) => el("ul", { class: "event-list" }, ...rows);
// One entry: what it is, then when and where in small, then anything more.
const eventRow = (what, where, ...more) => el("li", {}, el("div", {}, what), el("div", { class: "small muted" }, ...[where].flat()),
  ...more.filter(Boolean).map((part) => part instanceof Node ? part : el("div", { class: "small", text: part })));
// (one between two models: in the colour of the one that wrote it)
const inColour = (row, colour) => { if (colour) row.className = colour.trim(); return row; };
// Parts of one line, with a dot between them.
const dotted = (...parts) => parts.filter(Boolean).flatMap((part, i) => i ? [" · ", part] : [part]);

// A part that is read when it is first opened. A read that failed is tried again at the next opening.
function readWhenOpened(words, read) {
  const body = el("div");
  let asked = false;
  const box = el("details", { ontoggle: async () => {
    if (!box.open || asked) return;
    asked = true;
    body.textContent = "Loading…";
    try { body.replaceChildren(...await read()); }
    catch (e) {
      asked = false;
      body.replaceChildren(el("p", { class: "problem", text: `${e.message}. Close and open this to try again.` }));
    }
  } }, el("summary", { text: words }), body);
  return box;
}

// A list read a page at a time: `rows` makes its entries. The cursor alone says whether there is
// more: a page can be empty and still go on.
function pagedList(first, path, words, rows, nothing) {
  const list = eventList([]), said = el("p", { class: "muted", role: "status" });
  const add = (page) => {
    const found = rows(page);
    list.append(...found);
    said.textContent = found.length || (!page.before && list.firstElementChild) ? ""
      : page.before ? "None in this stretch. There is more before it." : nothing;
  };
  add(first);
  return [list, said, historyButton(words, first.before, async (before) => {
    const page = await api(`${path}before=${before}`, 20000);
    add(page);
    return page.before;
  })];
}

// What an older or damaged archive does not keep.
const ARCHIVE_PARTS = { alarms: "alarms", calls: "token counts", journal: "saved texts", notes_versions: "notes",
  state: "marks of a cut text", contexts: "contexts", items: "items" };
const notKept = (missing) => missing.length ? [el("p", { class: "small muted",
  text: `This archive does not keep: ${missing.map((name) => ARCHIVE_PARTS[name] || named(name)).join(", ")}.` })] : [];

const CONTEXT_ENDS = { open: "open now", voluntary: "ended by the model", automatic: "ended at its limit",
  interrupted: "interrupted", ended_run: "ended with the run" };
const HOW_SHOWN = { whole: "The next context was shown the whole saved text.", cut: "The next context was shown the beginning of the saved text.",
  later_version: "The next context was shown a later edit of the saved text." };
const exactText = (text, label) => el("pre", { class: "block", tabindex: "0", role: "region", "aria-label": label, text: text || "(empty)" });

function contextNode(c) {
  const t = c.tokens, end = c.ending, saved = c.saved;
  const title = `Context ${c.no}${c.model ? ` with ${c.model}` : ""}: ${CONTEXT_ENDS[end.how] || "how it ended is not recorded"}, ` + (end.how === "open" ? `since ${known(c.started_ts, when)}` : known(c.ended_ts, when));
  const linked = (part, kind) => !part ? "not recorded" : num(part.count) + (part.count ? ` (${kind} ${part.count > part.newest.length ? "…, " : ""}${part.newest.join(", ")})` : "");
  const rows = [["Began", el("span", {}, ...dotted(known(c.started_ts, when), c.opening_item && itemLink(c.opening_item, "its opening")))]];
  if (end.how !== "open") rows.push(["Ended", el("span", {}, ...dotted(known(c.ended_ts, when), end.why,
    end.item && itemLink(end.item, `item ${end.item}`), !end.item && end.after_item && itemLink(end.after_item, `after item ${end.after_item}`)))]);
  rows.push(["Items", c.first_item ? `${num(c.first_item)} to ${num(c.last_item)}` : "not recorded"],
    ["Tokens", !t || !t.measured ? "not recorded" : `${num(t.first)} at the first reply, ${num(t.peak)} at most` +
      (t.measured < t.replies ? ` (${num(t.measured)} of ${num(t.replies)} replies measured)` : "")],
    ["Replies", known(t && t.replies)]);
  if (c.notices.length) rows.push(["Size notices", el("div", {}, ...c.notices.map((n) => el("div", {}, ...dotted(
    n.stage === "last" ? "last" : `notice ${n.stage}`, n.tokens ? `${n.estimated ? "about " : ""}${num(n.tokens)} tokens` : "tokens not recorded",
    itemLink(n.item, `item ${n.item}`)))))]);
  if (end.how !== "open" || saved) rows.push(["Saved text", saved ? [`${num(saved.characters)} characters`,
    saved.how === "end_context" ? "written with its own call" : saved.how === "last_reply" ? "taken from its last reply" : "",
    saved.cut_off ? "cut off" : saved.cut_off === null ? "whether it was cut off is not recorded" : "",
    saved.edits ? `edited later ${counted(saved.edits, "time")}` : ""].filter(Boolean).join(", ")
    : c.not_saved ? `none: ${c.not_saved}` : "none recorded"]);
  rows.push(["Notes versions", linked(c.notes_versions, "version")], ["Alarms set", linked(c.alarms_set, "alarm")]);
  const settings = c.settings && Object.entries(c.settings), about = el("details", {}, el("summary", { text: "More about this context" }),
    factsTable(rows), settings ? el("details", {}, el("summary", { text: "Settings recorded at its opening" }), valuesTable(settings))
      : el("p", { class: "small muted", text: "Settings at its opening are not recorded." }));
  if (end.how === "open" && !saved) return el("details", {}, el("summary", { text: title }), el("p", { text: "This context is still open. Its text is saved when it ends." }), about);
  const box = readWhenOpened(title, async () => handoverNodes(await api(`/api/contexts/handover?no=${c.no}`, 20000)));
  box.append(about);
  return box;
}

function handoverNodes(h) {
  const next = h.next_opening;
  return [h.saved ? exactText(h.saved.text, `Text saved by context ${h.no}`) : el("p", { text: "No saved text is recorded." }),
    el("details", {}, el("summary", { text: "What the next context began with" }),
      next && h.saved ? el("p", { class: "small muted", text: HOW_SHOWN[h.shown] || "The archive does not prove how the saved text was shown." }) : null,
      next ? el("p", { class: "small muted" }, ...dotted(`${num(next.characters)} characters`, itemLink(next.item, `item ${next.item}`))) : null,
      next ? exactText(next.text, `Opening of context ${h.no + 1}`) : el("p", { text: "It is not recorded." }))];
}

const valueWords = (value) => value === null || value === undefined ? "none" : value === true ? "on" : value === false ? "off"
  : typeof value === "number" ? value.toLocaleString(undefined, { maximumFractionDigits: 6 }) : typeof value === "object" ? JSON.stringify(value) : String(value);
const valuesTable = (entries) => entries.length ? factsTable(entries.map(([key, value]) => [named(key), valueWords(value)])) : el("p", { class: "small muted", text: "None recorded." });

// The kinds of event in the timeline, as they are counted.
const EVENT_KINDS = { message: "Messages", message_state: "Message receipts", context: "Contexts begun or ended", saved_text: "Saved texts",
  notes: "Notes changes", stop: "Stops and starts", reply_cut: "Replies cut short", guard: "Repetition stopped", error: "Tool errors", record: "Other records" };
const STOPPED_PARTS = { pc: ["Thinking stopped", "Thinking resumed"], outage: ["Model server unavailable", "Model server available again"],
  machine: ["Computer unavailable", "Computer available again"], files: ["Memory files unavailable", "Memory files available again"] };

// (what a tool works with, in the words of the page)
const ERROR_FROM = { notes_add: "the notes", search: "its memory", read: "its memory", read_page: "a web page", web_search: "the web search", desktop: "its screen", read_mail: "its messages", send_mail: "its messages" };
const errorPart = (tool) => tool ? ERROR_FROM[SAME_STEP[tool] || tool] || named(tool) : "a tool";

function eventWords(e) {
  if (e.what === "to_other_model") return theOther("To the other model");
  if (e.what === "from_other_model") return theOther("From the other model");
  if (e.type === "message") return e.what === "from_model" ? "Message from the model" : e.from_outside ? "Your message to the model" : "Message to the model";
  if (e.type === "message_state") return { listed: "Message seen by the model", read: "Message read by the model" }[e.what] || "Message not sent";
  if (e.type === "context") return { began: `Context ${e.context} began`, asked: "Last reply of the context asked for",
    ended_by_model: "The model ended the context" }[e.what] || "Context ended";
  if (e.type === "saved_text") return "Text saved for the next context";
  if (e.type === "notes") return String(e.via).startsWith("owner-restore:") ? "Notes: an earlier version put back" : e.from_outside ? "Notes changed from outside the run" : "Notes changed by the model";
  if (e.type === "reply_cut") return "Reply cut short";
  if (e.type === "guard") return "Repetition stopped";
  if (e.type === "error") return `Error from ${errorPart(e.tool)}`;
  if (e.type !== "stop") return "Record of the harness";
  const part = STOPPED_PARTS[e.cause];
  if (part && (e.what === "began" || e.what === "ended")) return part[e.what === "began" ? 0 : 1];
  if (e.what === "started") return e.from_outside ? "Started again by you" : "Harness started";
  if (e.what === "ended_by_model") return "The model ended the run";
  if (e.what === "at_once") return "Stopped at once";
  if (e.what === "restarted") return "Restarted after an unfinished stop";
  if (e.what === "cleared") return "Stop cleared";
  return e.cause === "by_hand" ? "Stopped by hand" : e.cause === "self" ? "Stopped by the harness" : "Stopped";
}

async function timelineNodes(after = 0) {
  const path = `/api/timeline?${after ? `after=${after}&` : ""}`, first = await api(path.slice(0, -1), 20000);
  if (first.waiting) return [el("p", { class: "muted", text: NOTHING_YET })];
  return [...notKept(first.unavailable), ...pagedList(first, path, "Earlier events", (page) => page.events.map((e) =>
    inColour(eventRow(eventWords(e), dotted(known(e.ts, when), e.context && `context ${e.context}`, itemLink(e.item, `item ${e.item}`),
      e.about && itemLink(e.about, `message in item ${e.about}`)), e.text), /_other_model$/.test(e.what) ? byWriter(e.what === "from_other_model") : "")), "No events recorded.")];
}

// What is new since item `since`: each kind counted, then all of it in order.
async function eventsSince(since) {
  const [new_, list] = await Promise.all([api(`/api/timeline/since?item=${since}`, 20000), timelineNodes(since)]);
  if (new_.place === "past_the_end") return [el("p", { text: "That place is past the end of this archive, so nothing can be counted from it." })];
  const rows = Object.keys(EVENT_KINDS).filter((kind) => new_.events?.[kind]).map((kind) => {
    const found = new_.events[kind];
    return [EVENT_KINDS[kind], num(found.count), itemLink(found.first, "go to the first")];
  });
  return [...(rows.length ? [table(["event", "how many", ""], rows)] : []), ...list];
}

async function awayPage() {
  if (S.away) return [...awayNodes(S.away), readWhenOpened("Events since then", () => eventsSince(S.away.since))];
  if (S.awayLoading) return [el("p", { text: "Still loading. Open this page again in a moment." })];
  // With nothing new in between, what is told can span several visits: it is offered here, never announced as new.
  const since = S.unchangedItem, history = await api(`/api/alerts?since=${since}`, 10000);
  return [el("p", { text: `Nothing new since then. ${since ? `Alerts from item ${since} on, perhaps of earlier visits too:` : "Alerts:"}` }), ...historyNodes(history, since)];
}

const classed = (name, head, rows) => { const made = table(head, rows); made.className = name; return made; };
function siteTime(c) {
  const ts = Date.parse(String(c.time).replace(/([+-]\d\d)(\d\d)$/, "$1:$2")) / 1000;
  return el("td", {}, el("span", { class: "no-wrap", title: c.time, text: ts ? when(ts) : c.time || "–" }));
}
const siteBytes = (n) => typeof n === "number" ? diskSize(n) : n ?? "";

Object.assign(PANELS, {
  // (what is new since the last visit stands above all events, folded: the Live view says it in one line)
  async timeline() {
    const since = S.away || S.awayLoading ? part("While you were away", awayPage) : S.unchangedItem == null ? null : readWhenOpened("While you were away", awayPage);
    return [...(since ? [since, el("h3", { text: "All events" })] : []), ...await timelineNodes()];
  },

  async notes() {
    const { versions } = await api("/api/notes");
    if (!versions.length) return [el("p", { class: "muted", text: "No notes yet. The model writes them for itself." })];
    const out = [];
    const newest = versions[versions.length - 1];
    const textBox = el("pre", { class: "block" });
    const pick = { a: versions.length > 1 ? versions[versions.length - 2].id : newest.id, b: newest.id };
    let request = 0;
    const select = (side, id) => { pick[side] = id; request++; textBox.replaceChildren(); };
    const rows = [...versions].reverse().map((v) => [
      el("input", { type: "radio", name: "va", "aria-label": `compare from version ${v.id}`, checked: v.id === pick.a, onchange: () => select("a", v.id) }),
      el("input", { type: "radio", name: "vb", "aria-label": `compare to version ${v.id}`, checked: v.id === pick.b, onchange: () => select("b", v.id) }),
      el("button", { type: "button", class: "linkish", text: `version ${v.id}`, onclick: () => showVersion(v.id) }),
      when(v.ts), v.context_no ?? "–", `${num(v.chars)} (+${num(v.added)} / -${num(v.removed)})${v.large_deletion ? ", large deletion" : ""}`, v.who]);
    async function show(path, render) {
      const asked = ++request;
      textBox.textContent = "Loading…";
      try {
        const result = await api(path, 10000);
        if (asked === request) textBox.replaceChildren(...render(result));
      } catch (e) { if (asked === request) textBox.textContent = e.message; }
    }
    function showVersion(id) {
      return show(`/api/notes/text?id=${id}`, (t) => [
        el("div", { class: "small muted", text: `version ${t.id}, ${when(t.ts)}, ${num(t.chars)} characters` }), t.text || "(empty)"]);
    }
    function compare() {
      const { a, b } = pick;
      return show(`/api/notes/diff?a=${a}&b=${b}`, (d) => [
        el("div", { class: "small muted", text: `from version ${a} to version ${b}: added lines are marked +, removed lines -` }),
        ...d.lines.map(([m, t]) => el("div", { class: m === "+" ? "diff-add" : m === "-" ? "diff-del" : "", text: `${m} ${t}` }))]);
    }
    // (the text as it is now comes first: it is what one looks for)
    out.push(textBox, ...(versions.length < 2 ? [] : [el("details", {}, el("summary", { text: `${num(versions.length)} versions` }),
      el("p", { class: "small muted", text: "A click on a version shows its text above. To see what changed, pick two and compare them." }),
      table(["from", "to", "", "when", "context", "characters", "who changed it"], rows),
      el("div", { class: "row" }, el("button", { type: "button", text: "Compare the two picked", onclick: compare })))]),
      ...(S.info.help ? [] : [el("h3", { text: "Restore an earlier version" }),
        el("p", { class: "small", text: "Only by command, and only while the model is stopped. Put the version number in place of N:" }),
        copyLine(S.info.commands.restore)]));
    await showVersion(newest.id);
    return out;
  },

  // (each context with the text it left for the next one)
  async journal() {
    const first = await api("/api/contexts", 20000);
    if (first.waiting) return [el("p", { class: "muted", text: NOTHING_YET })];
    const unplaced = first.archive_alarms_unplaced;
    return [...notKept(first.unavailable),
      unplaced ? el("p", { class: "small muted", text: `${counted(unplaced, "alarm")} of the whole archive cannot be placed in one context.` }) : null,
      ...pagedList(first, "/api/contexts?", "Earlier contexts", (page) => page.contexts.map((c) => el("li", {}, contextNode(c))), "No contexts recorded."),
      readWhenOpened("All saved texts in one list", async () => {
        const { entries } = await api("/api/journal");
        return entries.length ? entries.map((e) => el("details", {},
          el("summary", { text: `${when(e.ts)}: context ${e.context_no ?? "–"}${e.edit_of ? `, a later change of entry ${e.edit_of}` : ""}, item ${e.item_id ?? "–"}` }),
          el("pre", { class: "block", text: e.text }))) : [el("p", { class: "muted", text: "No journal entries yet. One is written when a context ends." })];
      })].filter(Boolean);
  },

  async bookmarks() {
    const [first] = await Promise.all([api("/api/bookmarks", 10000), loadMarks().catch(() => {})]);
    return pagedList(first, "/api/bookmarks?", "Earlier bookmarks", (page) => page.bookmarks.map(markRow),
      "No bookmarks yet. Point at an entry in the Live view and press its bookmark button.");
  },
  async egress() {
    if (!S.info.live) return [el("p", { class: "muted", text: "Websites are not available for a finished run." })];
    if (S.info.world !== "vm") return [el("p", { class: "muted", text: "This run has no computer, so it has no websites." })];
    const filter = el("input", { type: "search", placeholder: "Filter by website", "aria-label": "Filter by website" });
    const box = el("div");
    let revision = 0;
    const load = async (asked, before) => {
      const path = `/api/egress?host=${encodeURIComponent(filter.value)}&paged=1`;
      let r;
      try { r = await api(path + (before ? "&before=" + encodeURIComponent(before) : ""), 15000); }
      catch (e) {
        if (asked !== revision) return;
        if (before) throw e;
        box.textContent = e.message;
        readLater(e, () => { if (asked === revision && box.isConnected) load(asked); });
        return;
      }
      if (asked !== revision) return;
      if (!before) box.replaceChildren();
      if (r.records.length) box.append(classed("sites", ["time", "website", "result", "sent", "received"], r.records.map((c) => c.switched ? el("tr", { class: "muted" }, siteTime(c), el("td", { colspan: "4", text: `Internet turned ${c.switched}` })) : [
        siteTime(c).firstElementChild,
        el("span", { class: "any-wrap", text: c.host ?? "–" }, el("wbr"), c.port != null ? `:${c.port}` : ""),
        el("div", {}, el("span", { class: c.allowed ? "" : c.off ? "muted" : "refused", text: c.allowed ? "allowed" : "refused" }), c.why ? el("div", { class: "small muted", text: c.why }) : null),
        siteBytes(c.bytes_out), siteBytes(c.bytes_in)])));
      else box.append(el("p", { class: "muted", text: r.nothing_yet ? "Nothing has been recorded yet: this run has not been started."
        : before || r.before ? "No matches in this period." : filter.value ? "No matches." : "No websites yet." }));
      if (r.note) box.append(el("p", { class: "small muted", text: r.note }));
      if (r.before) box.append(historyButton("Earlier websites", r.before, (cursor) => load(asked, cursor)));
    };
    filter.addEventListener("input", () => {
      const asked = ++revision;
      box.textContent = "Loading…";
      clearTimeout(filter._t);
      filter._t = setTimeout(() => load(asked), 300);
    });
    await load(revision);
    // (the PC keeps one list for the one computer that runs use after another)
    return [filter, el("p", { class: "small muted", text: "Runs with a computer use the same one after another: this list can hold websites of your other runs too." }), box];
  },

  async alarms() {
    const { alarms } = await api("/api/alarms");
    if (!alarms.length) return [el("p", { class: "muted", text: "The model has not set any alarms." })];
    return [classed("alarms", ["due", "note", "set at", "came due"],
      alarms.map((a) => [when(a.due_ts), a.note, when(a.set_ts), a.fired_ts ? when(a.fired_ts) : "not yet"]))];
  },

});
