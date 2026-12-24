// Run Management, Models: a model of a company, or on another server, by an address and a key; and what it costs, on the
// Live view. The application answers all of it (app/cloud_models.py). A key goes out once, in the body of a request, and
// no answer has one in it. A provider hears of nothing before the button that says so is pressed.
"use strict";

const usd = (n) => (n == null ? "not known" : n === 0 ? "$0" : n < 0.01 ? `$${n.toFixed(4)}` : `$${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`);
const usdEach = (n) => `$${n.toLocaleString(undefined, { minimumFractionDigits: Number.isInteger(n) ? 0 : 2, maximumFractionDigits: 4 })}`;
// One line of these pages: its name, its explanation behind the "i", its control and what stands under it.
const cloudRow = (name, control, { about, id = control?.id, under } = {}) => el("div", { class: "setting run-row" },
  el("span", { class: "with-info" }, id ? el("label", { for: id, text: name }) : name, about && infoButton(name.toLowerCase(), about)), control, ...[under].flat().filter(Boolean));
const lineBelow = (text, kind = "muted") => text && el("div", { class: `small ${kind}`, text });
// A number is taken when its field is left or Enter is pressed in it. No field but the key and the address stands in a
// form, so that Enter in one never sends a test, which can cost money.
function numberField(id, value, least, save, step = 1) {
  const node = el("input", { id, class: "cloud-number", type: "number", min: least, step, value, onchange: () => save(node.value === "" ? null : Number(node.value)) });
  return node;
}
function switchField(id, on, save) {
  const node = el("input", { type: "checkbox", role: "switch", id, onchange: () => save(node.checked) });
  node.checked = on;
  return node;
}
const linkOut = (text, href) => el("a", { href, target: "_blank", rel: "noopener noreferrer", text });
const pricesInWords = (p) => (!p ? "price not known" : p.input || p.output ? `${usdEach(p.input)} in, ${usdEach(p.output)} out` : "costs nothing");
const LIMIT_ABOUT = "It counts for all runs with this key together, on this PC, from midnight to midnight. When the next reply could go past it, the run pauses and you are told. Nothing of the run is lost.";
const PLAN_LIMIT_ABOUT = "Leave it empty for no limit here. The limits of your plan at ChatGPT count in any case. A number counts for all runs with this plan together, on this PC, from midnight to midnight. When it is reached, the run pauses and you are told. Nothing of the run is lost.";
const CLAUDE_LIMIT_ABOUT = PLAN_LIMIT_ABOUT.replace("your plan at ChatGPT", "your Claude plan");
const PRICES_ABOUT = "The prices come from the provider's list or from the list of this program, which can be out of date. What you type here is used instead. Only the provider's own bill is exact.";

// ---- the daily limit and the prices, on the page of a new one and of one that is there

function limitRows(id, { limits, prices, plan, program }, change) {
  const tokens = !prices, value = tokens ? limits.tokens : limits.dollars;
const key = tokens ? "tokens" : "dollars";
  const most = numberField(`${id}-limit`, value, tokens ? 1 : 0.01, (n) => { if (n != null || plan) change({ limits: { ...limits, [key]: n } }); }, tokens ? 1 : "any");
  if (plan) most.placeholder = "No limit";
  const goOn = switchField(`${id}-midnight`, limits.after_midnight, (on) => change({ limits: { ...limits, after_midnight: on } }));
  return [cloudRow(tokens ? "Daily limit in tokens" : "Daily limit in dollars", most, { about: program ? CLAUDE_LIMIT_ABOUT : plan ? PLAN_LIMIT_ABOUT : LIMIT_ABOUT }),
    cloudRow("Go on after midnight", goOn, { about: "On: a run that paused at the limit goes on by itself when the new day begins. Off: it waits until you raise the limit or let it go on." })];
}

