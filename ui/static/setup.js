// The first-time setup. The program decides and checks everything (/api/setup); this page shows one step
// at a time and sends what was chosen. What it keeps of its own is only what has been typed and not yet sent.
"use strict";

const $ = (id) => document.getElementById(id);
const TOKEN = document.querySelector('meta[name="window-token"]').content;
const TITLES = { welcome: "Welcome", pc: "Your PC", places: "Where to put it", engine: "The engine", model: "The AI model",
  machine: "The AI's own computer", resources: "Speed settings", review: "Download and install", preferences: "Your choices",
  remote: "Your phone", first_run: "Your first run", again: "Add or repair" };
// Plain words for the choices of the engine and the model. The maker's exact name stands small beside them;
// a part not named here is shown by that name alone.
const PLAIN = { "llama-cuda13": "llama.cpp, for an NVIDIA graphics card", "llama-cuda12": "llama.cpp, for an NVIDIA graphics card with an older driver",
  "llama-vulkan": "llama.cpp, for AMD, Intel or another graphics card", "llama-cpu": "llama.cpp, without a graphics card (very slow)",
  "strata-cuda13": "Strata, for an NVIDIA graphics card", "strata-cuda12": "Strata, for an NVIDIA graphics card with an older driver",
  "model-q4": "Recommended", "model-iq4": "Smaller", "model-q3": "Smallest", "model-compact": "Compact", "model-balanced": "Larger" };
const named = (o) => PLAIN[o.id] || o.title;
const exact = (o) => PLAIN[o.id] ? el("span", { class: "note", text: o.title }) : null;
const FIELDS = "input, textarea, select, button";
const S = { state: null, at: null, draft: {}, fault: null, busy: false, lost: false, drawn: "", pick: null };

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
      S.lost = false;
      apply(state);
    } catch (e) {
      if (e.status === 404 || e.status === 200) return location.replace("/");
      S.lost = true;
      render();
      await pause(2000);
    }
  }
}
function apply(state) {
  if (S.state && state.seq < S.state.seq && !S.lost) return;               // (an older answer that came late)
  if (state.opening_error && state.opening_error !== S.state?.opening_error) S.at = state.adding ? "again" : "first_run";
  S.state = state;
  if (!S.at) {
    const busy = ["working", "waiting", "stopped", "failed"].includes(state.work.state);
    S.at = busy ? "review" : state.adding ? "again" : state.step || "first_run";
  }
  render();
}
// A button's request. True when the program took it.
async function send(path, body) {
  if (S.busy) return false;
  S.busy = true;
  S.fault = null;
  render();
  try {
    const state = await api(path, body);
    S.busy = false;
    apply(state);
    return true;
  } catch (e) {
    S.busy = false;
    S.fault = { text: e.message, next: e.lost ? "Press the button again in a moment." : "Check what you chose, then press the button again." };
    render();
    return false;
  }
}

// ---- the steps
const step = (id) => S.state.steps.find((s) => s.id === id) || { id, values: {}, problems: [], notes: [] };
const value = (id, key, otherwise) => {
  const typed = S.draft[id]?.[key], kept = step(id).values?.[key];
  return typed !== undefined ? typed : known(kept) ? kept : otherwise;
};
function type(id, key, v, again) {
  (S.draft[id] ||= {})[key] = v;
  if (again) render(true);
}
const ownServer = () => !!step("engine").values?.url;
// (opened again beside the runs there are, setup begins with a screen that only this page knows)
const shownSteps = () => [...(S.state.adding ? [step("again")] : []), ...S.state.steps.filter((s) => !(s.id === "model" && ownServer()))];
function go(id) {
  S.at = id;
  S.fault = null;
  Tip.hide();
  render();
  scrollTo(0, 0);
  $("screen").querySelector("h1")?.focus({ preventScroll: true });
}
function move(by) {
  const list = shownSteps(), at = list.findIndex((s) => s.id === S.at);
  go(list[Math.max(0, Math.min(list.length - 1, at + by))].id);
}
// While the installation is at work (or waits) the program changes none of the choices made before it.
const EARLY = ["welcome", "pc", "places", "engine", "model", "machine", "resources"];
async function keep(id, values) {
  // (a choice made before the installation that stands and was not touched is not sent again: the program
  // takes it for a new one and checks or installs again)
  if (EARLY.includes(id) && step(id).done && !S.draft[id]) return true;
  if (EARLY.includes(id) && ["working", "waiting"].includes(S.state.work.state)) {
    if (!S.draft[id]) return true;
    S.fault = { text: "The installation is going on, so this cannot be changed now.", next: "Change it when the installation is paused or finished." };
    render();
    return false;
  }
  if (!await send("/api/setup/step", { step: id, values })) return false;
  const now = step(id);
  if (!now.done || now.problems?.length) {
    $("screen").querySelector(".problem")?.scrollIntoView({ block: "nearest" });
    return false;
  }
  delete S.draft[id];
  return true;
}
const onward = (id, values) => async () => { if (await keep(id, values())) move(1); };

