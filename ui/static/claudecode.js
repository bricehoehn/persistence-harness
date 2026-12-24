// Run Management, Models: the user's own Claude Code. Is it on this PC, has the user agreed, is he signed in? The
// application answers (app/claude_code_here.py). The sign-in is in Claude Code's own window and on Anthropic's page in
// the browser of the PC. Nothing of it ever comes to this page.
"use strict";

const CLAUDE_EVERY = 2000;
const CLAUDE_ABOUT = "This program starts the Claude Code that you installed, as Anthropic made it. You sign in inside Claude Code. This program has no sign-in for Claude of its own, and it never sees or keeps yours. To sign out, type claude auth logout in a terminal.";

// `box`: the place of the program can be typed here. `changed(ready, waited)` after each look. waited: the user has just
// come back from the window, so the page can go on by itself.
function claudePart({ said, box = false, changed = () => {} }) {
  const node = el("section", { id: "claude-part", class: "part" }, el("p", { class: "muted", text: "Looking for Claude Code…" }));
  const place = el("input", { id: "cloud-program", type: "text", autocomplete: "off", spellcheck: "false", placeholder: "Found by itself" });
  let waited = false, timer = null, other = false;
  const button = (id, text, onclick, more = {}) => el("button", { type: "button", id, text, onclick, ...more });
  async function ask(act, body = {}) {
    sayAt(said, "");
    try { show(await post(`/api/claude-code/${act}`, body, 60000)); }
    catch (e) { sayAt(said, refusal(e), true); }
  }
  const look = () => ask("look", box ? { program: place.value.trim() } : {});
  async function read() {
    try { const now = await api("/api/claude-code/state", 60000); if (!now.waits || !waited) place.value = now.place; show(now); }
    catch (e) { sayAt(said, e.message, true); again(); }
  }
  function again() { clearTimeout(timer); timer = setTimeout(() => { if (node.isConnected) read(); }, CLAUDE_EVERY); }
  function step(now) {
    const open = (text, more) => now.here ? button("claude-open", text, () => ask("open"), more) : lineBelow("Sign in at the PC itself. The window that opens is there.");
    if (!now.found) return [el("p", { text: now.place ? "Claude Code is not at this place." : "Claude Code was not found on this PC." }),
      el("p", { class: "muted" }, "It is a free program of Anthropic. Using it needs a paid Claude plan or an account for the Claude API. The one in the desktop application of Claude is found too, once you have used Claude Code there. ", linkOut("Get Claude Code from Anthropic", now.get)),
      el("div", { class: "row" }, button("claude-look", "Look again", box ? null : look, { type: box ? "submit" : "button", class: "primary" })),
      box && now.here && el("details", { open: other || !!now.place, ontoggle: (e) => { other = e.currentTarget.open; } }, el("summary", { text: "It is at another place" }), cloudRow("Whole path of claude.exe", place, { id: place.id }))];
    if (!now.agreed) return [el("h4", { text: "Before the first use" }), ...now.notice.map((text) => el("p", { text })),
      el("div", { class: "row" }, button("claude-agree", "I agree", () => ask("agree"), { class: "primary" }))];
    if (now.waits) return [el("p", { text: "Sign in in the browser that Claude Code opened. This page goes on by itself." }), lineBelow("If no page opened, look at the window of Claude Code. It says what to do."),
      now.here && el("div", { class: "row" }, button("claude-open", "Open it once more", () => ask("open")))];
    if (!now.signed) return [el("p", { text: waited ? "The window of Claude Code is closed, and nobody is signed in yet." : "Claude Code is here. Nobody is signed in to it yet." }),
      el("div", { class: "row" }, open("Open Claude Code", { class: "primary" }), button("claude-look", "Look again", look))];
    return [el("div", { class: "setting run-row" }, el("span", { text: "Claude Code is here" }), el("span", { class: "row" }, el("span", { class: "muted", text: now.by_key ? "Signed in for the Claude API, paid by the token" : "Signed in" }), now.here && open("Sign in again", { class: "small-button" })))];
  }
  function show(now) {
    node.replaceChildren(el("h3", { class: "with-info" }, "Claude Code", infoButton("Claude Code", CLAUDE_ABOUT)), ...step(now).filter(Boolean));
    const ready = now.found && now.agreed && now.signed;
    changed(ready, waited && !now.waits);
    waited = now.waits;
    if (now.waits) again();
  }
  read();
  return { node, look };
}
