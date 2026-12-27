// Run Management, Models: those a run can have, and adding one: one of the program's own, or a file of the user's.
// The application answers all of it (app/models.py), so a download goes on when the run or the page changes.
"use strict";

const readModels = () => api("/api/models/list", 20000);
const gb = (bytes) => diskSize(bytes || 0);
// A recommendation, never a reason to hold something back.
const fitWords = (fits) => fits && el("div", { class: `with-info ${fits.level === "fits" ? "muted" : "notice"}` }, fits.text,
  fits.numbers?.length > 0 && infoButton("what it needs", fits.numbers.map((n) => `${n.what}: ${n.gb == null ? "not known" : `${num(n.gb)} GB`}`).join("\n")));

// What a download brings, and whether there is room for it.
const downloadList = (items) => el("ul", { class: "cards" }, ...items.filter((item) => item.bytes_left > 0).map((item) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: item.title }), el("span", { class: "muted", text: gb(item.bytes_left) })),
        el("div", { class: "small muted any-wrap" }, [item.maker, /^[0-9a-f]{40}$/.test(item.version) ? item.version.slice(0, 8) : item.version].filter(Boolean).join(" · "), item.licence && " · Licence: ", item.licence && el("a", { href: item.licence.url, target: "_blank", rel: "noopener noreferrer", text: item.licence.name }), item.from && ` · from ${item.from}`))));
const spaceWords = (space) => space && el("p", { class: space.enough ? "muted" : "problem", text: `Needs ${gb(space.need)} on ${space.drive}, ${gb(space.free)} are free there.` });

// One that is being added: what it does now, how far it is, and what it waits for.
function jobCard(row, act) {
  const { load, wait, problem } = row, busy = row.state === "working", button = (text, path, body = {}) => el("button", { type: "button", text, "aria-label": `${text}: ${row.name}`, onclick: () => act(path, { job: row.id, ...body }) });
  const left = load?.seconds_left != null && load.speed ? `, about ${span(load.seconds_left)} left` : "";
  return el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: row.name }), el("span", { class: "card-actions" },
    busy && load && button("Pause", "pause"), row.state === "paused" && button("Resume", "go-on"), row.state === "failed" && button("Try again", "go-on"),
    wait?.button && button(wait.button, "go-on", wait.for === "admin" ? { yes: wait.key } : {}),
    el("button", { type: "button", text: "Cancel", "aria-label": `Cancel: ${row.name}`, onclick: async () => { if (await askFirst(`Stop adding ${row.name}? What was downloaded of it is deleted. Its engine stays.`, "Stop adding")) act("cancel", { job: row.id }); } }))),
  el("div", { class: "muted", text: wait?.text || row.text }),
  load && el("progress", { max: load.total || 1, value: load.done, "aria-label": `Download of ${row.name}` }),
  load && el("div", { class: "small muted", text: `${gb(load.done)} of ${gb(load.total)}${load.speed && busy ? `, ${gb(load.speed)} a second${left}` : ""}${load.slow ? ". The maker's server is slow at the moment." : ""}` }),
  problem && el("div", { class: "problem" }, problem.text, " ", problem.next, problem.details && el("details", { "data-job": row.id }, el("summary", { text: "Details", "aria-label": `Details: ${row.name}` }), el("pre", { class: "block", text: problem.details }))));
}

