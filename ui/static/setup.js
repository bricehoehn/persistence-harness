// The first-time setup, on one page. The program decides and checks everything (/api/setup); this page shows what is
// set for this PC, sends what is changed, and shows the work. What it keeps of its own is only what has been typed and
// not yet sent, which parts are open, and the tick beside the terms.
"use strict";

const $ = (id) => document.getElementById(id);
const TOKEN = document.querySelector('meta[name="window-token"]').content;
// Plain words for engines, models and what is downloaded. The maker's exact name stands small beside them; a part that
// is not named here is shown by that name alone.
const PLAIN = { "llama-cuda13": "llama.cpp, for an NVIDIA graphics card", "llama-cuda12": "llama.cpp, for an NVIDIA graphics card with an older driver",
  "llama-vulkan": "llama.cpp, for AMD, Intel or another graphics card", "llama-cpu": "llama.cpp, without a graphics card (very slow)",
  "strata-cuda13": "Strata, for an NVIDIA graphics card", "strata-cuda12": "Strata, for an NVIDIA graphics card with an older driver",
  "model-q4": "Standard, with llama.cpp", "model-iq4": "Smaller, with llama.cpp", "model-q3": "Smallest, with llama.cpp", "model-compact": "Compact", "model-balanced": "Larger" };
const LOADS = { llama: "The engine that runs the model", strata: "The engine that runs the model", "strata-control": "The engine's helper", "cuda13-runtime": "NVIDIA's files for the engine",
  "cuda12-runtime": "NVIDIA's files for the engine", model: "The AI model", vision: "The model's part for pictures", "strata-pictures": "The model's part for pictures", "strata-ple": "The model's word table",
  "strata-draft": "The model's draft layer, for speed", "strata-tokenizer": "The model's tokenizer", embed: "Memory search", qemu: "Virtual computer (QEMU)",
  "debian-dvd": "Virtual computer, system (Debian)", "7zip": "Virtual computer, unpacker (7-Zip)", "vc-runtime": "Microsoft's runtime" };
const named = (o) => PLAIN[o.id] || o.title;
const loaded = (i) => LOADS[i.id] || LOADS[i.id.split("-")[0]] || i.title;
const exact = (o) => PLAIN[o.id] ? el("span", { class: "note", text: o.title.replace(/^Model /, "") }) : null;
const TEXTS = [["terms", "Terms of use"], ["privacy", "Privacy"], ["licence", "Licence"], ["components", "Parts used"]];
// tick: beside the terms. open: which part of the page is open to be changed. look: the page with the choices is wanted
// although something was begun already.
const S = { state: null, draft: {}, open: "", look: false, tick: false, fault: null, busy: false, lost: false, drawn: "", at: "", pick: null };

function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === false || value === null || value === undefined) continue;
    if (key === "class") node.className = value;
    else if (key === "text") node.textContent = value;
    else if (key.startsWith("on")) node[key] = value;
    else if (key === "checked" || key === "value") node[key] = value;
    else node.setAttribute(key, value === true ? "" : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
  return node;
}

// ---- the small "i": a word explained, for pointer, keyboard and touch
const Tip = {
  from: null,
  show(button, words) {
    const box = $("tip");
    this.from = button;
    box.textContent = words;
    box.hidden = false;
    const at = button.getBoundingClientRect(), room = document.documentElement.clientWidth, edge = 8;
    box.style.left = `${Math.max(edge, Math.min(at.left + at.width / 2 - box.offsetWidth / 2, room - box.offsetWidth - edge))}px`;
    box.style.top = `${at.bottom + box.offsetHeight + 12 <= innerHeight ? at.bottom + 6 : Math.max(edge, at.top - 6 - box.offsetHeight)}px`;
  },
  hide() { this.from = null; $("tip").hidden = true; },
};
function icon() {
  const ns = "http://www.w3.org/2000/svg", svg = document.createElementNS(ns, "svg"), circle = document.createElementNS(ns, "circle"),
        path = document.createElementNS(ns, "path");
  svg.setAttribute("class", "icon"); svg.setAttribute("viewBox", "0 0 20 20"); svg.setAttribute("aria-hidden", "true");
  for (const [k, v] of [["cx", 10], ["cy", 10], ["r", 7.5]]) circle.setAttribute(k, v);
  path.setAttribute("d", "M10 9.2v4.6M10 6.3v.1");
  svg.append(circle, path);
  return svg;
}
function info(about, words) {
  if (!words) return null;
  const b = el("button", { type: "button", class: "icon-button quiet info", "aria-label": `What is ${about}?`, "aria-describedby": "tip" }, icon());
  b.onpointerenter = (e) => { if (e.pointerType === "mouse") Tip.show(b, words); };
  b.onpointerleave = (e) => { if (e.pointerType === "mouse" && document.activeElement !== b) Tip.hide(); };
  b.onfocus = () => Tip.show(b, words);
  b.onblur = () => Tip.hide();
  b.onclick = () => Tip.show(b, words);
  return b;
}

// ---- words
const known = (v) => v !== null && v !== undefined && v !== "";
function size(bytes) {
  if (!known(bytes)) return "not known";
  if (bytes >= 2 ** 30) return `${(bytes / 2 ** 30).toFixed(bytes >= 10 * 2 ** 30 ? 0 : 1)} GB`;
  return `${Math.max(bytes ? 1 : 0, Math.round(bytes / 2 ** 20))} MB`;
}
const gb = (v) => known(v) ? `${v} GB` : "not known";

// ---- talking with the program
async function api(path, body) {
  let response;
  try {
    response = await fetch(path, body === undefined ? { cache: "no-store" }
      : { method: "POST", headers: { "Content-Type": "application/json", "X-Window-Token": TOKEN }, body: JSON.stringify(body) });
  } catch { throw Object.assign(new Error("The program did not answer."), { lost: true }); }
  let data = null;
  try { data = await response.json(); } catch { /* not ours any more */ }
  if (!response.ok || !data) {
    throw Object.assign(new Error(data?.error || "The program gave an answer this page cannot read."), { status: response.status, ours: !!data });
  }
  return data;
}
const pause = (ms) => new Promise((done) => setTimeout(done, ms));
// One request waits at a time for the next change. Setup is over when the address answers as something else:
// then the run's own page is loaded.
async function follow() {
  let after = 0;
  for (;;) {
    try {
      const state = await api(`/api/setup?after=${after}`);
      if (!Array.isArray(state.steps)) return location.replace("/");
      after = state.seq;
      if (S.lost) S.state = null;                                          // (a program that was started anew counts from one)
      S.lost = false;
      apply(state);
    } catch (e) {
      if (e.status === 404 || e.status === 200) return location.replace("/");
      S.lost = true;
      after = 0;
      render();
      await pause(2000);
    }
  }
}
function apply(state) {
  if (S.state && state.seq < S.state.seq && !S.lost) return;               // (an older answer that came late)
  S.state = state;
  render();
}
// A button's request. True when the program took it. `at`: the part of the page a refusal is shown in.
async function send(path, body, at = "") {
  const asked = JSON.stringify([path, body]);
  if (S.busy === asked) return false;                                      // (the same button pressed twice)
  while (S.busy) await pause(50);
  S.busy = asked;
  S.fault = null;
  document.body.setAttribute("aria-busy", "true");
  try {
    apply(await api(path, body));
    return true;
  } catch (e) {
    S.fault = { at, text: e.message, next: e.lost ? "Press the button again in a moment." : "" };
    render(true);
    $("screen").querySelector(".fault")?.scrollIntoView({ block: "nearest" });
    return false;
  } finally {
    S.busy = false;
    document.body.removeAttribute("aria-busy");
  }
}

