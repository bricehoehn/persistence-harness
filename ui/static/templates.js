// Run Management, Templates: settings kept under a name, to begin new runs with.
"use strict";

const readTemplates = async () => (await api("/api/templates", 20000)).templates;

async function showTemplates(notice = "") {
  const list = el("ul", { id: "template-list", class: "cards" }), said = el("div", { id: "templates-said", role: "status", class: "answer", text: notice });
  const unread = el("p", { class: "problem" });                          // (something saved that could not be read is not in the list)
  const page = el("section", { id: "templates-page", class: "wide-page" }, el("p", { class: "muted", text: "Settings kept under a name. A new run can begin with them. They are saved from the page of a run." }), said, list, unread);
  const act = async (path, body, words) => {
    try { show(await post(path, body, 20000)); sayAt(said, words); }
    catch (e) { sayAt(said, refusal(e), true); read(); }
  };
  function show(now) {
    const { templates } = now;
    unread.textContent = now.unread || "";
    list.replaceChildren(...(templates.length ? templates.map(card) : [el("li", { class: "muted", text: "No templates yet." })]));
  }
  function card(row) {
    const { id, name, revision } = row, { name: model } = row.model || {}, box = el("div");
    const rename = el("button", { type: "button", text: "Rename", "aria-label": `Rename ${name}`, onclick: () => askWord(box, rename, { label: "Template name", value: name, yes: "Save" }, (wanted) => act("/api/templates/rename", { id, revision, name: wanted }, "")) });
    return el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: name }), el("span", { class: "card-actions" }, rename,
      el("button", { type: "button", text: "Delete", "aria-label": `Delete ${name}`, onclick: async () => { if (await askFirst(`Delete the template “${name}”? The runs made with it stay as they are.`, "Delete")) act("/api/templates/delete", { id, revision }, `${name} is deleted.`); } }),
      el("button", { type: "button", text: "New run", "aria-label": `New run with ${name}`, onclick: () => showRun({ template: id }) }))),
    el("div", { class: "muted", text: [model, row.own_computer ? "own computer" : "no own computer"].filter(Boolean).join(" · ") }), box);
  }
  async function read() { try { show(await api("/api/templates", 20000)); } catch (e) { sayAt(said, e.message, true); } }
  managementPage(page);
  await read();
}

// One word asked for where it is needed, in place of a page of its own. `take` gives words back only when it went wrong.
function askWord(box, from, { label, value = "", yes }, take) {
  if (box.firstElementChild) return;
  const input = el("input", { type: "text", maxlength: 120, autocomplete: "off", "aria-label": label, value }), said = el("div", { class: "problem", role: "alert" });
  const close = () => { box.replaceChildren(); from.focus(); };
  const form = el("form", { class: "ask-word", onkeydown: onEscape(close), onsubmit: async (e) => {
    e.preventDefault();
    if (!input.value.trim()) return input.focus();
    const wrong = await take(input.value.trim());
    if (wrong) said.textContent = wrong; else if (box.isConnected) box.replaceChildren();
  } }, input, el("button", { type: "submit", class: "primary", text: yes }), el("button", { type: "button", text: "Cancel", onclick: close }), said);
  input.value = value;
  box.replaceChildren(form);
  input.focus();
}

// On the page of a run: its settings as a template.
function templateButton(run) {
  const box = el("div"), said = el("span", { role: "status" });
  const from = el("button", { id: "run-template", type: "button", text: "Save these settings as a template", onclick: () => askWord(box, from, { label: "Template name", value: run.name, yes: "Save" }, async (name) => {
    try { await post("/api/templates/save", { name, like: run.id }, 20000); said.textContent = "Saved under Templates."; return ""; } catch (e) { return refusal(e); }
  }) });
  return el("div", {}, el("div", { class: "row" }, from, said), box);
}

Object.assign(PANELS, {
  templates: () => showTemplates(),
});
