// When the PC cannot be reached, another run is shown, or the page has to load itself again.
"use strict";

// ---------------------------------------------------------------- when the PC cannot be reached

// The plain viewer gives each run a page of its own, and the address of the old one goes silent: its last clear answer,
// "moved on", is remembered.
const Moved = {
  trouble(error) {
    if (S.info?.help) return null;                            // (the application's address goes on with every run)
    if (error.status === 409) S.movedOn = true;
    if (error.status || !S.movedOn) return null;
    return { title: "The program shows another run now", words: "This page stays with the old run. Go on in the page that opened then. If it is closed, open the program the way you usually do."
      + (unsentHere() ? " Your unsent message stays in the box below. Copy it to keep it." : "") };
  },
};

const OPENED = "window:opened";              // (written by every page of the viewer as it opens, for the others)

function showConnection(error) {
  if (error?.access === "device") window.Phone?.ended();
  const moved = error && Moved.trouble(error), trouble = moved || (error && troubleToShow(error, S.failures));
  if (!error) S.movedOn = false;
  if (!trouble) { if (!error) $("connection").hidden = true; return; }
  setText("connection-title", trouble.title);
  setText("connection-words", trouble.words);
  setText("connection-last", S.heard ? `Last update ${clock(S.heard)}.` : "");
  $("connection").hidden = false;
}

async function loadAway(lastSeen) {
  const banner = $("away-banner");
  S.awayLoading = true;
  S.away = await initialRead(`/api/away?since=${lastSeen}`, () => {});
  S.awayLoading = false;
  store.set("lastSeen", S.lastId);
  // (one line, and only when there is something to tell: thoughts and steps alone are its ordinary day)
  const many = (n, one, more) => n > 0 && counted(n, one, more), { counts, contexts, alerts } = S.away;
  const news = [many(counts.mail?.n || 0, "message"), many(alerts.filter((a) => !doneStop(a.text)).length, "alert"), many(contexts.length, "new context"), many(counts.notes?.n || 0, "change of its notes", "changes of its notes")].filter(Boolean);
  banner.hidden = !news.length;
  banner.replaceChildren(el("span", { text: `While you were away: ${news.join(", ")}.` }),
    el("button", { type: "button", class: "small-button", text: "Show", onclick: () => { banner.hidden = true; openDrawer("timeline"); } }),
    iconButton("close", "Hide (it stays under History, Timeline)", () => { banner.hidden = true; }, "small-button"));
}

// ---------------------------------------------------------------- the page loads itself again

// The viewer shows another run: nothing of the old one goes on, and the page loads itself again as soon as
// the viewer hands out a page. `back`: the same run, its archive put back to an earlier state.
async function leaveRun(back = false) {
  if (S.left) return;
  keepTextNow();
  S.left = true;
  if (Half.run) return leaveOther(back);
  if (Half.other) Half.other.S.left = true;
  const said = Page.heard, what = back ? "This run was put back to an earlier state." : "The program shows another run now.";
  S.elsewhere = !back;
  sayStopTarget();
  S.goneFrom?.(null);
  for (let wait = 3000; !S.loading; wait = Math.min(30000, wait * 2)) {
    const there = await served();
    // (this page's own run again, from the very start that named another one: they disagree, so no load.
    // From a later start the viewer has come back to it.)
    if (there && (back || !sameRun(Page.run, there.run) || there.start !== said)) {
      // (a switch that was asked for here is no reason to stop loading by itself)
      if (startingNow() || Tab.mayLoad(Date.now())) await loadPage();
      else sayChanged(`${what} Load this page again to see it.`);
      return;
    }
    await pause(wait);
  }
}

// The other of two models is asked for by its number, so only this half ends: the page is loaded again.
function leaveOther(back) {
  S.goneFrom?.(null);
  sayChanged(back ? `${its()} was put back to an earlier state. Load this page again to see it.` : `${its()} is not shown here any more. Load this page again.`);
  if (back) Half.other.loadPage();
}

// An open question about a stop always says where the stop goes now.
function sayStopTarget() {
  if (S.powerKind !== "stop") return;
  setText("power-what", POWER.stop.what());
  offerModel();
  if ($("power-work").textContent !== "What it does now is not known") previewWork("stop");
}

// Every answer names the run the viewer shows: another one, still another one, or this page's own again.
function hearElsewhere(r) {
  const run = r.headers?.get("X-Window-Run");
  if (!run || Half.run) return;
  S.elsewhere = sameRun(Page.run, run) ? false : nameHeard(r) || true;
  sayStopTarget();
}