// ---- what is chosen
const step = (id) => S.state.steps.find((s) => s.id === id) || { id, values: {}, problems: [], notes: [], none: true };
const value = (id, key, otherwise) => {
  const typed = S.draft[id]?.[key], kept = step(id).values?.[key];
  return typed !== undefined ? typed : known(kept) ? kept : otherwise;
};
function type(id, key, v, again) {
  (S.draft[id] ||= {})[key] = v;
  if (again) render(true);
}
const ownServer = () => "url" in (step("engine").values || {});
// A choice is taken at once. The part of the page it was made in closes when the program took it, unless it is to stay open.
async function take(id, values, stays) {
  if (!await send("/api/setup/step", { step: id, values }, id)) return false;
  delete S.draft[id];
  if (!stays && !step(id).problems?.length) S.open = "";
  render(true);
  return true;
}
function open(what) {
  S.open = S.open === what ? "" : what;
  S.fault = null;
  Tip.hide();
  render(true);
}

const PROGRAM_AT = "http://127.0.0.1:8099";
// The user's own engine: what the test is for is what was last kept, so keep, then test. What the test
// finds out about it (its model, how much it really holds) then takes the place of what was typed.
const engineWay = () => value("engine", "way", step("engine").values?.program ? "program" : ownServer() ? "own" : "ours");
const lineText = () => value("engine", "lines", (step("engine").values?.args || []).join("\n"));
const served = () => ({ url: String(value("engine", "url", engineWay() === "program" ? PROGRAM_AT : "")).trim(), model: value("engine", "model", step("engine").test?.models?.[0] || ""),
  context: Number(value("engine", "context", 32768)), vision: !!value("engine", "vision", false) });
const program = () => ({ ...served(), args: lineText().split("\n").map((t) => t.trim()).filter(Boolean), seconds: Number(value("engine", "seconds", 300)),
  ...Object.fromEntries(["program", "folder", "model_file"].map((name) => [name, String(value("engine", name, "")).trim()])) });
const ownEngine = () => engineWay() === "program" ? program() : served();
async function keepEngine() {
  const way = engineWay(), secret = S.draft.engine?.secret;
  if (!await send("/api/setup/step", { step: "engine", values: ownEngine() }, "engine")) return false;
  S.draft.engine = { way, ...(secret ? { secret } : {}) };                       // (the key is never kept by the program's page)
  render(true);
  return !step("engine").problems?.length;
}
async function testEngine() {
  const start = engineWay() === "program" ? step("engine").start?.key : null, secret = S.draft.engine?.secret;
  const about = start ? { start } : (({ url, model }) => ({ url, model }))(step("engine").values);
  if (!await send("/api/setup/test", { ...about, ...(secret ? { secret } : {}) }, "engine")) return;
  delete S.draft.engine;
  render(true);
}
async function testServer() { if (await keepEngine()) await testEngine(); }

// ---- parts of the page
const title = (words) => el("h1", { tabindex: "-1", text: words });
const say = (words, cls) => words ? el("p", { class: cls, text: words }) : null;
const list = (items, cls) => items?.length ? el("ul", { class: cls }, items.map((t) => el("li", { text: t }))) : null;
const button = (id, words, onclick, cls, more) => el("button", { type: "button", id, class: cls, onclick, ...more }, words);
const leave = () => S.state.adding ? button("leave", "Back to your runs", () => send("/api/setup/back", {}), "quiet") : null;
const submit = (words, more) => el("button", { type: "submit", id: "next", class: "primary", "data-deliberate": more?.deliberate }, words);
const fault = (at) => S.fault && (S.fault.at || "") === at ? el("div", { class: "fault", role: "alert" }, say(S.fault.text), say(S.fault.next)) : null;
const problems = (id) => (step(id).problems || []).map((p) => el("p", { class: "problem", role: "alert", "data-field": `${id}-${p.field}`, text: p.text }));
const notes = (id) => (step(id).notes || []).map((t) => say(t, "note"));
function field(id, words, control, explained, after) {
  control.id = id;
  return el("div", { class: "field" }, el("div", { class: "field-head" }, el("label", { for: id, text: words }), info(words.toLowerCase(), explained)),
    after ? el("div", { class: "field-row" }, control, after) : control);
}
function input(id, key, otherwise, attrs, again) {
  return el("input", { value: String(value(id, key, otherwise) ?? ""), autocomplete: "off", spellcheck: "false", ...attrs,
    oninput: (e) => type(id, key, e.target.value, again) });
}
function choice(name, v, chosen, words, note, extra, off, onchange) {
  return el("label", { class: "choice" },
    el("input", { type: "radio", name, value: v, id: `${name}-${v}`, checked: chosen === v, disabled: off, onchange: () => onchange(v) }),
    el("span", null, el("span", { text: words }), extra, note ? el("span", { class: "note", text: note }) : null));
}
function tick(id, key, words, otherwise, explained, onchange) {
  const box = el("input", { type: "checkbox", id: `${id}-${key}`, checked: !!value(id, key, otherwise), onchange: (e) => onchange ? onchange(e.target.checked) : type(id, key, e.target.checked) });
  return el("div", { class: "field-head" }, box, el("label", { for: box.id, text: words }), info(words.toLowerCase(), explained));
}
// A folder or a file: chosen with Windows' own dialog in the program's window, typed in a browser. `then`: what is done with
// one that was chosen there; without it, it is only filled in.
const view = () => window.chrome?.webview;
function pick(id, key, kind, then) {
  return view() ? button(`${id}-${key}-pick-${kind}`, kind === "file" ? "Choose file" : "Choose folder", () => { S.pick = { id, key, then }; view().postMessage(`pick-${kind}`); }) : null;
}
function folder(id, key, words, otherwise, explained, again) {
  return field(`${id}-${key}`, words, input(id, key, otherwise, null, again), explained, pick(id, key, "folder"));
}
// One line of the page: what it is, what is set, and the buttons that change it. `opened`: what stands below it then.
function row(id, words, explained, set, buttons, opened) {
  return el("section", { class: "row", id: `row-${id}`, "aria-labelledby": `row-${id}-name` },
    el("div", { class: "row-line" }, el("div", { class: "row-name" }, el("span", { id: `row-${id}-name`, text: words }), info(words.toLowerCase(), explained)),
      el("div", { class: "row-set" }, set), el("div", { class: "row-buttons" }, buttons)),
    opened ? el("div", { class: "row-open" }, opened) : null);
}
const changer = (id, what, words = "Change") => button(id, S.open === what ? "Close" : words, () => open(what), null, { "aria-expanded": String(S.open === what) });

