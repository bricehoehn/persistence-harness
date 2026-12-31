// Run Management, Prompts: the first words a new run reads, kept under names (ui/prompts.py).
"use strict";

const readPrompts = (before) => api(`/api/prompts${before ? `?before=${encodeURIComponent(before)}` : ""}`, 10000);
// All of them, for the choice on the page of a run.
async function allPrompts() {
  const all = [];
  for (let page, before; !page || (before = page.next_before);) all.push(...(page = await readPrompts(before)).prompts);
  return all;
}

async function showPrompts(notice = "", compare = false) {
  if (S.promptEditor && !compare) return managementPage(S.promptEditor);
  const list = el("ul", { id: "prompt-list", class: "cards" }), said = el("div", { id: "prompt-status", role: "status", class: "answer", text: notice }), gone = el("div", { id: "prompt-trash" });
  const page = el("section", { id: "prompts-page", class: "wide-page" }, compare && backButton("Back to editing", () => showPrompts()),
    el("div", { class: "page-head" }, el("p", { class: "muted", text: "The first words a new run reads. A run keeps its own copy, so nothing here changes one that exists." }),
      !compare && el("button", { id: "prompt-new", type: "button", class: "primary", text: "New prompt", onclick: () => editPrompt() })), said, list, gone);
  const act = async (path, row, words) => {
    try { await post(path, { prompt_id: row.prompt_id, ...(path.endsWith("default") ? {} : { version: row.version }) }, 10000); sayAt(said, words); }
    catch (e) { sayAt(said, refusal(e), true); }
    return read();
  };
  async function open(row) {
    try {
      const item = await api(`/api/prompts?prompt_id=${encodeURIComponent(row.prompt_id)}`, 10000);
      if ($("panel").contains(page)) editPrompt(item);
    } catch (e) { sayAt(said, e.message, true); }
  }
  const card = (row) => el("li", { class: "card" }, el("div", { class: "card-head" }, compare ? el("strong", { class: "card-name", text: row.name }) : el("button", { type: "button", class: "card-name", text: row.name, title: "Edit", onclick: () => open(row) }),
    row.default && el("span", { class: "tag", text: "Default" }),
    !compare && el("span", { class: "card-actions" }, el("button", { type: "button", text: row.default ? "Remove default" : "Set as default", "aria-label": row.default ? `${row.name}: not the default any more` : `Set ${row.name} as default`,
      onclick: () => act("/api/prompts/default", row.default ? { prompt_id: null } : row, row.default ? "A new run has to choose a prompt now." : `New runs begin with ${row.name}.`) }))));
  const lost = (row) => el("li", {}, el("div", { class: "card-head" }, el("span", { class: "card-name", text: row.name }), el("span", { class: "muted", text: row.until ? `until ${day(row.until)}` : "" }),
    el("span", { class: "card-actions" }, el("button", { type: "button", text: "Restore", "aria-label": `Restore ${row.name}`, onclick: () => act("/api/prompts/restore", row, `${row.name} is in the list again.`) }),
      el("button", { type: "button", class: "danger", text: "Delete now", "aria-label": `Delete ${row.name} now`, onclick: async () => { if (await askFirst(`Delete the prompt “${row.name}” for good? Nothing brings it back. Runs keep their own copy.`, "Delete for good")) act("/api/prompts/delete", row, `${row.name} is deleted.`); } }))));
  let shown = 0;
  async function load(before) {
    const now = await readPrompts(before);
    if (!before) {
      list.replaceChildren();
      gone.replaceChildren(...(now.trash?.length && !compare ? [el("details", {}, el("summary", { text: `Trash (${now.trash.length})` }), el("ul", { class: "event-list" }, ...now.trash.map(lost)))] : []));
    }
    list.append(...now.prompts.map(card));
    shown = list.children.length;
    return now.next_before;
  }
  async function read() {
    page.querySelector("#prompt-more")?.remove();
    try {
      const before = await load();
      if (!shown) list.replaceChildren(el("li", { class: "muted", text: "No saved prompts yet. A new run needs one." }));
      if (before) page.insertBefore(el("div", { id: "prompt-more" }, historyButton("Earlier prompts", before, load)), gone);
    } catch (e) { sayAt(said, e.message, true); }
  }
  managementPage(page);
  await read();
}

const PROMPT_BYTES = 64 * 1024;
function validPrompt(text) {
  return text.length <= PROMPT_BYTES && !/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]/u.test(text) &&
    new TextEncoder().encode(text).length <= PROMPT_BYTES;
}
const validDigest = (value) => typeof value === "string" && /^[0-9a-f]{64}$/.test(value);

