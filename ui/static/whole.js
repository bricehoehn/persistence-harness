// Whether every file of the page came. The browser drops a request now and then: the page then loads itself again, a few
// times at most, and does not start half. (The first file it loads, and it uses no other: any of them can be the lost one.)
"use strict";

globalThis.Whole = { missing: "" };
{
  const KEY = "window:loads", WAITS = [300, 1000, 3000];
  const wait = (ms) => new Promise((done) => setTimeout(done, ms));

  async function loadAgain(file) {
    try {
      for (let n; (n = Number(sessionStorage.getItem(KEY))) < WAITS.length;) {
        sessionStorage.setItem(KEY, n + 1);                  // (kept by the tab: a page that loads anew counts on)
        await wait(WAITS[n]);
        if (await fetch(file, { cache: "reload" }).then((r) => r.ok, () => false)) return location.reload();
      }
    } catch { /* nothing can be kept here: loading by itself could go on for ever */ }
    if (document.body) sayIt(); else addEventListener("DOMContentLoaded", sayIt);
  }

  function sayIt() {
    const node = (tag, own, ...inside) => { const made = Object.assign(document.createElement(tag), own); made.append(...inside); return made; };
    const app = document.querySelector('meta[name="window-app"]');         // (none on the page for viewing, which stops nothing)
    const stops = !app ? "" : app.content ? " On the PC, Stop and Emergency stop at the program's icon beside the clock work without this page."
      : " On the PC, “Stop the model” and “Emergency stop” in the program's folder work without this page.";
    delete document.documentElement.dataset.loading;
    document.body.replaceChildren(node("div", { className: "trouble", role: "alert" },
      node("div", {}, node("strong", { textContent: "This page did not load completely." }), node("span", { textContent: `A part of it did not come from the PC.${stops}` })),
      node("button", { type: "button", className: "small-button", textContent: "Load again", onclick: () => { forget(); location.reload(); } })));
  }
  function forget() { try { sessionStorage.removeItem(KEY); } catch { /* off */ } }

  addEventListener("error", ({ target }) => {
    const file = target?.tagName === "SCRIPT" ? target.src : target?.rel === "stylesheet" ? target.href : "";
    if (!file || Whole.missing) return;
    Whole.missing = file;
    loadAgain(file);
  }, true);                                                                // (a file that did not come tells it on its way down only)
  addEventListener("load", () => {
    if (Whole.missing) return;
    forget();
    delete document.documentElement.dataset.loading;                       // (a fault in a script never leaves it empty)
  });
  // (nothing of the page works before its files are there, so it does not show half until then: app.js)
  if (document.querySelector('meta[name="window-app"]')) document.documentElement.dataset.loading = "";
}