function priceRows(id, prices, typed, change) {
  const names = [["input", "Input"], ["cached", "Input read again"], ["write", "Input kept to be read again"], ["output", "Output"]], fields = {};
  const read = (key) => (fields[key].value === "" || fields[key].value == null ? null : Number(fields[key].value));
  const save = () => { const given = Object.fromEntries(names.map(([key]) => [key, read(key)])); if (given.input != null && given.output != null) change({ prices: given }); };
  for (const [key] of names) fields[key] = numberField(`${id}-price-${key}`, prices?.[key], 0, save, "any");
  const free = switchField(`${id}-free`, !!prices && !names.some(([key]) => prices[key]), (on) => change({ prices: on ? {} : null }));
  return [!free.checked && lineBelow("In dollars, for a million tokens."), ...(free.checked ? [] : names.map(([key, name]) => cloudRow(name, fields[key], key === "input" ? { about: PRICES_ABOUT } : {}))),
    prices?.long && lineBelow(`For a request of more than ${num(prices.long.over)} tokens: ${pricesInWords(prices.long)}.`),
    cloudRow("Costs nothing", free, { about: "For a server of your own." }),
    typed && !free.checked && el("button", { type: "button", id: `${id}-price-list`, text: "Use the listed prices", onclick: () => change({ prices: null }) })].filter(Boolean);
}

// ---- one: whose model, and the key

async function showCloudAdd() {
  const said = el("div", { id: "models-said", role: "status", class: "answer" }), body = el("div", {}, el("p", { class: "muted", text: "…" }));
  const page = el("form", { id: "cloud-add", class: "wide-page", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); return list(); } }, backButton("Models", () => showModels()), el("h3", { text: "Add a cloud model" }),
    el("p", { class: "muted", text: "The model works on the computers of its provider. What your runs use is paid to the provider, or taken from your plan there." }), body, said);
  let all = [], kept = [], sends = null, plan = null;
  const at = () => all.find((one) => one.id === who.value);
  const who = el("select", { id: "cloud-provider", onchange: () => show() });
  const url = el("input", { id: "cloud-url", type: "text", autocomplete: "off", spellcheck: "false", placeholder: "https://api.example.com/v1", oninput: () => { offerKeys(); tell(); } });
  const key = el("input", { id: "cloud-key", type: "password", autocomplete: "new-password", spellcheck: "false" });
  // A key that is kept here is only used when it is chosen, and only at its own address.
  const from = el("select", { id: "cloud-key-from", onchange: () => pick() });
  let keyRow = null, fromRow = null;
  const plain = (text) => text.trim().replace(/\/+$/, "").toLowerCase();
  function offerKeys() {
    const one = at(), was = from.value, there = kept.filter((k) => k.provider === one.id && (one.host || plain(k.url) === plain(url.value)));
    from.replaceChildren(el("option", { value: "", text: "Type a key" }), ...there.map((k) => el("option", { value: k.id, text: `The key of ${k.name}` })));
    from.value = there.some((k) => k.id === was) ? was : "";
    fromRow.hidden = !there.length;
    pick();
  }
  function pick() { keyRow.hidden = !!from.value; if (from.value) key.value = ""; }
  const host = () => at().host || /^https?:\/\/([^/]+)/i.exec(url.value.trim())?.[1] || "this address";
  const tell = () => { sends.textContent = at().host || url.value.trim() ? at().plan ? `This asks ${host()} for the models of your plan and sends nothing else.` : `This sends only your key to ${host()} and asks for its list of models.` : ""; };
  function show() {
    const one = at();
    sends = lineBelow(" ");
    plan = null;
    if (one.plan) {
      plan = planChoice(said, el("div", { class: "row" }, el("button", { id: "cloud-list", type: "submit", class: "primary", disabled: true, text: "Show models" }), sends));
      body.replaceChildren(cloudRow("Provider", who, { under: lineBelow(one.note) }), plan.node);
      return tell();
    }
    if (one.program) {
      sends.textContent = "This asks your Claude Code for its models. No model is asked anything.";
      const next = el("div", { class: "row", hidden: true }, el("button", { id: "cloud-list", type: "submit", class: "primary", disabled: true, text: "Show models" }), sends);
      plan = claudePart({ said, box: true, changed: (ready, waited) => { next.hidden = !ready; next.querySelector("button").disabled = !ready; if (ready && waited) list(); } });
      return body.replaceChildren(cloudRow("Provider", who, { under: lineBelow(one.note) }), plan.node, next);
    }
    fromRow = cloudRow("Key to use", from, { about: "A key you added before is on this PC. Choose it here, or type another one." });
    keyRow = cloudRow("Key", key, { about: "The provider gives it to you on its own website, where you also buy credit. Windows keeps it for your account on this PC. It is never shown again, stands in no backup, and the model cannot see it. Another program of your Windows account could read it.",
      under: el("div", { class: "small muted" }, !one.host ? "Leave it empty if the server asks for none. " : "", one.keys && linkOut(`Get a key from ${one.title}`, one.keys)) });
    body.replaceChildren(...[cloudRow("Provider", who, { under: lineBelow(one.note) }),
      !one.host && cloudRow("Address", url, { about: "The address of a service that speaks the OpenAI chat form, with https. A server in your own network can also be given as a number, such as http://192.168.1.20:8080/v1." }),
      fromRow, keyRow,
      el("div", { class: "row" }, el("button", { id: "cloud-list", type: "submit", class: "primary", text: "Show models" }), sends)].filter(Boolean));
    offerKeys();
    tell();
  }
  async function list() {
    const button = body.querySelector("#cloud-list"), one = at();
    if (one.program && button?.disabled) return plan.look();                // ("Look again", and Enter in the box for its place)
    if (!button || button.disabled) return;
    button.disabled = true;
    sayAt(said, `Asking ${one.program ? "Claude Code" : host()}…`);
    try {
      const found = await post("/api/cloud/list", one.plan ? { provider: one.id, account: plan.account() } : one.program ? { provider: one.id } : { provider: one.id, key: key.value.trim(), ...(from.value && { saved: from.value }), ...(one.host ? {} : { url: url.value.trim() }) }, 60000);
      key.value = "";
      if (page.isConnected) showCloudList(found);
    } catch (e) { sayAt(said, refusal(e), true); button.disabled = false; }
  }
  managementPage(page);
  try {
    const there = await api("/api/cloud/providers", 20000);
    all = there.providers;
    kept = there.saved_keys || [];
    who.replaceChildren(...all.map((one) => el("option", { value: one.id, text: one.title })));
    who.value = all[0].id;
    show();
  } catch (e) { body.replaceChildren(); sayAt(said, e.message, true); }
}

