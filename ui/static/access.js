// Settings, Access: the devices connected, view-only links and the access history. The server decides what
// anyone may do (ui/access.py); this only shows it. Read when the page is opened, never by itself.
"use strict";

const ACCESS_ENDS = [["7", "In 7 days"], ["1", "In 1 day"], ["30", "In 30 days"], ["", "When I end it"]];
const accessAgo = (then, now) => (now - then < 60 ? "in use now" : `last used ${span(now - then)} ago`);

async function accessPage() {
  const asked = `/api/access?page=${Visitor.id}`;
  const [found, past] = await Promise.all([api(asked, 10000), api("/api/access/history", 10000)]);
  const page = el("div", { id: "access-page" }), said = el("div", { id: "access-said", role: "status" }), help = el("p", { id: "access-help", class: "problem" });
  const devices = el("ul", { class: "event-list" }), links = el("ul", { class: "event-list" }), history = el("div");
  let busy = false;
  const say = (words, problem, by) => sayAt(said, words, problem, by);

  // One change at a time. What it says stays, after `by`; the lists are read again.
  async function change(path, body, done, by) {
    if (busy) return null;
    busy = true;
    say("Saving…", false, by);
    try {
      const result = await post(path, body, 10000);
      say(done);
      if (await reread()) say(done);                                     // (in view also after the lists have grown)
      return result;
    } catch (e) {
      say(e.refused ? e.message : "Not confirmed. Open this page again to see how it stands.", true);
      return null;
    } finally { busy = false; }
  }
  async function reread() {
    try {
      const [now, lines] = await Promise.all([api(asked, 10000), api("/api/access/history", 10000)]);
      show(now); showHistory(lines);
      return true;
    } catch { say(`${said.textContent} The lists could not be read again.`, true); return false; }
  }
  // A question under what it is about. Escape and Cancel close it, and the focus goes back.
  function ask(where, from, title, words, yes, act) {
    page.querySelector(".checkpoint-ask")?.remove();
    const close = () => { box.remove(); from.focus(); };
    const cancel = el("button", { type: "button", text: "Cancel", onclick: close });
    const box = el("div", { class: "checkpoint-ask", role: "group", "aria-label": title,
      onkeydown: (e) => { if (e.key === "Escape") { e.stopPropagation(); close(); } } },
    el("strong", { text: title }), el("div", { text: words }),
    el("div", { class: "row" }, cancel, el("button", { type: "button", class: "danger", text: yes, onclick: () => { box.remove(); $("panel").focus({ preventScroll: true }); act(); } })));
    where.append(box);
    cancel.focus();
  }
  const row = (name, facts, button) => el("li", {}, el("div", { class: "access-row" },
    el("div", {}, el("strong", { text: name }), el("div", { class: "small muted", text: facts })), button));
  // Made at an earlier address of this viewer, and not used at this one yet.
  const moved = (v, s, now) => now.address != null && v.made < now.address_since && !(s && s.last >= now.address_since);
  function linkRow(v, s, all) {
    const now = all.now;
    const button = el("button", { type: "button", class: "small-button", "aria-label": `End access for ${v.name}`, text: "End" });
    const entry = row(v.name, [v.activity ? "Status and activity" : "Status", v.until ? `ends ${when(v.until)}` : "no end date",
      s ? `${s.device}, ${accessAgo(s.last, now)}` : "not used lately", moved(v, s, all) && "needs the new address"].filter(Boolean).join(" · "), button);
    button.addEventListener("click", () => ask(entry, button, `End view-only access for ${v.name}?`,
      "The link stops working at once, on every device. It cannot be used again.", "End access",
      () => change("/api/access/end", { view: v.id }, `Access for ${v.name} ended.`, links)));
    return entry;
  }

  function show(now) {
    const seen = new Map(now.sessions.filter((s) => s.view).map((s) => [s.view, s]));
    devices.replaceChildren(...now.sessions.filter((s) => s.role === "owner").map((s) => row(s.here ? `${s.device} (this device)` : s.device,
      `${s.entry} · ${accessAgo(s.last, now.now)}${s.old ? " · an older page or a program" : ""}`)));
    links.replaceChildren(...now.views.map((v) => linkRow(v, seen.get(v.id), now)));
    if (!now.views.length) links.append(el("li", { class: "muted", text: "None. Nobody has view-only access." }));
    help.textContent = now.help || "";
    kept.hidden = now.kept;
    const old = now.views.some((v) => moved(v, seen.get(v.id), now));
    address.hidden = now.address == null || !now.kept;
    address.replaceChildren(el("p", { class: old ? "problem" : "small muted", text: "This viewer has a new address after each start and after each change of run. A link made before then opens nothing until its beginning, up to and including “?v=”, is replaced with the new one" +
      (old ? ":" : ". It is shown here then.") }), ...(old ? [copyLine(now.address, "The new beginning of a link")] : []));
  }
  function showHistory(lines) {
    history.replaceChildren(...pagedList(lines, "/api/access/history?", "Earlier lines", (p) => p.lines.map((l) => el("li", {},
      el("div", {}, el("strong", { text: l.what }), l.outcome ? ` (${l.outcome})` : ""),
      el("div", { class: "small muted", text: [when(l.ts), l.who === "Owner" ? "Owner" : l.role === "view-only" ? `${l.who}, view-only` : l.who, l.device, l.entry, l.run].filter(Boolean).join(" · ") }))), "Nothing yet."));
  }

  const address = el("div", { id: "access-address" });
  const kept = el("p", { class: "small muted", text: "Links and history last until the viewer on the PC is started again." });

  const name = el("input", { id: "access-name", type: "text", maxlength: 40, autocomplete: "off" });
  const ends = el("select", { id: "access-ends" }, ...ACCESS_ENDS.map(([value, text]) => el("option", { value, text })));
  const activity = el("input", { id: "access-activity", type: "checkbox", role: "switch" });
  const made = el("div");
  const create = el("button", { type: "submit", class: "primary", text: "Create link" });
  const form = el("form", { id: "access-form", onsubmit: async (e) => {
    e.preventDefault();
    const who = name.value.trim();
    if (!who) { name.focus(); say("Give the link a name first.", true, create.parentNode); return; }
    const result = await change("/api/access/create", { name: who, days: ends.value ? Number(ends.value) : null, activity: activity.checked }, `Link made for ${who}.`, create.parentNode);
    if (!result?.link) return;
    name.value = ""; activity.checked = false;
    const close = () => { made.replaceChildren(); name.focus(); };
    made.replaceChildren(el("div", { class: "checkpoint-ask", role: "group", "aria-label": `The link for ${who}`, onkeydown: onEscape(close) }, el("strong", { text: `The link for ${who}` }), copyLine(result.link, `The link for ${who}`),
      el("div", { text: "It is shown only now. Paste it into the address bar of another browser on this PC. In this browser you stay the owner." }),
      el("div", { class: "row" }, el("button", { type: "button", text: "Done", onclick: close }))));
    made.scrollIntoView({ block: "nearest" });
  } },
  setting(el("label", { for: "access-name", text: "Name" }), name), setting(el("label", { for: "access-ends", text: "Ends" }), ends),
  setting(el("span", { class: "with-info" }, el("label", { for: "access-activity", text: "Show activity" }),
    infoButton("show activity", "The latest thoughts and what kind of action followed. Thoughts can quote messages or anything else the model reads, private things too. Off: only the status is shown.")), activity),
  el("div", { class: "row" }, create));

  const clear = el("button", { id: "access-clear", type: "button", text: "Delete history" });
  const afar = !!S.info?.afar;                                           // (what only the PC may do is not offered)
  const historyBox = el("div", {}, el("div", { class: "row" }, afar ? el("span", { class: "small muted", text: "It can be deleted at the PC." }) : clear), history);
  clear.addEventListener("click", () => ask(historyBox.firstElementChild, clear, "Delete the access history?",
    "All its lines are deleted for good. Links and devices stay as they are.", "Delete", () => change("/api/access/history/clear", { confirm: true }, "Access history deleted.", historyBox.firstElementChild)));

  page.append(el("button", { type: "button", class: "quiet", text: "Back to Settings", onclick: () => openDrawer("settings") }), help,
    el("h3", {}, "Your devices", infoButton("your devices", "Browsers that opened this page with owner access in the last 7 days, or since the viewer was started. The name is what the browser says of itself. " +
      "The PC cannot tell whose hands a device is in. Remote entry: it came by way of Tailscale, or from a program.")), devices,
    el("p", { class: "small muted", text: S.info?.app || afar ? `A lost device: remove it ${afar ? "at the PC, " : ""}under Remote Access, and in Tailscale too.` : "A lost device: remove it in Tailscale. That shuts it out." }),
    el("h3", {}, "View-only access", infoButton("view-only access", "A link that shows a small page and can change nothing. It never shows messages, prompts, notes, bookmarks, settings, files, results, exports or this page.")),
    el("p", { class: "small muted", text: afar ? "A link works on the PC only, and is made there. It can be ended here." : S.info?.app ? "A link works on this PC only. For another device, add it as view-only under Remote Access." : "Works on this PC only for now: the remote entry lets in no one but you." }), links, address, ...(afar ? [] : [form, made]), kept,
    el("h3", {}, "Access history", infoButton("the access history", `Who connected, and important actions. It holds no message text, keys or addresses. The newest ${num(past.most)} lines are kept, outside every run.`)), historyBox);
  show(found); showHistory(past);
  return [page];
}
