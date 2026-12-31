// The reply being written, as it comes.
"use strict";

// ---------------------------------------------------------------- the entry being written

// A reply being written (/api/live): its thinking, then what it says after it, each the newest entry
// of the stream, growing at its end. Once the archive has the item, the same entry becomes that
// item (`adopted`): nothing is drawn a second time.
const LIVE_GROUP = { thinking: "thinking", text: "wrote", call: "did" };
const HOLD_SECONDS = 50;
const pause = (ms) => new Promise((r) => setTimeout(r, ms));

function newReply(line) {
  const part = (kind) => ({ kind, group: LIVE_GROUP[kind], raw: "", entry: null, pre: null, done: false });
  return { reply: line.reply, began: line.began || line.now / 1000, next: 0, ended: false, polls: 0,
           player: new Player(), seen: {}, parts: { thinking: part("thinking"), text: part("text"), call: part("call") } };
}

// One element for each line of the text: only the last one is laid out again as it grows, and
// what stands there is never touched (a selection in it stays).
function grow(pre, text) {
  text.split("\n").forEach((line, i) => {
    if (i || !pre.lastChild) pre.append(el("div", { class: "ln" }, document.createTextNode("")));
    if (line) pre.lastChild.lastChild.appendData(line);
  });
}

function drawPart(reply, part) {
  if (part.entry || part.done || !part.raw.trim() || !atNewest() || !shows(part)) return;
  const pre = el("pre", { class: "live-text" });
  grow(pre, part.raw);
  // (a step being written is one line like those that are done: a click shows it as it grows)
  const node = part.kind === "call" ? el("details", { class: "steps live" }, el("summary", {}, el("span", { class: "steps-words", text: "Writing the next step…" })), el("div", { class: "steps-list" }, pre))
    : el("div", { class: `item live g-${part.group}` }, headNode({ ts: reply.began, group: part.group }), el("div", { class: "body" }, pre));
  part.entry = el("div", { class: "entry" }, node);
  part.entry._live = part;
  part.pre = pre;
  entries().append(part.entry);
  showComing();
}

function drawLive() {
  dropLiveNodes();
  for (const r of S.replies) for (const p of Object.values(r.parts)) drawPart(r, p);
  S.stay.pin();
}

function dropLiveNodes() {
  for (const r of S.replies) for (const p of Object.values(r.parts)) { if (p.entry) p.entry.remove(); p.entry = null; }
}

function write(reply, out) {
  for (const [kind, text] of out) {
    const part = reply.parts[kind];
    part.raw += text;
    if (part.entry) grow(part.pre, text); else drawPart(reply, part);
  }
  if (out.length) S.stay.pin();
}