// A page that has left its run goes on with its poll only while a question about a stop is open, and takes
// nothing from the answer but the run it is of.
async function pollElsewhere() {
  if (S.powerKind !== "stop" || S.polling) return;
  S.polling = true;
  try {
    hearElsewhere(await fetch(`/api/poll?after=${S.lastId}&${fromHere()}`,
      { credentials: "same-origin", cache: "no-store", signal: AbortSignal.timeout(10000) }));
  } catch {
    if (S.elsewhere) S.elsewhere = true;
    sayStopTarget();
  } finally { S.polling = false; }
}

// The viewer was started again, perhaps with other files: the page goes on until a calm moment.
function pageChanged() {
  if (S.outdated === Page.heard || S.left || Half.run) return;
  S.outdated = Page.heard;
}

// Looked at after a poll only. One try for each start: a page and answers that disagree are left to the owner.
async function loadWhenCalm() {
  if (S.loading || S.tried === S.outdated || S.asking || !calm()) return;
  S.asking = true;
  const there = await served();
  S.asking = false;
  if (!there || S.left || !calm()) return;
  S.tried = S.outdated;
  if (there.start === S.outdated && sameRun(Page.run, there.run) && Tab.mayLoad(Date.now())) await loadPage();
  else sayChanged("The program was started again. Load this page again when it suits you.");
}

function sayChanged(words) { setText("changed-words", words); $("changed").hidden = false; }

const showing = (node) => node.getClientRects().length > 0;
const calmHere = () => !(S.powerKind || S.sending || S.reading || S.normal || (S.urgent && !S.urgent.finished) || S.pcBusy || S.checkpointBusy || unsentHere());
function calm() {
  const at = document.activeElement;
  return !(!Halves.parts().every((half) => half.calmHere()) || S.markOpen || hasEdits() || startingNow() ||
    !$("overlay").hidden || (at?.matches("input[type=text], input[type=search], textarea") && at.value) || typedElsewhere().length ||
    [...document.querySelectorAll("[id$='-confirm'], .checkpoint-ask, #approval-panel")].some(showing) ||
    performance.now() - S.touched < 3000);
}
const inBox = () => !!($("message").value.trim() || S.attachment || S.pictures.length || S.files.length || dictating());
// (what stands above the box is kept by itself, but its files are not: so no load without being asked)
const unsentHere = () => inBox() || S.outgoing.length > 0;

// What the viewer's page is loaded with now; null while the viewer is away or something else answers.
async function served(signal = AbortSignal.timeout(10000)) {
  try {
    const r = await fetch("/", { credentials: "same-origin", cache: "no-store", redirect: "error", signal });
    const html = r.ok ? await r.text() : "", of = (name) => new RegExp(`<meta name="window-${name}" content="([^"]*)">`).exec(html)?.[1];
    return of("token") && of("run") ? { token: of("token"), run: of("run"), start: of("start") } : null;
  } catch { return null; }
}

async function newKey(signal) {
  const there = await served(signal);
  if (!there || there.token === TOKEN) return false;
  TOKEN = there.token;
  return true;
}

// A question about a stop, or a stop not yet answered for: a change of the run takes neither away.
const stopHere = () => ["stop", "emergency"].includes(S.powerKind) || S.normal?.kind === "stop" || !!(S.urgent && !S.urgent.finished);
const stopOpen = () => Halves.parts().some((half) => half.stopHere());
const busyHere = () => stopOpen() || performance.now() - S.touched < 1500;

// Loads the page again, by itself never under the owner's hands. What was not sent or saved is kept in this tab.
// The old page lives until the new one answers, seconds on a slow line: so the words are taken once more as it
// goes, and whatever the owner does before that calls the load off (`S.callOff`).
async function loadPage(asked = false) {
  if (S.loading) return;
  S.loading = true;
  const later = () => { S.loading = false; S.tried = null; };           // (still this run: at the next calm moment)
  for (;; asked = false) {
    if (!asked && (busyHere() || !await served())) {
      if (!S.left) return later();
      await pause(1000);
      continue;
    }
    const halves = Halves.parts();
    await Promise.race([Promise.allSettled(halves.flatMap((half) => [...half.S.unanswered])), pause(5000)]);
    await pause(0);                                                     // (an answer that came is dealt with first)
    const pictures = await Promise.all(halves.map((half) => half.picturesRead())), others = Tab.get("kept", []);
    if (!asked && S.left && busyHere()) continue;
    const keep = () => halves.every((half, i) => half.keepUnsent(pictures[i], i ? Tab.get("kept", []) : others));
    if (!keep() && !S.notKept) {
      S.notKept = true;
      S.loading = false;
      return sayChanged("This browser could not keep your unsent text. Copy it, then load the page again.");
    }
    const going = () => { if (keep()) for (const half of halves) half.$("message").value = ""; };            // (and no browser puts it back into the new page)
    removeEventListener("beforeunload", warnDraft);
    addEventListener("pagehide", going);
    const calledOff = new Promise((done) => { S.callOff = () => {
      S.callOff = null;
      stop();
      removeEventListener("pagehide", going);
      if (hasEdits()) addEventListener("beforeunload", warnDraft);
      Tab.set("kept", others);
      Tab.take("place"); Tab.take("placeOther");
      done();
    }; });
    location.reload();
    await calledOff;
    if (!S.left) return later();
  }
}

