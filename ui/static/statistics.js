// Statistics: what a run did, in a few numbers and calm graphs, and all runs beside each other. Everything is counted
// on the PC (ui/statistics.py). The colours are those of the Live view for the same things.
"use strict";

const STAT_RANGES = [["0", "Whole time"], ["7", "Last 7 days"], ["1", "Last 24 hours"]];
const STAT_AGAIN = 30000, STAT_COUNTING = 700;
const shortly = new Intl.NumberFormat("en", { notation: "compact", maximumFractionDigits: 1 });
const brief = (n) => (n == null ? "–" : n < 10000 ? num(Math.round(n)) : shortly.format(n));
const share = (part, whole) => (whole > 0 ? `${part > 0 && part / whole < 0.01 ? "<1" : Math.round(part / whole * 100)}%` : "–");
const speedWords = (n) => (n == null ? "–" : `${n < 10 ? n.toFixed(1) : Math.round(n)} tok/s`);
const TIME_ABOUT = "Thinking is the time of the finished replies, from the request to the last word. Tools and waiting is the rest while it runs: its commands and web pages, and waiting for the model or its computer. " +
  "After an end without a proper stop, the time counts up to the last thing recorded.";
const READ_ABOUT = "With every reply the model is sent its whole context. Most of that it still has from the reply before. Counted here is what it had to read anew.";
const WRITTEN_ABOUT = "Thoughts, answers and tool calls together, as the model server counted them.";
const SPEED_ABOUT = "How fast it writes, as the model server measured it. Reading what is new before a reply is not in it.";

// The parts of the time, from the bottom up. (its two colours that some eyes cannot tell apart never touch)
const TIME_PARTS = [["thinking", "Thinking", "--think"], ["pausing", "Pausing", "--rest"], ["working", "Tools and waiting", "--did"], ["stopped", "Stopped", "--off"]];
const STAT_TOOLS = { shell: "Commands", read_page: "Pages read", web_search: "Web searches", desktop: "Screen, mouse and keyboard", search: "Memory searches", read: "Memory read",
  notes_add: "Notes added", notes_replace: "Notes changed", pause: "Pauses", set_alarm: "Alarms set", set_watch: "Watches", read_mail: "Messages opened", send_mail: "Messages sent", send_message: "Messages to the other model",
  end_context: "Contexts ended", terminate_execution_permanently: "Ended its running", other: "Unknown tools" };
const STAT_GUARD = { circling: "Went round in circles", same_call: "The same call again and again", backstop: "Thought until its room ran out", other: "Other" };

// ---- time

const columnDate = (ts, more) => new Date(ts * 1000).toLocaleDateString(undefined, more);
const hourOf = (ts) => { const d = new Date(ts * 1000); return `${pad(d.getHours())}:${pad(d.getMinutes())}`; };
// One column in words.
function columnWords(unit, from, to) {
  const date = columnDate(from, { weekday: "short", day: "numeric", month: "short" });
  if (unit === "hour" || unit === "part") return `${date}, ${hourOf(from)} to ${hourOf(to)}`;
  if (unit === "day") return date;
  if (unit === "week") return `${columnDate(from, { day: "numeric", month: "short" })} to ${columnDate(to - 43200, { day: "numeric", month: "short", year: "numeric" })}`;
  return columnDate(from, { month: "long", year: "numeric" });
}
// The few columns that get a word under them.
function columnMarks(unit, starts) {
  const natural = starts.map((ts, i) => [i, new Date(ts * 1000).getHours()]).filter(([, hour]) => (unit === "hour" ? hour % 6 === 0 : unit === "part" ? hour === 0 : true)).map(([i]) => i);
  const step = Math.max(1, Math.ceil(natural.length / 7));
  const words = (ts) => (unit === "hour" ? hourOf(ts) : columnDate(ts, unit === "month" ? { month: "short", year: "2-digit" } : { day: "numeric", month: "short" }));
  return natural.filter((_, i) => i % step === 0).map((i) => [i, words(starts[i])]);
}

// ---- one graph