// The user's own engine: what the test is for is what was last kept, so keep, then test. What the test
// finds out about it (its model, how much it really holds) then takes the place of what was typed.
const engineKind = () => value("engine", "kind", step("engine").values?.program ? "program" : ownServer() ? "own" : value("engine", "part", step("engine").proposed));
const lineText = () => value("engine", "lines", (step("engine").values?.args || []).join("\n"));
const served = () => ({ url: String(value("engine", "url", "")).trim(), model: value("engine", "model", step("engine").test?.models?.[0] || ""),
  context: Number(value("engine", "context", 32768)), vision: !!value("engine", "vision", false) });
const program = () => ({ ...served(), args: lineText().split("\n").map((t) => t.trim()).filter(Boolean), seconds: Number(value("engine", "seconds", 300)),
  ...Object.fromEntries(["program", "folder", "model_file"].map((name) => [name, String(value("engine", name, "")).trim()])) });
const ownEngine = () => engineKind() === "program" ? program() : served();
async function keepEngine() {
  const kind = engineKind(), secret = S.draft.engine?.secret;
  if (!await send("/api/setup/step", { step: "engine", values: ownEngine() })) return false;
  S.draft.engine = { kind, ...(secret ? { secret } : {}) };                       // (the key is never kept by the program's page)
  render(true);
  return !step("engine").problems?.length;
}
async function testEngine() {
  const start = engineKind() === "program" ? step("engine").start?.key : null, secret = S.draft.engine?.secret;
  const about = start ? { start } : (({ url, model }) => ({ url, model }))(step("engine").values);
  if (!await send("/api/setup/test", { ...about, ...(secret ? { secret } : {}) })) return;
  delete S.draft.engine;
  render(true);
}
async function testServer() { if (await keepEngine()) await testEngine(); }

const COMMUNICATION = { first_message: "After the first message", start: "From the start", none: "Disabled" };

// ---- parts of a screen
const title = (words, about, explained) => el("div", { class: "title-line" }, el("h1", { tabindex: "-1", text: words }), info(about, explained));
const say = (words, cls) => words ? el("p", { class: cls, text: words }) : null;
const list = (items, cls) => items?.length ? el("ul", { class: cls }, items.map((t) => el("li", { text: t }))) : null;
const button = (id, words, onclick, cls, more) => el("button", { type: "button", id, class: cls, onclick, disabled: S.busy, ...more }, words);
const leave = () => S.state.adding ? button("leave", "Back to your runs", () => send("/api/setup/back", {}), "quiet") : null;
const back = () => shownSteps()[0]?.id === S.at ? null : button("back", "Back", () => move(-1), "quiet");
const submit = (words, more) => el("button", { type: "submit", id: "next", class: "primary", disabled: S.busy || more?.off, "data-deliberate": more?.deliberate }, words);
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
function tick(id, key, words, otherwise, explained, asSwitch, off, again) {
  const box = el("input", { type: "checkbox", id: `${id}-${key}`, role: asSwitch ? "switch" : null, checked: !off && !!value(id, key, otherwise), disabled: off,
    onchange: (e) => type(id, key, e.target.checked, again) });
  return el("div", { class: asSwitch ? "switch-line" : "field-head" },
    asSwitch ? [el("span", { class: "field-head" }, el("label", { for: box.id, text: words }), info(words.toLowerCase(), explained)), box]
      : [box, el("label", { for: box.id, text: words }), info(words.toLowerCase(), explained)]);
}
// A folder: chosen with Windows' own dialog in the program's window, typed in a browser.
function folder(id, key, words, otherwise, explained, again) {
  const view = window.chrome?.webview;
  return field(`${id}-${key}`, words, input(id, key, otherwise, null, again), explained,
    view ? button(`${id}-${key}-pick`, "Choose folder", () => { S.pick = [id, key]; view.postMessage("pick-folder"); }) : null);
}

// (what runs or models still need, and "Repair what is missing" cannot put back by itself)
const missing = () => (S.state.missing?.length ? el("div", { class: "problem" }, S.state.missing.map((t) => say(t))) : null);

// ---- an engine of the user's own: a program that is started from here, or a server that runs already
const hasTyped = () => Object.keys(S.draft.engine || {}).some((name) => !["kind", "secret"].includes(name));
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
  const take = (one) => { S.draft.engine = { ...one, kind: "program", lines: one.args.join("\n"), example: "" }; render(true); };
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
  const start = hasTyped() ? null : s.start, pressed = S.busy || s.test?.state === "working";
  return el("div", { class: "inner" }, earlier(s), examples(s, "start"),
    field("engine-program", "Program file", input("engine", "program", "", { placeholder: "C:\\Engines\\engine.exe" }), "The engine's own .exe on this PC. Not a .bat, .cmd or .ps1 file and not a shortcut."),
    field("engine-args", "Start line", el("textarea", { rows: "8", spellcheck: "false", "data-lines": "yes", value: lineText(), oninput: (e) => type("engine", "lines", e.target.value) }),
      "What the program is started with, one argument in each line. {port}, {model} and {context} are filled in for you."),
    field("engine-model_file", "Model file (may stay empty)", input("engine", "model_file", ""), "Takes the place of {model} in the start line."),
    folder("engine", "folder", "Working folder (may stay empty)", "", "Where the program is started. Empty: its own folder."),
    field("engine-url", "Address it answers at", input("engine", "url", "http://127.0.0.1:8099", { inputmode: "url" }), "It has to begin with http://127.0.0.1: and a free port. {port} in the start line is this port."),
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
  return el("div", { class: "inner" }, examples(s, "runs"),
    field("engine-url", "Address of your server", input("engine", "url", "", { placeholder: "http://127.0.0.1:8080", inputmode: "url", "data-enter": "test" }),
      "Where your server answers. It has to be on this PC."),
    asked(s),
    say(`This server ${RECEIVES}`),
    say("Stop and Emergency stop end only what this program asks of it. The server itself may go on: end it where you started it.", "note"),
    button("test", "Test", testServer, null, { disabled: S.busy || s.test?.state === "working" }),
    tested(s));
}