// ---- two: which of its models

const CLOUD_MOST = 40;
function showCloudList(found) {
  const list = el("ul", { id: "cloud-list-models", class: "cards" }), more = el("p", { class: "muted", id: "cloud-more" }), again = () => showCloudList(found);
  const search = el("input", { id: "cloud-search", type: "search", autocomplete: "off", spellcheck: "false", placeholder: found.models.length ? "Search or type a name" : "Name of the model", "aria-label": "Name of the model", oninput: () => show() });
  const choose = (id, name) => showCloudNew(found.ask, id, name, again);
  const facts = (one) => [one.context && `context ${thousands(one.context)}`, one.pictures && "sees pictures", one.tools === false && "no tools", one.prices && `${pricesInWords(one.prices)} for a million tokens`].filter(Boolean).join(" · ");
  function show() {
    const typed = search.value.trim(), words = typed.toLowerCase().split(/\s+/), fits = found.models.filter((one) => words.every((word) => `${one.name} ${one.id}`.toLowerCase().includes(word)));
    list.replaceChildren(...fits.slice(0, CLOUD_MOST).map((one) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: one.name }), el("span", { class: "card-actions" }, el("button", { type: "button", text: "Choose…", "aria-label": `Choose ${one.name}`, onclick: () => choose(one.id, one.name) }))),
      one.id !== one.name && el("div", { class: "small muted", text: one.id }), el("div", { class: "muted", text: facts(one) }))),
    ...(typed && !found.models.some((one) => one.id === typed) && !fits.length ? [el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: typed }), el("span", { class: "card-actions" }, el("button", { type: "button", text: "Choose…", "aria-label": `Choose ${typed}`, onclick: () => choose(typed, typed) }))),
      found.models.length > 0 && el("div", { class: "muted", text: "Not in the list. You can try it all the same." }))] : []));
    more.textContent = fits.length > CLOUD_MOST ? `${num(fits.length - CLOUD_MOST)} more. Type a part of the name to find them.` : "";
  }
  const page = el("section", { id: "cloud-models-page", class: "wide-page" }, backButton("Provider and key", () => showCloudAdd()), el("h3", { text: "Choose a model" }),
    el("p", { class: "muted", text: found.models.length ? `From the list of ${found.host}${found.models.some((one) => one.prices) ? ", prices in dollars" : ""}.` : found.said }), el("div", { class: "row" }, search), list, more);
  managementPage(page);
  show();
}