// (what runs or models still need, and a repair cannot put back by itself)
const missing = () => (S.state.missing?.length ? el("div", { class: "problem" }, S.state.missing.map((t) => say(t))) : null);

// ---- an engine of the user's own: a program that is started from here, or a server that runs already
const hasTyped = () => Object.keys(S.draft.engine || {}).some((name) => !["way", "secret"].includes(name));
const RECEIVES = "receives everything the AI reads and writes. Choose only one you trust.";
const STATES = { works: "Works", limits: "Works, with a limit", "does not work": "Does not work" };
function examples(s, way) {
  const fitting = (s.lines || []).filter((o) => o.way === way), shown = fitting.find((o) => o.id === value("engine", "example", ""));
  const take = (id) => {
    const o = fitting.find((one) => one.id === id);
    if (o?.args) type("engine", "lines", o.args.join("\n"));
    if (o?.address) type("engine", "url", o.address);
    type("engine", "example", id, true);
  };
  return [field("engine-example", way === "start" ? "Fill in the start line of" : "Fill in the address of",
    el("select", { onchange: (e) => take(e.target.value) }, el("option", { value: "", text: "choose an example", selected: !shown }),
      fitting.map((o) => el("option", { value: o.id, text: `${o.name}${o.tried ? "" : " (not tried)"}`, selected: o === shown }))),
    "Examples from the makers' own pages. Not tried means: nobody has run this application with it yet."),
    shown ? el("p", { class: "note" }, `${shown.note} `, el("a", { href: shown.page, target: "_blank", rel: "noopener noreferrer", text: "The maker's page" })) : null];
}
function earlier(s) {
  if (!s.mine?.length) return null;
  const take = (one) => { S.draft.engine = { ...one, way: "program", lines: one.args.join("\n"), example: "" }; render(true); };
  return field("engine-mine", "Set up here before", el("select", { onchange: (e) => { if (e.target.value) take(s.mine[Number(e.target.value)]); } },
    el("option", { value: "", text: "choose one to use or test again" }),
    s.mine.map((one, at) => el("option", { value: String(at), text: `${one.program} (${one.model})` }))), "After an update of the program it has to be looked at and tested once more.");
}
function asked(s) {
  const models = s.test?.models || [], model = value("engine", "model", models[0] || "");
  return [field("engine-model", "Model name", models.length
    ? el("select", { onchange: (e) => type("engine", "model", e.target.value) }, models.map((m) => el("option", { value: m, text: m, selected: m === model })))
    : input("engine", "model", ""), "The name the engine gives the model. Leave it empty: the test fills in the names it finds."),
  field("engine-context", "Context size", input("engine", "context", 32768, { type: "number", min: "32768", class: "short" }),
    "How much the AI can keep in view at once, counted in tokens (small pieces of words). At least 32768. The test looks how much the engine really holds."),
  tick("engine", "vision", "The model can look at pictures", false),
  field("engine-secret", "Key (only if the engine asks for one)", input("engine", "secret", "", { type: "password" }),
    s.test?.secret ? "A key is kept in Windows' protected storage. Type here only to change it." : "It is kept in Windows' protected storage, never in a file that can be read, and is not shown again.")];
}
function tested(s) {
  const test = s.test;
  if (!test) return null;
  const text = test.state === "working" ? "Testing. An engine without a graphics card can take many minutes..." : test.state === "failed" ? `${test.text} Change what is named, then press the test again.`
    : test.state === "listed" ? `${test.text} Pick it above, then press the test again.` : test.text;
  return [el("p", { class: test.state === "failed" ? "problem" : "note", role: "status", text }), foundRows(test.found)];
}
const foundRows = (rows) => rows?.length ? el("dl", { class: "found" },
  rows.map((row) => [el("dt", { text: row.what }), el("dd", { text: `${STATES[row.state] || row.state}: ${row.text}` })])) : null;