const SCREENS = {
  again() {
    const computer = S.state.steps.some((s) => s.id === "machine");
    return { parts: [title("Add or repair"),
      say(`Put back what is missing, or add what you left out: another model${computer ? ", or the AI's own computer" : ""}.`),
      say("Your runs wait meanwhile. They keep what they have."), missing(),
      S.state.opening_error ? el("div", { class: "fault", role: "alert" }, say(S.state.opening_error), say("Press Back to your runs to try again.")) : null],
      buttons: [leave(), button("change", "Add or change something", () => move(1)), submit("Repair what is missing")],
      act: async () => {
        const open = shownSteps().find((s) => !s.done && !["again", "review"].includes(s.id));
        if (open) return go(open.id);
        go("review");
        // (what is agreed to already is put back at once; anything else is shown first)
        if (S.state.review.agreed && !S.state.review.problems?.length) await install();
      } };
  },
  welcome(s) {
    const texts = [["terms", "Terms of use"], ["privacy", "Privacy"], ["licence", "Licence"], ["components", "Parts used"]];
    const blocked = s.blocked?.length;
    return { parts: [title(`Welcome to ${S.state.product.name}`),
      say("This sets up an AI on your own PC, one small step at a time. You can close it and go on later."),
      say("The AI can make mistakes. It can also use the internet by itself, through your connection."),
      el("div", { class: "links" }, texts.map(([name, words]) => button(`text-${name}`, words, () => read(name, words)))),
      blocked ? el("div", { class: "problem" }, say("Setup cannot go on yet. Windows would block:"), list(s.blocked), say("Change that yourself if you want to, then press Look again.")) : null,
      tick("welcome", "agreed", "I have read the terms and I agree", false)],
      buttons: [blocked ? button("look", "Look again", () => send("/api/setup/look", {})) : null,
        submit("Continue", { off: !!blocked })],
      act: onward("welcome", () => ({ agreed: !!value("welcome", "agreed", false) })) };
  },
  pc(s) {
    const cpu = s.processor, memory = s.memory, cards = s.graphics, sum = s.sum;
    const rows = [["Processor", cpu ? `${cpu.name || "not known"}${cpu.cores ? `, ${cpu.cores} cores` : ""}` : "not known"],
      ["Memory", gb(memory?.installed_gb ?? memory?.usable_gb)],
      ["Graphics card", cards === null || cards === undefined ? "not known" : !cards.length ? "none found"
        : cards.map((c) => `${c.name} (${gb(c.memory_gb)})`).join(", ")],
      ...(s.drives || []).map((d) => [`Drive ${d.drive}`, `${gb(d.free_gb)} free`])];
    const good = sum?.verdict === "as recommended";
    return { parts: [title("Your PC"),
      say(!sum ? "The program could not tell how well your PC fits." : good ? "Your PC is as recommended."
        : "Your PC may be slow or not fit. You can still go on.", "verdict"),
      el("dl", null, rows.map(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })])),
      sum ? el("details", null, el("summary", { id: "sum-open", text: "How this is counted" }),
        el("dl", null, sum.items.map(([name, v]) => [el("dt", { text: name }), el("dd", { text: gb(v) })])),
        say(`Needed: ${gb(sum.need_gb)}. Your PC has: ${gb(sum.have_gb)} (memory and graphics card together).`),
        list(sum.notes)) : null],
      buttons: [back(), button("look", "Look again", () => send("/api/setup/look", {}), "quiet"), submit("Continue")],
      act: onward("pc", () => ({ seen: true })) };
  },
  places(s) {
    return { parts: [title("Where should the big files go?"),
      say(`They need about ${gb(s.need_gb)} of space.${known(s.free_gb) ? ` There is ${gb(s.free_gb)} free at the folder below.` : ""}`),
      folder("places", "folder", "Folder", s.proposed, "Pick a drive inside your PC, not a USB stick or a network drive. Use only plain English letters in the folder name.")],
      buttons: [back(), submit("Continue")],
      act: onward("places", () => ({ folder: String(value("places", "folder", s.proposed) || "").trim() })) };
  },
  engine(s) {
    const kind = engineKind(), way = ["program", "own"].includes(kind) ? kind : "ours";
    const pick = (v) => { type("engine", "kind", v === "ours" ? s.proposed : v, true); };
    const options = (s.options || []).map((o) => choice("engine", o.id, kind, named(o), o.note,
      [o.id === s.proposed ? el("span", { class: "picked", text: "Picked for your PC" }) : null, exact(o)], false, pick));
    return { parts: [title("Choose the engine", "the engine", "The engine is the program that runs the AI model. It has to suit your graphics card."),
      say("Not sure? Leave the first one and press Continue."),
      el("div", { role: "radiogroup", "aria-label": "Engine" },
        choice("way", "ours", way, "Set one up for me", "Strata or llama.cpp, downloaded and set for your PC.", null, false, pick),
        way === "ours" ? el("div", { role: "radiogroup", "aria-label": "For your graphics card", class: "inner" }, options, s.why ? say(s.why, "note") : null) : null,
        choice("way", "program", way, "Start my own engine program", "An engine on this PC. It is started and ended together with your run.", null, false, pick),
        way === "program" ? ownProgram(s) : null,
        choice("way", "own", way, "It already runs", "A server on this PC that you start and end yourself.", null, false, pick),
        way === "own" ? ownRunning(s) : null)],
      buttons: [back(), submit("Continue")],
      act: way === "ours" ? onward("engine", () => ({ part: kind }))
        : async () => { if (step("engine").done && !hasTyped()) move(1); else if (await keepEngine() && step("engine").done) move(1); } };
  },
  model(s) {
    const chosen = value("model", "kind", step("model").values?.file ? "file" : value("model", "part", s.proposed));
    const pick = (v) => type("model", "kind", v, true);
    return { parts: [title("Choose the AI model", "a model", "The model is the AI itself: a very large file. A bigger one is usually smarter and needs a stronger PC."),
      say("The one for your PC is already chosen. Who makes it and its licence are shown before anything is downloaded."),
      el("div", { role: "radiogroup", "aria-label": "Model" },
        (s.options || []).map((o) => choice("model", o.id, chosen, `${named(o)} (${size(o.bytes)})`,
          [o.fits === false ? "Does not fit this PC." : "", o.fits === true ? "" : o.why, o.note].filter(Boolean).join(" "),
          [o.id === s.proposed ? el("span", { class: "picked", text: "Picked for your PC" }) : null, exact(o)], o.fits === false, pick)),
        s.own === false ? null : choice("model", "file", chosen, "I already have a model file", "A file ending in .gguf. It is tested while it is installed.", null, false, pick)),
      s.own === false ? el("p", null, "Have your own model file (.gguf)? Go back and choose llama.cpp in ",
        button("to-engine", `step ${shownSteps().findIndex((x) => x.id === "engine") + 1}`, () => go("engine"), "linkish"), ".") : null,
      chosen === "file" ? el("div", null,
        field("model-file", "Model file", input("model", "file", ""), "The full path of the .gguf file, for example D:\\Models\\name.gguf."),
        field("model-vision", "Picture file (leave empty if none)", input("model", "vision", ""), "A second file some models need to look at pictures."))
        : el("details", { open: !!value("model", "folder", "") }, el("summary", { id: "have-open", text: "Downloaded it before?" }),
          folder("model", "folder", "Folder that already has it", "", "The files there are checked and used, so nothing is downloaded twice."))],
      buttons: [back(), submit("Continue")],
      act: onward("model", () => chosen === "file"
        ? { file: String(value("model", "file", "")).trim(), vision: String(value("model", "vision", "")).trim() }
        : { part: chosen, folder: String(value("model", "folder", "")).trim() }) };
  },
  machine(s) {
    const can = !s.reason;
    const wanted = can && value("machine", "wanted", true);
    const pick = (v) => type("machine", "wanted", v === "yes", true);
    return { parts: [title("Give the AI its own computer?", "the AI's own computer",
        "A virtual machine: a pretend computer inside your PC. The AI works there, apart from your files."),
      say("With it the AI can use a web browser and run programs, away from your own files. Without it the AI can only remember things and write to you."),
      can ? null : el("p", { class: "problem", text: `It cannot be set up now. ${s.reason}` }),
      el("div", { role: "radiogroup", "aria-label": "The AI's own computer" },
        choice("machine", "yes", wanted ? "yes" : "no", "Yes, set it up", "Takes more space and time.", null, !can, pick),
        choice("machine", "no", wanted ? "yes" : "no", "No, not now", "You can add it for later runs, in Settings.", null, false, pick)),
      wanted ? tick("machine", "firewall", "Add extra protection (recommended)", true,
        "Firewall rules: Windows blocks network traffic the AI's computer should never send. It is already closed off; this is a second wall.") : null],
      buttons: [back(), !can ? button("look", "Look again", () => send("/api/setup/look", {}), "quiet") : null, submit("Continue")],
      act: onward("machine", () => ({ wanted: !!wanted, firewall: !!(wanted && value("machine", "firewall", true)) })) };
  },
  resources(s) {
    const contexts = s.contexts || [], context = value("resources", "context", s.proposed?.context);
    const threads = value("resources", "threads", s.proposed?.threads);
    return { parts: [title("Speed settings"),
      say("These are already set for your PC. Just press Continue."),
      say(s.card, "note"),
      el("details", null, el("summary", { id: "change-open", text: "Change them" }),
        s.own_threads ? null : field("resources-threads", `Processor threads (at most ${s.threads_most ?? "not known"})`,
          input("resources", "threads", s.proposed?.threads, { type: "number", min: "1", max: s.threads_most, class: "short" }),
          "How many parts of your processor work on the AI at the same time."),
        contexts.length ? field("resources-context", "Context size",
          el("select", { onchange: (e) => type("resources", "context", Number(e.target.value)) },
            contexts.map((n) => el("option", { value: String(n), text: n.toLocaleString("en-US"), selected: n === context }))),
          "How much the AI can keep in view at once, counted in tokens (small pieces of words). Bigger needs more memory.") : null,
        s.machine ? say(`The AI's own computer gets ${s.machine.cpus} processors and ${gb(s.machine.memory_gb)} of memory.`, "note") : null)],
      buttons: [back(), (s.card || s.own_threads) && S.state.review.agreed && !["working", "waiting"].includes(S.state.work.state)
        ? button("engine-again", "Try the engine again", engineAgain, "quiet") : null, submit("Continue")],
      act: ownServer() ? async () => move(1) : onward("resources", () => ({ threads: Number(threads), context: Number(context) })) };
  },
  review() { return installing(); },
  preferences(s) {
    const theme = value("preferences", "theme", "auto");
    return { parts: [title("Your choices"),
      say("You can change all of these later in Settings."),
      // (a note here says that another copy starts with Windows: the choice then has no effect)
      tick("preferences", "start_with_windows", "Open when Windows starts", false, "The program opens by itself when you sign in. It does not start a run.", true, !!s.notes?.length),
      tick("preferences", "keep_awake", "Keep the PC awake while it works", true, "Stops the PC from going to sleep while a run is working.", true),
      el("div", { class: "switch-line" }, el("span", { class: "field-head", text: "Look" }),
        el("span", { class: "segments", role: "radiogroup", "aria-label": "Look" },
          [["auto", "Auto"], ["light", "Light"], ["dark", "Dark"]].map(([v, words]) => el("label", null,
            el("input", { type: "radio", name: "theme", id: `theme-${v}`, checked: theme === v,
              onchange: () => { type("preferences", "theme", v); Device.set({ theme: v === "auto" ? "system" : v }); } }),
            el("span", { text: words }))))),
      folder("preferences", "backups", "Folder for backups (optional)", "", "Each new run gets a folder of its own here for its daily backups. Another drive is safest. If you leave it empty, they stay beside the run, on the same drive. From a backup a run comes back with its archive and memory. If it had its own computer, it gets a new, clean one, and every other file on the old one is lost.")],
      buttons: [back(), submit("Continue")],
      act: onward("preferences", () => ({ start_with_windows: !!value("preferences", "start_with_windows", false),
        keep_awake: !!value("preferences", "keep_awake", true), theme, backups: String(value("preferences", "backups", "") || "").trim() })) };
  },
  remote() {
    return { parts: [title("Use it from your phone?"),
      say("You can switch this on later in Settings. There is nothing to do now.")],
      buttons: [back(), submit("Continue")],
      act: onward("remote", () => ({ later: true })) };
  },
  first_run(s) {
    const words = s.words || {}, ready = S.state.work.state === "done", offered = s.proposed || {};
    const opening = value("first_run", "opening", s.suggested || "");
    const wanted = !!offered.machine, machine = () => wanted && !!value("first_run", "machine", true);
    // (what needs its own computer is not offered without one; back with one, the choice is there again)
    const ways = () => Object.keys(COMMUNICATION).filter((id) => machine() || id !== "first_message");
    const way = () => { const picked = value("first_run", "communication", offered.communication); return ways().includes(picked) ? picked : "start"; };
    return { parts: [title("Your first run", "a run", "A run is one life of the AI: what it remembers and what it does. You can make more later."),
      say("Nothing starts yet. You press Start on the next page."),
      field("first_run-name", "Name", input("first_run", "name", offered.name), words.name),
      field("first_run-opening", "First words the AI reads", el("textarea", { value: opening, oninput: (e) => type("first_run", "opening", e.target.value) }), words.opening),
      el("p", { class: "note enter-hint", text: "Enter finishes. Shift+Enter starts a new line." }),
      field("first_run-pause_minutes", "Longest rest, in minutes", input("first_run", "pause_minutes", offered.pause_minutes, { type: "number", min: "1", max: "60", class: "short" }), words.pause),
      wanted ? tick("first_run", "machine", "Give this run its own computer", true, null, false, false, true) : null,
      field("first_run-communication", "Communication", el("select", { onchange: (e) => type("first_run", "communication", e.target.value) },
        ways().map((id) => el("option", { value: id, text: COMMUNICATION[id], selected: id === way() }))), "After the first message: the AI does not know that you can write to it until you do."),
      tidying(),
      ready ? null : say("The installation is not finished yet. Your choices are kept; finish when it is done.", "problem"),
      S.state.opening_error ? el("div", { class: "fault", role: "alert" }, say(S.state.opening_error), say("Press Finish setup to try again.")) : null],
      buttons: [back(), submit(ready ? "Finish setup" : "Save and watch the installation")],
      act: async () => {
        const text = value("first_run", "opening", s.suggested || "");
        if (!await keep("first_run", { name: String(value("first_run", "name", offered.name)).trim(),
          opening: text === s.suggested ? null : text, pause_minutes: Number(value("first_run", "pause_minutes", offered.pause_minutes)),
          machine: machine(), communication: way() })) return;
        const missed = shownSteps().find((x) => !x.done && x.id !== "review");
        if (missed) go(missed.id);
        else if (S.state.work.state === "done") await send("/api/setup/begin", {});
        else go("review");
      } };
  },
};

