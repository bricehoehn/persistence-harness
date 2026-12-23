// The page as an app on a phone, a tablet or a Mac: the offline page (sw.js), how to add the page, and what
// goes when the PC ends this device. Nothing of a run is stored by any of it.
"use strict";

var Phone = {                                             // (var: the other scripts ask for window.Phone)
  installed: navigator.standalone === true || !!globalThis.matchMedia?.("(display-mode: standalone)").matches,
  offer: null,                                            // Chrome's and Edge's own question, kept for the button
  over: false,
  atPC: () => location.hostname === "127.0.0.1",

  // (not at the PC: its window shows its own faults, and "the PC cannot be reached" would be wrong there)
  register() { if (!this.atPC()) navigator.serviceWorker?.register("/sw.js", { updateViaCache: "none" }).catch(() => {}); },

  steps(agent = navigator.userAgent, touches = navigator.maxTouchPoints) {
    if (/iPhone|iPad|iPod/.test(agent) || (/Macintosh/.test(agent) && touches > 1)) return "In Safari, tap Share, then “Add to Home Screen”. " +
      "Open it from the new icon. It keeps its own key, so add it once more there with a new code from the PC.";
    if (/Android|Chrome\/|Edg\//.test(agent)) return "Choose “Install app” or “Add to Home screen” in the browser’s menu. Where an Install button shows here, it does the same.";
    if (/Safari\//.test(agent) && /Macintosh/.test(agent)) return "In Safari, choose File, then “Add to Dock”. If the app asks, add it with a new code from the PC.";
    return "This browser cannot add a page as an app. Keep a bookmark instead.";
  },

  // For the Settings of an added device (app.js). At the PC the program has a window of its own.
  nodes() {
    if (this.atPC()) return [];
    const words = el("p", { id: "phone-app", class: "small", text: this.installed ? "This page is open as an app." : this.steps() });
    const button = el("button", { id: "phone-install", type: "button", text: "Install", onclick: async () => {
      const offer = this.offer;
      this.offer = null;
      button.hidden = true;
      try { await offer?.prompt(); } catch { /* asked already */ }
    } });
    button.hidden = this.installed || !this.offer;
    return [el("h3", {}, "App on this device", infoButton("the app on this device",
      "The app is this same page, opened from an icon. It stores nothing of a run on the device: without the PC it only says that the PC cannot be reached. Removing the device on the PC clears it.")),
      words, el("div", { class: "row" }, button)];
  },

  // The PC does not know this device any more: nothing of the run stays on the screen or in the browser, and
  // the page that the PC shows to a stranger takes its place.
  ended() {
    if (this.over || this.atPC()) return;
    this.over = true;
    document.title = "";
    document.documentElement.style.display = "none";                    // (hidden at once; the loading below drops it)
    for (const name of ["localStorage", "sessionStorage"]) try { globalThis[name].clear(); } catch { /* off */ }
    try { Storage.prototype.setItem = () => {}; } catch { /* (the page that goes would write an unsent message again) */ }
    const gone = Promise.allSettled([
      navigator.serviceWorker?.getRegistrations().then((all) => Promise.all(all.map((one) => one.unregister()))),
      globalThis.caches?.keys().then((names) => Promise.all(names.map((name) => caches.delete(name))))]);
    Promise.race([gone, new Promise((done) => setTimeout(done, 1000))]).then(() => location.replace("/"));
  },

  // The bar of the phone takes the page's colour, also when light or dark is chosen on the page.
  colour() {
    const colour = getComputedStyle(document.documentElement).getPropertyValue("--bg").trim();
    let meta = document.querySelector('meta[name="theme-color"]');
    if (!meta) document.head.append(meta = Object.assign(document.createElement("meta"), { name: "theme-color" }));
    if (colour) meta.content = colour;
  },

  // An app on a home screen has no button of the browser to load the page again.
  reload() {
    for (const id of ["connection", "view-trouble"]) document.getElementById(id)?.append(Object.assign(document.createElement("button"),
      { type: "button", className: "small-button", textContent: "Load again", onclick: () => location.reload() }));
  },
};

addEventListener("beforeinstallprompt", (event) => {
  event.preventDefault();
  Phone.offer = event;
  const button = document.getElementById("phone-install");
  if (button) button.hidden = false;
});
document.addEventListener("appearance", () => Phone.colour());
Phone.colour();
if (Phone.installed) Phone.reload();
if (document.getElementById("view-main")) Phone.register();          // (the owner's page asks app.js, in the application only)
