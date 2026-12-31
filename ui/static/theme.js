// The preferences of this device, kept in this browser: how the page looks and what it tells of.
// Loaded before anything is drawn, so the page never shows in another look first. Nothing of it goes
// to the server.
"use strict";

const Device = {
  KEY: "window:device", OLD: "window:appearance", FORMAT: "owner-page-preferences", MOST_BYTES: 2048,
  // each preference: what it may be, the default first
  ALLOWED: { theme: ["system", "light", "dark"], size: ["standard", "small", "large", "largest"], width: ["standard", "wide", "full"], density: ["comfortable", "compact"],
             notify: [false, true], messages: [true, false], alerts: [true, false],
             quiet: [0, 5, 10, 15, 30, 60, 120, 240], repeats: [false, true],         // (quiet: minutes, 0 is off)
             commands: [true, false] },
  dark: matchMedia("(prefers-color-scheme: dark)"),
  values: {}, saved: {}, kept: true,
  around: (change) => change(),                       // (the page keeps the reader's place around a change)
  shown() {},                                         // (its open Settings mark what is chosen now)
  allowed(key, value) { return Object.hasOwn(this.ALLOWED, key) && this.ALLOWED[key].includes(value); },
  defaults(keys = Object.keys(this.ALLOWED)) { return Object.fromEntries(keys.map((key) => [key, this.ALLOWED[key][0]])); },
  read() {
    let saved = null;
    this.values = this.defaults();
    try {
      const theme = localStorage.getItem(this.OLD);   // (where the theme alone was kept before)
      if (this.allowed("theme", theme)) this.values.theme = theme;
      saved = JSON.parse(localStorage.getItem(this.KEY));
    } catch { /* off or damaged: the defaults */ }
    this.saved = Object.fromEntries(Object.entries(saved && typeof saved === "object" ? saved : {}).filter(([key, value]) => this.allowed(key, value)));
    Object.assign(this.values, this.saved);
    this.show();
  },
  set(changes) {
    Object.assign(this.values, changes);
    this.saved = { ...this.values };
    try { localStorage.setItem(this.KEY, JSON.stringify(this.values)); this.kept = true; } catch { this.kept = false; }
    this.show();
  },
  show() {
    const { theme, size, width, density } = this.values, root = document.documentElement;
    const shown = theme === "system" ? (this.dark.matches ? "dark" : "light") : theme;
    this.around(() => Object.assign(root.dataset, { theme: shown, size, width, density }));
    document.querySelector('meta[name="color-scheme"]').content = shown;
    this.shown();
    document.dispatchEvent(new Event("appearance"));
  },
  exported() { return JSON.stringify({ format: this.FORMAT, version: 1, preferences: this.values }, null, 2) + "\n"; },
  // The preferences of an exported file, or null unless every part of it is exactly as exported() writes it.
  imported(text) {
    const same = (found, keys) => !!found && typeof found === "object" && !Array.isArray(found) &&
      Object.keys(found).sort().join() === [...keys].sort().join();
    let file;
    try { file = JSON.parse(text); } catch { return null; }
    if (!same(file, ["format", "version", "preferences"]) || file.format !== this.FORMAT || file.version !== 1) return null;
    for (const later of [["width"], ["width", "commands"]])                   // (made before there were these)
      if (same(file.preferences, Object.keys(this.ALLOWED).filter((key) => !later.includes(key)))) Object.assign(file.preferences, this.defaults(later));
    if (!same(file.preferences, Object.keys(this.ALLOWED))) return null;
    return Object.entries(file.preferences).every(([key, value]) => this.allowed(key, value)) ? file.preferences : null;
  },
};

Device.read();
// (a page that is loaded again over another page than the Live view does not show that one first: holdPage)
try { if ((JSON.parse(sessionStorage.getItem("window:place")) || history.state)?.page) document.documentElement.dataset.over = "page"; } catch { /* off */ }
Device.dark.addEventListener("change", () => Device.show());
addEventListener("storage", (e) => { if (e.key === Device.KEY) Device.read(); });             // (chosen in another tab)
