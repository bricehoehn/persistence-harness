// The box to write in, and what goes with a message.
"use strict";

const narrow = () => matchMedia("(max-width: 820px)").matches;
// The box says to whom one writes.
function writeTo(st = S.status) {
  $("message").placeholder = !S.info.live ? "A finished run: nothing can be sent." : st?.awaiting_archive ? "You can write after the first start"
    : `Write to ${its()}${commandsOn() && !narrow() && !(Half.root?.clientWidth < 440) ? ", or type / for commands" : ""}`;
}

// What is typed stays with its run in this browser until it is sent: after a switch, a reload or the next opening.
let unsentTimer = 0;
function keepText() {
  clearTimeout(unsentTimer);
  unsentTimer = setTimeout(keepTextNow, 400);
}

function takeKeptText() {
  $("message").value = keptText(store.get("unsent", ""));
  messageChanged();
}
// (the page before this one kept one that was perhaps sent here, with that said: it goes to the others of its kind)
function keptText(kept) {
  if (typeof kept === "string") return kept;
  S.outgoing.push({ id: newMessageId(), ts: 0, text: kept.text, attachment: null, pictures: [], state: "unsure", why: "Perhaps sent already." });
  return "";
}

// (written past `store`, which is shut once the page has let go of its run: this is still that run's own text)
function keepTextNow() {
  if (!S.info || !canWrite()) return;
  clearTimeout(unsentTimer);
  const key = store.key("unsent"), text = $("message").value;
  try { if (text) localStorage.setItem(key, JSON.stringify(text)); else if (localStorage.getItem(key)) localStorage.removeItem(key); } catch { /* full or off */ }
}

function setupComposer() {
  const live = S.info.live, msg = $("message");
  if (messagesDisabled()) {
    for (const id of ["message", "attach", "send"]) $(id).disabled = true;
    $("composer").hidden = true;
    $("dock").hidden = !msg.value;
    // A browser can restore text before the viewer has loaded the run's settings.
    if (msg.value) {
      const unsent = el("details", { id: "unsent-text" },
        el("summary", { text: "Unsent text in this tab" }), el("pre", { text: msg.value }),
        el("button", { type: "button", text: "Clear unsent text", onclick: async () => {
          if (!await askFirst("Clear the unsent text in this tab?", "Clear")) return;
          msg.value = "";
          unsent.remove();
          $("dock").hidden = true;
        } }));
      $("dock").append(unsent);
    }
    return;
  }
  for (const id of ["message", "attach"]) $(id).disabled = !live;
  writeTo();
  if (live && S.info.no_door) alertLine("This run has no way in for messages: what you write is kept, not delivered.");
  msg.addEventListener("input", () => { oldLineGone(); messageChanged(); lookForCommand(); keepText(); if (S.attachment) composePreview(); });
  setupCommands();
  addEventListener("pagehide", keepTextNow);
  addEventListener("storage", followTyping);
  addEventListener("resize", messageRoom);
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); sendMessage(); });
  setupAttach();
  msg.addEventListener("paste", (e) => {
    const files = [...(e.clipboardData ? e.clipboardData.files : [])];
    if (!files.length) return;
    // (words copied with a picture are pasted too, by the browser; the mere name of a copied file is not)
    const words = e.clipboardData.getData("text/plain").trim();
    if (!words || words === files.map((f) => f.name).join("\n")) e.preventDefault();
    attach(files);
  });
  // (observing, the button Enter presses cannot be pressed: the reason is said all the same)
  msg.addEventListener("keydown", (e) => { if (e.key === "Enter" && e.defaultPrevented && observationBlocked()) sendMessage(); });
  const dropTarget = (node) => live && ($("composer").contains(node) || (Half.root || $("large")).contains(node));
  let over = 0;
  const mark = (on) => { clearTimeout(over); $("composer").classList.toggle("drop", on); if (on) over = setTimeout(() => mark(false), 600); };
  const holdsFiles = (e) => !!e.dataTransfer && [...e.dataTransfer.types].includes("Files");
  document.addEventListener("dragover", (e) => {
    if (!holdsFiles(e)) return;
    e.preventDefault();
    const here = dropTarget(e.target);
    e.dataTransfer.dropEffect = here ? "copy" : "none";
    mark(here);
  });
  document.addEventListener("drop", (e) => {
    if (!holdsFiles(e)) return;
    e.preventDefault();
    mark(false);
    if (dropTarget(e.target)) attach(takesFiles() ? droppedFiles(e.dataTransfer) : [...e.dataTransfer.files]);
  });
  messageChanged();                                                    // (a browser can have put text back into the box)
}

