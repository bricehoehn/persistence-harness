// What the page says when it cannot reach the PC, or its key or access has ended: what happened, in plain
// words, and what to do. The page itself goes on trying (app.js, view.js).
"use strict";

// The number this browser made up for itself, so that the owner can tell his devices apart.
// It is no key: it opens nothing. Kept in this browser only.
const Visitor = {
  KEY: "window:visitor", id: "",
  fresh() {
    this.id = [...crypto.getRandomValues(new Uint8Array(16))].map((n) => n.toString(16).padStart(2, "0")).join("");
    try { localStorage.setItem(this.KEY, this.id); } catch { /* off: another number for each load */ }
  },
  read() {
    try { this.id = localStorage.getItem(this.KEY) || ""; } catch { /* off */ }
    if (!/^[0-9a-f]{32}$/.test(this.id)) this.fresh();
  },
};
if (globalThis.crypto?.getRandomValues) Visitor.read();

const onThisPC = () => location.hostname === "127.0.0.1";

// The native Mac window uses the private mac_window.py listener. This
// identifies which menu instructions to display, never who may connect.
const macHarnessWindow = () => ["http://127.0.0.1:8771", "http://127.0.0.1:8772"].includes(globalThis.location?.origin)
  && /Macintosh/.test(globalThis.navigator?.userAgent || "");
const reconnectMac = "Save any edits, then choose View → Reconnect to Harness (⌘R). Check the run status before trying again.";

// `error.status`: what the answer's status was, none without an answer. `error.access`: the viewer's own word
// for why there is no access. An answer of the way in between names neither the viewer nor a reason.
function connectionTrouble(error, here = onThisPC(), online = navigator.onLine !== false) {
  const say = (title, words, more = {}) => ({ title, words, ...more });
  const usual = "Open the program the way you usually do, in this browser.";
  if (here && macHarnessWindow() && error.access === "key") {
    return say("The local service restarted", reconnectMac, { now: true });
  }
  switch (error.access) {
    case "key": return say("This page's key has ended", here ? `The program was started again. ${usual} This page then goes on by itself.` : "The program was started again. Load this page again.", { now: true });
    case "device": return say("The PC does not know this device", "It was not added there, or it was removed. Load this page to add it.", { now: true });
    case "view-only": return say("This browser has view-only access now", usual, { now: true });
    case "link": return say("Your access is not known any more", "Ask the owner for a new link.", { now: true });
    case "view-ended": return say("Your view-only access has ended", "The owner ended it. Ask for a new link if you still need one.", { now: true });
    case "view-expired": return say("Your view-only access has ended", "Its end date has passed. Ask the owner for a new link if you still need one.", { now: true });
  }
  if (!error.status) {
    if (here) return say("The program on this PC does not answer", `It is closed or starting again. If it stays so: ${usual.toLowerCase()}`);
    if (!online) return say("This device is offline", "Check its Wi-Fi or mobile connection.");
    return say("The PC cannot be reached", "Check that Tailscale is on, on this device. If it is, the PC may be off, asleep or offline.");
  }
  if (error.status === 403 && !here) return say("The PC refused this device", "Check in Tailscale that this device is signed in with an account that the PC lets in.", { now: true });
  if (error.status === 409) return say("The program shows something else now", here ? "It switched to another run. Use the page that opened then." : "Load this page again.");
  if (error.status === 502 && !here) return say("The PC answers, but its remote entry is off", "It has to be started on the PC.");
  if ([502, 503, 504].includes(error.status)) return say("The PC answers, but the program does not", "It may be starting. If it stays so, load this page again.");
  return say("The program could not answer", "There may be a fault on the PC. Health, Technical details can say more once the page is back.");
}

// The key of this page, or of this browser, is not taken any more. Asking again changes nothing by itself.
const keyEnded = (error) => ["key", "device", "link", "view-only", "view-ended", "view-expired"].includes(error.access);

// Shown after a few failures in a row, so that a short break is no alarm. A clear answer is shown at once.
const TROUBLE_AFTER = 3;
function troubleToShow(error, failures, ...where) {
  const trouble = connectionTrouble(error, ...where);
  return trouble.now || failures >= TROUBLE_AFTER ? trouble : null;
}