// The item of a finished reply takes over the entry it was written in, where it stands. True: it
// is in the stream (or left out by the filter) and needs no entry of its own.
function adopted(item) {
  if (item.kind === "action" || item.kind === "cut_reply") {       // (a call as it was written: its item says it better)
    const r = [...S.broken, ...S.replies].find((x) => x.parts.call.raw && !x.parts.call.done && item.ts >= x.began - 1 &&
      (item.kind === "cut_reply" || x.parts.call.raw.startsWith(item.tool + " ")));
    if (r) {
      if (r.player.waiting) write(r, r.player.rest());
      r.parts.call.done = item.taken = true;
      if (r.parts.call.entry) r.parts.call.entry.remove();
      r.parts.call.entry = null;
    }
  }
  if (item.kind !== "thought" && item.kind !== "cut_reply") return false;
  const same = (a, b) => !!a && !!b && (a.startsWith(b) || b.startsWith(a));
  for (const r of S.replies) {
    const { thinking, text } = r.parts;
    const part = item.kind === "cut_reply" ? (thinking.raw && !thinking.done ? thinking : text)
               : item.group === "thinking" ? thinking : text;
    if (part.done || item.ts < r.began - 1) continue;
    if (r.player.waiting && same(part.raw, item.text)) write(r, r.player.rest());
    if (!same(part.raw, item.text)) continue;
    part.done = true;
    if (item.kind === "cut_reply" && text !== part) {   // (one item holds both)
      text.done = true;
      if (text.entry) text.entry.remove();
      text.entry = null;
    }
    const entry = part.entry;
    part.entry = null;
    if (!entry) return false;
    if (!shows(item)) { entry.remove(); return true; }
    // Preserve archive order when identical text in quick replies matched a later entry.
    if (entry !== firstLive()) {
      entry.remove();
      return false;
    }
    if (item.text.length > part.raw.length) { grow(part.pre, item.text.slice(part.raw.length)); part.raw = item.text; }
    if (part.raw !== item.text && (!item.cut || [...part.raw].length !== item.length || part.gap)) {
      entry.remove();
      return false;
    }
    item.text = part.raw;
    item.cut = false;
    let prev = entry.previousElementSibling;
    while (prev && !prev._item) prev = prev.previousElementSibling;
    const node = entry.lastElementChild;
    node.className = `item g-${item.group} k-${item.kind}`;
    node.dataset.id = item.id;
    const head = headNode(item);
    node.firstElementChild.replaceWith(head);
    if (item.text.length > 1500 || item.cut) {
      const btn = el("button", { class: "more", type: "button", text: "fold" });
      btn.addEventListener("click", () => keepPlace(() => { part.pre.parentNode.replaceWith(folded(item, 14)); btn.remove(); }));
      head.insertBefore(btn, head.querySelector(".num"));
    }
    delete entry._live;
    entry._item = entry._end = item;
    entry.prepend(...dividers(prev ? prev._end : null, item));
    return true;
  }
  // (one called broken off that the archive got after all: its entry goes, the item comes as any other)
  for (const r of S.broken) for (const p of Object.values(r.parts)) {
    if (p.entry && p.kind !== "call" && item.ts >= r.began - 1 && same(p.raw, item.text)) { p.entry.remove(); p.entry = null; }
  }
  return false;
}

// Replies that are over go from the list once the archive has them. One the archive never got (the
// model server went away in the middle of it) stays readable, and says so.
function settleReplies() {
  S.replies = S.replies.filter((r) => {
    if (!r.ended || r.player.waiting) return true;
    const open = Object.values(r.parts).filter((p) => p.raw.trim() && !p.done);
    if (!open.length) return false;
    if (++r.polls < 4) return true;
    for (const p of open) if (p.entry) {
      // (a short reply can be in the archive before the page has its words: its items stand there already)
      const there = [...entries().children].slice(-60).flatMap((e) => e._steps?.items || e._item || []).some((item) => p.kind === "call"
        ? item.kind === "action" && !item.taken && item.ts >= r.began - 1 && p.raw.startsWith(item.tool + " ")
        : item.kind === "thought" && item.ts >= r.began - 1 && p.raw.startsWith(item.text));
      if (there) { p.entry.remove(); p.entry = null; continue; }
      const said = p.entry.querySelector(p.kind === "call" ? ".steps-words" : ".num");
      said.classList.add("lost");
      said.textContent = p.kind === "call" ? "A step that was not finished, not saved" : "Interrupted, not saved";
      p.entry.lastElementChild.classList.remove("live");
      delete p.entry._live;                             // (what comes now stands below it)
    }
    S.broken = [...S.broken, r].slice(-5);
    return false;
  });
}

function endReply(r) {
  if (r.ended) return;
  r.ended = true;
  setTimeout(poll, 120);                         // (its items are in the archive a moment later)
}

// The piece file may stop mid-reply. Reuse the live entry only when the
// fallback tail overlaps text already received.
function continueTail(r, line) {
  if (!line.tail || !line.live || !r || r.ended || r.reply === line.reply) return;
  write(r, r.player.rest());
  for (const kind of ["thinking", "text"]) {
    const have = r.parts[kind].raw, tail = line.tail[kind];
    if (!have || !tail || !(tail.startsWith(have) || tail.includes(have.slice(-200)))) continue;
    r.reply = line.reply;
    r.next = 0;
    r.seen = { thinking: r.parts.thinking.raw, text: r.parts.text.raw };
    return;
  }
}