// The message box is as high as its lines. style.css says up to where; past that it scrolls.
function messageRoom() {
  const box = $("message"), frame = $("composer-box");
  frame.style.height = frame.offsetHeight + "px";                       // (measured without moving the stream above it)
  box.style.height = "";
  if (box.value) box.style.height = box.scrollHeight + "px";
  frame.style.height = "";
}

function messageChanged() {
  const text = $("message").value;
  messageRoom();
  $("send").disabled = messagesDisabled() || (observationBlocked() && !commandIn($("message").value)) || !S.info.live || (!S.info.pictures && S.pictures.length > 0)
    || S.reading > 0 || !(text.trim() || S.attachment || S.pictures.length || S.files.length);
}

// "+": what can go with a message, and the commands.
function setupAttach() {
  const from = $("attach"), menu = $("attach-menu"), any = takesFiles();
  $("attach-folder").hidden = !any || !("webkitdirectory" in $("folder"));
  $("attach-commands").hidden = !commandsOn();
  const rows = [...menu.children].filter((row) => !row.hidden);
  if (any) $("files").removeAttribute("accept");
  else if (S.info.files?.why) menu.append(el("div", { class: "small muted", text: S.info.files.why }));
  const show = (open, refocus = true) => { menu.hidden = !open; from.setAttribute("aria-expanded", String(open)); if (open) rows[0].focus(); else if (refocus) from.focus(); };
  from.addEventListener("click", () => show(menu.hidden));
  for (const [id, input] of [["attach-files", "files"], ["attach-photos", "photos"], ["attach-folder", "folder"]]) {
    $(id).addEventListener("click", () => { show(false); $(input).click(); });
    $(input).addEventListener("change", (e) => { const files = [...e.target.files]; e.target.value = ""; attach(files); });
  }
  $("attach-commands").addEventListener("click", () => {
    show(false, false);
    $("message").focus();
    if ($("message").value.trim()) return COMMANDS.help.run();          // (what is typed stays: the list is only shown)
    $("message").value = "/";
    messageChanged();
    return lookForCommand();
  });
  menu.addEventListener("keydown", (e) => {
    const at = rows.indexOf(document.activeElement), to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: rows.length - 1 }[e.key];
    if (to !== undefined) { e.preventDefault(); rows[(to + rows.length) % rows.length].focus(); }
    else if (e.key === "Escape") { e.stopPropagation(); show(false); }
    else if (e.key === "Tab") show(false, false);
  });
  document.addEventListener("click", (e) => { if (!menu.hidden && !menu.contains(e.target) && !from.contains(e.target)) show(false, false); });
}

// Files chosen, dropped or pasted: pictures by their kind, everything else is tried as a text file.
async function attach(files) {
  if (messagesDisabled()) return;
  if (takesFiles()) return attachAny(files);
  const picture = (f) => f.type.startsWith("image/");
  const texts = files.filter((f) => !picture(f));
  S.problems = [];
  S.reading += 1;
  messageChanged();
  try {
    // (the first that can be taken; each of the others is named, with the reason)
    while (texts.length && !await attachText(texts.shift()));
    if (texts.length) S.problems.push(`One text file goes in a message: ${texts.map((f) => f.name).join(", ")} left out.`);
    await addPictures(files.filter(picture));
  } finally { S.reading -= 1; }
  showAttached();
  if (S.attachment) composePreview();
  $("message").focus();
}

// (any kind, where the run has a computer of its own: a promise of them while a dropped folder is read)
async function attachAny(files) {
  S.problems = [];
  S.reading += 1;
  messageChanged();
  try { addFiles((await files).map((one) => (one.file ? one : { file: one, path: one.webkitRelativePath || one.name || "file" }))); } finally { S.reading -= 1; }
  showAttached();
  $("message").focus();
}

