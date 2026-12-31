// Run Management, the page of one run: a new one with everything on one page and Start at its head, or one that was
// started, in three groups. Every change is saved at once, so a run that is not started yet is simply left as it is.
"use strict";

const SEES = { start: ["From the start", "What you write stands before the model as it is, as soon as the step it is at has ended."],
  first_message: ["After my first", "It knows nothing of messages until your first one. It finds that in its mailbox when it looks."], none: ["Never", "It has no messages at all."] };
const CONTEXT_STEPS = [8000, 16000, 32000, 64000, 128000, 200000, 262144, 524288, 1048576];
// The size of a context: one of the usual ones, or any other up to what the model was made for.
function contextChoice(id, { value, least, most, standard, external }, save, refuse) {
  const choices = external ? [32768, 65536, 131072] : [...CONTEXT_STEPS, most];
  const sizes = [...new Set([...choices.filter((n) => n >= least && n <= most), standard, value])].filter(Boolean).sort((a, b) => a - b);
  const label = (n) => external ? (n % 1024 ? num(n) : `${n / 1024}K (${num(n)})`) : thousands(n);
  const node = el("select", { id, onchange: () => (node.value === "other" ? other() : save(Number(node.value))) },
    ...sizes.map((n) => el("option", { value: n, text: label(n) + (n === standard ? " (default)" : "") })), el("option", { value: "other", text: "Other size…" }));
  node.value = String(value ?? "");
  function other() {
    const typed = el("input", { id, type: "number", min: least, max: most, step: 1, value: value ?? "", onchange: () => {
      const n = Number(typed.value);
      return typed.value === "" || !Number.isInteger(n) || n < least || n > most ? refuse(`Enter a whole number from ${num(least)} to ${num(most)}.`) : save(n);
    } });
    node.replaceWith(typed);
    typed.focus();
  }
  return node;
}
// Probe only an approved run or model. Replacing the row detaches its outstanding response.
function serverContext(query, size, editable, handover = false) {
  const note = el("div", { class: "small muted", role: "status" });
  const check = el("button", { type: "button", text: "Check server", onclick: refresh });
  const controls = el("div", { class: "row" }, check);
  async function refresh() {
    controls.replaceChildren(check);
    check.disabled = true;
    note.className = "small muted";
    note.textContent = "Checking the local server…";
    try {
      const r = await api(`/api/runs/context?${new URLSearchParams(query)}`, 15000);
      const over = r.trained && size > r.trained, reload = r.loaded && size > r.loaded;
      const words = [
        r.loaded ? `Loaded per request ${num(r.loaded)} tokens.` : "Loaded context unknown.",
        r.trained ? `Model training limit ${num(r.trained)} tokens.` : "Model limit unknown.",
      ];
      if (r.unconfirmed) words.push("Check that the model ID matches the server.");
      if (over) words.push("This exceeds the training context. Quality may drop even if the server supports it.");
      if (handover) words.push("Keep the server at its previous size until the current context has finished.");
      else if (r.managed) {
        if (editable && size !== r.loaded) controls.append(el("button", {
          type: "button", text: "Resize and restart server", onclick: async () => {
            if (!await askFirst(`Restart the local model server with ${num(size)} tokens? All runs must be stopped.`, "Restart server")) return;
            try {
              controls.replaceChildren();
              note.textContent = "Restarting the local server…";
              await post("/api/models/context-restart", { ...query, size }, 30000);
              note.textContent = "Restart requested. Check the server again after the model loads.";
              controls.replaceChildren(check);
            } catch (e) { note.textContent = e.message; controls.replaceChildren(check); }
          },
        }));
      } else if (reload || !r.loaded) words.push(`Set at least ${num(size)} tokens per request in the app that runs the server, reload it and check again before starting.`);
      else words.push("Changing this run does not change the server allocation.");
      const tight = r.each && r.free != null && r.each * Math.max(0, size - (r.loaded || 0)) > r.free;
      if (r.each) words.push(`Estimated KV cache for this size is ${diskSize(r.each * size)} per sequence, plus the model and other memory.`);
      else words.push("Cache size unavailable. Larger contexts can increase memory pressure.");
      if (tight) words.push("The additional cache may exceed available memory.");
      if (over || reload || tight || r.unconfirmed) note.className = "small notice";
      note.textContent = words.join(" ");
    } catch { note.textContent = "Cannot check the server right now. Verify its context before starting."; }
    finally { check.disabled = false; }
  }
  refresh();
  return el("div", {}, note, controls);
}
// What stands under it: what this size takes on this PC. It never forbids one. `of`: how many models have it.
function contextNote(size, { each, room, card_room: card } = {}, of = 1) {
  if (!each || !size) return null;
  const more = room !== undefined && size * of > room ? "That is more than this PC is likely to hold beside the model: it may not start, or be very slow. You can choose it all the same."
    : card !== undefined && size * of > card ? "That is more than fits on the graphics card beside the model, so it will be slower." : "";
  return el("div", { class: more ? "small notice" : "small muted", text: `Takes about ${Math.max(0.1, size * each * of / 2 ** 30).toFixed(1)} GB of memory once ${of > 1 ? "both are" : "it is"} full. ${more}`.trim() });
}
// What is said under the processors and the memory of its own computer. A choice that is only tight stays a choice.
function sizeNote(value, most, words) {
  const text = value > most ? `This is more than this PC has. Choose ${words.most} or less, or the run cannot start here.` : words.tight;
  return text ? el("div", { class: "small notice", text }) : null;
}
const budgetLabels = {
  turnover_tokens: "Start handover at", handover_reserve_tokens: "Handover reserve",
  notes_max_tokens: "Notes", history_entry_tokens: "Previous handover", history_thinking_tokens: "Recent thinking",
  history_mail_tokens: "Messages", history_actions_tokens: "Action history", history_reads_tokens: "Read history",
  compact_repeats: "Group repeated entries",
};
const optionLabels = { context_tokens: "Context size", temperature: "Temperature", top_p: "Top P", top_k: "Top K", thinking_level: "Thinking level", keep_thinking: "Send previous thinking", ...budgetLabels };
const CONTEXT_ABOUT = "How much the model has in view at once, in tokens (small pieces of words). A larger one needs more memory.";
const SHARED = new Set(["models", "options.context_tokens", "context", "processors", "memory_mb"]);
const TOGETHER = [["yes", "At the same time"], ["no", "Take turns"]];
// What two models share, by the engine they answer with (kind in ui/together.py): under "Models", under the size,
// behind the "i" of the size and of the answers, and how many contexts take memory at once.
function sharing({ value: atOnce, engine }) {
  const WHOLE = "Each model gets the full context size. It is not cut in half", EACH = "This size is for each model.", turns = "Take turns: while one answers, the other waits";
  const speed = atOnce ? "While both write at once, they share the speed." : "They take turns. While one writes, the other waits, so they do not share the speed.";
  if (engine === "basalt" || engine === "llama-server") {
    const basalt = engine === "basalt";
    return { models: `${WHOLE}${atOnce ? ", so it needs its memory twice" : ""}. ${speed}`, size: `${EACH} It is not cut in half.`, held: atOnce ? 2 : 1,
      sizeAbout: basalt ? (atOnce ? "If the graphics card has no room for both contexts, one model waits for the other, and the size stays." : "Only the model that writes needs its context on the graphics card. When room is short, the engine moves the other one to the memory of the PC or to the disk.")
        : atOnce ? "The engine is started with twice this size, one half for each model. If the start line places a fixed part of the model on the graphics card, that stays as it is. If both contexts do not fit beside it, the engine may not start. The page then shows what the engine says." : "The engine works on one context at a time, so it may have to read the other one again at its turn.",
      about: `At the same time: both can answer at once and share the speed. ${turns}. Each answer is then faster, and only one context at a time needs ${basalt ? "room on the graphics card" : "memory"}. ${basalt ? "The engine of this model is started with --max-running 2, or with 1 when they take turns." : "For “At the same time” the engine is started with -np 2 and twice the size at -c, unless its start line has room for both already. For “Take turns” the start line stays as it is."}` };
  }
  if (engine === "cloud") return { models: `${WHOLE} and needs no memory of this PC. Both count towards your limits and costs at the provider.`, size: `${EACH} It is not cut in half.`, held: 1,
    about: `At the same time: both can answer at once. ${turns}.` };
  if (!engine) return { held: 1, about: `At the same time: both can answer at once. ${turns}.` };
  const server = engine === "server", name = server ? "server" : "engine";
  return { models: `Each model counts on the full context size. ${!server ? "This engine may cut or share one size between both, so check its start line." : atOnce ? "Some servers cut one size in half for two, so give yours room for both. That needs the memory twice." : "Some servers cut one size in half for two, so check yours."} ${speed}`, held: 1,
    size: `${EACH} ${server ? "If your server cuts or shares one size between requests, set it to twice this size there." : "If the start line of the engine cuts or shares it, each has less."}`,
    sizeAbout: `Some ${name}s cut the size they were started with into equal parts, one for each request they take at once. With two parts each model has half, also when they take turns. Others share one size between all requests, so what one model fills is missing for the other. With llama-server, -np cuts the size of -c, and --kv-unified shares it.`,
    about: `At the same time: both requests are sent at once. Whether both are really answered at once depends on the ${name}. ${turns}, which needs less from the PC. A size that the ${name} cuts into parts stays cut.` };
}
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
  let now = first, waiting = {}, sent = {}, missed = {}, going = false, saving = null, running = S.status?.running, custom = false, typing = "", points = null, picked = null;
  const rows = new Map(), slots = new Map(), wrong = new Map(), lastRow = {};           // (the rows as drawn, where each says what is wrong, and that)
  const fresh = () => !now.run?.started, own = () => now.run?.open === true;
  const title = el("h3", { class: "run-title" }), tag = el("span", { class: "tag", text: "Open", hidden: true }), actions = el("span", { class: "row" }), problems = el("div", { id: "run-problems" });
  const said = el("div", { id: "run-said", role: "status", class: "answer" }), body = el("div", { class: "groups" }), foot = el("p", { class: "muted" }), takes = el("span");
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
  function fault(row, words, calm = false) {
    if (words) wrong.set(row, words); else wrong.delete(row);
    slots.get(row)?.classList.toggle("problem", !calm);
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
      for (const name of names) fault(lastRow[name] || name, !isFault(e) ? "Not saved yet." : e.status === 409 ? "Not saved: it was changed elsewhere meanwhile. Choose it again." : "Not saved.", !isFault(e));
      missed = { ...missed, ...settings };                            // (Start tries it once more)
      sayAt(said, refusal(e), isFault(e));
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
  const of = () => (two() ? 2 : 1), share = () => (two() ? sharing(set("together")) : { held: 1 });
  const cpusNote = () => { const { value, most } = set("processors"); return sizeNote(value, most, { most: num(most), tight: value * of() >= most && `${two() ? "Together these are" : "These are"} all the processors this PC has. Windows and your other programs share them, so the PC may feel slow while the run works. You can choose it all the same.` }); };
  const memoryNote = () => {
    const { value, most, kept, free } = set("memory_mb");
    const n = of(), tight = value * n + kept > most * n ? `This leaves less than ${wholeGb(kept)} for Windows, your other programs and the model. The PC may become slow. You can choose it all the same.` : free != null && value * n > free ? `Only ${wholeGb(free)} are free on this PC now. The run can start once ${two() ? `${wholeGb(value * n)} for both are` : "this much is"} free.` : "";
    return sizeNote(value, most, { most: two() ? `${wholeGb(most)} each` : wholeGb(most), tight });
  };
  // Two models in one run: what is chosen counts for both, and the names are for the owner alone.
  const two = () => set("models")?.value === 2, sizeWords = (about) => (two() ? `${about} Each of the two has a computer of this size.` : about);
  const lacksSecond = () => two() && set("own_computer").value && (now.problems || []).some((words) => /second/.test(words));
  const small = (text, notice) => text && el("div", { class: notice ? "small notice" : "small muted", text });
  // The size is that of each of the two: said before what it takes.
  const sized = (...notes) => { const under = [small(share().size), ...notes].filter(Boolean); return under.length > 0 && el("div", {}, ...under); };
  const sizeAbout = (about) => [about, share().sizeAbout].filter(Boolean).join(" ");
  const nameOf = (name, label, place) => line(name, label, field(name, "text", set(name).value, { maxlength: 120, placeholder: place, onchange: (e) => change(name, e.target.value) }), { about: "Only you see this name. The models do not." });
  const option = (key) => set("options")?.schema?.[key];
  function setOption(key, value) {
    const options = { ...latest("options") };
    if (value === null || value === option(key)?.default) delete options[key]; else options[key] = value;
    return change("options", options, `options.${key}`);
  }

  const context = () => set("options")?.value.context_tokens ?? option("context_tokens")?.default ?? now.run?.context_tokens ?? now.settings.model?.choices?.find((m) => m.id === set("model").value?.id)?.context_tokens;

  // ---- another model for a run that has begun: chosen, looked at, and only then changed

  const swaps = () => !fresh() && set("model")?.when === "stopped";
  async function look(choice) {
    const { value, choices } = set("model"), m = choices.find((one) => one.id === (choice === "again" ? value.id : choice));
    fault("model", "");
    picked = m && (choice === "again" || m.id !== value?.id) ? { choice, model: { id: m.id, revision: m.revision } } : null;
    draw();
    const mine = picked;
    if (!mine) return;
    let found;
    try { found = { said: await api(`/api/runs/model?${new URLSearchParams({ id: now.run.id, model: m.id, revision: m.revision })}`, 20000) }; } catch (e) { found = { error: e.message }; }
    if (picked === mine) { picked = { ...mine, ...found }; draw(); }
  }
  function swapWords({ name, was, pictures, values, not_taken: lost, last_reply: last, paid, memory, clock_change }) {
    const shown = (key, value) => (value === null ? "as the model has it" : key === "context_tokens" ? thousands(value) : optionText(value));
    return [last ? `At the next start ${was} writes down what it wants to keep.${paid ? " You pay for this reply like for any other." : ""} Then a new context begins with ${name}, with that and the notes. If ${was} does not answer any more, it begins without it.` : `${name} goes on where the run is.`,
      clock_change && (clock_change === "events" ? "The program will identify automatic time updates separately from your messages." : "The format for automatic time updates will change back."),
      "The notes, memory, messages, computer and checkpoints stay with this run. The model receives no announcement of the change.",
      pictures[0] && !pictures[1] && `${name} sees no pictures. The ones shown so far stay in the record.`, pictures[1] && !pictures[0] && `${name} sees pictures.`,
      ...Object.entries(values).map(([key, [before, after]]) => `${optionLabels[key]}: ${shown(key, after)} instead of ${shown(key, before)}.`),
      lost.length > 0 && `What you chose for ${lost.map((key) => optionLabels[key] || named(key)).join(", ")} does not fit ${name}, so its own value counts.`]
      .filter(Boolean).map((text) => el("p", { text })).concat(contextNote(values.context_tokens?.[1], memory) || []);
  }
  function swapReview({ said, error, model }) {
    if (error) return el("div", { class: "small problem", role: "alert", text: error });
    if (!said) return el("div", { class: "small muted", text: "…" });
    return el("div", { id: "run-swap", role: "group", "aria-label": `Change to ${said.name}` }, ...swapWords(said), ...(said.leaves ? [el("h4", { text: "What leaves this PC" }), el("p", { text: said.leaves })] : []),
      el("div", { class: "row" }, el("button", { id: "run-swap-yes", type: "button", class: "primary", text: `Change to ${said.name}`, onclick: () => { picked = null; return change("model", model); } }), el("button", { id: "run-swap-no", type: "button", text: "Cancel", onclick: () => { picked = null; draw(); $(id("model"))?.focus(); } })));
  }
  function swapRow() {
    const { value, choices, before, newer } = set("model"), name = value?.name || now.run?.model?.name || "Not known";
    const about = "You can change the model while the run is stopped. The page says what changes before you agree.";
    if (!may("model")) return line("model", "Model", null, { text: name, about, under: before && el("div", { class: "small muted", text: `Before: ${before}. Stop the run to go back to it.` }) });
    const node = choose("model", [...(value ? [] : [["", name]]), ...choices.map((m) => [m.id, m.name]), ...(newer ? [["again", `${name}, as the list has it now`]] : [])], picked?.choice ?? value?.id, () => look(node.value));
    const back = before && el("div", { id: "run-before", class: "row" }, el("span", { class: "small muted", text: `Before: ${before}.` }), el("button", { id: "run-swap-back", type: "button", class: "small-button", text: `Go back to ${before}`, onclick: () => change("model", { back: true }) }));
    return line("model", "Model", node, { about, under: picked ? swapReview(picked) : back });
  }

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
      if (swaps()) return swapRow();
      const { value, choices } = set("model"), size = context();
      if (!may("model") && set("context")) return line("model", "Model", null, { text: value?.name || now.run?.model?.name || "Not known" });
      if (!may("model")) return line("model", "Model and context size", null, { text: [value?.name || now.run?.model?.name || "Not known", size && thousands(size)].filter(Boolean).join(" · ") });
      const node = choose("model", [...(value ? [] : [["", choices.length ? "Choose a model" : "No model yet", true]]), ...choices.map((m) => [m.id, m.name])], value?.id, () => { const m = choices.find((one) => one.id === node.value); return change("model", { id: m.id, revision: m.revision }); });
      return line("model", "Model", node, { under: offered("models") && el("button", { type: "button", text: "Add a model", onclick: () => showTab("models") }) });
    },
    models: () => may("models") ? line("models", "Models", segments(id("models"), "Models", [["1", "1"], ["2", "2"]], String(set("models").value), (n) => change("models", Number(n))), { plain: true, about: "2: two models run side by side with the same settings and the same prompt, each with a memory, notes and a computer of its own. They can write to each other. Fixed once the run has started.",
        under: small(set("models").why_not, true) || small(share().models) })
      : line("models", "Models", null, { text: num(set("models").value) }),
    first_name: () => nameOf("first_name", "Name of model 1", "1"),
    second_name: () => nameOf("second_name", "Name of model 2", "2"),
    together: () => {
      const { value } = set("together"), { about } = share();
      if (!may("together")) return line("together", "Answer", null, { text: TOGETHER.find(([key]) => key === (value ? "yes" : "no"))[1], about });
      return line("together", "Answer", segments(id("together"), "Answer", TOGETHER, value ? "yes" : "no", (key) => change("together", key === "yes")), { plain: true, about });
    },
    "options.context_tokens": () => {
      const spec = option("context_tokens"), size = context(), key = "options.context_tokens";
      if (!spec) return size ? line(key, "Context size", null, { text: thousands(size), about: sizeAbout("How much the model has in view at once. This model has one size only."), under: sized() }) : null;
      const external = set("options").external, model = set("model").value;
      const node = contextChoice(id("context"), { value: size, least: spec.minimum, most: spec.maximum, standard: spec.default, external }, (n) => setOption("context_tokens", n), (words) => fault(key, words));
      const under = external && model ? serverContext({ model: model.id, revision: model.revision }, size, true) : contextNote(size, set("options").memory, share().held);
      return line(key, "Context size", node, { about: sizeAbout(external ? CONTEXT_ABOUT : `${CONTEXT_ABOUT} This model was made for up to ${num(spec.maximum)}.`), under: sized(under) });
    },
    // Of a run that has begun. Smaller than what is in view now: said here, and it is no reason to refuse it.
    context: () => {
      const { value, least, most, used, goes_on_from: goesOn, memory, external } = set("context");
      const about = sizeAbout(external ? CONTEXT_ABOUT + " Applies on the next start." : `${CONTEXT_ABOUT} It can be from ${num(least)} to ${num(most)} with this model, and counts from the next start.`);
      const begins = value < goesOn && el("div", { class: "small notice", text: `Its context holds ${num(used)} tokens now, more than fits into this size. At the next start the model writes down what it wants to keep, and a new context begins with that and its notes. Its memory keeps everything.` });
      const under = sized(external ? serverContext({ id: now.run.id, revision: now.revision }, value, may("context"), value < goesOn) : contextNote(value, memory, share().held), begins);
      if (!may("context")) return line("context", "Context size", null, { text: external ? num(value) : thousands(value), about, under });
      return line("context", "Context size", contextChoice(id("context"), { value, least, most, external }, (n) => change("context", n), (words) => fault("context", words)), { about, under });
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
      const node = timeField(field("longest_pause", "text", hms(value), { class: "time" }), (typed) =>
        typed < least || typed > most ? fault("longest_pause", `Hours, minutes and seconds, from ${hms(least)} to ${hms(most)}.`) : change("longest_pause", typed));
      return line("longest_pause", "Longest pause", node, { about: `Hours, minutes and seconds. Type only the digits and they move in from the right, so 100 is one minute. It may wait as long as it likes, up to this.${set("longest_pause").why ? ` ${set("longest_pause").why}` : ""}` });
    },
    own_computer: () => {
      const { value, why_not: not } = set("own_computer");
      if (!may("own_computer")) return line("own_computer", "Own computer", null, { text: optionText(value) });
      return line("own_computer", "Own computer", turn("own_computer", value, switchComputer, !!not && !value), { about: "A computer inside this PC, sealed off, with a shell, a desktop and the web. Without one it has its memory, notes and messages.",
        under: not && !value && el("div", { class: "small muted" }, `${not} `, S.info.app && el("button", { id: "run-add-computer", type: "button", class: "small-button", text: "Add its own computer", onclick: () => addOrRepair((words, problem) => sayAt(said, words, problem)) })) });
    },
    second: () => lacksSecond() && el("div", { class: "setting run-row", id: "row-second" }, secondComputer(read)),
    processors: () => set("processors") && (may("processors") ? line("processors", two() ? "Processors, each" : "Processors", number("processors", set("processors"), (n) => change("processors", n)), { about: sizeWords(`${num(set("processors").least)} to ${num(set("processors").most)}. How many of this PC's processor threads its computer may use while the run works.`), under: cpusNote() }) : line("processors", two() ? "Processors, each" : "Processors", null, { text: num(set("processors").value) })),
    memory_mb: () => { const s = set("memory_mb"); return s && (may("memory_mb") ? line("memory_mb", two() ? "Memory (GB), each" : "Memory (GB)", number("memory_mb", { ...s, step: "any", scale: 1024 }, (n) => change("memory_mb", n)), { about: sizeWords(`${wholeGb(s.least)} to ${wholeGb(s.most)}. It is taken from this PC's memory while the run works.`), under: memoryNote() }) : line("memory_mb", two() ? "Memory, each" : "Memory", null, { text: wholeGb(s.value) })); },
    // (one not started yet has its computer only in its settings: there is nothing to switch, only something to choose)
    internet: () => (own() && now.run.started && now.run.own_computer && !now.run.pair ? internetRow() : set("internet") && line("internet", "Internet", turn("internet", set("internet").value, (on) => change("internet", on)), { about: "On: its computer reaches websites and downloads. Off: nothing gets in or out. You can switch it any time, also while the run works." })),
    watch: () => S.observation && watchNodes(),
    commands: () => commandsRow(),
    schedule: () => checkpointsEnabled() && (points ||= checkpointRows()).schedule,
    load: () => (own() ? checkpointsEnabled() && (points ||= checkpointRows()).load : line("load", "Load checkpoint", null, { text: "Open the run to see its checkpoints" })),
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

  const layout = () => fresh() ? [["The run", ["name", "prompt", "model", "models", "first_name", "second_name", "together", "options.context_tokens", "context_hidden", "end_early"]], ["Messages", ["communication", "longest_pause", "commands"]], ["Its computer", ["own_computer", "second", "processors", "memory_mb", "internet"]], ["", ["more"]]]
    : [["Change any time", ["name", "first_name", "second_name", "note", "longest_pause", "internet", ...(own() ? ["watch", "commands", "schedule"] : [])]], ["Only while stopped", [...(swaps() ? ["model"] : []), "context", "together", "processors", "memory_mb", "load"]], ["Fixed since the first start", ["prompt", ...(swaps() ? [] : ["model"]), "models", "own_computer", "communication", "context_hidden", "end_early", "more"]]];
  let shape = "";
  function draw() {
    body.className = fresh() ? "groups" : "groups started";
    const groups = layout().map(([name, names]) => [name, names.filter((row) => (!SETTINGS.has(row) || set(row)) && (row !== "models" || fresh() || two()))]);
    const key = (row) => JSON.stringify([fresh(), own(), row === "second" && lacksSecond(), SHARED.has(row) && two() && set("together"), row === "context" && set(row)?.external && now.revision, row === "more" ? [set("options"), set("tools"), fresh() && set("note")] : row === "options.context_tokens" ? [set("options"), set("model")] : row === "internet" ? [set(row), now.run?.own_computer] : [set(row), row === "model" && [context(), picked, now.run?.model?.name]], row === "prompt" && custom]);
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
    const was = now.run?.id, model = now.run?.model?.name;
    now = answer;
    if (now.run) { page.about = now.run.id; ask = { id: now.run.id }; }
    tag.hidden = !own();
    if (own() && set("context") && S.info.context && (set("context").value !== S.info.context.window || (was === now.run.id && model !== now.run.model?.name))) followSize();
    title.textContent = now.run ? now.run.name : "New run";
    const starting = S.starting?.state === "working";
    actions.replaceChildren(...[
      !now.run && templates.length > 0 && fromTemplate(),
      now.run && !fresh() && el("button", { id: "run-copy", type: "button", text: "Copy", title: "A new run with the same settings", onclick: () => showRun({ like: now.run.id }) }),
      now.run && !fresh() && !own() && el("button", { id: "run-look", type: "button", text: "Open", title: "Shows it without starting it", disabled: starting, onclick: () => go(false) }),
      el("button", { id: "run-start", type: "button", class: "primary", text: now.run ? startWord(now.run) : "Start", title: now.run?.cannot?.start, onclick: () => go(true) }),
      now.run && el("button", { id: "run-trash", type: "button", text: "Move to Trash", title: now.run.cannot?.trash || TRASH_ABOUT, onclick: toTrash })].filter(Boolean));
    foot.replaceChildren(...(fresh() ? [now.stops ? `${stoppedFirst(now.stops)} ` : "", "After the start, prompt and own computer can no longer be changed."]
      : ["Want to change something fixed? Copy makes a new run with the same settings, and there you can change everything."]), " ", takes, " ", ...(now.run ? [templateButton(now.run)] : []));
    draw();
    page.showStart();
    if (was !== now.run?.id && own()) showName();
  }
  // (the head of the page counts by the size of the open run, too, and what can be sent and what it costs go by its model)
  async function followSize() {
    let info;
    try { info = await api("/api/life", 20000); } catch { return; }
    for (const name of ["context", "pictures", "limits"]) if (name in info) S.info[name] = info[name];
    if (S.status) showContext(S.status.context || {});
    if (S.costSaid === "{}") { S.costSaid = ""; followCost(); }          // (it ends by itself for a model on this PC)
  }
  let underWay = startingNow();
  page.showStart = () => {
    const at = now.run && startOf(now.run.id), cannot = now.run && whyNot(now.run), open = [...(now.problems || []), ...(cannot && !now.problems?.length ? [cannot] : [])];
    // (settings of 1.0.0 can have a rule for a tool that runs with direct messages do not have)
    const rule = open.findIndex((words) => /tool restrictions are unavailable|restrictions include unavailable tools/.test(words));
    if (rule >= 0) open[rule] = "It has a permission for a tool that is no longer there.";
    const reset = rule >= 0 && fresh() && el("button", { id: "run-reset-tools", type: "button", class: "small-button", text: "Reset tool permissions", onclick: () => change("tools", {}) });
    problems.replaceChildren(...(at ? [startSteps(at)] : open.length ? [el("div", { class: now.run?.state === "needs attention" || (!fresh() && now.problems?.length) ? "problem" : "muted", text: `${fresh() && now.problems?.length ? "Before it can start: " : ""}${open.join(" ")} ` }, reset)] : []));
    const button = actions.querySelector("#run-start"), trash = actions.querySelector("#run-trash"), under = startingNow();
    if (button) button.disabled = under || !!now.run?.cannot?.start;
    if (trash) trash.disabled = at?.state === "working" || !!now.run.cannot?.trash;
    if (underWay !== under && now.run) read();                          // (what can be done changes as one begins and ends)
    underWay = under;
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
    return startRun({ ...now.run, revision: now.revision }, { start, say: sayHere });
  }
  async function leave() {
    if (wrong.size && !await askFirst("Leave without what could not be saved?", "Leave")) return null;
    if (page.isConnected) rememberEdit(null, "run");
    return showRuns();
  }
  const sayHere = (words, problem = true) => sayAt(said, words, problem);
  async function toTrash() {
    const words = await trashRun({ ...now.run, revision: now.revision }, sayHere);
    if (!words) return;
    rememberEdit(null, "run");
    if (page.isConnected) await showRuns(words);
  }
  page.follow = () => {
    if (running === S.status?.running || !own()) return;
    running = S.status?.running;
    points?.read();
    read();
  };
  show(first);
  // (measuring can take a while, so it comes when it is there)
  if (now.run?.started) api(`/api/runs/size?id=${encodeURIComponent(now.run.id)}`, 120000).then((found) => { takes.textContent = `It takes ${diskSize(found.bytes)} on this PC.`; }, () => {});
  if (own() && now.run.started) page.append(...openRunParts());
  return page;
}
// (these rows show only where the run has the setting)
const SETTINGS = new Set(["name", "note", "prompt", "model", "models", "first_name", "second_name", "together", "context", "context_hidden", "end_early", "communication", "longest_pause", "own_computer", "processors", "memory_mb"]);

