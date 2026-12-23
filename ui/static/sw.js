// What the page does when the PC cannot be reached, as an app on a phone or anywhere else: it shows a page of
// its own that says so. That is all this file does. It stores nothing: no page, no answer of the PC, no
// picture and no key. The page it shows is written into it (the server puts it in), so no store is needed.
// Only the opening of a page is looked at. Everything else, every stop among it, goes to the PC as if this
// file were not there, and is never answered from here.
"use strict";

const PAGE = "{{PAGE}}", CSP = "{{CSP}}";
const WAIT = 20000;                                       // a PC that sleeps can leave a question open for long

self.addEventListener("install", () => self.skipWaiting());
// A new version takes over at once, and whatever any version may have stored goes.
self.addEventListener("activate", (event) => event.waitUntil(
  caches.keys().then((names) => Promise.all(names.map((name) => caches.delete(name)))).then(() => self.clients.claim())));

const away = () => new Response(PAGE, { status: 503, headers: {
  "Content-Type": "text/html; charset=utf-8", "Content-Security-Policy": CSP, "Cache-Control": "no-store",
  "X-Content-Type-Options": "nosniff", "X-Frame-Options": "DENY", "Referrer-Policy": "no-referrer" } });

async function open(request) {
  let timer;
  const late = new Promise((done) => { timer = setTimeout(done, WAIT, null); });
  try {
    const answer = await Promise.race([fetch(request), late]);          // (the request goes on unchanged)
    // 502, 504: the way there answers, and the program behind it does not.
    return answer && answer.status !== 502 && answer.status !== 504 ? answer : away();
  } catch {
    return away();
  } finally {
    clearTimeout(timer);
  }
}

self.addEventListener("fetch", (event) => {
  if (event.request.mode === "navigate" && event.request.method === "GET") event.respondWith(open(event.request));
});
