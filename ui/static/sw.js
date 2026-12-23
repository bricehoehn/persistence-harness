// The worker of the page, as an app on a phone or anywhere else. It does two things. When the PC cannot be reached it
// shows a page of its own that says so. And it shows a notification when the PC sends word: that word is empty, so
// what it is about is asked of the PC itself (app/push.py). It stores nothing: no page, no answer of the PC, no
// picture and no key. The page it shows is written into it (the server puts it in), so no store is needed.
// Of what the page asks for, only the opening of a page is looked at. Everything else, every stop among it, goes to
// the PC as if this file were not there, and is never answered from here.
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

// ---- notifications (switched on in Settings, for each device)

const UNKNOWN = { title: "Something new", text: "Open the page to see it." };   // (the PC cannot be asked just now)

async function news() {
  const late = new AbortController(), timer = setTimeout(() => late.abort(), 8000);
  try {
    const answer = await fetch("/api/notices/last", { credentials: "same-origin", cache: "no-store", signal: late.signal });
    const said = answer.ok ? await answer.json() : UNKNOWN;
    return said.title ? said : UNKNOWN;
  } catch {
    return UNKNOWN;
  } finally {
    clearTimeout(timer);
  }
}

// (Each word from the PC must show something: a browser ends the notifications of a page that stays silent.)
self.addEventListener("push", (event) => event.waitUntil(news().then(({ title, text }) =>
  self.registration.showNotification(title, { body: text, tag: "news", renotify: true, icon: "/static/icon-192.png" }))));

self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(self.clients.matchAll({ type: "window" }).then((open) => open.length ? open[0].focus() : self.clients.openWindow("/")));
});