function editPrompt(item) {
  const name = el("input", { id: "prompt-name", type: "text", required: true, maxlength: 120, value: item?.name || "" });
  const text = el("textarea", { id: "prompt-text", rows: 10, spellcheck: "false" });
  const status = el("div", { id: "prompt-status", role: "status", class: "problem" });
  const file = el("input", { id: "prompt-file", type: "file", accept: ".txt", hidden: true, onchange: readFile });
  const save = el("button", { id: "prompt-save", type: "submit", class: "primary", text: "Save" });
  const action = (id, label, onclick) => el("button", { id: "prompt-" + id, type: "button", text: label, onclick });
  const duplicate = action("duplicate", "Save as new", () => write(true));
  const trash = action("trash", "Move to Trash", toTrash);
  const check = action("check", "Check saved prompts", () => showPrompts("", true));
  const form = el("form", { class: "draft-page", id: "prompt-form", autocomplete: "off", oninput: () => { form.typed?.(); sync(); },
    onsubmit: (e) => { e.preventDefault(); if (!save.disabled) return write(false); } },
    backButton("All prompts", leave), el("h3", { text: item ? item.name : "New prompt" }),
    el("label", {}, "Name", name),
    el("label", {}, "Prompt text", text, el("span", { class: "muted", text: "Plain text, up to 64 KB." }, enterHint())),
    file, el("div", { class: "row" }, action("import", "Import .txt", () => file.click()),
      action("export", "Export .txt", download), action("copy", "Copy", (e) => nothing() || copyFrom(text, e.currentTarget, exact())),
      action("clear", "Clear", async () => { if (text.value && await askFirst("Clear the text in this editor?", "Clear") && !busy && form.isConnected) replace(""); })),
    status, el("div", { class: "row" }, save, item && duplicate, item && trash, check));

  // Textareas normalize CR and CRLF to LF. Keep the exact loaded string for unchanged text.
  let raw, shown, busy = false, conflict = false, uncertain = false;
  const exact = () => text.value === shown ? raw : text.value;
  const dirty = () => name.value !== (item?.name || "") || exact() !== (item?.text || "");
  function sync() {
    if (busy) return;
    const changed = dirty();
    save.disabled = !changed || conflict;
    trash.hidden = changed || conflict || uncertain;
    check.hidden = !conflict && !uncertain;
    rememberEdit(changed || !check.hidden ? form : null, "prompt");
  }
  function replace(value) {
    raw = value;
    text.value = raw;
    shown = text.value;
    status.textContent = "";
    sync();
  }
  function lock(on) {
    busy = on;
    for (const field of form.elements) field.disabled = on;
    if (on) rememberEdit(form, "prompt");
    else sync();
  }
  async function leave() {
    if (busy || (dirty() && (!await askFirst("Discard unsaved changes to this prompt?", "Discard") || busy || !form.isConnected))) return null;
    rememberEdit(null, "prompt");
    return showPrompts();
  }
  replace(item?.text || "");
  form.idle = item ? sayIdle(form, status)
    : () => { if (!status.textContent) aboutTyped(form, status, "Enter a name for the prompt, then save it.", { kind: "muted" }); };
  managementPage(form);

  async function readFile() {
    const selected = file.files[0];
    file.value = "";
    if (!selected || busy) return;
    lock(true);
    try {
      if (!/\.txt$/i.test(selected.name) || selected.size > PROMPT_BYTES) throw new Error();
      const value = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true }).decode(await selected.arrayBuffer());
      if (!validPrompt(value)) throw new Error();
      if (!form.isConnected || $("drawer").hidden) return;
      // (this question comes by itself, so never beside one about a stop or a start, nor with its focus)
      if (text.value && S.powerKind) aboutTyped(form, status, "Not taken: a question about the run is open. Answer it, then choose the file again.", { kind: "muted" });
      else if (!text.value || (await askFirst("Replace the text in this editor with the text of the file?", "Replace") && form.isConnected)) replace(value);
    } catch { aboutTyped(form, status, "Choose a plain text file (.txt, UTF-8) of up to 64 KB."); }
    finally { lock(false); }
  }
  const nothing = () => !exact() && (aboutTyped(form, status, "There is no text yet.", { kind: "muted" }), true);
  function download() {
    if (nothing()) return;
    const value = exact();
    if (!validPrompt(value)) return aboutTyped(form, status, "Plain text of up to 64 KB.");
    const href = URL.createObjectURL(new Blob([value], { type: "text/plain;charset=utf-8" }));
    el("a", { href, download: "prompt.txt" }).click();
    setTimeout(() => URL.revokeObjectURL(href), 1000);
  }
  async function send(path, data, done) {
    const focusAgain = holdFocus(form);
    lock(true);
    try {
      const saved = await post(path, data, 10000);
      rememberEdit(null, "prompt");
      if (form.isConnected && !$("drawer").hidden) showPrompts(done(saved));
    } catch (e) {
      if (e.status === 409) conflict = true;
      uncertain = !e.refused && !e.answer;
      status.textContent = conflict ? "This prompt was changed elsewhere meanwhile. Your words are still here: “Save as new” keeps them." : uncertain ? "No answer from the PC, so it is not known whether it was saved. Look at the saved ones first." : e.message;
      lock(false);
      focusAgain();
    }
  }
  async function write(copy) {
    if (busy) return null;
    const data = item && !copy ? { prompt_id: item.prompt_id, version: item.version } : {};
    if (!name.value.trim() || [...name.value].length > 120) return aboutTyped(form, status, "Enter a name of up to 120 characters.");
    if (!validPrompt(exact())) return aboutTyped(form, status, "Plain text of up to 64 KB.");
    if (uncertain && !data.prompt_id && (!await askFirst("It may be saved already. Save it even if there are two then?", "Save") || busy || !form.isConnected)) return null;
    const wanted = name.value;
    return send("/api/prompts", { ...data, name: wanted, text: exact() }, (saved) => (saved.name === wanted ? `${wanted} is saved.` : `Saved as “${saved.name}”. Another one is named “${wanted}”.`) + (exact() ? "" : " It has no text yet."));
  }
  function toTrash() {
    if (!busy && !trash.hidden) return send("/api/prompts/trash", { prompt_id: item.prompt_id, version: item.version }, () => `${item.name} is in Trash for 7 days.`);
    return null;
  }
}

Object.assign(PANELS, {
  prompts: () => showPrompts(),
});