// ---- three: its size, its limit, what leaves the PC, the test

function contextSizes(id, { value, least, choices }, change) {
  const node = el("select", { id, onchange: () => { if (node.value !== "other") return change(Number(node.value)); const typed = numberField(id, value, least, (n) => { if (n != null) change(n); }); node.replaceWith(typed); typed.focus(); } },
    ...choices.map((n) => el("option", { value: n, text: thousands(n) })), el("option", { value: "other", text: "Other size…" }));
  node.value = String(value);
  return node;
}
const LONGEST_ABOUT = "Thinking counts as part of the reply. The daily limit has to have room for the longest possible reply before each request, so a very long one can pause a run earlier.";
const fullWords = ({ dollars, again }) => (dollars == null ? "" : `Sending a full context costs ${usd(dollars)}, or ${usd(again)} where the provider still has it from the reply before.`);

async function showCloudNew(ask, model, title, back) {
  const said = el("div", { id: "models-said", role: "status", class: "answer" }), body = el("div", {}, el("p", { class: "muted", text: "…" }));
  const page = el("section", { id: "cloud-new", class: "wide-page" }, backButton("Choose a model", back), el("h3", { text: title }), body, said);
  let asked = { ask, model }, tested = null, looks = 0, busy = false, name = null, open = false;
  managementPage(page);
  // (what the test looked at has changed: it says nothing of the model as it would be added now)
  async function look(more = {}) {
    const mine = ++looks;
    asked = { ...asked, ...more };
    if ("context" in more || "pictures" in more || "longest_reply" in more) tested = null;
    try { const { review } = await post("/api/cloud/look", asked, 60000); if (mine === looks) { sayAt(said, ""); show(review); } }
    catch (e) { if (mine === looks) { sayAt(said, refusal(e), true); if (!body.querySelector(".setting")) body.replaceChildren(); } }
  }
  function show(review) {
    const at = document.activeElement?.id, id = "cloud-new";
    name ??= review.name;
    const called = el("input", { id: "cloud-new-name", type: "text", maxlength: 100, value: name, oninput: () => { name = called.value; } });
    const pictures = switchField(`${id}-pictures`, review.pictures.on, (on) => look({ pictures: on }));
    const longest = numberField(`${id}-longest`, review.longest_reply, 1, (n) => { if (n != null) look({ longest_reply: n }); });
    const cost = review.test.dollars == null ? `at most ${thousands(review.test.tokens)} tokens` : review.test.dollars ? `at most ${usd(review.test.dollars)}` : "costs nothing";
    const more = el("details", { id: "cloud-more-settings", ontoggle: () => { open = more.open; } }, el("summary", { text: review.plan ? "Longest reply" : "Prices and longest reply" }), ...(review.plan ? [] : priceRows(id, review.prices, review.typed, look)),
      cloudRow("Longest reply in tokens", longest, { about: LONGEST_ABOUT }));
    more.open = open || (!review.prices && !review.plan);
    more.hidden = !!review.plan && !review.program;                         // (nothing is paid by the reply, and OpenAI takes no longest one)
    body.replaceChildren(cloudRow("Name", called), ...(review.program ? [cloudRow("Claude Code", el("span", { id: "cloud-program-said", class: "value", text: review.program }))] : []),
      cloudRow("Context size", contextSizes(`${id}-context`, review.context, (context) => look({ context })), { about: `How much the model has in view at once. ${review.context.most ? `This model holds up to ${num(review.context.most)} tokens.` : "The provider's list does not say how much this model holds."} All of it is sent with every reply, so a smaller one costs less.`, under: lineBelow(fullWords(review.context)) }),
      cloudRow("Pictures", pictures, { about: "On: it is shown the screen of its computer and the pictures you send. Switch it off for a model that sees none.", under: review.pictures.known == null && lineBelow("The provider's list does not say whether it sees pictures. The test finds out if this is on.") }),
      ...limitRows(id, review, look), more, ...review.warnings.map((text) => el("p", { class: "notice cloud-warning", text })),
      el("section", { class: "part" }, el("h3", { text: "What leaves this PC" }), el("p", { id: "cloud-leaves", text: review.leaves }), review.thinking && el("p", { class: "muted", text: review.thinking })),
      el("section", { class: "part" }, el("h3", {}, "Test", infoButton("the test", `It sends one or two short made-up questions to ${review.provider}, one of them with a small red picture if pictures are on. Nothing of yours is in them.`)),
        tested && el("ul", { id: "cloud-test-rows", class: "event-list" }, ...tested.rows.map((row) => el("li", { class: row.good ? "" : "problem" }, el("strong", { text: row.what }), ` ${row.text}`))), tested && el("p", { class: tested.good ? "muted" : "problem", text: tested.said }),
        el("div", { class: "row" }, el("button", { id: "cloud-test", type: "button", class: tested ? "" : "primary", text: tested ? `Test again (${cost})` : `Test (${cost})`, onclick: () => test() }),
          el("button", { id: "cloud-new-add", type: "button", class: tested ? "primary" : "", text: tested ? "Add" : "Add without a test", onclick: () => add() }))));
    const to = at && $(at);
    if (to && body.contains(to)) to.focus({ preventScroll: true });
  }
  async function press(words, work) {
    if (busy) return;
    busy = true;
    const buttons = [...body.querySelectorAll("button")].filter((b) => ["cloud-test", "cloud-new-add"].includes(b.id));
    for (const b of buttons) b.disabled = true;
    sayAt(said, words);
    try { await work(); }
    catch (e) { sayAt(said, refusal(e), true); }
    finally { busy = false; for (const b of buttons) b.disabled = false; }
  }
  const test = () => press("Testing. This can take a minute or two…", async () => {
    const mine = ++looks, now = await post("/api/cloud/test", asked, 600000);
    if (mine !== looks) return;
    if (!now.review) return sayAt(said, now.said, true);
    tested = now;
    asked.pictures = now.review.pictures.on;
    sayAt(said, "");
    show(now.review);
  });
  const add = () => press("Adding…", async () => {
    const { added } = await post("/api/cloud/add", { ...asked, name: (name || "").trim() }, 60000);
    if (!page.isConnected) return;
    await showModels();
    const there = $("panel").querySelector("#models-said");
    if (there) sayAt(there, `${added} is added. You can choose it for a new run.`);
  });
  await look();
}