// The highest value of the axis, clean and with a clean half. Of what is counted in whole ones the half is whole too.
function niceTop(most, whole) {
  if (!(most > 0)) return whole ? 2 : 1;
  const ten = 10 ** Math.floor(Math.log10(most));
  return [1, 2, 3, 4, 5, 6, 8, 10, 20].map((n) => n * ten).find((n) => n >= most * 0.999 && (!whole || n % 2 === 0));
}
const dyed = (node, colour) => { node.style.background = `var(${colour})`; return node; };
const swatch = (colour, line) => dyed(el("span", { class: line ? "stat-key line" : "stat-key", "aria-hidden": "true" }), colour);

// `parts`: [name, words, colour, how its value is said], drawn on each other from the bottom up. `line`: one part as a line.
function statGraph(data, { title, about, parts, say = brief, top, axis = say, line, head, whole = true, extra }) {
  const { edges, unit, series } = data, starts = edges.slice(0, -1), count = starts.length;
  const sum = (i) => parts.reduce((n, [name]) => n + (series[name][i] || 0), 0);
  const most = top || niceTop(Math.max(...starts.map((_, i) => sum(i))), whole);
  const columns = starts.map((_, i) => {
    const bar = el("div", { class: "stat-bar" });
    const there = top ? sum(i) / (edges[i + 1] - edges[i]) : sum(i) / most;
    if (!line && sum(i) > 0) {
      bar.style.height = `${Math.max(there * 100, 1)}%`;
      // (the last one is on top: a flex column that begins at the bottom)
      for (const [name, , colour] of parts) if (series[name][i] > 0) {
        const piece = dyed(el("div", { class: "stat-piece" }), colour);
        piece.style.flexGrow = String(series[name][i] / sum(i) * 100);         // (shares under 1 in all would not fill it)
        bar.append(piece);
      }
    }
    return el("div", { class: "stat-column" }, bar);
  });
  const tip = el("div", { class: "stat-tip", role: "status", hidden: true }), field = el("div", { class: "stat-field" }, ...columns);
  if (line) field.append(statLine(series[parts[0][0]], most, parts[0][2]));
  let on = -1;
  const show = (i) => {
    if (i === on) return;
    columns[on]?.removeAttribute("data-on");
    on = i;
    tip.hidden = i < 0;
    if (i < 0) return;
    columns[i].setAttribute("data-on", "");
    const rows = parts.map(([name, words, colour, as = say]) => el("div", {}, swatch(colour, true), el("strong", { text: as(series[name][i], i) }), el("span", { text: words })));
    tip.replaceChildren(el("div", { class: "muted", text: columnWords(unit, starts[i], edges[i + 1]) }), ...rows.reverse(), ...(extra ? [extra(i)].filter(Boolean) : []));
    // (beside the column, never over it, and inside the graph)
    const at = (i + 0.5) / count * 100, left = at > 50;
    tip.style.left = left ? "auto" : `calc(${at}% + 12px)`;
    tip.style.right = left ? `calc(${100 - at}% + 12px)` : "auto";
  };
  const plot = el("div", { class: "stat-plot", tabindex: "0", role: "group", "aria-label": `${title}. The arrow keys go from column to column.`,
    onpointermove: (e) => { const r = field.getBoundingClientRect(); show(Math.max(0, Math.min(count - 1, Math.floor((e.clientX - r.left) / r.width * count)))); },
    onpointerleave: () => { if (document.activeElement !== plot) show(-1); },
    onfocus: () => { if (on < 0) show(count - 1); }, onblur: () => show(-1),
    onkeydown: (e) => {
      const to = { ArrowLeft: on - 1, ArrowRight: on + 1, Home: 0, End: count - 1 }[e.key];
      if (to === undefined) return;
      e.preventDefault();
      show(Math.max(0, Math.min(count - 1, to)));
    } }, field, tip);
  const marks = columnMarks(unit, starts).map(([i, words], n) => {
    const mark = el("span", { class: n % 2 ? "stat-other" : "", text: words });
    mark.style.left = `${i / count * 100}%`;
    return mark;
  });
  const scale = [1, 0.5, 0].map((n) => el("span", { text: top ? `${n * 100}%` : n ? axis(most * n) : "0" }));
  return el("section", { class: "stat-box" }, el("h3", {}, title, about && infoButton(title.toLowerCase(), about)),
    head || (parts.length > 1 ? el("div", { class: "stat-legend" }, ...parts.map(([, words, colour]) => el("span", {}, swatch(colour), words))) : null),
    el("div", { class: "stat-graph" }, el("div", { class: "stat-scale", "aria-hidden": "true" }, ...scale), plot, el("div", { class: "stat-marks", "aria-hidden": "true" }, ...marks)));
}