function commandsRow() {
  const toggle = el("input", { id: "run-commands", type: "checkbox", role: "switch", onchange: () => { Device.set({ commands: toggle.checked }); writeTo(); } });
  toggle.checked = commandsOn();
  return el("div", { class: "setting run-row", id: "row-commands" }, el("span", { class: "with-info" }, el("label", { for: toggle.id, text: "Commands with /" }),
    infoButton("commands with /", "In the box to write in, a text that begins with / is a command for the program, such as /stop. The model never sees it. Off: / is a letter like any other. It holds for this device, in every run.")), toggle);
}

// The second computer of this PC, for a run with two models: it is set up once. `ready` is called when it is there.
function secondComputer(ready) {
  const box = el("div", { id: "second-computer" }), said = el("div", { role: "status", class: "answer" }), amount = el("div", { class: "small muted" });
  let shape = "", busy = false;
  const button = (text, body, main) => el("button", { type: "button", class: main ? "primary" : "", text, onclick: () => act(body) });
  async function act(body) {
    if (busy) return;
    busy = true;
    try { draw(await post("/api/runs/second", body, 60000)); sayAt(said, ""); } catch (e) { sayAt(said, refusal(e), isFault(e)); }
    busy = false;
  }
  const again = (text, needs) => [needs?.parts.length > 0 && downloadList(needs.parts), button(text, { agreed: (needs?.parts || []).map((one) => one.id) }, true)];
  const what = {
    cannot: ({ text }) => [el("p", { class: "small muted", text })],
    none: ({ needs: { parts, space, free, administrator } }) => [
      el("p", { class: "small", text: "The second model needs a second computer inside this PC. It is set up once and stays for later runs. The first one is not changed." }),
      parts.length > 0 && downloadList(parts),
      el("p", { class: free < space ? "small problem" : "small muted", text: `Needs ${gb(space)}, ${gb(free)} are free on that drive.${administrator ? " Windows asks for an administrator once." : ""}` }),
      free >= space && button(parts.length ? "Download and set up" : "Set up the second computer", { agreed: parts.map((one) => one.id) }, true)],
    working: ({ text, percent }) => [el("p", { class: "small", text: text || "Setting up the second computer" }), el("progress", { max: 100, value: percent, "aria-label": "Setup of the second computer" }), amount, button("Stop", { stop: true })],
    waiting: ({ wait }) => [el("p", { class: "small", text: wait.for === "admin" ? "Windows has to ask for an administrator, on the PC. This is what will be done:" : wait.text }), wait.plan && el("ul", {}, ...wait.plan.map((text) => el("li", { class: "small", text }))),
      wait.key && el("div", { class: "row" }, button("Ask Windows now", { key: wait.key, yes: true }, true), button(wait.optional ? "Skip" : "Stop", wait.optional ? { key: wait.key, yes: false } : { stop: true }))],
    failed: ({ problem, needs }) => [el("div", { class: "small problem" }, problem.text, " ", problem.next, problem.details && el("details", {}, el("summary", { text: "Details" }), el("pre", { class: "block", text: problem.details }))), ...again("Try again", needs)],
    stopped: ({ needs }) => [el("p", { class: "small muted", text: "Stopped. What is there already stays." }), ...again("Go on", needs)],
  };
  function draw(now) {
    if (now.state === "ready") { box.replaceChildren(el("p", { class: "small muted", text: "The second computer is ready." })); ready(); return false; }
    const { load, ...rest } = now, is = JSON.stringify(rest);
    amount.textContent = load ? loadWords(load) : "";
    if (shape !== is) box.replaceChildren(...what[now.state](now).filter(Boolean), said);
    shape = is;
    return true;
  }
  async function look() {
    if (box.isConnected || !shape) try { if (!busy && !draw(await api("/api/runs/second", 20000))) return; } catch { /* asked again */ }
    if (box.isConnected || !shape) setTimeout(look, 2000);
  }
  look();
  return box;
}

// The plain viewer's page of its one run: what can be set while it is looked at.
function onlyRun() {
  const points = checkpointsEnabled() && checkpointRows();
  managementPage(el("section", { id: "run-page", class: "wide-page" }, S.observation && watchNodes(), commandsRow(), points && points.schedule, points && points.load, ...openRunParts()));
}

// Of the open run only: its backups and the messages with a chosen time.
const openRunParts = () => Halves.parts().flatMap(({ Half: { whose, label }, api, backupNodes, checkPlanNodes, plannedPage }) => [
  part(whose && label, async () => { const [backups, plan] = await Promise.all([api("/api/backups", 20000), checkPlanNodes()]); return [backupNodes(backups), ...plan]; }),
  ...(messagesDisabled() ? [] : [part(whose ? `Scheduled messages, ${label}` : "Scheduled messages", plannedPage)]),
]);