// ---- one that is there: in the list, and its own page

const cloudCard = (row, act) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: row.name }), el("span", { class: "tag", text: "Cloud" }), el("span", { class: "card-actions" },
  el("button", { type: "button", text: "Settings", "aria-label": `Settings of ${row.name}`, onclick: () => showCloudModel(row.id) }),
  el("button", { type: "button", text: "Delete", "aria-label": `Delete ${row.name}`, onclick: async () => {
    const runs = row.runs.length ? `These runs were made with it and cannot go on: ${row.runs.join(", ")}.` : "A run made with it cannot go on.";
    const about = row.cloud.program ? "You stay signed in in Claude Code." : row.cloud.plan ? "You stay signed in with ChatGPT." : "Its key is deleted from this PC when no other model in the list has the same one. It still works at the provider until you delete it there.";
    if (await askFirst(`Delete ${row.name} from the list? ${runs} ${about}`, "Delete")) act("/api/cloud/remove", { id: row.id, revision: row.revision }, `${row.name} is deleted.`);
  } }))),
el("div", { class: "muted", text: [row.engine, `context ${thousands(row.context_tokens)}`, row.vision && "sees pictures"].filter(Boolean).join(" · ") }), row.problem && el("div", { class: "problem", text: row.problem }));

const costWords = (now) => (now.plan ? `${thousands(now.tokens_unpriced)}${now.limits.tokens ? ` of ${thousands(now.limits.tokens)}` : ""} tokens` : now.dollars == null ? `${thousands(now.tokens_unpriced)} ${now.limits.tokens ? `of ${thousands(now.limits.tokens)} tokens` : "tokens, no limit yet"}` : `${usd(now.dollars)} of ${usd(now.limits.dollars)}`);
const reused = (now) => (now.cached_share == null ? "" : `${Math.round(now.cached_share * 100)}% reused`);