async function loadByHand() {
  if (await served()) await loadPage(true);
  else sayChanged("No answer from the PC. Nothing was reloaded.");
}

async function picturesRead() {
  return Promise.all(S.pictures.map(async (p) => ({ name: p.name, type: p.type, data: await toBase64(p.file).catch(() => "") })));
}

// What was typed into a field of no editor that watches its own changes (rememberEdit), and is still there.
const typedInto = new Set(), watched = new WeakSet();
function typedElsewhere() {
  const gone = (n) => { for (let p = n; p && p !== $("panel"); p = p.parentNode) if (p.hidden || watched.has(p)) return true; return false; };
  return [...typedInto].filter((n) => n.isConnected && n.value.trim() && !gone(n));
}

function fieldName(n) {
  const words = [...(n.labels?.[0]?.childNodes || [])].filter((c) => c !== n).map((c) => c.textContent.trim()).find(Boolean);  // (what follows explains it)
  return words || n.getAttribute("aria-label") || "Text";
}

// (nothing is waited for in here: it runs once more as the page goes)
function keepUnsent(pictures, others) {
  const unread = pictures.filter((p) => !p.data).map((p) => p.name);
  // (a page that saves by itself names what is wrong on it, or half typed)
  const open = new Set([...openEditors(), $("panel").firstElementChild].filter((form) => form && (form.unsaved || openEditors().includes(form))));
  const fields = [...open].flatMap((form) => form.unsaved?.() || [...form.querySelectorAll("textarea, input[type=text], input[type=number], input[type=datetime-local], select")]);
  const notes = Half.run ? [] : [...new Set([...fields, ...typedElsewhere().filter((n) => n.type !== "search")])].filter((n) => n.value.trim())
    .map((n) => ({ what: fieldName(n), text: n.selectedOptions?.[0]?.textContent || n.value }));
  Tab.set(Half.run ? "placeOther" : "place", { run: Page.run, view: S.view, operations: S.operations,
    page: $("drawer").hidden || Half.run ? null : S.tab, half: Halves.pages.place, about: aboutRun(),
    item: S.stay && !(S.stay.on && atNewest()) ? topNode()?.parentNode._item?.id : null });
  if (!(inBox() || notes.length)) { Tab.set("kept", others); return true; }
  return Tab.keep(unsentNow(pictures.filter((p) => p.data), unread, notes), others);
}

const unsentNow = (pictures, lost, notes) => ({ run: Page.run, name: S.info?.name || "", text: $("message").value,
  attachment: S.attachment, pictures, lost: [...lost, ...fileEntries(S.files).map((entry) => entry.name)], notes });

// However else the page goes, a reload by the owner above all, his unsent message is kept in this tab. (A picture
// cannot be read in that moment: it is named, to be attached again.)
function keepMessage() {
  let before = null;
  addEventListener("pagehide", () => {
    if (S.callOff || !canWrite() || !inBox()) return;               // (loadPage keeps it itself)
    before = Tab.get("kept", []);
    Tab.keep(unsentNow([], S.pictures.map((p) => p.name), []), before);
  });
  // (the very same page comes back, with the message still in its box)
  // (of two models each takes back its own)
  const back = () => (!Half.whose ? before : Tab.get("kept", []).filter((k) => !sameRun(k.run, Page.run) || before.some((b) => JSON.stringify(b) === JSON.stringify(k))));
  addEventListener("pageshow", (e) => { if (e.persisted && before) Tab.set("kept", back()); before = null; });
}

// The run whose settings are open. (One that is being made has got its own number meanwhile.)
function aboutRun() {
  const id = $("run-page")?.about;
  return id && id === S.startAsked && S.starting ? S.starting.id : id;
}

// Its page stands there from the first moment, not the Live view before it.
function holdPage(tab) {
  delete document.documentElement.dataset.over;
  S.tab = tab;
  $("drawer").hidden = false;
  $("large").inert = true;
  currentPage(document.querySelector(`#sidebar [data-place="${placeOf(tab)}"]`));
  setText("drawer-title", PLACES[placeOf(tab)].title);
}