// A line over the columns, broken where nothing was measured. A value alone between two gaps is a dot.
function statLine(values, most, colour) {
  const svg = (tag, attrs) => { const node = document.createElementNS("http://www.w3.org/2000/svg", tag); for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v); return node; };
  const at = (i) => `${i + 0.5} ${(100 - values[i] / most * 100).toFixed(2)}`, there = (i) => values[i] != null;
  let path = "";
  values.forEach((_, i) => { if (there(i)) path += there(i - 1) ? `L${at(i)}` : there(i + 1) ? `M${at(i)}` : `M${at(i)}h0`; });
  const box = svg("svg", { class: "stat-line", viewBox: `0 0 ${values.length} 100`, preserveAspectRatio: "none", "aria-hidden": "true" });
  const drawn = svg("path", { d: path });
  drawn.style.stroke = `var(${colour})`;
  box.append(drawn);
  return box;
}

// Named amounts, the largest first.
function statBars(rows, colour) {
  const most = Math.max(...rows.map((row) => row.n || 0), 0);
  return el("ul", { class: "stat-bars" }, ...rows.map((row) => {
    const bar = dyed(el("div", { class: row.n ? "some" : "" }), colour);
    bar.style.width = `${most ? (row.n || 0) / most * 100 : 0}%`;
    return el("li", {}, el("span", { class: "stat-name" }, ...[row.words].flat()), el("span", { class: "stat-track", "aria-hidden": "true" }, bar), el("span", { class: "stat-n", text: row.said ?? num(row.n) }));
  }));
}

// ---- this run

const tile = (words, value, under, about) => el("div", { class: "stat-tile" }, el("div", { class: "with-info muted" }, words, about && infoButton(words.toLowerCase(), about)), el("div", { class: "stat-value", text: value }), el("div", { class: "small muted", text: under || "" }));

function statTiles({ total, now, since }) {
  const messages = total.from_you + total.from_model;
  return el("div", { class: "stat-tiles" },
    tile("Time running", span(total.running), `${share(total.running, now - since)} of ${span(now - since)}`),
    tile("Tokens written", brief(total.written), `in ${counted(total.replies, "reply", "replies")}`, WRITTEN_ABOUT),
    tile("Tokens read", brief(total.read), total.reused_share == null ? "" : `${Math.floor(total.reused_share * 100)}% of the context reused`, READ_ABOUT),
    total.speed == null ? null : tile("Speed", speedWords(total.speed), "", SPEED_ABOUT),
    total.cost == null ? null : tile("Cost", usd(total.cost), "", "Counted on this PC, as at the head of the Live view. Only the provider's own bill is exact."),
    tile("Contexts", num(total.contexts), ""),
    tile("Messages", num(messages), messages ? `${num(total.from_you)} from you, ${num(total.from_model)} from the model` : ""));
}