const limits = () => S.state.review.limits?.length ? [say("Your model file works, with these limits:"), foundRows(S.state.review.limits)] : null;
function ownProgram(s) {
  const start = hasTyped() ? null : s.start, pressed = s.test?.state === "working";
  return el("div", { class: "inner", "data-enter": start ? "" : "look-start" }, earlier(s), examples(s, "start"),
    field("engine-program", "Program file", input("engine", "program", "", { placeholder: "C:\\Engines\\engine.exe" }), "The engine's own .exe on this PC. Not a .bat, .cmd or .ps1 file and not a shortcut."),
    field("engine-args", "Start line", el("textarea", { rows: "8", spellcheck: "false", "data-lines": "yes", value: lineText(), oninput: (e) => type("engine", "lines", e.target.value) }),
      "What the program is started with, one argument in each line. {port}, {model} and {context} are filled in for you."),
    field("engine-model_file", "Model file (may stay empty)", input("engine", "model_file", ""), "Takes the place of {model} in the start line."),
    folder("engine", "folder", "Working folder (may stay empty)", "", "Where the program is started. Empty: its own folder."),
    field("engine-url", "Address it answers at", input("engine", "url", PROGRAM_AT, { inputmode: "url" }), "It has to begin with http://127.0.0.1: and a free port. {port} in the start line is this port."),
    field("engine-seconds", "Longest start, in seconds", input("engine", "seconds", 300, { type: "number", min: "1", max: "3600", class: "short" }), "How long loading the model may take."),
    asked(s),
    start ? el("div", { class: "agree" }, say("This is started, and nothing else:"), el("ol", null, start.line.map((t) => el("li", null, el("code", { text: t })))),
      el("p", { class: "note", text: `In the folder ${start.folder}. Fingerprint of the program file (SHA-256): ${start.sha256}` }),
      say(`This program runs with your rights and ${RECEIVES} What it loads by itself is not checked. If its file changes, you are asked again.`),
      say("This also counts for runs you made earlier with this start line.", "note"),
      button("test", "Start it once and test", testEngine, null, { disabled: pressed }))
      : button("look-start", "Show what will be started", keepEngine),
    tested(s));
}
function ownRunning(s) {
  return el("div", { class: "inner", "data-enter": "test" }, examples(s, "runs"),
    field("engine-url", "Address of your server", input("engine", "url", "", { placeholder: "http://127.0.0.1:8080", inputmode: "url" }),
      "Where the server answers: http://127.0.0.1:8080/v1 for one on this PC, http://192.168.1.20:8080/v1 for one on another PC in your network, https:// for one on the internet."),
    asked(s),
    say(`This server ${RECEIVES}`),
    say("A service that costs money is better added under Run Management, Models, \"Add a cloud model\": that has a daily limit, this has none.", "note"),
    say("Stop and Emergency stop end only what this program asks of it. The server itself may go on: end it where you started it.", "note"),
    button("test", "Test", testServer, null, { disabled: s.test?.state === "working" }),
    tested(s));
}
// The three ways to an engine: one of the program's own, or one of the user's.
function engine(s, way) {
  const to = (v) => {
    if (v !== "ours") return type("engine", "way", v, true);
    delete S.draft.engine;
    if (ownServer()) take("model", { part: step("model").proposed }, true); else render(true);
  };
  const options = (s.options || []).map((o) => choice("engine", o.id, s.taken, named(o), o.note, [o.id === s.proposed ? el("span", { class: "tag", text: "Picked for your PC" }) : null, exact(o)], false,
    (v) => take("engine", { part: v }, true)));
  return el("div", { role: "radiogroup", "aria-label": "Engine" },
    s.keep ? choice("way", "ours", way, "Keep my current models", "Leave the model list unchanged.", null, false, to)
      : choice("way", "ours", way, "Set one up for me", "Strata or llama.cpp, downloaded and set for your PC.", null, false, to),
    way === "ours" && !s.keep ? el("div", { role: "radiogroup", "aria-label": "For your graphics card", class: "inner" }, options, s.why ? say(s.why, "note") : null) : null,
    choice("way", "program", way, "Start my own engine program", "An engine on this PC. It is started and ended together with your run.", null, false, to),
    way === "program" ? ownProgram(s) : null,
    choice("way", "own", way, "It already runs", "A server on this PC, on another PC or online. The harness only talks to it, and never starts or ends it.", null, false, to),
    way === "own" ? ownRunning(s) : null);
}