async function showCloudModel(id) {
  const said = el("div", { id: "models-said", role: "status", class: "answer" }), body = el("div", {}, el("p", { class: "muted", text: "…" })), title = el("h3", { text: "Cloud model" });
  const page = el("section", { id: "cloud-model", class: "wide-page" }, backButton("Models", () => showModels()), title, said, body);
  const key = el("input", { id: "cloud-model-key", type: "password", autocomplete: "new-password", spellcheck: "false" });
  let open = false, plan = null;
  managementPage(page);
  const change = async (more, words = "Saved.") => {
    try { show(await post("/api/cloud/change", { id, ...more }, 30000)); sayAt(said, words); return true; }
    catch (e) { sayAt(said, refusal(e), true); return false; }
  };
  const newKey = async () => { if (key.value.trim() && await change({ key: key.value.trim() }, "The new key is saved.")) key.value = ""; };
  function show(now) {
    const at = document.activeElement?.id, more = el("details", { id: "cloud-model-prices", ontoggle: () => { open = more.open; } }, el("summary", { text: now.plan ? "Longest reply" : "Prices and longest reply" }), ...(now.plan ? [] : priceRows("cloud-model", now.prices, JSON.stringify(now.prices) !== JSON.stringify(now.listed), change)),
      cloudRow("Longest reply in tokens", numberField("cloud-model-longest", now.longest_reply, 1, (n) => { if (n != null) change({ longest_reply: n }); }), { about: LONGEST_ABOUT }));
    const program = now.plan && "program" in now.plan;
    more.open = open || (!now.prices && !now.plan);
    more.hidden = !!now.plan && !program;
    if (now.plan) Object.assign(now.today, { plan: true, program });
    if (program) plan ||= claudePart({ said }).node;
    else if (now.plan) plan ||= planPart({ said, only: now.plan.account || "none" });
    title.textContent = now.name;
    body.replaceChildren(cloudRow("Provider", el("span", { class: "value", text: now.provider })), cloudRow("Model", el("span", { class: "value", text: now.model })),
      cloudRow("Context size", el("span", { class: "value", text: thousands(now.context) }), { about: "Add the model once more to have it with another size." }),
      cloudRow("Used today", el("span", { class: "value", text: [costWords(now.today), reused(now.today)].filter(Boolean).join(" · ") }), { about: aboutCost(now.today) }),
      ...limitRows("cloud-model", { ...now, program }, change), now.plan ? plan : cloudRow("New key", el("form", { class: "row", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); return newKey(); } }, key, el("button", { type: "submit", text: "Save key" })), { id: key.id, about: "It takes the place of the old one, for all models that had the same key. A run that works takes it with its next request.", under: lineBelow(now.key ? "" : "The key is not on this PC any more. Type it again.", "problem") }),
      more, el("section", { class: "part" }, el("h3", { text: "What leaves this PC" }), el("p", { text: now.leaves }), now.thinking && el("p", { class: "muted", text: now.thinking })));
    const to = at && $(at);
    if (to && body.contains(to)) to.focus({ preventScroll: true });
  }
  try { show(await post("/api/cloud/show", { id }, 30000)); }
  catch (e) { body.replaceChildren(); sayAt(said, refusal(e), true); }
}

