// Live view, Messages: what goes to and fro in the one stream. A message of the user waits above the box to write in
// until it is delivered; then it stands at its place in the stream. How each stands comes from /api/mail.
"use strict";

const messagesDisabled = () => S.info?.messages_disabled === true;
const mailKnown = new Map();                                   // (the messages that are in the archive, by their numbers)

const MAIL_WORDS = {
  sent: ["Sent", "It is there. No reply has begun with it yet."], seen: ["Seen", "It has been told that there is a message and has not opened it yet."],
  read: ["Read", "It has read it."], kept: ["Kept, not delivered", "This run has no way in for messages."],
};
const mailState = (m) => MAIL_WORDS[S.info.no_door ? "kept" : m.state || (m.opened ? "read" : "sent")] || MAIL_WORDS.sent;

// Under a message in the stream: Sent, Seen or Read, and at one from it, whether it is new.
function mailWords(item) {
  const m = mailKnown.get(item.id);
  if (item.delivery === "failed") return el("span", { class: "problem", text: "Not sent", title: "It wrote this, but it could not be passed on to you as a message." });
  if (item.delivery === "pending") return el("span", { text: "On its way" });
  if (item.kind === "mail_out") return m?.unread ? el("span", { class: "new", text: "New" }) : null;
  if (!m) return null;
  const [words, about] = mailState(m);
  return el("span", { class: "mail-state", text: words, title: about });
}
function showMailWords(id) {
  const node = entries().querySelector(`.item[data-id="${Number(id)}"]`), old = node?.querySelector(".mail-words");
  if (old) old.replaceChildren(...[mailWords(node._mail)].filter(Boolean));
  const box = node?.querySelector(".mail-files");
  if (box && node._mail.kind === "mail_in" && !box.children.length) box.append(...messageFiles(node._mail));
}

// The newest hundred are read again whenever something changed; further back only as far as the stream has gone.
// Says false when the last look failed: what is known then is old.
function loadMail() {
  if (S.mailLoading) { S.mailAgain = true; return S.mailLoading; }
  return (S.mailLoading = (async () => {
    let looked;
    do { S.mailAgain = false; looked = await readMail(); } while (S.mailAgain);
    S.mailLoading = null;
    return looked;
  })());
}
async function readMail() {
  try {
    let page = await api("/api/mail", 10000);
    const take = (messages) => { for (const m of messages) mailKnown.set(m.id, m); for (const m of messages) showMailWords(m.id); };
    take(page.messages);
    S.pending = page.pending;
    S.mailTop = Math.max(0, ...page.messages.map((m) => m.id));
    S.mailFrom ??= page.more ? page.before : 0;
    while (S.mailWanted < S.mailFrom) {
      page = await api(`/api/mail?before=${S.mailFrom}`, 10000);
      S.mailFrom = page.more ? page.before : 0;
      take(page.messages);
    }
    for (const out of [...S.outgoing.filter((one) => one.state === "sent"), ...S.outgoing]) if (arrived(out)) goneFrom(out);
    keepOutgoing();
    // (one that went up waits with the thought before it for its entry: until then it stays here)
    if (S.held.some((item) => item.kind === "mail_in")) S.waitsForHeld = true; else showWaiting();
    lookForSeen();
    return true;
  } catch { S.mailMark = null; return false; }
}
// (an entry of the stream older than what is known asks for its page)
function wantMail(id) {
  if (S.mailFrom === undefined || id >= S.mailFrom || id >= (S.mailWanted ?? Infinity)) return;
  S.mailWanted = id;
  loadMail();
}

// ---- what two models write to each other: in the colour of the one that wrote it, which goes by its place of the two

const theOther = (words) => words.replace("the other model", (as) => Half.twin?.whose || as);
// (`came`: it is from the other one)
const byWriter = (came) => (Half.twin ? ` between by-${came ? Half.twin.place : Half.place}` : "");
const writerOf = (item) => (item.kind === "peer_in" ? byWriter(true) : item.kind === "peer_out" || (item.group === "did" && item.tool === "send_message") ? byWriter(false) : "");