// After the load: the same view and page, and in the same run the same place. What a start or stop said stays
// under Technical details with the name of its run, and at the top only if it was about the run shown here.
function resumePlace(place) {
  if (!place) return loadNewest();
  const same = sameRun(place.run, Page.run), here = (o) => o.run === S.info.name && (same || o.other);
  // (a stop that failed, had no answer or went to another run is said on the page of any run)
  const told = (o) => here(o) || (o.kind !== "start" && (!o.done || o.problem || o.other));
  if (same && place.item) jumpTo(place.item); else loadNewest();
  S.operations = (place.operations || []).map((o) => ({ ...o, ...(!o.done && { problem: true, summary: `${o.summary} Outcome unknown` }) }))
    .map((o) => (here(o) || o.summary.includes(o.run) ? o : { ...o, summary: `${o.summary} · ${o.run}` }));
  const last = S.operations.find(told);
  if (last && Date.now() / 1000 - last.time < 120) setPowerLine(last, last.problem, last.summary, true);
  if (place.page) Trail.open(place);
}

const canWrite = () => S.info.live && !messagesDisabled();
function showKept() {
  // (what was written for another run waits there until that run is open again; only words of a form are shown elsewhere)
  const all = Tab.get("kept", []).filter((k) => sameRun(k.run, Page.run) || (k.notes.length && !Half.run)), mine = all.filter((k) => sameRun(k.run, Page.run)), own = mine.length === 1 && mine[0];
  // (only the page was loaded again: the message goes on where it was)
  if (own && !own.notes.length && canWrite() && !inBox()) return useKept(own);
  if (!mine.length && canWrite() && !inBox()) takeKeptText();
  $("kept").hidden = !all.length;
  if (messagesDisabled()) $("dock").hidden = !all.length && !$("message").value;
  $("kept").replaceChildren(...all.map((kept) => {
    const files = [kept.attachment, ...kept.pictures].filter(Boolean).map((f) => f.name);
    const title = sameRun(kept.run, Page.run) ? "Not sent before this page was loaded again" : `Written for ${kept.name ? `“${kept.name}”` : "another run"}, not for this run`;
    return el("div", { class: "kept" }, el("strong", { text: title }),
      kept.text.trim() && el("pre", { text: kept.text }),
      files.length > 0 && el("div", { text: `Attached: ${files.join(", ")}` }),
      kept.lost.length > 0 && el("div", { class: "problem", text: `Could not be kept, attach again: ${kept.lost.join(", ")}` }),
      ...kept.notes.map((n) => el("div", {}, `Not saved: ${n.what}`, el("pre", { text: n.text }))),
      el("div", { class: "row" },
        canWrite() && (kept.text.trim() || files.length > 0) && el("button", { type: "button", text: "Put in message box", onclick: () => useKept(kept) }),
        el("button", { type: "button", text: "Discard", onclick: async () => { if (await askFirst("Discard this unsent text?", "Discard")) dropKept(kept); } })));
  }));
}

function dropKept(kept, rest = []) {
  const same = JSON.stringify(kept);
  Tab.set("kept", Tab.get("kept", []).flatMap((k) => (JSON.stringify(k) === same ? rest : [k])));
  try { localStorage.removeItem(`window:run:${kept.run}:unsent`); } catch { /* off */ }      // (the same text, kept a second time)
  showKept();
}

// Only fills the message box. Sending stays the owner's own step.
function useKept(kept) {
  const box = $("message"), problems = kept.lost.map((name) => `${name} could not be kept. Attach it again.`);
  box.value = [box.value, kept.text].filter((t) => t.trim()).join("\n\n");
  if (kept.attachment && S.attachment) problems.push(`One text file goes in a message: ${kept.attachment.name} left out.`);
  else S.attachment = kept.attachment || S.attachment;
  for (const { name, type, data } of kept.pictures) {
    const file = new File([Uint8Array.from(atob(data), (c) => c.charCodeAt(0))], name, { type });
    if (S.pictures.length < S.info.limits.pictures) S.pictures.push({ file, type, url: URL.createObjectURL(file), name });
    else problems.push(`At most ${S.info.limits.pictures} pictures in one message: ${name} left out.`);
  }
  S.problems = problems;
  dropKept(kept, kept.notes.length ? [{ ...kept, text: "", attachment: null, pictures: [], lost: [] }] : []);   // (those stay to be copied)
  showAttached();
  composePreview();
}