async function showModels(notice = "") {
  const said = el("div", { id: "models-said", role: "status", class: "answer", text: notice }), jobs = el("ul", { id: "model-jobs", class: "cards" }), list = el("ul", { id: "model-list", class: "cards" });
  const offers = el("section", { class: "part", hidden: true }), page = el("section", { id: "models-page", class: "wide-page" },
    el("div", { class: "page-head" }, el("p", { class: "muted", text: "The models a new run can use." }), el("span", { class: "card-actions" }, el("button", { id: "model-own", type: "button", text: "Add your own model", onclick: () => showModelFiles() }), el("button", { id: "model-server", type: "button", text: "Add by address", onclick: () => showServerAdd() }), el("button", { id: "model-cloud", type: "button", text: "Add a cloud model", onclick: () => showCloudAdd() }))), said, jobs, list, offers);
  let again = 0;
  const drawn = new Map();
  // Drawn anew only when it says something else: this page is asked every second, and what is opened, marked or scrolled in it has to stay.
  const redraw = (box, rows, make) => {
    const now = JSON.stringify(rows);
    if (drawn.get(box) === now) return;
    drawn.set(box, now);
    const opened = [...box.querySelectorAll("details[open]")].map((one) => one.dataset.job);
    box.replaceChildren(...make());
    for (const one of box.querySelectorAll("details")) if (opened.includes(one.dataset.job)) one.open = true;
  };
  const act = async (path, body, words = "") => {
    try { const now = await post(path.startsWith("/") ? path : `/api/models/${path}`, body, 60000); show(now); sayAt(said, [words, ...(now.stays || [])].filter(Boolean).join(" ")); }
    catch (e) { sayAt(said, refusal(e), true); read(); }
  };
  async function remove(row) {
    const words = [`Delete ${row.name}${row.bytes ? `, ${gb(row.bytes)}` : ""}?`, row.runs.length ? `Made with it: ${row.runs.join(", ")}. Runs that were started keep working, those not started yet have to choose another.` : "",
      row.own.length ? `Your own files stay where they are: ${row.own.join(", ")}.` : ""].filter(Boolean).join(" ");
    if (await askFirst(words, "Delete")) act("remove", { id: row.id, revision: row.revision }, `${row.name} is deleted.`);
  }
  // (the user's own files are not deleted here: the list follows them, and one of theirs that is gone leaves it)
  const model = (row) => row.cloud ? cloudCard(row, act) : el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: row.name }),
    row.own.length > 0 && !row.own_away ? null : el("span", { class: "card-actions" }, el("button", { type: "button", text: "Delete", "aria-label": `Delete ${row.name}`, onclick: () => remove(row) }))),
  el("div", { class: "muted", text: [row.engine, row.context_tokens && `context ${thousands(row.context_tokens)}`, row.vision && "sees pictures", (row.bytes || row.own_bytes) && gb((row.bytes || 0) + (row.own_bytes || 0)), row.speed && `${num(Math.round(row.speed))} tok/s`].filter(Boolean).join(" · ") }),
  row.problem && el("div", { class: "problem", text: row.problem }), ...(row.limits || []).map((one) => el("div", { class: "notice", text: one.text })));
  const offer = (row) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: row.title }), row.recommended && el("span", { class: "tag", text: "Recommended" }),
    !row.cannot && el("span", { class: "card-actions" }, el("button", { type: "button", text: "Add…", "aria-label": `Add ${row.title}`, onclick: () => showReview({ offer: row.id }) }))),
  el("div", { class: "muted", text: [row.remark && row.remark[0].toUpperCase() + row.remark.slice(1), row.bytes_left ? `${gb(row.bytes_left)} to download` : "Already on this PC"].filter(Boolean).join(" · ") }), row.cannot ? el("div", { class: "notice", text: row.cannot }) : fitWords(row.fits));
  function show(now) {
    const at = document.activeElement?.getAttribute?.("aria-label"), focused = page.contains(document.activeElement);
    if (notice && !now.adding.length && said.textContent === notice) sayAt(said, "");        // (it is in the list now)
    redraw(jobs, now.adding, () => now.adding.map((row) => jobCard(row, act)));
    redraw(list, [now.models, now.adding.length > 0], () => (now.models.length ? now.models.map(model) : now.adding.length ? [] : [el("li", { class: "muted", text: "No models yet. Add one to make a run." })]));
    const open = now.offers.filter((row) => !row.listed && !now.adding.some((one) => one.name === row.title));
    offers.hidden = !open.length;
    redraw(offers, open, () => [el("h3", { text: "Models you can add" }), el("ul", { class: "cards" }, ...open.map(offer))]);
    if (focused && at && !page.contains(document.activeElement)) [...page.querySelectorAll("button, summary")].find((b) => b.getAttribute("aria-label") === at)?.focus({ preventScroll: true });
    clearTimeout(again);
    if (now.adding.length) again = setTimeout(() => { if (page.isConnected) read(); }, 1000);
  }
  async function read() {
    try { show(await readModels()); }
    catch (e) { sayAt(said, e.message, true); again = setTimeout(() => { if (page.isConnected) read(); }, 5000); }
  }
  managementPage(page);
  await read();
}