// ---- the page with everything that is set for this PC
const GOOD = { fits: "good", slower: "slow", "too big": "slow", unknown: "" };
const advice = (fits) => fits ? el("span", { class: `advice ${GOOD[fits.level] || ""}`, text: fits.text }) : null;
const loads = (left) => left ? `${size(left)} to download` : "is on this PC already";
function thisPc() {
  const { processor, memory, graphics } = S.state.pc, card = (graphics || []).map((c) => `${c.name}, ${gb(Math.round(c.memory_gb))}`).join("; ");
  return row("pc", "This PC", null, [el("span", { text: graphics === null ? "Graphics card not known" : card || "No graphics card" }),
    el("span", { class: "note", text: [known(memory?.usable_gb) ? `${gb(Math.round(memory.installed_gb ?? memory.usable_gb))} memory` : "", processor?.name].filter(Boolean).join(", ") })],
    button("look", "Check again", () => send("/api/setup/look", {}), "quiet"));
}
// The one for this PC. When none of them fits there is none to recommend, and that is said.
const recommended = (o) => !!o && o.id === step("model").proposed && o.fits?.level !== "too big";
const noneFits = () => { const all = step("model").options || []; return all.length > 0 && all.every((o) => o.fits?.level === "too big"); };
function model() {
  const s = step("model"), options = s.options || [], chosen = options.find((o) => o.id === s.values?.part), file = s.values?.file, taken = chosen && s.own?.[chosen.id];
  if (ownServer()) return row("model", "AI model", null, el("span", { text: "Your own engine brings its model" }), button("model-ours", "Use one of the program's", () => take("model", { part: s.proposed })));
  const name = file ? file.split("\\").at(-1) : chosen ? named(chosen) : "";
  const set = [el("span", null, name, recommended(chosen) && !file ? el("span", { class: "tag", text: "Recommended" }) : null), chosen ? exact(chosen) : null,
    el("span", { class: "note", text: file ? `Your own file. It stays where it is, and is tested once.` : taken ? `Taken from ${taken}. ${chosen.bytes_left ? `${size(chosen.bytes_left)} of it are still to download.` : ""}` : loads(chosen?.bytes_left) }), advice(s.fits),
    noneFits() && !file ? el("span", { class: "note", text: "None of the program's models fits this PC. You can go on anyway, or use a smaller model of your own." }) : null];
  const use = () => take("model", { path: String(value("mine", "path", "")).trim() });
  const mine = S.open === "mine" ? el("div", { "data-enter": "model-use" },
    field("mine-path", "Your model: a file or its folder", input("mine", "path", file || taken || "", { placeholder: "D:\\Models\\my-model.gguf" }),
      "A file ending in .gguf or .strata, or the folder it lies in. What belongs to it is found beside it and is not downloaded again."),
    el("div", { class: "inline" }, pick("mine", "path", "file", use), pick("mine", "path", "folder", use), button("model-use", "Use this", use, "primary"))) : null;
  const others = S.open === "model" ? el("div", { role: "radiogroup", "aria-label": "AI model" }, options.map((o) => choice("model", o.id, file ? "" : chosen?.id, named(o), loads(o.bytes_left),
    [recommended(o) ? el("span", { class: "tag", text: "Recommended" }) : null, exact(o), advice(o.fits)], false, (v) => take("model", { part: v }, true)))) : null;
  const eyes = file ? el("details", { class: "small-open" }, el("summary", { id: "eyes-open", text: s.values.vision ? "It can see pictures" : "It cannot see pictures" }),
    el("div", { "data-enter": "vision-use" }, field("model-vision", "Its file for pictures", input("model", "vision", ""), "A second file that some models have. Empty: none."),
      button("vision-use", "Use this", () => take("model", { path: file, vision: String(value("model", "vision", "")).trim() })))) : null;
  return row("model", "AI model", "The model is the AI itself: a very large file. A bigger one is usually smarter and needs a stronger PC.", set,
    [changer("have", "mine", "Use my own model"), changer("model-change", "model")], [mine, others, eyes, S.open === "mine" || S.open === "model" ? fault("model") : null, problems("model")]);
}
function drive() {
  const s = step("places"), taken = s.values?.folder || s.proposed || "", opened = S.open === "places";
  const use = () => take("places", { folder: String(value("places", "folder", taken)).trim() });
  return row("places", "Drive", "Where the large files go: the model and the AI's own computer.", [el("span", { text: `${taken.slice(0, 2)} ${known(s.free_gb) ? `(${gb(Math.floor(s.free_gb))} free)` : ""}` }),
    el("span", { class: "note", text: `${s.need_gb ? `Needs ${gb(s.need_gb)}. ` : ""}In ${taken}` })], changer("places-change", "places"),
    [opened ? el("div", { "data-enter": "places-use" }, field("places-folder", "Folder", input("places", "folder", taken), "A drive inside your PC, not a USB stick or a network drive. Only plain English letters."),
      el("div", { class: "inline" }, pick("places", "folder", "folder", use), button("places-use", "Use this folder", use, "primary")), fault("places")) : null, problems("places")]);
}
function computer() {
  const s = step("machine"), wanted = !!s.values?.wanted, firewall = s.values?.firewall !== false;
  if (s.none) return null;
  const box = el("input", { type: "checkbox", role: "switch", id: "machine-wanted", checked: wanted, disabled: !!s.reason && !wanted, "aria-labelledby": "row-machine-name",
    onchange: (e) => take("machine", { wanted: e.target.checked, firewall }) });
  return row("machine", "Own computer", "A computer inside your PC, closed off from your files. The AI uses a browser and runs programs there.",
    el("span", { class: "note", text: wanted ? "The AI works in a computer of its own, apart from your files. It can use the internet by itself." : s.reason ? "" : "Without it the AI can remember things and write to you, but has no browser and runs no programs." }), box,
    [s.reason ? el("p", { class: "problem", text: `${s.reason} Until then it can be left out and added later.` }) : null, notes("machine"), fault("machine")]);
}
// One of the usual sizes, or any other that the model was made for. What it takes here is said, and none is forbidden.
const number = (n) => (known(n) ? n.toLocaleString("en-US") : "not known");
function contextChoice(r, now, save) {
  const sizes = [...new Set([...(r.contexts || []), r.context_most, now])].filter(known).sort((a, b) => a - b);
  const node = el("select", { onchange: () => { if (node.value !== "other") return save(Number(node.value)); node.replaceWith(typed); typed.focus(); return null; } },
    sizes.map((n) => el("option", { value: String(n), text: number(n), selected: n === now })), el("option", { value: "other", text: "Other size\u2026" }));
  const typed = el("input", { id: "resources-context", type: "number", class: "short", min: String(r.context_least), max: String(r.context_most), step: "1", value: String(now), onchange: () => typed.value && save(Math.round(Number(typed.value))) });
  return node;
}
function contextWords(memory, size) {
  const { each, room, card_room: card } = memory || {};
  if (!each || !size) return "";
  return `It takes about ${gb(Math.round(size * each / 2 ** 30 * 10) / 10)} of memory once it is full.` + (known(room) && size > room ? " That is more than this PC is likely to hold beside the model: it may not start, or be very slow. You can choose it all the same."
    : known(card) && size > card ? " That is more than fits on the graphics card beside the model, so it will be slower." : "");
}
// What hardly anybody changes: the engine, how it is set, and the extra wall around the AI's computer.
function advanced() {
  const s = step("engine"), r = step("resources"), m = step("machine"), way = engineWay(), context = r.values?.context || r.proposed?.context, threads = value("resources", "threads", r.proposed?.threads);
  const speed = (more) => take("resources", { threads: Number(threads), context, ...more }, true);
  return el("details", { class: "advanced", open: S.open === "engine" }, el("summary", { id: "advanced-open", text: "Advanced" }),
    s.none ? null : el("fieldset", null, el("legend", { text: "Engine" }), say("The program that runs the model. It is picked for the model and your graphics card."), engine(s, way), problems("engine"), notes("engine"), fault("engine")),
    r.none || ownServer() ? null : el("fieldset", null, el("legend", { text: "Speed and memory" }), say(r.card, "note"),
      field("resources-context", "Context size", contextChoice(r, context, (n) => speed({ context: n })),
        `How much the AI can keep in view at once, counted in tokens (small pieces of words). Any size up to ${number(r.context_most)} with this model. Bigger needs more memory.`), say(contextWords(r.context_memory, context), "note"),
      r.own_threads ? null : field("resources-threads", `Processor threads (at most ${r.threads_most ?? "not known"})`, input("resources", "threads", r.proposed?.threads, { type: "number", min: "1", max: r.threads_most, class: "short", onchange: () => speed() }),
        "How many parts of your processor work on the AI at the same time."), problems("resources"), notes("resources"), fault("resources")),
    m.none || !m.values?.wanted ? null : tick("machine", "firewall", "Extra protection around its computer (recommended)", true,
      "Firewall rules: Windows blocks network traffic the AI's computer should never send. It is already closed off; this is a second wall.", (on) => take("machine", { wanted: true, firewall: on }, true)));
}
// (the model first, then what runs it, then its computer; loaded in another order: small ones show early what cannot be done)
const ORDER = ["The AI model", "The model", "The engine", "NVIDIA", "Virtual computer", "Memory search"];
const order = (i) => { const at = ORDER.findIndex((words) => loaded(i).startsWith(words)); return at < 0 ? ORDER.length : at; };
function downloads() {
  const { items, bytes_left, bytes_spare, changes } = S.state.review, coming = items.filter((i) => i.bytes_left !== 0).sort((a, b) => order(a) - order(b)), here = items.filter((i) => i.bytes_left === 0);
  const link = (l) => /^https?:\/\//.test(l?.url || "") ? el("a", { href: l.url, target: "_blank", rel: "noopener noreferrer", text: l.name }) : el("span", { text: l?.name || "not known" });
  const licence = (l) => l?.also ? [link(l), " and ", link(l.also)] : link(l);
  const windows = changes.find((t) => t.startsWith("Windows may ask")), rest = changes.filter((t) => t !== windows);
  return [el("h2", { text: coming.length ? `Downloads: ${size(bytes_left)}` : "Nothing has to be downloaded" }),
    coming.length ? el("ul", { class: "items" }, coming.map((i) => el("li", null, el("span", { text: loaded(i) }), el("span", { class: "note" }, `${i.maker}. Licence: `, licence(i.licence)),
      el("span", { class: "size", text: size(i.bytes_left ?? i.bytes) })))) : null,
    here.length ? say(`On this PC already: ${here.map((i) => loaded(i).replace(/^The /, "the ")).join(", ")}.`, "note") : null,
    bytes_spare ? say(`${size(bytes_spare)} of it are only packages. They are deleted again when everything is ready.`, "note") : null,
    say(windows, "note"),
    el("details", null, el("summary", { id: "exact-open", text: "Details" }),
      items.length ? el("ul", { class: "items exact" }, items.map((i) => el("li", null, el("span", { text: i.title.replace(/^Model /, "") }), el("span", { class: "size", text: size(i.bytes) }),
        el("span", { class: "note", text: `Version ${String(i.version).replace(/^([0-9a-f]{8})[0-9a-f]{32}$/, "$1")}. ${i.bytes_left === 0 ? "On this PC already" : `From ${i.from}`}, in ${i.to}` }), i.note ? el("span", { class: "note", text: i.note }) : null))) : null,
      list(rest))];
}
const agreed = () => step("welcome").none || step("welcome").values.agreed;
function terms() {
  const links = TEXTS.map(([name, words]) => button(`text-${name}`, words, () => read(name, words), "linkish"));
  return el("div", { class: "terms" }, agreed() ? null : el("div", { class: "agree-line" },
    el("input", { type: "checkbox", id: "agreed", checked: S.tick, "aria-describedby": "terms-links", onchange: (e) => { S.tick = e.target.checked; S.fault = null; render(true); } }),
    el("label", { for: "agreed", text: "I have read the terms and the licences, and I agree" })), el("div", { id: "terms-links", class: "links" }, links), fault("terms"));
}
// What the button does, in its own words.
function deed() {
  const left = S.state.review.bytes_left, load = left ? `Download ${size(left)} and ` : "", words = S.state.adding ? "repair" : "install";
  return load ? load + words : words[0].toUpperCase() + words.slice(1);
}
const install = () => send("/api/setup/install", { key: S.state.review.key, ...(S.tick ? { agreed: true } : {}) }, "main");
async function begin() {
  const wrong = $("screen").querySelector(".row .problem, .advanced .problem, .blocked");
  if (wrong && S.state.review.problems?.length) {
    const inside = wrong.closest("details");
    if (inside) inside.open = true;
    S.fault = { at: "main", text: "Something above has to be changed first.", next: "" };
    render(true);
    $("screen").querySelector(".row .problem, .advanced .problem, .blocked")?.scrollIntoView({ block: "center" });
    return;
  }
  if (!agreed() && !S.tick) {
    S.fault = { at: "terms", text: "Tick the box to agree first.", next: "" };
    render(true);
    $("agreed").focus();
    return;
  }
  if (await install()) { S.look = false; render(true); }
}
function choices() {
  const { adding, review, lacks = [], known: chosen } = S.state, blocked = step("welcome").blocked;
  if (adding && step("model").none && !lacks.length && !S.state.missing?.length &&
      !review.problems.length && !review.items.some((item) => item.id === "vc-runtime") &&
      !S.state.opening_error && !step("machine").values.wanted) {
    return { parts: [title("Repair"), say("Nothing is missing."), computer(), advanced(), fault("main")], buttons: [leave()] };
  }
  if (adding) return { parts: [title("Repair"), say("Your runs wait meanwhile. They keep what they have."),
    S.state.opening_error ? el("div", { class: "fault", role: "alert" }, say(S.state.opening_error), say("Press Back to your runs to try again.")) : null,
    lacks.length ? [say("This is missing:"), list(lacks)] : chosen ? say("Nothing is missing.") : null, missing(),
    chosen && !["model", "mine"].includes(S.open) ? null : model(), computer(), advanced(), downloads(), list(review.problems, "problem"), fault("main")],
    buttons: [leave(), submit(deed(), { deliberate: "yes" })], act: begin };
  return { parts: [title(`Set up ${S.state.product.name}`),
    say("It puts an AI on your own PC. The AI can make mistakes, and it can use the internet by itself, through your connection."),
    blocked?.length ? el("div", { class: "problem blocked", role: "alert" }, say("Setup cannot go on yet. Windows would block:"), list(blocked)) : null, problems("welcome"), notes("welcome"),
    S.look && !review.agreed ? say("The list below is another one now. Look at it, then press the button.", "changed") : null,
    el("h2", { text: noneFits() ? "For this PC" : "Recommended for this PC" }), thisPc(), model(), drive(), computer(), advanced(), downloads(), terms(), fault("main")],
    buttons: [submit(deed(), { deliberate: "yes" })],
    after: say("Nothing is downloaded before you press the button. You can close the window afterwards: it goes on, and you are told when it is ready.", "note"), act: begin };
}

