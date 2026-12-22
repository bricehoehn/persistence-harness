// Which run and start of the viewer this page was loaded with, and what one tab keeps while the
// page loads itself again because one of them changed. app.js puts it to work.
"use strict";

const loadedWith = (name) => document.querySelector(`meta[name="window-${name}"]`).content || "";

// Whether a page loaded with the run `earlier` belongs to `later` too: the same run, or the same
// folder from before its run began (ui/identity.py).
function sameRun(earlier, later) {
  return !earlier || earlier === later || (!earlier.includes("-") && later.startsWith(`${earlier}-`));
}

const Page = {
  run: loadedWith("run"), start: loadedWith("start"),
  heard: "",                                    // the start another answer named last
  // What an answer says has changed: "run", "page" (another start: other files perhaps, another key) or nothing.
  // An answer that names no run says nothing: it did not come from the viewer, or not for this reader.
  hear(run, start) {
    if (!run) return null;
    this.heard = start;
    if (!sameRun(this.run, run)) return "run";
    this.run = run;
    return start === this.start ? null : "page";
  },
};

// What this tab alone keeps, only as long as it is open.
const Tab = {
  MOST: 3, WITHIN: 300_000,
  get(key, none) { try { return JSON.parse(sessionStorage.getItem(`window:${key}`)) ?? none; } catch { return none; } },
  set(key, value) { try { sessionStorage.setItem(`window:${key}`, JSON.stringify(value)); return true; } catch { return false; } },
  take(key) { const value = this.get(key, null); try { sessionStorage.removeItem(`window:${key}`); } catch { /* off */ } return value; },
  // Whether the page may load itself again without being asked. Where that cannot be counted, never.
  mayLoad(now) {
    const loads = this.get("loads", []).filter((at) => at <= now && now - at < this.WITHIN);
    return loads.length < this.MOST && this.set("loads", [...loads, now]);
  },
  // An unsent message beside `others`, whole if the browser has the room; what had to be left out is named in `lost`.
  keep(message, others = this.get("kept", [])) {
    while (!this.set("kept", [...others, message])) {
      const largest = message.pictures.reduce((a, b) => (a && a.data.length >= b.data.length ? a : b), null);
      if (largest) message.pictures = message.pictures.filter((p) => p !== largest);
      else if (!message.attachment) return false;
      message.lost.push((largest || message.attachment).name);
      if (!largest) message.attachment = null;
    }
    return true;
  },
};
