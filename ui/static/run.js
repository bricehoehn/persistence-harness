// Run Management, the page of one run: a new one with everything on one page and Start at its head, or one that was
// started, in three groups. Every change is saved at once, so a run that is not started yet is simply left as it is.
"use strict";

const SEES = { start: ["From the start", "What you write stands before the model as it is, as soon as the step it is at has ended."],
  first_message: ["After my first", "It knows nothing of messages until your first one. It finds that in its mailbox when it looks."], none: ["Never", "It has no messages at all."] };
const CONTEXT_STEPS = [8000, 16000, 32000, 64000, 128000, 200000, 262144, 500000, 1000000];
const budgetLabels = {
  turnover_tokens: "Start handover at", handover_reserve_tokens: "Handover reserve",
  notes_max_tokens: "Notes", history_entry_tokens: "Previous handover", history_thinking_tokens: "Recent thinking",
  history_mail_tokens: "Messages", history_actions_tokens: "Action history", history_reads_tokens: "Read history",
  compact_repeats: "Group repeated entries",
};
const optionLabels = { context_tokens: "Context size", temperature: "Temperature", top_p: "Top P", top_k: "Top K", thinking_level: "Thinking level", keep_thinking: "Send previous thinking", ...budgetLabels };
const optionText = (value) => (typeof value === "boolean" ? (value ? "Yes" : "No") : typeof value === "number" ? num(value) : String(value));
const toolLabels = { search: "Search memory", read: "Read memory", notes_add: "Add notes", notes_replace: "Replace notes", read_mail: "Read messages", send_mail: "Send messages" };
// What each of them does, behind its "i".
const optionAbout = {
  temperature: "How freely it picks its words. Low: steady and predictable. High: more varied, and more often wrong.",
  top_p: "It picks each word only from the likeliest ones, until their chances add up to this. 1 leaves out none.",
  top_k: "It picks each word only from this many of the likeliest ones.",
  thinking_level: "How much it thinks before it answers or acts. More is slower and fills the context sooner.",
  keep_thinking: "Yes: its earlier thinking in this context stays in view. No: only what it said and did stays, which leaves more room.",
  turnover_tokens: "How full its context is, in tokens, when it begins to hand over to the next one.",
  handover_reserve_tokens: "Tokens kept free at the end of a context, so it can write what it wants to keep for the next one. More means a context ends sooner.",
  notes_max_tokens: "The most tokens its notes may take. They are always in view, so more notes leave less room for everything else.",
  history_entry_tokens: "When a new context begins: the most tokens of the text it saved for it, its journal entry.",
  history_thinking_tokens: "When a new context begins: the most tokens it sees of its latest thinking from the one before.",
  history_mail_tokens: "When a new context begins: the most tokens it sees of your latest messages with it.",
  history_actions_tokens: "When a new context begins: the most tokens it sees of its latest actions and their results.",
  history_reads_tokens: "When a new context begins: the most tokens for the list of its latest web searches and pages.",
  compact_repeats: "When a new context begins: pauses in a row that are alike take one line instead of one each.",
};
const toolAbout = {
  search: "Finds things in the record of all it thought, said and did, by words or by meaning.",
  read: "Opens entries of that record, word for word.",
  notes_add: "Adds text to its notes, the file it always has in view.",
  notes_replace: "Changes or removes text in its notes.",
  read_mail: "Opens the messages you sent it.",
  send_mail: "Sends you a message.",
};
const permissionLabels = { allow: "Allow", ask: "Ask", disabled: "Off" };
const wholeGb = (mb) => `${num(Math.round(mb / 1024 * 10) / 10)} GB`;

// Hours, minutes and seconds, as they are typed. null: not a time.
const hms = (s) => [s / 3600, s / 60 % 60, s % 60].map((n) => pad(Math.floor(n))).join(":");
function fromHms(text) {
  const [, h, m, s] = /^\s*(\d{1,3}):([0-5]?\d):([0-5]?\d)\s*$/.exec(text) || [];
  return h === undefined ? null : h * 3600 + m * 60 + Number(s);
}