const unreadable = (file) => `${file.name || "that file"} could not be read (a folder?) and was left out.`;

async function attachText(file) {
  const limits = S.info.limits;
  if (file.size > limits.text_file_bytes) {
    S.problems.push(`${file.name} is ${num(file.size)} bytes; a text file may be at most ${num(limits.text_file_bytes)} bytes.`);
    return;
  }
  let bytes, text;
  try { bytes = new Uint8Array(await file.arrayBuffer()); }
  catch { S.problems.push(unreadable(file)); return; }
  try { text = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
  catch { S.problems.push(`${file.name} is not a text file (not UTF-8 text). Text files and PNG or JPEG pictures can be attached.`); return; }
  if (text.includes("\u0000")) { S.problems.push(`${file.name} holds binary data. Text files and PNG or JPEG pictures can be attached.`); return; }
  S.attachment = { name: file.name, text, size: file.size };
  return true;
}

// The whole message as the model will get it, worked out by the server (the newest answer counts).
async function composePreview() {
  if (messagesDisabled()) return;
  const asked = ++S.composes;
  S.composed = null;
  if (S.attachment) {
    let res;
    try { res = await post("/api/compose", { text: $("message").value, attachment: S.attachment }, 10000); }
    catch (e) { res = { problem: e.message }; }
    if (asked !== S.composes || !S.attachment) return;
    S.composed = res;
  }
  showWhole();
}

const PNG = [0x89, 0x50, 0x4e, 0x47], JPG = [0xff, 0xd8, 0xff];
async function addPictures(files) {
  const limits = S.info.limits, problems = S.problems;
  for (const f of files) {
    if (S.pictures.length >= limits.pictures) { problems.push(`At most ${limits.pictures} pictures in one message.`); break; }
    if (f.size > limits.picture_bytes) { problems.push(`${f.name || "the picture"} is ${(f.size / 1048576).toFixed(1)} MB; at most ${limits.picture_bytes / 1048576} MB.`); continue; }
    let head;
    try { head = new Uint8Array(await f.slice(0, 4).arrayBuffer()); } catch { problems.push(unreadable(f)); continue; }
    const type = PNG.every((b, i) => head[i] === b) ? "image/png" : JPG.every((b, i) => head[i] === b) ? "image/jpeg" : null;
    if (!type) { problems.push(`${f.name || "that file"} is not a PNG or JPEG picture.`); continue; }
    S.pictures.push({ file: f, type, url: URL.createObjectURL(f), name: f.name || "pasted picture" });
  }
}

const fileSize = (n) => n < 1024 ? `${num(n)} bytes` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`;

// What goes with the message: one chip each, with its name, its size and an x.
function showAttached() {
  const box = $("attached");
  const chip = (first, name, size, remove) => el("div", { class: "chip" }, first,
    el("span", { class: "chip-name", title: name, text: name }), el("span", { class: "muted", text: diskSize(size) }),
    iconButton("close", `Remove ${name}`, () => { remove(); S.problems = []; oldLineGone(); showAttached(); $("message").focus(); }, "quiet small-button"));
  const chips = [];
  if (S.attachment) chips.push(chip(icon("file"), S.attachment.name, S.attachment.size, () => { S.attachment = null; composePreview(); }));
  for (const p of S.pictures) chips.push(chip(
    el("button", { type: "button", class: "thumb", title: "Show it large", onclick: () => enlarge(p.url) }, el("img", { src: p.url, alt: p.name })),
    p.name, p.file.size, () => { URL.revokeObjectURL(p.url); S.pictures = S.pictures.filter((x) => x !== p); }));
  for (const entry of fileEntries(S.files)) chips.push(chip(entry.url ? el("button", { type: "button", class: "thumb", title: "Show it large", onclick: () => enlarge(entry.url) }, el("img", { src: entry.url, alt: entry.name })) : icon(entry.folder ? "folder" : "file"),
    entry.folder ? `${entry.name} (${counted(entry.files.length, "file")})` : entry.name, entry.size, () => { letGo(entry.files); S.files = S.files.filter((one) => !entry.files.includes(one)); }));
  const problems = [...S.problems];
  if (S.pictures.length && !S.info.pictures) problems.unshift("Pictures cannot be sent in this run. Remove them to send the text.");
  box.replaceChildren(...problems.map((p) => el("div", { class: "problem", role: "alert", text: p })), ...chips, el("div", { id: "whole" }));
  box.hidden = !chips.length && !problems.length;
  showWhole();
  if (problems.length) box.scrollTop = 0;
  messageChanged();
}

// With a text file: how long the whole message is, what is wrong with it, and, behind it, its exact words.
function showWhole() {
  const box = $("whole"), res = S.composed;
  if (!box) return;
  if (!S.attachment || !res) return box.replaceChildren();
  const open = !!box.querySelector("details[open]");
  box.replaceChildren(...(res.problem ? [el("div", { class: "problem", text: res.problem })] : []),
    ...(res.message ? [el("details", { open }, el("summary", { text: `What the model sees: ${num(res.chars)} of at most ${num(res.limit)} characters` }),
      el("div", { class: "muted", text: "Exactly this; nothing says who sent it:" }), el("pre", { text: res.message }))] : []));
  return null;
}

function toBase64(file) {
  return new Promise((ok, fail) => {
    const r = new FileReader();
    r.onload = () => ok(String(r.result).split(",", 2)[1]);
    r.onerror = () => fail(new Error("a file could not be read"));
    r.readAsDataURL(file);
  });
}

const NOT_SENT = "Not sent. ";
function sayObserving() {
  $("sent-line").className = "small problem";
  setText("sent-line", NOT_SENT + (S.failures ? "No answer from the PC." : S.observation.enabled ? "Watch only is on. Turn it off on the page of the run, in Run Management, to write." : "Whether Watch only is on is still being looked up. Try again in a moment."));
}

// `asMessage`: the user has said that a text beginning like a command is one to send. What is sent leaves the box at
// once and stands above it until it is delivered, also when it could not be sent.
function sendMessage(asMessage = false) {
  if (messagesDisabled() || !S.info.live) return null;
  const text = $("message").value;
  if (!asMessage && handleCommand(text)) return null;                  // (before anything that holds a message back)
  if (S.reading || (!text.trim() && !S.attachment && !S.pictures.length && !S.files.length)) return null;
  if (observationBlocked()) return sayObserving();
  if (S.pictures.length && !S.info.pictures) return alertLine("Pictures cannot be sent yet. Remove them to send the text.");
  if (S.composed?.problem) return alertLine(S.composed.problem);
  const out = { id: newMessageId(), ts: Date.now() / 1000, text, attachment: S.attachment, pictures: S.pictures, files: S.files, as_message: !!asMessage || !commandsOn() };
  if (document.activeElement === $("send")) $("message").focus();       // (a button switched off loses the keyboard)
  $("message").value = "";
  Object.assign(S, { attachment: null, pictures: [], files: [], composed: null, problems: [] });
  setText("sent-line", "");
  showAttached();
  S.outgoing.push(out);
  if (S.mode === "stream" && S.atEnd) S.stay.set(true);
  const gone = deliver(out);
  keepTextNow();                                                       // (only now that it is kept above the box)
  return gone;
}

// One after the other, so that they arrive in the order they were written.
let sendTurn = Promise.resolve();
function deliver(out) {
  Object.assign(out, { maybe: out.maybe || out.state === "unsure", state: "sending", why: "", asked: false, cancelled: false, going: "" });
  keepOutgoing();
  showWaiting();
  return (sendTurn = sendTurn.then(() => sendOne(out)));
}
async function sendOne(out) {
  S.sending = true;
  try {
    const pictures = [];
    for (const p of out.pictures) pictures.push({ type: p.type, data: await toBase64(p.file), name: p.name });
    if (observationBlocked()) throw new Error("Watch only is on.");        // (switched on while it was made ready)
    if (out.files?.length && !(out.maybe && await thereAlready(out))) await sendFiles(out);
    if (!numbered() && await loadMail() !== false) countBefore(out);        // (without a look nothing is counted: old figures would take another for it)
    out.asked = true;
    keepOutgoing();
    showWaiting();
    const res = await post("/api/send", { text: out.text, attachment: out.attachment, pictures, message_id: out.id, as_message: out.as_message, files: out.files?.length ? out.id : undefined },
      30000 + out.pictures.reduce((n, p) => n + p.file.size, out.attachment ? out.attachment.size : 0) / 50);      // (a slow line: 50 KB a second)
    if (res?.error || !Number.isFinite(res?.sent) || typeof res.file !== "string" || !res.file || res.pictures !== out.pictures.length) throw new Error("Unconfirmed receipt");
    out.state = "sent";
    // (only what went wrong with it is said here; how it stands is seen above the box)
    if (S.info.no_door || res.warning === true) alertLine(res.not_delivered || "");
    letGo([...out.pictures, ...(out.files || [])]);
    await loadMail();
    goneFrom(out);
  } catch (e) {
    const known = !out.asked || e.refused;
    if (known && !out.maybe) out.before = undefined;                      // (it is not there: counted anew when it goes again)
    Object.assign(out, { state: known && !out.maybe ? "failed" : "unsure", why: known ? (out.maybe ? `Perhaps sent the first time. Now: ${e.message}` : `Not sent: ${e.message}`) : e.stalePage ? "Perhaps not sent: this page is out of date. Load it again and look." : "Perhaps not sent: the PC gave no answer." });
    S.mailMark = null;                                                  // (looked at again: it goes from here if it did arrive)
  } finally { S.sending = false; keepOutgoing(); showWaiting(); messageChanged(); }
}
// One with files whose first answer was lost: if the PC has it, nothing of it is sent ahead a second time.
async function thereAlready(out) {
  try { return (await post("/api/send", { text: out.text, attachment: null, pictures: [], message_id: out.id, as_message: out.as_message, files: out.id }, 30000))?.sent > 0; } catch { return false; }
}
// The same number goes with it again, so one that did arrive is not sent twice.
async function sendAgain(out) {
  if (observationBlocked()) return sayObserving();
  if (out.state === "unsure" && !S.info.messages && !await askFirst("It may have arrived. Send it again?", "Send again")) return null;
  return deliver(out);
}

// What was not delivered to the PC yet stays with its run in this browser. (Not its files: they are named.) Another tab
// of this browser keeps its own beside them.
const outgoingHere = new Set();
function keepOutgoing() {
  for (const { id } of S.outgoing) outgoingHere.add(id);
  const own = S.outgoing.filter((out) => out.state !== "sent").map(({ id, ts, text, as_message, state, why, before, after, attachment, pictures, files = [], asked, maybe, lost = [] }) =>
    ({ id, ts, text, as_message, before, after, state: state !== "sending" ? state : asked || maybe || !files.length ? "unsure" : "failed", why: why || (asked || maybe || !files.length ? "Perhaps not sent: the page was closed." : "Not sent: the page was closed."), lost: [...lost, ...[attachment, ...pictures, ...fileEntries(files)].filter(Boolean).map((f) => f.name)] }));
  store.set("outgoing", [...store.get("outgoing", []).filter(({ id }) => !outgoingHere.has(id)), ...own]);
}
function takeOutgoing() {
  if (!canWrite()) return;
  S.outgoing.push(...store.get("outgoing", []).map((out) => ({ ...out, attachment: null, pictures: [], files: [] })));
  keepOutgoing();
  showWaiting();
}
// What is typed in another tab of this browser stands here too, for as long as nothing else was typed here.
function followTyping(e) {
  if (e.key !== store.key("unsent") || !canWrite()) return;
  const text = (kept) => { try { return JSON.parse(kept || '""'); } catch { return null; } };
  if ($("message").value !== text(e.oldValue)) return;
  $("message").value = text(e.newValue) || "";
  messageChanged();
}

// Back into the box, to be changed and sent anew.
function intoBox({ text, attachment = null, pictures = [], files = [] }) {
  const box = $("message");
  box.value = [box.value, text].filter((t) => t.trim()).join("\n\n");
  S.attachment = attachment || S.attachment;
  S.pictures = [...S.pictures, ...pictures];
  S.files = [...S.files, ...files];
  keepText();
  showAttached();
  composePreview();
  box.focus();
}

// (why the last one was not sent: gone once the message is changed)
function oldLineGone() { if (!S.info.no_door) setText("sent-line", ""); }
function alertLine(text) { const l = $("sent-line"); l.className = "small problem"; l.textContent = text; }