function onLive(line) {
  const local = performance.now();
  let r = S.replies[S.replies.length - 1];
  continueTail(r, line);
  if (line.reply && (!r || r.reply !== line.reply)) {
    if (!line.live) { if (r && line.over) endReply(r); return; }
    if (r) { write(r, r.player.rest()); endReply(r); }
    r = newReply(line);
    S.replies.push(r);
    // What was written before the page looked is there at once; from then on it flows.
    const pieces = line.pieces || [], old = pieces.filter((p) => p[1] < line.now - 2000);
    write(r, old.map(([kind, , text]) => [kind, text]));
    line.pieces = pieces.slice(old.length);
  }
  if (!r || r.ended) return;
  if (line.reply === r.reply) {
    if (line.next) r.next = line.next;
    if (line.pieces?.length) S.wroteAt = line.pieces.at(-1)[1] / 1000;
    if (line.pieces && line.pieces.length) r.player.take(line.pieces, line.now, local);
    if (line.tail) takeTail(r, line, local);
  }
  if (line.over && !line.live) endReply(r);                    // (only when it is known: silence is no end)
  if (r.player.waiting) play();
}

// A harness that offers only the end of the reply, twice a second: what is new in it.
function takeTail(r, line, local) {
  for (const kind of ["thinking", "text"]) {
    const tail = line.tail[kind] || "", have = r.seen[kind] || "";
    if (!tail || tail === have) continue;
    S.wroteAt = line.now / 1000;
    let from = tail.startsWith(have) ? have.length : -1;
    if (from < 0) {
      const end = have.slice(-200), at = tail.lastIndexOf(end);
      if (at >= 0) from = at + end.length;
    }
    if (from < 0) r.parts[kind].gap = true;
    r.player.take([[kind, line.now, from < 0 ? "\n[…]\n" + tail : tail.slice(from), 500]], line.now, local);
    r.seen[kind] = tail;
  }
}

function play() {
  if (S.playing) return;
  S.playing = true;
  const frame = () => {
    let more = false;
    for (const r of S.replies) { write(r, r.player.step(performance.now())); more = more || r.player.waiting; }
    if (more) requestAnimationFrame(frame);
    else { S.playing = false; heldItems(); }
  };
  requestAnimationFrame(frame);
}

// New items wait (at most a second and a half) until the end of the reply they belong to has appeared.
function heldItems(items) {
  if (items && items.length) { if (!S.held.length) S.heldSince = performance.now(); S.held.push(...items); }
  if (!S.held.length) return;
  const r = S.replies[0];
  if (r && S.replies.length === 1 && r.player.waiting && !document.hidden && !Half.hidden && performance.now() - S.heldSince < 1500) return;
  onNewItems(S.held.splice(0));
  if (S.waitsForHeld) { S.waitsForHeld = false; showWaiting(); }
}

// One answer that stays open and brings each piece as it comes; where something on the way holds
// the answer back until it is whole, short looks instead.
async function liveLoop() {
  for (;;) {
    if (document.hidden || Half.hidden || S.shut) { await pause(1000); continue; }
    const r = S.replies[S.replies.length - 1];
    const from = (r && !r.ended ? `reply=${encodeURIComponent(r.reply)}&from=${r.next}` : "reply=&from=0") + `&${fromHere()}`;
    const stop = new AbortController();
    let first = 0;
    try {
      if (S.shortLooks) {
        const line = await api(`/api/live?${from}`, 10000);
        onLive(line);
        await pause(line.live ? 120 : 500);
        continue;
      }
      first = setTimeout(() => { S.shortLooks = true; stop.abort(); }, 4000);
      const answer = await ask(`/api/live?${from}&hold=${HOLD_SECONDS}`, { signal: stop.signal });
      if (!answer.ok || !answer.body) throw new Error("no live words");
      const reader = answer.body.getReader(), words = new TextDecoder();
      let rest = "", least = Infinity, late = 0, heard = false;
      for (;;) {
        const { done, value } = await reader.read();
        if (done || S.left) break;
        clearTimeout(first);
        first = setTimeout(() => stop.abort(), 12000);  // (a line comes every 5 seconds at least)
        heard = true;
        rest += words.decode(value, { stream: true });
        const lines = rest.split("\n");
        rest = lines.pop();
        for (const text of lines) {
          const line = JSON.parse(text), took = Date.now() - line.now;
          least = Math.min(least, took);
          if (took - least > 1500 && ++late > 20) { S.shortLooks = true; stop.abort(); }
          onLive(line);
        }
        if (document.hidden || Half.hidden) stop.abort();
      }
      if (S.left) stop.abort();
      if (!heard) await pause(1000);
    } catch { await pause(500); }
    clearTimeout(first);
  }
}