// ---- download and install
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
const install = () => send("/api/setup/install", { key: S.state.review.key });
// Another engine takes another model: both are chosen anew and shown in the list before anything is loaded.
async function otherEngine() {
  if (await send("/api/setup/step", { step: "engine", values: { part: step("engine").otherwise } })) go("model");
}
// The same speed settings sent again make the program try the engine anew at the next install.
async function engineAgain() {
  const s = step("resources");
  const values = { threads: Number(s.values?.threads ?? s.proposed?.threads), context: Number(s.values?.context ?? s.proposed?.context) };
  if (await send("/api/setup/step", { step: "resources", values })) await install();
}
// The loaded packages nobody needs once all is installed.
function tidying() {
  const spare = S.state.review.spare_bytes;
  return spare ? [say(`The downloaded packages are not needed any more. They take ${size(spare)}.`, "note"),
    button("tidy", "Delete the downloaded packages", () => send("/api/setup/tidy", {}))] : [];
}
const onwards = (words, cls) => button("onward", words, () => move(1), cls);
function installing() {
  const { review, work } = S.state;
  const tasks = () => el("ul", { class: "tasks" }, work.tasks.map((t) => el("li", { class: t.state },
    el("span", { class: "sign", "aria-hidden": "true", text: { done: "\u2713", working: "\u25b6", skipped: "\u2013", open: "\u25cb" }[t.state] || "\u25cb" }),
    el("span", { text: `${t.title}${{ done: " (done)", working: " (now)", skipped: " (skipped)", open: "" }[t.state] || ""}` }))));
  const amounts = () => [el("p", { id: "left" }), el("progress", { id: "left-bar", max: "1", "aria-label": "Downloaded so far" }),
    el("p", { id: "now" }), el("progress", { id: "now-bar", max: "1", "aria-label": "This file" }), tasks()];
  const adding = S.state.adding;
  if (work.state === "done" && adding) return { parts: [title(S.state.missing?.length ? "Something is still missing" : "Everything is in place"), missing(), limits(),
    say("New runs can use what you added. Runs made before stay as they are."), tidying()],
    buttons: [back(), submit("Back to your runs")], act: () => send("/api/setup/back", {}) };
  if (work.state === "done") return { parts: [title("Everything is installed"), say("A few short questions are left."), limits(), tidying()],
    buttons: [back(), submit("Continue")],
    act: async () => go(S.state.step && S.state.step !== "review" ? S.state.step : "first_run") };
  if (work.state === "waiting" && work.wait?.for === "admin") {
    const answer = (approve) => send("/api/setup/admin", { key: work.wait.key, approve });
    return { parts: [title("Windows needs your OK", "this", "Some steps need an administrator. Windows asks once, in its own window."),
      say("This is what will be done:"), list(work.wait.plan),
      say("Press the button, then choose Yes in the Windows window.")],
      buttons: [back(), work.wait.optional ? button("skip", "Skip this", () => answer(false), "quiet") : null, submit("Ask Windows now", { deliberate: "yes" })],
      act: () => answer(true) };
  }
  if (work.state === "waiting" && work.wait) return { parts: [title("Restart your PC"), say(work.wait.text)],
    buttons: [back(), adding ? leave() : onwards("Answer more questions first")], act: async () => {} };
  const more = work.state === "failed" ? again(work.error?.kind, work.error?.kind === "engine-card" ? engineAgain : install) : null;
  if (more) return { parts: [title("Something went wrong"),
    el("div", { class: "fault", role: "alert" }, say(work.error?.text || "The installation stopped."), say(work.error?.next || "Press Try again.")),
    say("What is already downloaded is kept.", "note"),
    work.error?.details ? el("details", null, el("summary", { id: "details-open", text: "What exactly was said" }),
      el("p", { class: "said", text: work.error.details })) : null,
    more.parts, tasks()],
    buttons: [back(), leave(), work.error?.kind === "strata" ? button("other-engine", "Use llama.cpp instead", otherEngine) : null, more.button], act: more.act };
  if (work.state === "stopped" || work.state === "waiting") return { parts: [title("Paused"), say("What is already downloaded is kept."), ...amounts()],
    buttons: [back(), leave(), submit("Go on")], act: install };
  if (work.state === "working") return { parts: [title("Installing"), say(adding ? "This can take a long time. Your runs wait until it is finished." : "This can take a long time. You can answer the next questions meanwhile."), ...amounts()],
    buttons: [button("pause", "Pause", () => send("/api/setup/pause", {}), "quiet"), adding ? null : submit("Answer more questions")], act: async () => { if (!adding) move(1); } };
  if (review.agreed) return { parts: [title(adding ? "Check and repair" : "Go on installing"),
    say(adding ? "You agreed to all of this before. Only what is missing is put back." : "You agreed to this before. What is already downloaded is kept."), ...amounts()],
    buttons: [back(), leave(), submit("Go on", { deliberate: "yes" })], act: install };
  const link = (licence) => licence?.also ? [oneLink(licence), " and ", oneLink(licence.also)] : oneLink(licence);
  const oneLink = (licence) => /^https?:\/\//.test(licence?.url || "")
    ? el("a", { href: licence.url, target: "_blank", rel: "noopener noreferrer", text: licence.name }) : el("span", { text: licence?.name || "not known" });
  return { parts: [title("Check, then install", "a licence", "A licence is the maker's rules for using their software."),
    say("Nothing is downloaded until you press the button."),
    el("p", { class: "verdict", text: `To download: ${size(review.bytes_left)}. Space needed: ${size(review.space_needed)}.` }),
    el("ul", { class: "items" }, review.items.map((i) => el("li", null,
      el("div", null, el("span", { text: i.title }), el("span", { text: size(i.bytes) })),
      el("div", { class: "note" }, `Made by ${i.maker}. Version ${String(i.version).replace(/^([0-9a-f]{8})[0-9a-f]{32}$/, "$1")}. Licence: `, link(i.licence), "."),
      el("div", { class: "note", text: `From ${i.from} to ${i.to}${i.bytes_left === 0 ? " (already here)" : ""}` }),
      i.note ? el("div", { class: "note", text: i.note }) : null))),
    review.changes?.length ? [el("h2", { text: "Also done on your PC" }), list(review.changes)] : null,
    review.problems?.length ? el("div", { class: "problem", role: "alert" }, review.problems.map((t) => say(t)), say("Go back and change what is named, then come here again.")) : null],
    buttons: [back(), leave(), submit("Download and install", { off: !!review.problems?.length, deliberate: "yes" })],
    act: install };
}
// The figures that change every moment are written into the screen as it stands.
function figures() {
  const { review, work } = S.state, total = review.items.reduce((n, i) => n + (i.bytes || 0), 0), left = review.bytes_left;
  if ($("left")) {
    const done = work.tasks.filter((t) => t.state === "done" || t.state === "skipped").length;
    $("left").textContent = `Still to download: ${size(left)} of ${size(total)}.${work.tasks.length ? ` Parts done: ${done} of ${work.tasks.length}.` : ""}`;
    $("left-bar").value = total ? (total - (left || 0)) / total : 0;
    const now = work.state === "working" ? work.now : null;
    const does = { download: "Downloading", check: "Checking", unpack: "Unpacking", work: "Working" }[now?.stage] || "Working";
    $("now").hidden = $("now-bar").hidden = !now;
    if (now) {
      $("now").textContent = `${now.text || does}${now.file ? `: ${now.file}` : ""}${now.total ? ` (${size(now.done)} of ${size(now.total)})` : ""}`;
      if (now.total) $("now-bar").value = now.done / now.total; else $("now-bar").removeAttribute("value");
    }
  }
  const away = S.at !== "review" && ["working", "waiting", "stopped", "failed"].includes(work.state);
  $("status").hidden = !away && !S.lost;
  $("status-show").hidden = S.lost;
  $("status-text").textContent = S.lost ? "The program does not answer. Wait a moment; if this stays, close the window and open the program again."
    : work.state === "working" ? `Installing in the background. Still to download: ${size(left)}.`
    : work.state === "waiting" ? "The installation is waiting for you." : work.state === "failed" ? "The installation stopped with a fault."
    : "The installation is paused.";
}