// The two were given other names: what stands in the stream says them.
function sayNames() {
  for (const entry of entries().children) {
    if (entry._signs) addSigns(entry, []);
    if (entry._steps) addSteps(entry, []);
  }
  for (const node of entries().querySelectorAll(".between")) {
    const label = node.querySelector(".label"), step = node.querySelector(".said-step span");
    label.textContent = label.title = labelOf(node._between);
    if (step) step.textContent = `${stepSaid(node._between)[0]}: `;
  }
}

// ---- above the box: what waits, what is on its way, and what was not sent

// Whether one that was sent from here is there: by the number the page gave it. A PC that keeps no numbers has only the
// words: then those with the same words are counted before it goes, and it is there once there are more of them than
// that. No clock is asked: another device has another one. (Files alone have no words: they stay as perhaps not sent.)
const numbered = () => !!S.info.messages;
const sameWords = (a, b) => !!a.text.trim() && a.text.trim() === b.text.trim();
const alike = (out) => [...[...mailKnown.values()].filter((m) => m.kind !== "mail_out" && m.id > out.after && sameWords(m, out)), ...S.pending.filter((p) => sameWords(p, out))];
function countBefore(out) {
  if (numbered() || out.before !== undefined) return;                  // (sent again: what counted the first time still does)
  out.after = S.mailTop || 0;
  out.before = alike(out).length;
}
// Its copy at the PC: waiting there, or in the archive already.
function copyOf(out) {
  if (numbered()) return [...S.pending, ...mailKnown.values()].find((m) => m.message_id === out.id);
  const there = out.before === undefined ? [] : alike(out);
  return there.length > (out.before ?? 0) ? there.at(-1) : undefined;
}
function arrived(out) {
  if (out.state === "failed" || out.state === "sending") return false;
  // (which of two with the same words it was is known only once the other has its answer)
  return !!copyOf(out) && (numbered() || !S.outgoing.some((one) => one !== out && /^sen/.test(one.state) && sameWords(one, out)));
}
// It leaves the page's own list. For the others with the same words there is one more now that is not theirs.
function goneFrom(out) {
  if (!S.outgoing.includes(out)) return;
  S.outgoing = S.outgoing.filter((one) => one !== out);
  for (const one of S.outgoing) if (one.before !== undefined && sameWords(one, out)) one.before += 1;
}

const waitingNodes = new Map();
function showWaiting() {
  // (while it is being sent its copy can be there before the answer: it stands here once, or in the stream already)
  const sending = S.outgoing.filter((out) => out.state === "sending" || out.state === "sent").map((out) => [out, copyOf(out)]).filter(([, copy]) => copy);
  const mine = new Set(sending.map(([out, copy]) => (S.pending.includes(copy) ? copy : out)));
  const box = $("waiting"), rows = [...S.pending.map((p) => [`p${p.name}`, p, pendingNode]), ...S.outgoing.map((out) => [`o${out.id}`, out, outgoingNode])].filter(([, m]) => !mine.has(m)).sort((a, b) => a[1].ts - b[1].ts);
  for (const [key, was] of waitingNodes) if (!rows.some(([k]) => k === key)) {
    const typed = was.node.querySelector("form textarea")?.value ?? was.text;
    was.node.remove();
    waitingNodes.delete(key);
    // (it went while its text was being changed: what was typed is not lost)
    if (typed.trim() && typed !== was.text) { intoBox({ text: typed }); alertLine("That message does not wait any more. Your change is in the box."); }
  }
  rows.forEach(([key, m, make], i) => {
    const is = JSON.stringify([m.text, m.state, m.why, m.now, m.change, m.revision, m.picture_count, m.files, m.files_state, m.asked, S.info.messages?.now, S.status?.running]);
    let was = waitingNodes.get(key);
    // (one that is being changed stays as it is until that is done)
    if (!was || (was.is !== is && !was.node.querySelector("form"))) {
      const node = make(m);
      was?.node.remove();
      waitingNodes.set(key, was = { is, node, text: m.text });
    }
    const at = box.children[i];
    if (at !== was.node) box.insertBefore(was.node, at || null);
  });
  box.hidden = !rows.length;
  if (rows.length) box.scrollTop = box.scrollHeight;
  S.stay?.pin();
}