function statPage(data) {
  const { total, series } = data, timeOf = (name) => (value, i) => `${span(value)} · ${share(value, TIME_PARTS.reduce((n, [part]) => n + series[part][i], 0))}`;
  const all = TIME_PARTS.reduce((n, [part]) => n + total[part], 0);
  const legend = el("dl", { class: "stat-legend stat-times" }, ...TIME_PARTS.map(([name, words, colour]) => el("div", {}, swatch(colour), el("dt", { text: words }), el("dd", {}, el("strong", { text: span(total[name]) }), ` ${share(total[name], all)}`))));
  const guard = data.guard.map(({ name, n }) => ({ words: STAT_GUARD[name] || STAT_GUARD.other, n }));
  const tools = data.tools.map(({ name, n }) => ({ words: theOther(STAT_TOOLS[name] || STAT_TOOLS.other), n }));
  const none = (words) => el("p", { class: "muted", text: words });
  return [statTiles(data),
    statGraph(data, { title: "Time", about: TIME_ABOUT, head: legend, top: 1, parts: TIME_PARTS.map(([name, words, colour]) => [name, words, colour, timeOf(name)]) }),
    el("div", { class: "stat-pairs" },
      statGraph(data, { title: "Tokens written", about: WRITTEN_ABOUT, parts: [["written", "written", "--think"]] }),
      statGraph(data, { title: "Tokens read", about: READ_ABOUT, parts: [["read", "read", "--back"]] }),
      total.speed == null ? null : statGraph(data, { title: "Speed", about: SPEED_ABOUT, line: true, whole: false, say: speedWords, axis: (n) => num(n), parts: [["speed", "on average", "--accent"]] }),
      total.cost == null ? null : statGraph(data, { title: "Cost", about: "What the provider charges for its replies, counted on this PC.", whole: false, say: usd, parts: [["cost", "cost", "--accent"]] }),
      statGraph(data, { title: "Messages", say: num, parts: [["from_model", "From the model", "--mail-out"], ["from_you", "From you", "--text"]] }),
      statGraph(data, { title: "Notes and journal", say: num, about: ["Every change the model made to its notes, and one journal entry for each context that ended with one.", data.notes_size != null && `Its notes hold ${num(data.notes_size)} characters now.`].filter(Boolean).join(" "),
        parts: [["notes", "Changes of its notes", "--think"], ["journal", "Journal entries", "--journal"]] }),
      el("section", { class: "stat-box stat-tall" }, el("h3", {}, "Tools", infoButton("tools", "How often it used each one, also where that failed.")), tools.length ? statBars(tools, "--did") : none("None used.")),
      el("section", { class: "stat-box" }, el("h3", {}, "Repetition stopped", infoButton("repetition stopped", "How often the harness stepped in because the model repeated itself or its thought did not end.")),
        guard.length ? statBars(guard, "--step") : none("Never."))),
    statTable(data)];
}

// The same numbers in words, for whoever reads them better so. (it scrolls by itself, also with the keyboard)
const numbers = (about, ...nodes) => el("div", { class: "stat-table", tabindex: "0", role: "region", "aria-label": about }, ...nodes);
const STAT_ROWS = [["Running", "running", span], ...TIME_PARTS.map(([name, words]) => [words, name, span]), ["Tokens written", "written", num], ["Tokens read", "read", num], ["Speed", "speed", speedWords],
  ["Cost", "cost", (n) => usd(n)], ["Replies", "replies", num], ["Contexts", "contexts", num], ["From you", "from_you", num], ["From the model", "from_model", num], ["Tools used", "tools", num],
  ["Notes", "notes", num], ["Journal", "journal", num], ["Repetition stopped", "guard", num]];
function statTable(data) {
  const { edges, unit, series, total } = data, rows = STAT_ROWS.filter(([, name]) => series[name] && total[name] != null), body = numbers("All numbers");
  return el("details", { id: "stat-table", ontoggle: (e) => {
    if (!e.target.open || body.firstElementChild) return;
    body.append(table(["Time", ...rows.map(([words]) => words)], [["All", ...rows.map(([, name, say]) => say(total[name]))],
      ...edges.slice(0, -1).map((from, i) => [columnWords(unit, from, edges[i + 1]), ...rows.map(([, name, say]) => say(series[name][i]))]).reverse()]));
  } }, el("summary", { text: "All numbers as a table" }), body);
}

const countingNodes = (done) => [el("p", { text: "This run is counted for the first time. That is done once and does not hold up the run." }), el("progress", { max: "1", value: String(done), "aria-label": "How much is counted" })];

// ---- all runs

const STAT_MEASURES = [["running", "Time running", "--step", span], ["thinking", "Time thinking", "--think", span], ["written", "Tokens written", "--think", brief], ["read", "Tokens read", "--back", brief],
  ["speed", "Speed", "--step", speedWords], ["contexts", "Contexts", "--step", num], ["from_model", "Messages from the model", "--mail-out", num], ["from_you", "Messages from you", "--step", num],
  ["tools", "Tools used", "--did", num], ["notes", "Changes of its notes", "--think", num], ["guard", "Repetition stopped", "--step", num], ["cost", "Cost", "--step", (n) => usd(n)]];