// `ask`: {id}, or for a new run {new: 1}, {template: id} or {like: id}.
async function showRun(ask) {
  underTab("runs");
  if (S.runEditor && S.runEditor.about !== ask.id) return managementPage(S.runEditor);       // (something on it is not saved)
  const wait = el("section", { class: "wide-page" }, backButton("All runs", () => showRuns()), el("p", { class: "muted", text: "…" }));
  managementPage(wait);
  try {
    const [now, prompts, templates] = await Promise.all([api(`/api/runs/one?${new URLSearchParams(ask)}`, 20000), allPrompts().catch(() => null), ask.id ? [] : readTemplates().catch(() => [])]);
    if ($("panel").contains(wait)) managementPage(runPage(now, ask, { prompts, templates }));
  } catch (e) { wait.lastElementChild.className = "problem"; wait.lastElementChild.textContent = e.message; }
}

function runPage(first, ask, { prompts, templates }) {
  let now = first, waiting = {}, sent = {}, missed = {}, going = false, saving = null, running = S.status?.running, size = null, custom = false, typing = "", points = null;
  const rows = new Map(), slots = new Map(), wrong = new Map(), lastRow = {};           // (the rows as drawn, where each says what is wrong, and that)
  const fresh = () => !now.run?.started, own = () => now.run?.open === true;
  const title = el("h3", { class: "run-title" }), tag = el("span", { class: "tag", text: "Open", hidden: true }), actions = el("span", { class: "row" }), problems = el("div", { id: "run-problems" });
  const said = el("div", { id: "run-said", role: "status", class: "answer" }), body = el("div", { class: "groups" }), foot = el("p", { class: "muted" });
  const page = el("form", { id: "run-page", class: "wide-page", autocomplete: "off", onsubmit: (e) => e.preventDefault() },
    backButton("All runs", leave), el("div", { class: "page-head" }, el("div", { class: "with-info" }, title, tag), actions), problems, said, body, foot);
  page.about = ask.id;
  watched.add(page);                                                 // (what is typed here is saved by itself, or said not to be)
  page.addEventListener("input", (e) => { typing = e.target.id; });
  page.addEventListener("change", () => { typing = ""; }, true);
  page.unsaved = () => [...body.querySelectorAll("textarea, select, input:not([type=checkbox], [type=radio])")].filter((n) => n.id === typing || [...wrong.keys()].some((row) => slots.get(row)?.parentNode.contains(n)));
  // (Enter saves the field it is pressed in; nothing on this page is started by it)
  page.idle = () => { if (page.contains(document.activeElement)) document.activeElement.dispatchEvent(new Event("change", { bubbles: true })); };

  // ---- saving: one change after the other, each as soon as it is made

  // (what was chosen last, also when it is still on its way)
  const latest = (name) => (name in waiting ? waiting : name in sent ? sent : { [name]: now.settings[name]?.value })[name];
  function change(name, value, row = name) {
    lastRow[name] = row;
    delete missed[name];
    if (JSON.stringify(value) === JSON.stringify(latest(name))) return fault(row, "");
    waiting[name] = value;
    return flush();
  }
  function fault(row, words) {
    if (words) wrong.set(row, words); else wrong.delete(row);
    if (slots.has(row)) slots.get(row).textContent = words;
    rememberEdit(wrong.size ? page : null, "run");
  }
  const flush = () => (saving ||= (async () => {
    try { while (Object.keys(waiting).length) await send(); } finally { saving = null; }
  })());
  async function send() {
    const settings = sent = waiting, names = Object.keys(settings);
    waiting = {};
    const at = now.run ? { id: now.run.id, revision: now.revision } : ask.template ? { template: ask.template } : ask.like ? { like: ask.like } : {};
    try {
      const saved = await post("/api/runs/save", { ...at, settings }, 20000);
      for (const name of names) fault(lastRow[name] || name, "");
      sayAt(said, "");
      show(saved);
    } catch (e) {
      const { field, fits } = e.answer || {}, { [field]: refused, ...rest } = settings;
      if (field in settings) { fault(lastRow[field] || field, [e.message, ...nearest(fits)].join(" ")); waiting = { ...rest, ...waiting }; return; }
      for (const name of names) fault(lastRow[name] || name, e.status === 409 ? "Not saved: it was changed elsewhere meanwhile. Choose it again." : "Not saved.");
      missed = { ...missed, ...settings };                            // (Start tries it once more)
      sayAt(said, refusal(e), true);
      if (now.run && e.status !== 400) await read();
    } finally { sent = {}; }
  }
  const nearest = (fits) => Object.entries(fits || {}).map(([key, value]) => `${optionLabels[key] || named(key)}: ${optionText(value)} would fit.`);
  async function read() {
    try { show(await api(`/api/runs/one?id=${encodeURIComponent(now.run.id)}`, 20000)); } catch { /* it stays as it is, and says so where it was changed */ }
  }

  // Without its own computer a run cannot wait for a first message: "After my first" goes with it, and comes back with it.
  let waited = false;
  function switchComputer(on) {
    if (on && waited) waiting.communication = "first_message";
    waited = !on && latest("communication") === "first_message";
    return change("own_computer", on);
  }

  // ---- what stands on it

  // One line: its name, what it is set to, and under it what is wrong. `about`: behind the "i".
  function line(name, label, control, { about, under, text, plain = !control } = {}) {
    const problem = el("div", { class: "row-said problem", role: "alert", text: wrong.get(name) });
    slots.set(name, problem);
    return el("div", { class: "setting run-row", id: `row-${name}` }, el("span", { class: "with-info" }, el(plain ? "span" : "label", { for: plain ? null : control.id, text: label }), about && infoButton(label.toLowerCase(), about)),
      control || el("span", { class: "value", text }), under, problem);
  }
  const id = (name) => `run-${name}`;
  const field = (name, type, value, more = {}) => el("input", { id: id(name), type, value, ...more });
  const choose = (name, options, value, onchange) => { const node = el("select", { id: id(name), onchange }, ...options.map(([v, text, off]) => el("option", { value: v, text, disabled: off }))); node.value = String(value ?? ""); return node; };
  const turn = (name, on, onchange, off) => { const node = el("input", { id: id(name), type: "checkbox", role: "switch", disabled: off, onchange: () => onchange(node.checked) }); node.checked = on; return node; };
  // A number within its limits; empty means the standard, where there is one.
  function number(name, { value, least, most, step = 1, none, scale = 1 }, save) {
    const node = field(name, "number", value == null ? "" : value / scale, { min: least / scale, max: most / scale, step, placeholder: none, onchange: () => {
      if (node.value === "" && none) return save(null);
      const typed = Number(node.value) * scale;
      if (node.value === "" || node.validity?.badInput || typed < least || typed > most || (step === 1 && !Number.isInteger(typed))) return fault(name, `Enter a number from ${num(least / scale)} to ${num(most / scale)}.`);
      return save(scale === 1 ? typed : Math.round(typed));
    } });
    return node;
  }
  const set = (name) => now.settings[name], may = (name) => set(name)?.editable;
  const option = (key) => set("options")?.schema?.[key];
  function setOption(key, value) {
    const options = { ...latest("options") };
    if (value === null || value === option(key)?.default) delete options[key]; else options[key] = value;
    return change("options", options, `options.${key}`);
  }

  const context = () => set("options")?.value.context_tokens ?? option("context_tokens")?.default ?? now.run?.context_tokens ?? now.settings.model?.choices?.find((m) => m.id === set("model").value?.id)?.context_tokens;
  const LINES = {
    name: () => line("name", "Name", field("name", "text", set("name").value, { maxlength: 120, onchange: (e) => change("name", e.target.value) })),
    note: () => { const node = el("textarea", { id: id("note"), rows: 2, maxlength: 4096, onchange: () => change("note", node.value) }); node.value = set("note").value; return line("note", "Description", node, { about: "Only for you. Not shown to the model." }); },
    prompt: () => {
      const { value } = set("prompt");
      if (!may("prompt")) return line("prompt", "Prompt", null, { text: value ? value.name : "None", under: value && textBox(value.text) });
      const free = custom || (value && !value.prompt_id), known = prompts?.some((p) => p.prompt_id === value?.prompt_id);
      const node = choose("prompt", [...(value || custom ? [] : [["", "Choose a prompt", true]]), ...(prompts || []).map((p) => [p.prompt_id, p.name + (p.default ? " (default)" : "")]),
        ...(value?.prompt_id && !known ? [[value.prompt_id, value.name]] : []), ["own", "Text for this run only"]], free ? "own" : value?.prompt_id, () => {
        custom = node.value === "own";
        if (custom) return draw();
        const chosen = prompts.find((p) => p.prompt_id === node.value);
        return change("prompt", { prompt_id: chosen.prompt_id, version: chosen.version });
      });
      const words = el("textarea", { id: id("prompt-text"), rows: 8, "aria-label": "Prompt text", spellcheck: "false", onchange: () => {
        if (!validPrompt(words.value)) return fault("prompt", "Plain text of up to 64 KB.");
        return change("prompt", { text: words.value, name: value?.prompt_id ? value.name : value?.name || "Text for this run only" });
      } });
      words.value = value?.text || "";
      return line("prompt", "Prompt", node, { about: "The first words it reads. It keeps its own copy of them, so a later change in Prompts does not reach it.", under: free ? el("div", {}, words, el("span", { class: "small muted" }, enterHint())) : value && textBox(value.text) });
    },
    model: () => {
      const { value, choices } = set("model"), size = context();
      if (!may("model")) return line("model", "Model and context size", null, { text: [value?.name || now.run?.model?.name || "Not known", size && thousands(size)].filter(Boolean).join(" · ") });
      const node = choose("model", [...(value ? [] : [["", choices.length ? "Choose a model" : "No model yet", true]]), ...choices.map((m) => [m.id, m.name])], value?.id, () => { const m = choices.find((one) => one.id === node.value); return change("model", { id: m.id, revision: m.revision }); });
      return line("model", "Model", node, { under: offered("models") && el("button", { type: "button", text: "Add a model", onclick: () => showTab("models") }) });
    },
    "options.context_tokens": () => {
      const spec = option("context_tokens"), size = context(), key = "options.context_tokens";
      if (!spec) return size ? line(key, "Context size", null, { text: thousands(size), about: "How much the model has in view at once. This model has one size only." }) : null;
      const sizes = [...new Set([...CONTEXT_STEPS.filter((n) => n >= spec.minimum && n <= spec.maximum), spec.maximum, spec.default, size])].sort((a, b) => a - b);
      const node = choose("context", [...sizes.map((n) => [n, thousands(n) + (n === spec.default ? " (default)" : "")]), ["other", "Other size…"]], size, () => {
        if (node.value !== "other") return setOption("context_tokens", Number(node.value));
        const typed = number(key, { value: size, least: spec.minimum, most: spec.maximum }, (n) => setOption("context_tokens", n));
        node.replaceWith(typed);
        typed.focus();
      });
      return line(key, "Context size", node, { about: "How much the model has in view at once, in tokens. A larger one needs more memory on the graphics card." });
    },
    context_hidden: () => may("context_hidden") ? line("context_hidden", "Sees its context count", turn("context_hidden", !set("context_hidden").value, (on) => change("context_hidden", !on)), { about: "On: the time line shows how much of the context is used, such as “context: 82,140 of 262,144 tokens”. Off: the model sees no figure. Fixed once the run has started." })
      : line("context_hidden", "Sees its context count", null, { text: optionText(!set("context_hidden").value) }),
    // (a run from before this choice has none)
    end_early: () => set("end_early") && (may("end_early") ? line("end_early", "Can end a context early", turn("end_early", set("end_early").value, (on) => change("end_early", on)), { about: "On: the model has a tool that ends its context at any time. Off: it has no such tool, and a new context begins only when this one is nearly full. Fixed once the run has started." })
      : line("end_early", "Can end a context early", null, { text: optionText(set("end_early").value) })),
    communication: () => {
      const { value, choices } = set("communication");
      if (!may("communication")) return line("communication", "Sees messages", null, { text: SEES[value]?.[0] || named(value) });
      return line("communication", "Sees messages", segments("run-communication", "Sees messages", (choices || Object.keys(SEES)).map((key) => [key, SEES[key][0]]), value, (key) => { waited = false; return change("communication", key); }),
        { plain: true, about: Object.values(SEES).map(([name, words]) => `${name}: ${words}`).join(" ") });
    },
    longest_pause: () => {
      const { value, least, most } = set("longest_pause");
      const node = field("longest_pause", "text", hms(value), { class: "time", inputmode: "numeric", autocomplete: "off", onchange: () => {
        const typed = fromHms(node.value);
        return typed === null || typed < least || typed > most ? fault("longest_pause", `Hours, minutes and seconds, from ${hms(least)} to ${hms(most)}.`) : change("longest_pause", typed);
      } });
      return line("longest_pause", "Longest pause", node, { about: `Hours, minutes and seconds. It may wait as long as it likes, up to this.${set("longest_pause").why ? ` ${set("longest_pause").why}` : ""}` });
    },
    own_computer: () => {
      const { value, why_not: not } = set("own_computer");
      if (!may("own_computer")) return line("own_computer", "Own computer", null, { text: optionText(value) });
      return line("own_computer", "Own computer", turn("own_computer", value, switchComputer, !!not && !value), { about: "A computer inside this PC, sealed off, with a shell, a desktop and the web. Without one it has its memory, notes and messages.",
        under: not && !value && el("div", { class: "small muted" }, `${not} `, S.info.app && el("button", { id: "run-add-computer", type: "button", class: "small-button", text: "Add its own computer", onclick: () => addOrRepair((words, problem) => sayAt(said, words, problem)) })) });
    },
    processors: () => set("processors") && (may("processors") ? line("processors", "Processors", number("processors", set("processors"), (n) => change("processors", n)), { about: `${num(set("processors").least)} to ${num(set("processors").most)}. How many of this PC's processor threads its computer may use while the run works.` }) : line("processors", "Processors", null, { text: num(set("processors").value) })),
    memory_mb: () => { const s = set("memory_mb"); return s && (may("memory_mb") ? line("memory_mb", "Memory (GB)", number("memory_mb", { ...s, step: "any", scale: 1024 }, (n) => change("memory_mb", n)), { about: `${wholeGb(s.least)} to ${wholeGb(s.most)}. It is taken from this PC's memory while the run works.` }) : line("memory_mb", "Memory", null, { text: wholeGb(s.value) })); },
    // (one not started yet has its computer only in its settings: there is nothing to switch, only something to choose)
    internet: () => (own() && now.run.started && now.run.own_computer ? internetRow() : set("internet") && line("internet", "Internet", turn("internet", set("internet").value, (on) => change("internet", on)), { about: "On: its computer reaches websites and downloads. Off: nothing gets in or out. You can switch it any time, also while the run works." })),
    watch: () => S.observation && watchNodes(),
    commands: () => commandsRow(),
    schedule: () => checkpointsEnabled() && (points ||= checkpointRows()).schedule,
    load: () => (own() ? checkpointsEnabled() && (points ||= checkpointRows()).load : line("load", "Load checkpoint", null, { text: "Open the run to see its checkpoints" })),
    trash: () => {
      const why = now.run.cannot?.trash, node = el("button", { id: "run-trash", type: "button", text: "Move to Trash", disabled: !!why, onclick: toTrash });
      return line("trash", "Delete", node, { plain: true, under: el("div", { class: "small muted" }, size === null ? "" : `${diskSize(size)}. `, why || "It stays in Trash for 7 days, then it is permanently deleted.") });
    },
    more: () => el("details", { id: "run-more", class: "wide" }, el("summary", { text: fresh() ? "Advanced" : "All settings" }), ...advanced()),
  };
  const textBox = (text) => el("details", { class: "read-it" }, el("summary", { text: "Show text" }), el("pre", { class: "block", tabindex: "0", text: text || "(empty)" }));

  // What few ever change: the model's own numbers, how its context is shared out, and what its tools may do.
  function advanced() {
    const { schema = {}, value: chosen = {}, preview } = set("options") || {}, tools = set("tools"), keys = Object.keys(optionLabels).filter((key) => key !== "context_tokens" && !(may("options") && key === "turnover_tokens") && (may("options") ? schema[key] : key in chosen));
    const lines = keys.map((key) => {
      const spec = schema[key], row = `options.${key}`, label = optionLabels[key];
      const about = optionAbout[key];
      if (!may("options")) return line(row, label, null, { text: optionText(chosen[key]), about });
      const list = spec.type === "boolean" ? [true, false] : spec.enum, none = `Default · ${optionText(preview?.[key] ?? spec.default)}`;
      const node = list ? choose(row, [["", none], ...list.map((v) => [String(v), optionText(v)])], chosen[key] ?? "", () => setOption(key, node.value === "" ? null : spec.type === "boolean" ? node.value === "true" : node.value))
        : number(row, { value: chosen[key], least: spec.minimum ?? 0.01, most: spec.maximum, step: spec.type === "integer" ? 1 : "any", none }, (n) => setOption(key, n));
      return line(row, label, node, { about });
    });
    const allowed = tools && Object.entries(tools.value).filter(([, mode]) => may("tools") || mode !== "allow").map(([key, mode]) => {
      const about = toolAbout[key];
      if (!may("tools")) return line(`tools.${key}`, toolLabels[key] || named(key), null, { text: permissionLabels[mode], about });
      const node = choose(`tools.${key}`, tools.choices.map((one) => [one, permissionLabels[one]]), mode, () => change("tools", { ...latest("tools"), [key]: node.value }, `tools.${key}`));
      return line(`tools.${key}`, toolLabels[key] || named(key), node, { about });
    });
    return [...(fresh() ? [LINES.note()] : []), ...lines, preview?.last_reply_at && el("p", { class: "small muted", text: `The model is asked what it wants to keep once its context holds more than ${num(preview.last_reply_at)} of ${num(preview.context_tokens)} tokens.` }),
      allowed?.length > 0 && el("h4", { class: "with-info" }, "Tool permissions", infoButton("tool permissions", "Only for the tools named here. With its own computer it can do similar things there. “Ask”: each call waits for your approval, and is refused after 60 seconds without it.")), ...(allowed || []),
      !lines.length && !allowed?.length && el("p", { class: "muted", text: fresh() ? "Choose a model first." : "Everything else is as the model has it." })];
  }

  // ---- drawing it: only what changed is made anew, so what is being typed or chosen stays

  const layout = () => fresh() ? [["The run", ["name", "prompt", "model", "options.context_tokens", "context_hidden", "end_early"]], ["Messages", ["communication", "longest_pause", "commands"]], ["Its computer", ["own_computer", "processors", "memory_mb", "internet"]], ["", ["more", ...(now.run ? ["trash"] : [])]]]
    : [["Change any time", ["name", "note", "longest_pause", "internet", ...(own() ? ["watch", "commands", "schedule"] : [])]], ["Only while stopped", ["processors", "memory_mb", "load", "trash"]], ["Fixed since the first start", ["prompt", "model", "own_computer", "communication", "context_hidden", "end_early", "more"]]];
  let shape = "";
  function draw() {
    body.className = fresh() ? "groups" : "groups started";
    const groups = layout().map(([name, names]) => [name, names.filter((row) => !SETTINGS.has(row) || set(row))]);
    const key = (row) => JSON.stringify([fresh(), own(), row === "more" ? [set("options"), set("tools"), fresh() && set("note")] : row === "options.context_tokens" ? [set("options"), set("model")] : row === "trash" ? [now.run?.cannot, size] : row === "internet" ? [set(row), now.run?.own_computer] : [set(row), row === "model" && context()], row === "prompt" && custom]);
    const made = groups.map(([name, names]) => [name, names.map((row) => {
      const was = rows.get(row), is = key(row);
      if (was?.key === is) return was.node;
      const node = LINES[row]() || null, open = was?.node?.open;
      if (node && open) node.open = true;
      rows.set(row, { key: is, node });
      if (was?.node?.isConnected && node) {
        const from = was.node.contains(document.activeElement) ? document.activeElement : null;
        was.node.replaceWith(node);
        const to = from?.id && $(from.id);
        if (to) { if (typing === from.id) to.value = from.value; to.focus({ preventScroll: true }); }
      }
      return node;
    }).filter(Boolean)]).filter(([, nodes]) => nodes.length);
    const now_ = JSON.stringify(made.map(([name, nodes]) => [name, nodes.map((n) => n.id)]));
    if (shape === now_) return;
    shape = now_;
    body.replaceChildren(...made.map(([name, nodes]) => el("section", { class: name ? "group" : "group wide" }, name && el("h4", { text: name }), ...nodes)));
  }

  function show(answer) {
    const was = now.run?.id;
    now = answer;
    if (now.run) { page.about = now.run.id; ask = { id: now.run.id }; }
    tag.hidden = !own();
    title.textContent = now.run ? now.run.name : "New run";
    const starting = S.starting?.state === "working";
    actions.replaceChildren(...[
      !now.run && templates.length > 0 && fromTemplate(),
      now.run && !fresh() && el("button", { id: "run-copy", type: "button", text: "Copy", title: "A new run with the same settings", onclick: () => showRun({ like: now.run.id }) }),
      now.run && !fresh() && !own() && el("button", { id: "run-look", type: "button", text: "Open", title: "Shows it without starting it", disabled: starting, onclick: () => go(false) }),
      (fresh() || !own()) && el("button", { id: "run-start", type: "button", class: "primary", text: fresh() ? "Start" : "Switch", disabled: starting || !!now.run?.cannot?.start, title: now.run?.cannot?.start, onclick: () => go(true) })].filter(Boolean));
    foot.replaceChildren(...(fresh() ? [now.stops ? `${now.stops.name} is stopped and saved first. ` : "", "After the start, prompt, model, context size and computer can no longer be changed."]
      : ["Want to change something fixed? Copy makes a new run with the same settings, and there you can change everything."]), " ", ...(now.run ? [templateButton(now.run)] : []));
    draw();
    page.showStart();
    if (was !== now.run?.id && own()) showName();
  }
  page.showStart = () => {
    const at = now.run && startOf(now.run.id), cannot = (fresh() || !own()) && now.run?.cannot?.start, open = [...(now.problems || []), ...(cannot && !now.problems?.length ? [cannot] : [])];
    // (settings of 1.0.0 can have a rule for a tool that runs with direct messages do not have)
    const rule = open.findIndex((words) => /tool restrictions are unavailable|restrictions include unavailable tools/.test(words));
    if (rule >= 0) open[rule] = "It has a permission for a tool that is no longer there.";
    const reset = rule >= 0 && fresh() && el("button", { id: "run-reset-tools", type: "button", class: "small-button", text: "Reset tool permissions", onclick: () => change("tools", {}) });
    problems.replaceChildren(...(at ? [startSteps(at)] : open.length ? [el("div", { class: fresh() ? "muted" : "problem", text: `${fresh() ? "Before it can start: " : ""}${open.join(" ")} ` }, reset)] : []));
    const button = actions.querySelector("#run-start");
    if (button) button.disabled = at?.state === "working" || !!now.run?.cannot?.start;
  };
  function fromTemplate() {
    const node = el("select", { id: "run-from", "aria-label": "Begin with the settings of a template", onchange: () => showRun(node.value ? { template: node.value } : { new: 1 }) }, el("option", { value: "", text: "Default settings" }), ...templates.map((t) => el("option", { value: t.id, text: t.name })));
    node.value = ask.template || "";
    return node;
  }

  // Start, Switch and Open: what was typed last is saved first.
  async function go(start) {
    if (going) return null;
    going = true;
    try { return await begin(start); } finally { going = false; }
  }
  async function begin(start) {
    page.idle();
    waiting = { ...missed, ...waiting };
    missed = {};
    await flush();
    if (wrong.size) return slots.get([...wrong.keys()][0])?.scrollIntoView({ block: "nearest" });
    if (!now.run) {
      try { show(await post("/api/runs/save", { ...(ask.template ? { template: ask.template } : ask.like ? { like: ask.like } : {}), settings: {} }, 20000)); }
      catch (e) { return sayAt(said, refusal(e), true); }
    }
    return startRun({ ...now.run, revision: now.revision }, { start, say: (words) => sayAt(said, words, true) });
  }
  async function leave() {
    if (wrong.size && !await askFirst("Leave without what could not be saved?", "Leave")) return null;
    if (page.isConnected) rememberEdit(null, "run");
    return showRuns();
  }
  async function toTrash() {
    try {
      await post("/api/runs/trash", { id: now.run.id, revision: now.revision }, 20000);
      rememberEdit(null, "run");
      if (page.isConnected) await showRuns(`${now.run.name} is in Trash.`);
    } catch (e) { sayAt(said, refusal(e), true); }
  }
  page.follow = () => {
    if (running === S.status?.running || !own()) return;
    running = S.status?.running;
    points?.read();
    read();
  };
  show(first);
  // (measuring can take a while, so it comes when it is there)
  if (now.run?.started) api(`/api/runs/size?id=${encodeURIComponent(now.run.id)}`, 120000).then((found) => { size = found.bytes; draw(); }, () => {});
  if (own() && now.run.started) page.append(...openRunParts());
  return page;
}
// (these rows show only where the run has the setting)
const SETTINGS = new Set(["name", "note", "prompt", "model", "context_hidden", "end_early", "communication", "longest_pause", "own_computer", "processors", "memory_mb"]);

function commandsRow() {
  const toggle = el("input", { id: "run-commands", type: "checkbox", role: "switch", onchange: () => { Device.set({ commands: toggle.checked }); writeTo(); } });
  toggle.checked = commandsOn();
  return el("div", { class: "setting run-row", id: "row-commands" }, el("span", { class: "with-info" }, el("label", { for: toggle.id, text: "Commands with /" }),
    infoButton("commands with /", "In the box to write in, a text that begins with / is a command for the program, such as /stop. The model never sees it. Off: / is a letter like any other. It holds for this device, in every run.")), toggle);
}

// The plain viewer's page of its one run: what can be set while it is looked at.
function onlyRun() {
  const points = checkpointsEnabled() && checkpointRows();
  managementPage(el("section", { id: "run-page", class: "wide-page" }, S.observation && watchNodes(), commandsRow(), points && points.schedule, points && points.load, ...openRunParts()));
}

// Of the open run only: its backups and the messages with a chosen time.
const openRunParts = () => [
  part("", async () => { const [backups, plan] = await Promise.all([api("/api/backups", 20000), checkPlanNodes()]); return [backupNodes(backups), ...plan]; }),
  ...(messagesDisabled() ? [] : [part("Scheduled messages", plannedPage)]),
];