// ---- after a failure
const download = (i) => `${i.title} (${i.files.join(", ")}), ${size(i.bytes)} from ${i.from}, made by ${i.maker}`;
// Nothing is loaded without a yes to exactly what is shown: what was not agreed to yet is named at the button.
const unagreed = () => S.state.review.items.filter((i) => !i.agreed && i.bytes_left !== 0);
// A maker no longer offers a file, or the user's own one is wrong: another copy of the user's own, checked by the
// program, can be used, or with an emptied box the maker's. The one button of the page sends the box first.
function ownFile() {
  // (a part with an own file counts as loaded; the one that failed is what the choice is about)
  const about = S.state.work.error.part || "", chosen = `part for ${about}`;
  const left = S.state.review.items.filter((i) => i.bytes_left !== 0 || i.id === about);
  const item = left.find((i) => i.id === value("review", chosen, about)) || left[0];
  const path = String(value("review", "path", item?.own || "")).trim(), changed = !!item && path !== item.own;
  const other = (e) => { type("review", "path", undefined); type("review", chosen, e.target.value, true); };
  return { load: changed && !path ? [item] : [], use: changed && !!path,
    send: () => changed ? send("/api/setup/file", { part: item.id, path }) : true,
    parts: el("details", { open: S.state.work.error.kind === "own-file" || changed }, el("summary", { id: "own-open", text: "I have this file myself" }),
      field("review-part", "Which part", el("select", { onchange: other }, left.map((i) => el("option", { value: i.id, text: i.title, selected: i === item })))),
      folder("review", "path", "Your file, or the folder with the files", item?.own || "", "The program checks that it is exactly the same file.", true)) };
}
// The end of a page with a failure: what the button will load, and the button, whose words say what it does.
function again(kind, onward) {
  const own = ["gone", "own-file"].includes(kind) ? ownFile() : { load: [], use: false, send: () => true, parts: null };
  const loads = [...own.load, ...unagreed()].map(download).sort();
  return { parts: [own.parts, own.load.length ? say("An empty box means: download it.") : null,
      loads.length ? [say("This is downloaded when you press the button:"), list(loads, "loads")] : null],
    button: submit(own.use ? "Use my file and go on" : loads.length ? "Download and go on" : "Try again", { deliberate: loads.length ? "yes" : null }),
    act: async () => {
      if (!await own.send()) return;
      if (own.use || own.load.length) type("review", "path", undefined);
      // (what is to be loaded now is what was shown, or it is shown first)
      if (JSON.stringify(unagreed().map(download).sort()) === JSON.stringify(loads)) await onward(); else render(true);
    } };
}
// ---- the work
function time(seconds) {
  if (!known(seconds)) return "";
  const minutes = Math.round(seconds / 60);
  if (minutes < 1) return "less than a minute left";
  if (minutes < 60) return `about ${minutes} minute${minutes === 1 ? "" : "s"} left`;
  const half = Math.round(minutes / 30) / 2;
  return `about ${half} hour${half === 1 ? "" : "s"} left`;
}
const tasks = () => el("details", null, el("summary", { id: "tasks-open", text: "All steps" }), el("ul", { class: "tasks" }, S.state.work.tasks.map((t) => el("li", { class: t.state },
  el("span", { class: "sign", "aria-hidden": "true", text: { done: "\u2713", working: "\u25b6", skipped: "\u2013", open: "\u25cb" }[t.state] || "\u25cb" }),
  el("span", { text: `${t.title}${{ done: " (done)", working: " (now)", skipped: " (skipped)", open: "" }[t.state] || ""}` })))));