function compareNodes({ runs }, measure, choose) {
  if (!runs.length) return [el("p", { class: "muted", text: "No runs to compare." })];
  const has = (name) => runs.some((run) => run.total?.[name] != null), offer = STAT_MEASURES.filter(([name]) => has(name) || name === "running");
  const [name, words, colour, say] = offer.find(([key]) => key === measure) || offer[0];
  const select = el("select", { id: "stat-measure", onchange: () => choose(select.value) }, ...offer.map(([key, text]) => el("option", { value: key, text, selected: key === name })));
  const value = (run) => run.total?.[name] ?? null, sorted = [...runs].sort((a, b) => (value(b) ?? -1) - (value(a) ?? -1));
  const named = (run) => [el("strong", { text: run.name }), run.open && el("span", { class: "tag", text: "Open" }), run.model && el("span", { class: "small muted", text: run.model })];
  return [el("section", { class: "stat-box" }, el("div", { class: "stat-choice" }, el("label", { for: "stat-measure", text: "Compare" }), select),
    statBars(sorted.map((run) => ({ words: named(run).filter(Boolean), n: value(run), said: run.counting != null && !run.total ? "Being counted…" : value(run) == null ? "–" : say(value(run)) })), colour)),
  numbers(`All numbers, sorted by ${words.toLowerCase()}`, table(["Run", ...offer.map(([, text]) => text)],
    sorted.map((run) => [run.name, ...offer.map(([key, , , as]) => (run.total?.[key] == null ? "–" : as(run.total[key])))])))];
}

// ---- the two pages: one row to choose the time, and under it what belongs to it, drawn again by itself

function statisticsPage(tab, path, draw) {
  const body = el("div", { class: "stat-page" }, el("p", { class: "muted", text: "…" })), said = el("p", { class: "problem", role: "status", hidden: true });
  const kept = store.get("statistics", "0"), page = { days: STAT_RANGES.some(([key]) => key === kept) ? kept : "0", asked: 0, last: null };
  // (what is being pointed at or read with the keyboard is not taken away)
  const inUse = () => body.contains(document.activeElement) || [...body.querySelectorAll(".stat-tip")].some((tip) => !tip.hidden);
  const put = (found) => {
    const open = body.querySelector("#stat-table")?.open, at = $("panel").scrollTop;
    page.last = found;
    body.replaceChildren(...draw(found, page, put).filter(Boolean));
    const more = body.querySelector("#stat-table");
    if (open && more) more.open = true;
    $("panel").scrollTop = at;
  };
  async function load(fresh) {
    const mine = ++page.asked;
    let wait = STAT_AGAIN;
    if (fresh) body.setAttribute("data-old", "");                         // (the old ones stay in their place until the new ones come)
    if (fresh || !document.hidden) try {
      const found = await api(`${path}?days=${page.days}&zone=${encodeURIComponent(deviceZone())}`, 20000);
      if (mine !== page.asked) return;
      if (found.counting != null || found.runs?.some((run) => run.counting != null)) wait = STAT_COUNTING;
      if (fresh || !inUse()) put(found);
      said.hidden = true;
      body.removeAttribute("data-old");
    } catch (e) {
      if (mine !== page.asked) return;
      if (!page.last) body.replaceChildren();
      body.removeAttribute("data-old");
      Object.assign(said, { textContent: `${e.message[0].toUpperCase()}${e.message.slice(1)}. It is tried again.`, hidden: false });
      readLater(e, () => { if (mine === page.asked && body.isConnected) load(false); });
    }
    setTimeout(() => { if (mine === page.asked && body.isConnected && detailVisible(tab)) load(false); }, wait);
  }
  load(true);
  return [segments(`${tab}-time`, "Time", STAT_RANGES, page.days, (days) => { page.days = days; store.set("statistics", days); load(true); }), said, body];
}

Object.assign(PANELS, {
  statistics: async () => statisticsPage("statistics", "/api/statistics", (found) => (found.empty ? [el("p", { class: "muted", text: "Nothing yet. It is counted once the run has begun." })]
    : found.counting != null ? countingNodes(found.counting) : statPage(found))),
  compare: async () => statisticsPage("compare", "/api/statistics/runs", (found, page, put) => compareNodes(found, page.measure, (measure) => { page.measure = measure; put(found); $("stat-measure").focus(); })),
});