// ---- the model that a server holds now, on this PC (such as the Strata app), on another PC or online: tested once, then in the list

async function showServerAdd() {
  const said = el("div", { id: "models-said", role: "status", class: "answer" });
  const url = el("input", { id: "server-url", type: "text", autocomplete: "off", spellcheck: "false" }), key = el("input", { id: "server-key", type: "password", autocomplete: "new-password", spellcheck: "false" });
  const model = el("select", { id: "server-model" }), models = cloudRow("Model", model, { under: lineBelow("The server names more than one.") });
  const context = el("input", { id: "server-context", type: "number", class: "cloud-number", min: 32768, step: 1, placeholder: "Automatic" });
  const go = el("button", { id: "server-add", type: "submit", class: "primary", text: "Test and add" });
  const form = el("form", { id: "server-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); add(); } },
    cloudRow("Address", url, { about: "Where the server answers: http://127.0.0.1:8080/v1 for one on this PC, http://192.168.1.20:8080/v1 for one on another PC in your network, https:// for one on the internet. The Strata app answers at http://127.0.0.1:47831/v1." }),
    cloudRow("Key", key, { about: "Only if the server asks for one. Windows keeps it for your account on this PC. It is not shown again." }), models,
    cloudRow("Context size", context, { about: "How much the model has in view at once, in tokens. Left empty, it is what the server reports, up to 262,144. You can type another size, at most what the server allows. The test fills the whole of it once, so a smaller size is tested faster." }),
    el("div", { class: "row" }, go));
  const page = el("section", { id: "server-page", class: "wide-page" }, backButton("Models", () => showModels()), el("h3", { text: "Add a model by its address" }),
    el("p", { class: "muted", text: "For the Strata app and any other server that speaks the OpenAI chat form, on this PC, on another PC or online. Load the model there first. It is tested once, which can take some minutes, and then stands in the list. The harness only talks to the server: have the same model loaded there before you start its run. For a service that costs money use \"Add a cloud model\", which has a daily limit." }), form, said);
  const show = ({ server }) => {
    const busy = server.state === "working";
    go.disabled = busy;
    models.hidden = !server.models.length;
    model.replaceChildren(...server.models.map((name) => el("option", { value: name, text: name })));
    key.placeholder = server.key ? "Kept. Type only to change it" : "";
    sayAt(said, server.text, server.state === "failed");
    if (busy) setTimeout(read, 1000);
  };
  async function read() {
    if (!page.isConnected) return;
    try {
      const now = await readModels();
      if (now.server.state === "done") { if (page.isConnected) await showModels(now.server.text); } else show(now);
    } catch (e) { sayAt(said, e.message, true); setTimeout(read, 5000); }
  }
  async function add() {
    if (go.disabled) return;
    go.disabled = true;
    try { show(await post("/api/models/server", { url: url.value.trim(), key: key.value.trim(), model: models.hidden ? "" : model.value, context: context.value === "" ? null : Number(context.value) }, 20000)); key.value = ""; }
    catch (e) { sayAt(said, refusal(e), true); go.disabled = false; }
  }
  models.hidden = true;
  managementPage(page);
  try {
    const now = await readModels();
    url.value = now.server.url;
    show(now.server.state === "done" ? { server: { ...now.server, text: "" } } : now);
  } catch (e) { sayAt(said, e.message, true); }
}

// ---- a file of one's own: it stays where it is, and only folders that were opened are looked into

async function showModelFiles(notice = "") {
  const said = el("div", { id: "models-said", role: "status", class: "answer", text: notice }), folders = el("div", { id: "model-folders" }), list = el("ul", { id: "model-files", class: "cards" }, el("li", { class: "muted", text: "…" }));
  const path = el("input", { id: "model-folder", type: "text", autocomplete: "off", spellcheck: "false", placeholder: "Folder path, or leave empty to choose", "aria-label": "Folder on this PC" });
  const opener = el("button", { type: "submit", class: "primary", text: "Open folder" });
  const form = el("form", { class: "row", onsubmit: (e) => { e.preventDefault(); if (path.value.trim()) open(path.value.trim()); else choose(); } }, path, opener);
  const page = el("section", { id: "model-files-page", class: "wide-page" }, backButton("Models", () => showModels()), el("h3", { class: "with-info" }, "Add your own model", infoButton("which files", "Model files with the ending .gguf or .strata on a drive of this PC. Only their names and sizes are read, only in the folders you open here, and never deleted by the program.")),
    form, folders, said, list);
  const change = async (body) => {
    try { showFolders((await post("/api/models/folders", body, 20000)).folders); sayAt(said, ""); await look(); return true; }
    catch (e) { sayAt(said, refusal(e), true); return false; }
  };
  const open = async (folder) => { if (await change({ open: folder })) path.value = ""; };
  // (a browser does not tell a page where a folder lies: Windows' own dialog does, at the PC only)
  async function choose() {
    if (opener.disabled) return;
    opener.disabled = true;
    sayAt(said, "Choose the folder in the window that opens on this PC.");
    try {
      const { folder } = await post("/api/models/choose", {});
      sayAt(said, "");
      if (folder && page.isConnected) await open(folder);
    } catch (e) { sayAt(said, refusal(e), true); }
    finally { opener.disabled = false; }
  }
  function showFolders({ opened, suggested }) {
    folders.replaceChildren(...opened.map((one) => el("div", { class: "row" }, el("span", { class: "any-wrap", text: one.path }), el("button", { type: "button", class: "small-button", text: "Remove", "aria-label": `Remove ${one.path}`, onclick: () => change({ close: one.id }) }))),
      ...suggested.filter((one) => !opened.some((o) => o.path === one)).map((one) => el("button", { type: "button", text: `Open ${one}`, onclick: () => open(one) })));
  }
  async function look() {
    try {
      const { files, more } = await api("/api/models/files", 120000);
      list.replaceChildren(...(files.length ? files.map((file) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: file.name }),
        file.listed ? el("span", { class: "tag", text: "Added" }) : el("span", { class: "card-actions" }, el("button", { type: "button", text: "Add…", "aria-label": `Add ${file.name}`, onclick: () => showReview({ path: file.path }, () => showModelFiles()) }))),
      el("div", { class: "muted any-wrap", text: `${gb(file.bytes)} · ${file.folder}` }))) : [el("li", { class: "muted", text: "No model file found in the opened folders." })]), more && el("li", { class: "muted", text: "There are more. Open a smaller folder to see them." }) || "");
    } catch (e) { list.replaceChildren(el("li", { class: "problem", text: e.message })); }
  }
  managementPage(page);
  try { showFolders((await readModels()).folders); } catch (e) { sayAt(said, e.message, true); }
  await look();
}

