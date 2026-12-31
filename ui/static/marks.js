"use strict";

// ---- the owner's bookmarks (harness/owner_marks.py): kept on the PC, and the model is never told of
// them. Read with the page and when their own page is opened, changed by the owner only, never polled.

const marked = new Set();

function markButton(id) {
  const button = iconButton("bookmark", "", () => openMark(id, button));
  button._marks = id;
  button.setAttribute("aria-haspopup", "dialog");
  showMarked(button);
  return button;
}

function showMarked(button) {
  const saved = marked.has(button._marks);
  const words = saved ? `Edit the bookmark of item ${button._marks}` : `Bookmark item ${button._marks}`;
  button.className = `icon-button quiet mark${saved ? " saved" : ""}`;
  button.setAttribute("title", words);
  button.setAttribute("aria-label", words);
}

function showMarks() { for (const node of entries().querySelectorAll(".mark")) if (node._marks) showMarked(node); }

async function loadMarks() {
  const { items } = await api("/api/bookmarks/items", 10000);
  marked.clear();
  for (const id of items) marked.add(id);
  S.marksRead = true;
  showMarks();
}

// The editor of one bookmark, over the page without covering the run controls. `from`: the button it
// was opened with. `done` is told what is saved now (null: removed) and can name what gets the focus.
function openMark(id, from, done, removing = false) {
  if (S.markOpen) {
    if (S.markOpen.id === Half.run + id || S.markOpen.unsaved()) return S.markOpen.stay(Half.run + id);
    S.markOpen.close();
  }
  let revision = 0, saved = "", busy = false;
  const note = el("textarea", { id: "mark-note", rows: 4, maxlength: 4000, "aria-describedby": "mark-status" });
  const status = el("div", { id: "mark-status", class: "small", role: "status" });
  const theirs = el("pre", { class: "block", role: "region", tabindex: "0", "aria-label": "The note saved on the PC", hidden: true });
  const save = el("button", { type: "submit", class: "primary", text: "Save" });
  const cancel = el("button", { type: "button", text: "Cancel", onclick: () => close() });
  const remove = el("button", { type: "button", text: "Remove", hidden: true, onclick: () => ask(true) });
  const yes = el("button", { type: "button", class: "danger", text: "Remove", onclick: () => change(true) });
  const keep = el("button", { type: "button", text: "Keep", onclick: () => { ask(false); note.focus(); } });
  const actions = el("div", { class: "row" }, save, cancel, remove);
  const sure = el("div", { class: "row", hidden: true }, el("span", { text: "Remove this bookmark and its note?" }), yes, keep);
  const form = el("form", { id: "mark-editor", role: "dialog", "aria-labelledby": "mark-title",
    onsubmit: (e) => { e.preventDefault(); return change(false); },
    onkeydown: (e) => {
      if (e.key !== "Escape") return;
      e.stopPropagation();
      if (busy) return;
      if (unsaved()) say("This note is not saved. Save it, or Cancel to discard it."); else close();
    } },
  el("h2", { id: "mark-title", text: `Bookmark, item ${id}` }),
  el("label", { for: "mark-note", text: "Private note (optional)" }), note, status, theirs, actions, sure);

  const unsaved = () => note.value !== saved;
  const say = (words, problem = false) => { status.className = problem ? "small problem" : "small"; status.textContent = words; };
  const remember = () => rememberEdit(unsaved() ? form : null, "mark");
  const ask = (on) => { actions.hidden = on; sure.hidden = !on; if (on) keep.focus(); };
  const hold = (on) => { busy = note.readOnly = on; for (const button of [save, cancel, remove, yes, keep]) button.disabled = on; };
  function take(mark) {
    const mine = unsaved();
    revision = mark ? mark.revision : 0;
    saved = mark ? mark.note : "";
    if (!mine) note.value = saved;
    remove.hidden = !mark;
    remember();
    return mine;
  }
  function close(target = from) {
    form.remove();
    S.markOpen = null;
    rememberEdit(null, "mark");
    (target.isConnected ? target : $($("drawer").hidden ? "stream" : "panel")).focus({ preventScroll: true });
  }
  function finish(mark) {
    if (mark) marked.add(id); else marked.delete(id);
    showMarks();
    close(done?.(mark) || from);
  }
  const current = async () => (await api(`/api/bookmarks?item=${id}`, 10000)).bookmark;
  async function read() {
    hold(true);
    say("Loading…");
    try {
      const mark = await current();
      if (removing && !mark) return finish(null);
      take(mark);
      hold(false);
      say("");
      if (removing) ask(true);
    } catch (e) {
      // (a save from here names no saved note, so it cannot replace one: it is refused and shown)
      hold(false);
      say(`What is saved could not be read: ${e.message}`, true);
    }
  }
  async function change(gone) {
    if (busy) return;
    const text = note.value;
    hold(true);
    theirs.hidden = true;
    say(gone ? "Removing…" : "Saving…");
    try {
      const out = await post(gone ? "/api/bookmarks/remove" : "/api/bookmarks", gone ? { item: id, revision } : { item: id, note: text, revision }, 10000);
      return finish(gone ? null : out.bookmark);
    } catch (e) {
      let words = `Not ${gone ? "removed" : "saved"}: ${e.message}`;
      if (e.status === 409) try {
        const mark = await current();
        // (the answer to an earlier try was lost: what was asked for is so already)
        if (gone ? !mark : mark?.note === text) return finish(mark);
        const mine = take(mark);
        words = !mark ? "Removed in another window. Save adds it again."
          : mine ? "Changed in another window. The note saved there is below. Save replaces it with yours."
          : "Changed in another window. This is the note now.";
        theirs.textContent = mark?.note || "(no note)";
        theirs.hidden = !mark || !mine;
      } catch { /* the refusal above is said */ }
      hold(false);
      ask(false);
      say(words, true);
      note.focus();
    }
  }

  note.addEventListener("input", remember);
  const whole = Half.run + id;                                         // (two models can have entries of the same number)
  S.markOpen = { id: whole, unsaved, close, stay(asked) { if (asked !== whole) say("Save or cancel this note first."); note.focus(); } };
  $("main").append(form);
  note.focus();
  // (what is saved is read again: another device can have changed it since the page was loaded)
  if (removing || marked.has(id) || !S.marksRead) read();
}

function markRow(mark) {
  const { item } = mark;
  const open = (removing) => (e) => openMark(item, e.currentTarget, (now) => {
    const list = row.parentNode;
    if (!list) return null;
    if (now) {
      const changed = markRow(now);
      row.replaceWith(changed);
      return changed.querySelector("button.mark-edit");
    }
    row.remove();
    if (!list.firstElementChild) showTab("bookmarks", true);
    return $("panel");
  }, removing);
  const row = inColour(eventRow(mark.found ? theOther(mark.label) : "This item is not in the archive any more",
    mark.found ? dotted(when(mark.ts), mark.ctx && `context ${mark.ctx}`, itemLink(item, `item ${item}`)) : `item ${item}`,
    mark.found && el("div", { class: "small muted excerpt", text: mark.text }),
    mark.note && el("pre", { class: "mark-text", text: mark.note }),
    el("div", { class: "row" },
      mark.found && el("button", { type: "button", class: "mark-edit", text: mark.note ? "Edit note" : "Add note", "aria-label": `${mark.note ? "Edit" : "Add"} note, item ${item}`, onclick: open(false) }),
      el("button", { type: "button", text: "Remove", "aria-label": `Remove the bookmark of item ${item}`, onclick: open(true) }))), writerOf(mark));
  return row;
}