// ---- drawing
function render(force) {
  const state = S.state;
  if (!state) { $("status").hidden = !S.lost; $("status-show").hidden = true; $("status-text").textContent = "Waiting for the program..."; return; }
  if (!(state.steps.some((s) => s.id === S.at) || (state.adding && S.at === "again")) || (S.at === "model" && ownServer())) S.at = state.step || "first_run";
  const steps = shownSteps(), at = steps.findIndex((s) => s.id === S.at);
  $("product").textContent = state.product.name;
  document.title = `${state.product.name} setup`;
  $("step-count").textContent = `Step ${at + 1} of ${steps.length}: ${TITLES[S.at] || S.at}`;
  $("step-bar").value = (at + 1) / steps.length;
  const { now, ...work } = state.work, { bytes_left, ...review } = state.review;
  const drawn = JSON.stringify([S.at, step(S.at), S.at === "review" || S.at === "first_run" ? [review, work] : null, state.missing, state.opening, state.opening_error, S.fault, S.busy]);
  if (force || drawn !== S.drawn) { S.drawn = drawn; draw(); }
  figures();
}
function draw() {
  const screen = $("screen"), held = screen.contains(document.activeElement) ? document.activeElement : null;
  const id = held?.id, from = held?.selectionStart, to = held?.selectionEnd;
  const open = [...screen.querySelectorAll("details[open] > summary")].map((s) => s.id);
  const s = step(S.at);
  if (S.state.opening) {
    screen.replaceChildren(title("Almost done"), say(S.state.opening), say("Please wait. The next page opens by itself.", "note"));
    return;
  }
  const made = SCREENS[S.at](s);
  const problems = (s.problems || []).map((p) => el("p", { class: "problem", role: "alert", "data-field": p.field, text: p.text }));
  const form = el("form", { novalidate: true, onsubmit: (e) => { e.preventDefault(); if (!S.busy) made.act(); } },
    made.parts.flat(), (s.notes || []).map((t) => say(t, "note")), problems,
    S.fault ? el("div", { class: "fault", role: "alert" }, say(S.fault.text), say(S.fault.next)) : null,
    el("div", { class: "buttons" }, made.buttons));
  screen.replaceChildren(form);
  for (const summary of form.querySelectorAll("summary")) if (open.includes(summary.id)) summary.parentElement.open = true;
  for (const p of s.problems || []) form.querySelector(`#${CSS.escape(`${s.id}-${p.field}`)}`)?.setAttribute("aria-invalid", "true");
  if (!id) return;
  const again = document.getElementById(id);
  // (a button that was pressed is off while its request runs: the focus waits on the heading)
  if (!again || again.disabled) { screen.querySelector("h1")?.focus({ preventScroll: true }); return; }
  again.focus({ preventScroll: true });
  if (typeof from === "number") try { again.setSelectionRange(from, to); } catch { /* a number field */ }
}

