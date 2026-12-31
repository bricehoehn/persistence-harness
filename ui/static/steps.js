// Live view, Messages: what it does stands folded in one line of plain words, and a click opens it. What it thinks and
// says, messages and whatever went wrong stay whole. Only the drawing is folded: the record and the search know each step.
"use strict";

const STEP_WORDS = {
  shell: ["Ran a command", (n) => `Ran ${n} commands`],
  read_page: ["Read a page", (n) => `Read ${n} pages`],
  web_search: ["Searched the web", (n) => `Searched the web ${n} times`],
  look: ["Looked at the screen", (n) => `Looked at the screen ${n} times`],
  desktop: ["Used mouse and keyboard", (n) => `Used mouse and keyboard ${n} times`],
  search: ["Searched its memory", (n) => `Searched its memory ${n} times`],
  read: ["Read in its memory", (n) => `Read in its memory ${n} times`],
  notes_add: ["Wrote a note", (n) => `Wrote ${n} notes`],
  pause: ["Paused", (n) => `Paused ${n} times`],
  set_alarm: ["Set an alarm", (n) => `Set ${n} alarms`],
  set_watch: ["Set a watch", (n) => `Set ${n} watches`],
  read_mail: ["Opened a message", (n) => `Opened ${n} messages`],
  send_mail: ["Wrote to you", (n) => `Wrote to you ${n} times`],
  send_message: ["Wrote to the other model", (n) => `Wrote to the other model ${n} times`],
  end_context: ["Ended the context", (n) => `Ended the context ${n} times`],
};
const SAME_STEP = { web_fetch: "read_page", archive_search: "search", archive_read: "read", computer: "desktop", memory_append: "notes_add",
  notes_replace: "notes_add", memory_replace: "notes_add" };           // (the names of a tool in older and newer runs)
const KINDS_NAMED = 3, STEP_TEXT = 700, STEPS_DRAWN = 100;

function stepKind(item) {
  const tool = SAME_STEP[item.tool] || String(item.tool);
  return tool === "desktop" && /"action": ?"screenshot"/.test(item.text) ? "look" : tool;
}
function stepWords(items) {
  const counts = new Map(), said = !S.sorts || S.sorts.has("mail");
  for (const item of items) if (item.group === "did") counts.set(stepKind(item), (counts.get(stepKind(item)) || 0) + 1);
  // (a message stands in the stream itself, so the step that sent it is not said again, nor that it was sent)
  if (!counts.size) {
    const back = items.filter((item) => item.group === "came_back"), sent = back.filter((item) => said && !item.error && ["send_mail", "send_message"].includes(item.tool));
    return back.length && sent.length === back.length ? "" : counted(back.length - sent.length || 1, "result");
  }
  if (said && ["send_mail", "send_message"].filter((tool) => counts.delete(tool)).length && !counts.size) return "";
  const named = [...counts].map(([kind, n]) => {
    const [one, many] = Object.hasOwn(STEP_WORDS, kind) ? STEP_WORDS[kind] : [`Used ${kind}`, (times) => `Used ${kind} ${times} times`];
    return theOther(n === 1 ? one : many(num(n)));
  });
  return named.slice(0, KINDS_NAMED).map((words, i) => (i ? words[0].toLowerCase() + words.slice(1) : words)).join(", ") + (named.length > KINDS_NAMED ? ", and more" : "");
}

// One step in plain words, and what it was about: ["Ran", "python3 tide.py"]. What was sent, word for word, is one click further.
const STEP_SAID = {
  shell: ["Ran", "command"], read_page: ["Read", "url"], web_search: ["Searched the web for", "query"], search: ["Searched its memory for", "query"],
  read: ["Read in its memory", "item"], notes_add: ["Wrote a note", "text"], notes_replace: ["Changed a note", "new"], memory_replace: ["Changed a note", "new"],
  pause: ["Paused, minutes", "minutes"], set_alarm: ["Set an alarm", "note"], send_mail: ["Wrote to you", "text"], send_message: ["Wrote to the other model", "text"], read_mail: ["Opened a message", ""], end_context: ["Ended the context", ""],
};
const HANDS = { screenshot: "Looked at the screen", left_click: "Clicked", double_click: "Double-clicked", right_click: "Right-clicked", type: "Typed", key: "Pressed", scroll: "Scrolled", mouse_move: "Moved the mouse", wait: "Waited" };
function stepSaid(item) {
  const sent = item.text.slice(String(item.tool).length).trim(), kind = SAME_STEP[item.tool] || String(item.tool);
  let given;
  try { given = JSON.parse(sent); } catch { given = null; }                       // (a long one is not all here)
  const of = (name) => {
    const value = given ? given[name] : new RegExp(`"${name}": ?"((?:[^"\\\\]|\\\\.)*)`).exec(sent)?.[1].replace(/\\n/g, "\n").replace(/\\(.)/g, "$1");
    return Array.isArray(value) ? value.join(", ") : value === undefined || value === null || typeof value === "object" ? "" : String(value);
  };
  if (kind === "desktop") return [HANDS[of("action")] || `Used its computer: ${of("action")}`, of("text") || of("key") || of("coordinate")];
  const [words, about] = STEP_SAID[item.tool] || STEP_SAID[kind] || [`Used ${item.tool}`, ""];
  return [theOther(words), about ? of(about) || of("source") : ""];
}