// ---- before the yes: exactly what is taken, loaded and done

async function showReview(first, back = () => showModels()) {
  const said = el("div", { id: "models-said", role: "status", class: "answer" }), body = el("div", {}, el("p", { class: "muted", text: "Checking…" }));
  const page = el("form", { id: "model-review", class: "wide-page", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); return add(); } }, backButton("Models", back), el("h3", { text: "Add a model" }), said, body);
  let asked = { ...first }, now = null, looks = 0;
  managementPage(page);
  async function look(more = {}) {
    const mine = ++looks;
    asked = { ...asked, ...more };
    page.setAttribute("aria-busy", "true");
    try {
      const { review } = await post("/api/models/look", asked, 120000);
      if (mine === looks) { sayAt(said, ""); show(review); }
    } catch (e) {
      if (mine !== looks) return;
      if (e.answer?.open && await askFirst(`Open the folder ${e.answer.open} for models? Only names and sizes of model files in it are read.`, "Open")) return look({ open: true });
      sayAt(said, refusal(e), true);
      if (!now) body.replaceChildren();
    } finally { if (mine === looks) page.removeAttribute("aria-busy"); }
  }
  const row = (name, control, more) => el("div", { class: "setting run-row" }, control ? el("label", { for: control.id, text: name }) : el("span", { text: name }), control || "", ...[more].flat().filter(Boolean));
  function show(review) {
    now = review;
    const at = document.activeElement?.id, name = el("input", { id: "model-name", type: "text", maxlength: 120, value: review.name, onchange: () => look({ name: name.value.trim() || undefined }) });
    const { value, least, most, proposed: standard, memory } = review.context, wrong = el("div", { class: "row-said problem", role: "alert" });
    const size = contextChoice("model-context", { value, least, most, standard }, (n) => look({ context: n }), (words) => { wrong.textContent = words; });
    const copy = review.copy?.possible && el("input", { id: "model-copy", type: "checkbox", role: "switch", onchange: () => look({ copy: copy.checked }) });
    if (copy) copy.checked = review.copy.on;
    const files = (review.files || []).map((file) => {
      const state = { here: gb(file.bytes), load: `${gb(file.bytes)} to download`, lacks: file.may_lack ? "none" : "missing" }[file.state], choice = file.others?.length || (file.may_lack && file.path);
      const pick = choice && el("select", { id: `model-file-${file.role}`, "aria-label": file.title, onchange: () => look({ with: { ...asked.with, [file.role]: pick.value } }) },
        ...[...new Set([file.path || "", ...(file.others || []), ...(file.may_lack ? [""] : [])])].map((one) => el("option", { value: one, text: one ? one.split(/[\\/]/).pop() : "None" })));
      if (pick) pick.value = file.path || "";
      return el("tr", {}, el("th", { scope: "row", text: file.title }), el("td", { class: file.state === "lacks" && !file.may_lack ? "problem" : "" }, pick || (file.path ? el("span", { title: file.path, text: file.path.split(/[\\/]/).pop() }) : ""), el("div", { class: "small muted", text: state })));
    });
    const items = (review.items || []).filter((item) => item.bytes_left > 0), start = review.bytes_left ? `Download ${gb(review.bytes_left)} and add` : "Add";
    body.replaceChildren(...[fitWords(review.fits), review.cannot && el("div", { class: "problem", text: review.cannot }), row("Name", name), row("Context size", size, [contextNote(value, memory), wrong]),
      el("div", { class: "setting run-row" }, el("span", { class: "with-info" }, "Engine", infoButton("the engine", review.engine.why)), el("span", { class: "value", text: review.engine.title })),
      copy && row(`Copy the files into the program's folder (${gb(review.copy.bytes)})`, copy),
      files.length > 0 && el("section", { class: "part" }, el("h3", { text: "Files" }), el("table", { class: "facts-table" }, el("tbody", {}, ...files))),
      items.length > 0 && el("section", { class: "part" }, el("h3", { text: "Downloads" }), downloadList(items)),
      spaceWords(review.space),
      ...(review.words || []).map((words) => el("p", { class: "muted", text: words })),
      !review.cannot && el("div", { class: "row" }, el("button", { id: "model-add", type: "submit", class: "primary", text: start, disabled: review.space?.enough === false }))].filter(Boolean));
    const to = at && $(at);
    if (to && body.contains(to)) to.focus({ preventScroll: true });
  }
  async function add() {
    const button = body.querySelector("#model-add");
    if (!button || button.disabled || !now) return;
    // (Enter in a field comes before the field is left: what stands in it is looked at first)
    const typed = [["#model-name", now.name], ["#model-context", now.context.value]].map(([id, was]) => [body.querySelector(id), was]).find(([node, was]) => node && node.value.trim() !== String(was));
    if (typed) return void typed[0].dispatchEvent(new Event("change", { bubbles: true }));
    button.disabled = true;
    try { await post("/api/models/add", { ...asked, key: now.key }, 60000); if (page.isConnected) await showModels(`${now.name} is being added. It goes on when you close this page.`); }
    catch (e) {
      if (e.answer?.review) { show(e.answer.review); return sayAt(said, "Something has changed meanwhile. Look at it once more.", true); }
      sayAt(said, refusal(e), true);
      button.disabled = false;
    }
  }
  await look();
}

Object.assign(PANELS, {
  models: () => showModels(),
});