// ---- "Help": the how-to at the section of the step that is shown
const HELP_AT = { welcome: "1-get-it-running", pc: "what-your-pc-needs", places: "what-your-pc-needs", engine: "6-a-different-model",
  model: "6-a-different-model", machine: "4-its-own-computer", resources: "1-get-it-running", review: "1-get-it-running",
  preferences: "1-get-it-running", remote: "5-phone-or-another-computer", first_run: "1-get-it-running", again: "8-something-is-not-working" };
function help() {
  const failed = S.at === "review" && S.state?.work.state === "failed";
  $("help-box").showModal();
  window.Help?.show($("help-text"), failed ? "8-something-is-not-working" : HELP_AT[S.at]);
}

// ---- the long texts, shown here without leaving the page
async function read(name, words) {
  $("reader-title").textContent = words;
  $("reader-text").replaceChildren(el("p", { text: "Loading..." }));
  $("reader").showModal();
  $("reader-title").focus();
  try {
    const { text } = await api(`/api/setup/text?name=${name}`);
    const blocks = [];
    for (const part of String(text).replace(/\r/g, "").split(/\n\s*\n/)) {
      let now = null;
      for (const line of part.split("\n")) {
        const head = /^#+\s+(.*)/.exec(line), item = /^\s*[-*]\s+(.*)/.exec(line);
        if (head) { blocks.push(el("h3", { text: head[1] })); now = null; }
        else if (item) { now = el("li", { text: item[1] }); if (blocks.at(-1)?.tagName === "UL") blocks.at(-1).append(now); else blocks.push(el("ul", null, now)); }
        else if (now) now.textContent += ` ${line.trim()}`;
        else blocks.push(now = el("p", { text: line.trim() }));
      }
    }
    $("reader-text").replaceChildren(...blocks);
  } catch (e) {
    $("reader-text").replaceChildren(el("p", { class: "problem", text: `${e.message} Close this and open it again.` }));
  }
}