// ---- the line at the head of the Live view: only for a run with a cloud model

const COST_EVERY = 15000;
function aboutCost(now) {
  if (now.program) return "What the runs with your Claude plan used since midnight, in tokens, counted on this PC. What you do with Claude elsewhere is not in it. What your plan has left only Claude's own page of usage knows.";
  if (now.plan) return "What the runs with your ChatGPT plan used since midnight, in tokens, counted on this PC. What your plan has left only ChatGPT knows.";
  return ["What the runs with this key used since midnight, counted on this PC. Only the provider's own bill is exact.", now.run != null && `This run used ${usd(now.run)} since it was made.`,
    now.cached_share != null && `${Math.round(now.cached_share * 100)}% of what this model was sent today the provider still had from the reply before. It reads that again at a lower price.`,
    now.estimated > 0 && `${counted(now.estimated, "request")} without a known cost ${now.estimated === 1 ? "is" : "are"} counted at the highest possible one.`].filter(Boolean).join(" ");
}
// Why the run asks its model nothing now, and what ends that: another try, or what its own page has.
const WAIT_ENDS = { signin: "Sign in…", key: "New key…", access: "New key…", limit: "Change limit…", price: "Type its price…", "claude code": "Open Claude Code…" };
const openCloudModel = (id) => { openDrawer("models"); return showCloudModel(id); };
function waitRow({ waits, id, plan, program }) {
  const again = el("button", { type: "button", id: "cloud-again", class: "small-button", text: "Try again", onclick: async () => {
    again.disabled = true;
    try { await post("/api/cloud/again", {}); again.textContent = "Trying again…"; }
    catch (e) { again.disabled = false; said.textContent = refusal(e); }
  } });
  const said = el("span", { text: waits.words });
  return el("div", { id: "cloud-wait", role: "status" }, said, el("span", { class: "row" }, plan && !program && ["plan", "access", "wait"].includes(waits.why) && usageLink({ class: "button small-button" }), again, WAIT_ENDS[waits.why] && id && !(plan && waits.why === "access") && el("button", { type: "button", class: "small-button", text: WAIT_ENDS[waits.why], onclick: () => openCloudModel(id) })));
}
function showCost(now) {
  const line = $("cloud-line");
  if (now.of && !sameRun(Page.run, now.of)) return;                         // (another run is open there by now)
  line.hidden = !now.limits && !now.problem;
  if (line.hidden) return;
  if (now.problem) return line.replaceChildren(el("span", { class: "problem", text: now.problem }));
  const nearly = (now.plan ? now.tokens_unpriced / (now.limits.tokens || Infinity) : now.dollars == null ? now.tokens_unpriced / now.limits.tokens : now.dollars / now.limits.dollars) >= 0.9;
  line.replaceChildren(...(now.waits ? [waitRow(now)] : []), ...(now.plan ? [el("span", { id: "cloud-plan", text: now.program ? "Using Claude Code" : "Using ChatGPT plan" }), !now.program && usageLink()].filter(Boolean) : []), el("span", { class: nearly ? "problem" : "", text: `Today ${costWords(now)}` }), ...[now.run != null && el("span", { class: "cloud-run", text: `This run ${usd(now.run)}` }), !now.reused_low && reused(now) && el("span", { text: reused(now) })].filter(Boolean),
    ...(now.reused_low ? [el("span", { class: "problem", text: `Only ${reused(now)}, so replies cost more` })] : []), infoButton("the cost", aboutCost(now)),
    ...(now.id ? [el("button", { type: "button", class: "small-button", text: "Change limit", onclick: () => openCloudModel(now.id) })] : []));
}
async function followCost() {
  let now = null;
  try { if (!document.hidden) now = await api("/api/cloud/now", 10000); } catch { /* the line keeps what it said */ }
  if (now) {
    // (the text is only set anew when it changed: its button keeps the focus)
    const said = JSON.stringify(now);
    if (S.costSaid !== said) { S.costSaid = said; showCost(now); }
    if (!now.limits && !now.problem) return;                               // (another run is another page)
  }
  setTimeout(followCost, COST_EVERY);
}