const small = (text, onclick, more = {}) => el("button", { type: "button", class: "small-button quiet", text, onclick, ...more });
function waitingMessage(text, pictures, words, buttons, wrong) {
  return el("div", { class: `waits${wrong ? " wrong" : ""}` }, el("div", { class: "bubble" }, text && el("pre", { text }), pictures),
    el("div", { class: "waits-line" }, el("span", { class: wrong ? "problem" : "", role: wrong ? "alert" : null, text: words }), ...buttons.filter(Boolean)));
}

function pendingNode(p) {
  const kept = p.state === "kept" || S.info.no_door, change = p.change === true && !kept;
  const files = p.files || [], going = files.length ? p.files_state || {} : {};
  const words = kept ? "Kept, not delivered" : going.state === "problem" ? going.words : going.state === "going" ? `Its files go into its computer: ${diskSize(going.done)} of ${diskSize(going.bytes)}` : p.now ? "Waiting, goes at once" : S.status && !S.status.running ? "Waiting until it runs" : "Waiting";
  const pictures = files.length ? el("div", { class: "mail-files" }, ...sentFiles(p.name, files)) : p.picture_count ? el("div", { class: "small muted", text: counted(p.picture_count, "picture") }) : null;
  // One request about a message that waits. The PC answers in words when it was delivered or changed meanwhile.
  const ask = async (what, body = {}, again = true) => {
    try { const res = await post(`/api/mail/${what}`, { file: p.name, revision: p.revision, ...body }, 10000); if (what === "withdraw" && res?.files) dropFiles(res.files); node.querySelector("form")?.remove(); loadMail(); return ""; }
    catch (e) {
      const { reason, revision, text } = e.answer || {};
      if (reason === "busy" && again) { await pause(1000); return ask(what, body, false); }
      if (reason === "command" && await askFirst("This begins like a command. Save it as a message to the model?", "Save")) return ask(what, { ...body, as_message: true }, false);
      loadMail();
      if (reason !== "changed" || !revision || what !== "change") return e.message;
      p.revision = revision;                                           // (a second Save is then a choice between the two)
      return `Changed on another page meanwhile. It says now: “${text}”. Save again to put yours in its place.`;
    }
  };
  const act = (what) => async (e) => { e.currentTarget.disabled = true; const wrong = await ask(what); if (wrong) alertLine(wrong); };
  const node = waitingMessage(p.text, pictures, words, [
    change && S.info.messages?.now && !p.now && S.status?.running && small("Send now", act("now"), { title: "It stops writing and gets this at once" }),
    change && small("Edit", () => edit()), change && small("Remove", act("withdraw"))], going.state === "problem");
  function edit() {
    const text = el("textarea", { rows: 3, "aria-label": "The message" }), said = el("div", { class: "problem", role: "alert" });
    text.value = p.text;
    const back = () => { form.replaceWith(...was); showWaiting(); $("message").focus(); }, was = [...node.children];
    const form = el("form", { onkeydown: onEscape(back), onsubmit: async (e) => {
      e.preventDefault();
      if (text.value === p.text) return back();
      const wrong = text.value.trim() ? await ask("change", { text: text.value }) : "A message needs words.";
      if (wrong) said.textContent = wrong; else { p.text = text.value; showWaiting(); $("message").focus(); }
    } }, text, said, el("div", { class: "row" }, el("button", { type: "submit", class: "primary small-button", text: "Save" }), small("Cancel", back)));
    node.replaceChildren(form);
    text.focus();
  }
  return node;
}