const isStep = (item) => !item.error && (item.group === "did" || item.group === "came_back");
// (what the program tells it between two steps, as the time, and the change of its notes that a step made)
const goesWithSteps = (item) => isStep(item) || (item.group === "shown" && !item.fold) || (item.group === "notes" && item.source === "self");
const together = (a, b) => a.ctx === b.ctx && day(a.ts) === day(b.ts);

function stepsEntry(prev, item) {
  const words = el("span", { class: "steps-words" }), time = el("span", { class: "time" }), list = el("div", { class: "steps-list" });
  // (who opens one wants to read it: what comes next does not push it away)
  const box = el("details", { class: "steps", ontoggle: () => {
    keepPlace(() => drawSteps(entry));
    if (!box.open && atNewest() && nearEnd()) S.stay.set(true);
  } },
    el("summary", { onclick: () => S.stay.set(false) }, words, time), list);
  const entry = el("div", { class: "entry" }, ...dividers(prev, item), box);
  entry._steps = { items: [], box, list, words, time, from: null };
  addSteps(entry, [item]);
  return entry;
}

// Steps come at the end of a line, or before its beginning when an older page is read.
function addSteps(entry, items, before = false) {
  const steps = entry._steps, light = items.map((item) => (item.text.length > STEP_TEXT ? { ...item, text: item.text.slice(0, STEP_TEXT), cut: true } : item));
  steps.items = before ? [...light, ...steps.items] : steps.items;
  if (!before) steps.items.push(...light);
  entry._item = steps.items[0];
  entry._end = steps.items.at(-1);
  steps.words.textContent = stepWords(steps.items);
  steps.box.hidden = !steps.words.textContent;
  steps.time.textContent = minute(entry._end.ts);
  steps.time.setAttribute("title", when(entry._end.ts));
  if (steps.from === null) return;
  if (before) { steps.from += light.length; moreSteps(entry); } else steps.list.append(...light.map(itemNode));
}

// Drawn only while it is open, and only the newest of many: a line can hold thousands.
function drawSteps(entry) {
  const steps = entry._steps;
  if (!steps.box.open) { steps.from = null; steps.list.replaceChildren(); return; }
  if (steps.from !== null) return;
  steps.from = Math.max(0, steps.items.length - STEPS_DRAWN);
  steps.list.replaceChildren(...steps.items.slice(steps.from).map(itemNode));
  moreSteps(entry);
}
function moreSteps(entry) {
  const { list, from } = entry._steps;
  list.querySelector(".steps-more")?.remove();
  if (from) list.prepend(el("button", { type: "button", class: "more steps-more", text: `${num(from)} earlier steps`, onclick: () => keepPlace(() => earlierSteps(entry)) }));
}
function earlierSteps(entry, to = Math.max(0, entry._steps.from - STEPS_DRAWN)) {
  const steps = entry._steps, first = steps.list.querySelector(".steps-more");
  const next = first.nextElementSibling;
  for (const item of steps.items.slice(to, steps.from)) steps.list.insertBefore(itemNode(item), next || null);
  steps.from = to;
  moreSteps(entry);
}

// The node of item `id`; the line that holds it is opened down to it.
function findItem(id) {
  const there = entries().querySelector(`.item[data-id="${Number(id)}"]`);
  if (there) return there;
  const entry = [...entries().children].find((e) => e._steps?.items.some((item) => item.id === id));
  if (!entry) return null;
  const at = entry._steps.items.findIndex((item) => item.id === id);
  entry._steps.box.open = true;
  entry._steps.box.hidden = false;
  drawSteps(entry);
  if (at < entry._steps.from) earlierSteps(entry, Math.max(0, at - 5));
  return entry.querySelector(`.item[data-id="${Number(id)}"]`);
}

// Two entries that came with different pages: one line if they belong together, else the second has a new neighbour.
function joinEntries(a, b) {
  const lines = (entry) => [...entry.children].filter((node) => /^divider/.test(node.className));
  for (const line of lines(b)) line.remove();
  if (a._steps && b._steps && together(a._end, b._item)) {
    b.prepend(...lines(a));
    addSteps(b, a._steps.items, true);
    a.remove();
  } else if (a._signs && b._signs && together(a._end, b._item)) {
    b.prepend(...lines(a));
    addSigns(b, a._signs.items, true);
    a.remove();
  } else b.prepend(...dividers(a._end, b._item));
}

// The step under way, marked on the line it stands in.
function showRunning(d, now) {
  const found = d.what === "tool" && d.call_id ? [...entries().children].slice(-20)
    .find((e) => e._steps?.items.some((item) => item.group === "did" && item.call_id === d.call_id))?._steps : null;
  if (S.runningMark && S.runningOn !== found) { S.runningMark.remove(); S.runningMark = null; }
  if (!found) return;
  S.runningOn = found;
  if (!S.runningMark) {
    S.runningMark = el("span", { class: "running" });
    found.time.parentNode.insertBefore(S.runningMark, found.time);
  }
  S.runningMark.textContent = `running, ${span(d.since ? now - d.since : 0)}`;
}