// What a failure can be answered with besides "Try again". The words in setup_work.py (SAY) name these buttons.
const WAYS = {
  machine: [["Continue without a computer", () => instead("machine", { wanted: false, firewall: false })]],
  engine: [["Use a smaller context", smaller], ["Choose another model", otherModel]],
  "own-model": [["Choose another model", otherModel]],
  "own-pack": [["Choose another model", otherModel]],
  strata: [["Use another engine", otherEngine]],
  "engine-card": [["Use another engine", otherEngine]],
  folder: [["Choose another folder", otherFolder]],
};
// Another choice, and on with it at once if nothing new comes with it; else the page with the new list comes first.
async function instead(id, values) {
  if (!await take(id, values)) return;
  if (S.state.review.agreed && !S.state.review.problems?.length) await install();
  else { S.look = true; render(true); }
}
function smaller() {
  const r = step("resources"), now = r.values?.context || r.proposed?.context, less = (r.contexts || []).filter((n) => n < now).at(-1);
  if (less) return instead("resources", { threads: Number(r.values?.threads ?? r.proposed?.threads), context: less });
  return otherModel();
}
function change(what) { S.look = true; S.open = what; render(true); $(`row-${what}`)?.scrollIntoView({ block: "center" }); }
function otherModel() { change("model"); }
function otherFolder() { change("places"); }
function otherEngine() {
  const s = step("engine"), next = s.taken?.startsWith("strata") ? s.otherwise : s.taken === "llama-vulkan" ? "llama-cpu" : "llama-vulkan";
  return instead("engine", { part: next });
}
function working() {
  const { review, work, adding } = S.state;
  if (S.state.opening) return { parts: [title("Ready"), say(S.state.opening), say("Please wait. The next page opens by itself.", "note")], buttons: [] };
  if (S.state.opening_error) return { parts: [title("Almost ready"), el("div", { class: "fault", role: "alert" }, say(S.state.opening_error)), fault("main")],
    buttons: [work.state === "done" ? submit("Try again") : submit("Continue")], act: work.state === "done" ? () => send("/api/setup/begin", {}, "main") : install };
  if (work.state === "done" && adding) return { parts: [title(S.state.missing?.length || S.state.lacks?.length ? "Something is still missing" : "Everything is in place"), list(S.state.lacks), missing(), fault("main")],
    buttons: [submit("Back to your runs")], act: () => send("/api/setup/back", {}, "main") };
  if (work.state === "done") return { parts: [title("Everything is installed"), limits(), fault("main")], buttons: [submit("Continue")], act: () => send("/api/setup/begin", {}, "main") };
  if (work.state === "waiting" && work.wait?.for === "admin") {
    const answer = (approve) => send("/api/setup/admin", { key: work.wait.key, approve }, "main");
    return { parts: [title("Windows has a question for you"), say("Some steps need an administrator. Windows asks once, in its own window. This is what will be done:"), list(work.wait.plan),
      say("Press the button, then choose Yes in the Windows window."), work.wait.optional ? say("It is only an extra protection. Without it everything works as well.", "note") : null, fault("main")],
      buttons: [work.wait.optional ? button("skip", "Skip", () => answer(false), "quiet") : null, submit("Ask Windows now", { deliberate: "yes" })], act: () => answer(true) };
  }
  if (work.state === "waiting" && work.wait) return { parts: [title("Restart your PC"), say(work.wait.text)], buttons: [leave()], act: async () => {} };
  if (work.state === "failed") {
    const kind = work.error?.kind, more = again(kind, install), ways = (WAYS[kind] || []).map(([words, act], at) => button(`way-out-${at}`, words, act));
    return { parts: [title("Something went wrong"), el("div", { class: "fault", role: "alert" }, say(work.error?.text || "The installation stopped."), say(work.error?.next || "Press Try again.")),
      work.error?.details ? el("details", null, el("summary", { id: "details-open", text: "Details" }), el("p", { class: "said", text: work.error.details })) : null,
      more.parts, tasks(), fault("main")], buttons: [leave(), button("settings", "Change settings", () => { S.look = true; render(true); }, "quiet"), ways, more.button], act: more.act };
  }
  const bar = [el("progress", { id: "bar", max: "1", "aria-label": "Downloaded so far" }), el("p", { id: "amount", class: "amount" }), el("p", { id: "slow", class: "note" }), el("p", { id: "now", class: "note" }), tasks(), fault("main")];
  if (work.state === "working") return { parts: [title(adding ? "Repairing" : "Installing"),
    say(adding ? "Your runs wait until it is finished." : "You can close this window and go on using the PC. It stays awake, and you are told when everything is ready."), ...bar],
    buttons: [button("pause", "Pause", () => send("/api/setup/pause", {}, "main"))], act: async () => {} };
  return { parts: [title("Paused"), say("What is already downloaded is kept."), ...bar],
    buttons: [leave(), button("settings", "Change settings", () => { S.look = true; render(true); }, "quiet"), submit("Resume", { deliberate: "yes" })], act: install };
}
// The figures that change every moment are written into the page as it stands.
function figures() {
  const { work, review } = S.state, going = work.state === "working", load = going ? work.now?.load : null;
  if ($("bar")) {
    if (load?.total) $("bar").value = load.done / load.total; else if (going) $("bar").removeAttribute("value"); else $("bar").value = 0;
    $("bar").hidden = !going;
    $("amount").textContent = load ? [`${size(load.done)} of ${size(load.total)}`, load.speed ? `${speed(load.speed)} a second` : "", time(load.seconds_left)].filter(Boolean).join(", ")
      : going ? "" : review.bytes_left ? `Still to download: ${size(review.bytes_left)}.` : "Everything is downloaded.";
    $("slow").textContent = load?.slow ? "Your connection is slow right now. It goes on by itself, and a new connection is tried." : "";
    const task = work.tasks.find((t) => t.state === "working");
    $("now").textContent = going ? `Now: ${task?.title || work.now?.text || "starting"}` : "";
  }
  $("status").hidden = !S.lost;
}
const speed = (bytes) => bytes >= 2 ** 20 ? `${(bytes / 2 ** 20).toFixed(bytes >= 10 * 2 ** 20 ? 0 : 1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;

// ---- drawing
// Which of the two is shown: the work, once there is a yes to it, or the page with the choices.
function atWork() {
  const { work, review, opening, opening_error } = S.state;
  if (opening || (opening_error && !S.state.adding) || ["working", "waiting"].includes(work.state)) return true;
  if (S.look) return false;
  return ["stopped", "failed"].includes(work.state) || (work.state === "done" && (S.state.adding || agreed())) || (!S.state.adding && review.agreed && agreed());
}
function render(force) {
  const state = S.state;
  if (S.lost || !state) {
    $("status").hidden = !S.lost;
    $("status-text").textContent = state ? "The program does not answer. Wait a moment. If this stays, quit it with its icon beside the clock and open it again." : "Waiting for the program...";
  }
  if (!state) return;
  $("product").textContent = state.product.name;
  const { now, ...work } = state.work, { bytes_left, ...review } = state.review, at = atWork() ? "work" : "choices";
  const drawn = JSON.stringify([at, at === "work" ? [work, review.items.map((i) => i.agreed)] : [state.steps, review, bytes_left], state.missing, state.lacks, state.opening, state.opening_error, S.fault, S.open, S.tick, S.look]);
  if (force || drawn !== S.drawn) { S.drawn = drawn; draw(at); }
  figures();
}
function draw(at) {
  const screen = $("screen"), held = screen.contains(document.activeElement) ? document.activeElement : null, before = S.at;
  const id = held?.id, reading = held?.tagName === "H1", from = held?.selectionStart, to = held?.selectionEnd;
  const opened = [...screen.querySelectorAll("details[open] > summary")].map((s) => s.id);
  const made = at === "work" ? working() : choices(), head = made.parts[0].textContent;
  const form = el("form", { novalidate: true, onsubmit: (e) => { e.preventDefault(); made.act?.(); } },
    made.parts, made.buttons.flat(2).some(Boolean) ? el("div", { class: "buttons" }, made.buttons) : null, made.after);
  screen.replaceChildren(form);
  document.title = `${head} - ${S.state.product.name}`;
  for (const summary of form.querySelectorAll("summary")) if (opened.includes(summary.id)) summary.parentElement.open = true;
  for (const p of form.querySelectorAll("[data-field]")) document.getElementById(p.dataset.field)?.setAttribute("aria-invalid", "true");
  S.at = head;
  if (before && before !== head) {                                          // (another page: read from its top, also aloud)
    scrollTo(0, 0);
    screen.querySelector("h1")?.focus({ preventScroll: true });
    return;
  }
  if (reading) screen.querySelector("h1")?.focus({ preventScroll: true });
  if (!id) return;
  const again = document.getElementById(id);
  // (what was pressed is no longer there: the reader goes on from the heading)
  if (!again || again.disabled) { screen.querySelector("h1")?.focus({ preventScroll: true }); return; }
  again.focus({ preventScroll: true });
  if (typeof from === "number") try { again.setSelectionRange(from, to); } catch { /* a number field */ }
}

// ---- "Help": the how-to, at the question that belongs to what is shown
function help() {
  $("help-box").showModal();
  window.Help?.show($("help-text"), S.state?.work.state === "failed" ? "it-does-not-start-or-setup-stopped" : S.open === "mine" || S.open === "model" ? "how-do-i-use-another-model" : null);
}

// ---- the long texts, shown here without leaving the page
async function read(name, words) {
  $("reader-title").textContent = words;
  $("reader-text").replaceChildren(el("p", { text: "Loading..." }));
  $("reader").showModal();
  $("reader-title").focus();
  try {
    const { text } = await api(`/api/setup/text?name=${name}`);
    // (the licence is a plain text, set in lines and paragraphs)
    const plain = () => text.replace(/\r/g, "").split(/\n\s*\n/).map((part) => el("p", { text: part.trim().replace(/\s+/g, " ") }));
    $("reader-text").replaceChildren(...(name === "licence" ? plain() : window.Help.text(text)));
  } catch (e) {
    $("reader-text").replaceChildren(el("p", { class: "problem", text: `${e.message} Close this and open it again.` }));
  }
}

// Enter presses the button that belongs to a field. What downloads or asks Windows is pressed only with its own button, and
// the second of two quick clicks presses nothing.
function enter(e) {
  if (e.key === "Escape") return Tip.hide();
  if (e.key !== "Enter" || e.isComposing || e.keyCode === 229 || $("reader").open || $("help-box").open) return;
  const box = e.target;
  if (!box.matches?.("input, select")) { if (e.repeat && box.matches?.("button, a, summary")) e.preventDefault(); return; }
  e.preventDefault();
  if (e.repeat) return;
  const near = box.closest("[data-enter]"), main = $("next");
  if (near) return $(near.dataset.enter)?.click();
  if (box.type === "checkbox") return box.click();
  if (main && !main.dataset.deliberate) main.click();
}

addEventListener("keydown", enter, true);
addEventListener("click", (e) => {
  if (e.detail > 1 && e.target.closest?.("button")) { e.preventDefault(); e.stopPropagation(); }
  else if (Tip.from && !Tip.from.contains(e.target) && !$("tip").contains(e.target)) Tip.hide();
}, true);
addEventListener("scroll", () => Tip.hide(), true);
$("help-open").onclick = help;
view()?.addEventListener("message", (e) => {
  if (!["folder", "file"].includes(e.data?.kind) || !S.pick) return;
  const { id, key, then } = S.pick;
  S.pick = null;
  if (!e.data.path) return;
  type(id, key, e.data.path, true);
  then?.();
});
render();
follow();