// Enter presses the screen's main button, also from a box of several lines (Shift+Enter starts a new line;
// a touch keyboard has no Shift+Enter, so there the button confirms). A key held down presses once. What
// downloads or asks Windows is pressed only with the button itself or from a field.
function enter(e) {
  if (e.key === "Escape") return Tip.hide();
  if (e.key !== "Enter" || e.shiftKey || e.isComposing || e.keyCode === 229 || $("reader").open || $("help-box").open) return;
  const box = e.target, lines = box.matches?.("textarea");
  if (lines && (box.dataset.lines || e.altKey || matchMedia("(pointer: coarse)").matches)) return;
  if (box.matches?.("button, a, summary")) { if (e.repeat) e.preventDefault(); return; }
  e.preventDefault();
  if (e.repeat) return;
  if (box.dataset?.enter === "test" && step("engine").test?.state !== "good") return $("test").click();
  const main = $("screen").querySelector("button[type=submit]");
  if (main && !main.disabled && !(main.dataset.deliberate && !box.matches?.(FIELDS))) main.click();
}

addEventListener("keydown", enter, true);
addEventListener("click", (e) => {                                     // (the second of two quick clicks presses nothing)
  if (e.detail > 1 && e.target.closest?.("button")) { e.preventDefault(); e.stopPropagation(); }
  else if (Tip.from && !Tip.from.contains(e.target) && !$("tip").contains(e.target)) Tip.hide();
}, true);
addEventListener("scroll", () => Tip.hide(), true);
$("status-show").onclick = () => go("review");
$("help-open").onclick = help;
window.chrome?.webview?.addEventListener("message", (e) => {
  if (e.data?.kind !== "folder" || !S.pick) return;
  const [id, key] = S.pick;
  S.pick = null;
  if (e.data.path) type(id, key, e.data.path, true);
});
render();
follow();