function outgoingNode(out) {
  const files = [out.attachment, ...out.pictures, ...fileEntries(out.files || [])].filter(Boolean).map((f) => f.name), lost = out.lost || [];
  const about = el("div", { class: "small muted" }, files.join(", "), lost.length > 0 && el("div", { class: "problem", text: `Has to be attached again: ${lost.join(", ")}` }));
  if (out.state === "sending") {
    const stop = out.files?.length > 0 && !out.asked && small("Cancel", (e) => { e.currentTarget.disabled = true; out.cancelled = true; });
    const node = waitingMessage(out.text, about, out.going || "Sending…", [stop]);
    out.goingNode = node.children[1].children[0];
    return node;
  }
  const drop = () => { if (takesFiles() && (out.files?.length || lost.length)) dropFiles(out.id); S.outgoing = S.outgoing.filter((one) => one !== out); keepOutgoing(); showWaiting(); };
  return waitingMessage(out.text, about, out.why, [!lost.length && small("Try again", () => sendAgain(out)), small("Edit", () => { drop(); intoBox(out); }), small("Remove", () => { letGo(out.files || []); drop(); })], true);
}

// ---- its messages count as read once they have been on the screen in full, as in a mail app: all at once or by
// scrolling. Only a page in front counts, and nothing over the stream. The user's own list: the model learns nothing of it.
const seenEdges = new Map(), seenToSay = new Set(), seenSaid = new Set();

function lookForSeen() {
  if (S.seenLook) return;
  S.seenLook = requestAnimationFrame(() => { S.seenLook = 0; noteSeen(); });
}

const unreadHere = () => [...mailKnown.values()].filter((m) => m.unread && !seenSaid.has(m.id)).map((m) => m.id).sort((a, b) => a - b);
function noteSeen() {
  if (Half.hidden || S.view !== "stream" || !$("drawer").hidden || !$("sidebar-backdrop").hidden || sidebarPreview()) return;
  if (document.hidden || !document.hasFocus() || !$("overlay").hidden || !S.info || !S.info.live) return;
  const panel = $("stream").getBoundingClientRect(), newest = $("newer");
  const news = $("news").getBoundingClientRect();
  const covered = news.height && news.right > panel.left && news.left < panel.right && news.top < panel.bottom;
  const top = Math.max(panel.top, covered ? news.bottom : 0);
  let bottom = Math.min(panel.bottom, innerHeight);
  if (!newest.hidden) bottom = Math.min(bottom, newest.getBoundingClientRect().top);       // (the button lies over the stream)
  for (const id of unreadHere()) {
    const node = entries().querySelector(`.item[data-id="${id}"]`);
    if (!node) { seenEdges.delete(id); continue; }
    const r = node.getBoundingClientRect(), edges = seenOf(seenEdges.get(id), r.top, r.bottom, top, bottom);
    if (!edges) { seenEdges.delete(id); continue; }
    seenEdges.set(id, edges);
    if (edges.top && edges.end) seenToSay.add(id);
  }
  saySeen();
}

async function saySeen() {
  if (S.seenSaying || !seenToSay.size) return;
  S.seenSaying = true;
  const items = [...seenToSay].slice(0, 10000);
  try {
    const result = await post("/api/mail/read", { items }, 10000);
    if (!Number.isSafeInteger(result?.marked) || result.marked < 0 || result.marked > items.length || result.error) return;
    for (const i of items) { seenToSay.delete(i); seenEdges.delete(i); seenSaid.add(i); }
    poll();                                         // (the count, and what stands under them, change)
  } catch { /* said again at the next look */ }
  finally { S.seenSaying = false; }
}

// "Messages" pressed while something new is not in view: to the first of it.
function toMessages() {
  const [first] = S.view === "stream" && S.status?.unread ? unreadHere() : [];
  if (S.mode === "search") { $("search").value = ""; loadNewest(); }
  showView("stream");
  if (first) jumpTo(first);
}
