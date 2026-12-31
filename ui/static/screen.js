// Live view: Messages or Screen, and the picture of the model's screen.
"use strict";

// (a run without a computer of its own has no screen to look at)
const hasScreen = () => S.info.live && S.info.world === "vm";

function showView(view) {
  if (view !== "screen" || !hasScreen()) view = "stream";
  S.view = view;
  store.set("view", view);
  for (const b of document.querySelectorAll("#views button")) {
    const on = b.dataset.view === view;
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;
    $(`view-${b.dataset.view}`).classList.toggle("off", !on);
  }
  for (const id of ["stream-tools", "filter-box"]) $(id).hidden = view !== "stream";
  $("screen-time").hidden = view !== "screen";
  if (view === "screen" && S.screenNow) S.screenNow();
  if (Half.other?.S.ready && Half.other.S.view !== view) Half.other.showView(view);      // (one choice for both of two models)
}

let screenUrl = null;
async function screenLoop() {
  if (!S.info.live) return;
  if (S.info.world !== "vm") return;
  for (;;) {
    let wait = 1000;
    if (document.hidden || Half.hidden || S.shut) wait = 1000;
    else if (S.view !== "screen") wait = 5000;        // (asked for only while it is looked at)
    else {
      const stop = new AbortController(), late = setTimeout(() => stop.abort(), 10000);
      try {
        const r = await ask(`/api/screen?${fromHere()}`, { signal: stop.signal });
        if (r.ok && (r.headers.get("Content-Type") || "").startsWith("image/png")) {
          const blob = await r.blob();
          const url = URL.createObjectURL(blob);
          $("screen-img").src = url;
          if (S.largeScreen) { $("overlay-img").src = url; $("overlay-img").hidden = false; }
          if (screenUrl) URL.revokeObjectURL(screenUrl);
          screenUrl = url;
          $("screen-img").hidden = false; $("screen-words").hidden = true;
          const ts = parseFloat(r.headers.get("X-Screen-Time"));
          setText("screen-time", isFinite(ts) ? `Picture of ${clock(ts)}` : "");
        } else {
          const body = await r.json().catch(() => ({}));
          $("screen-img").hidden = true; $("screen-words").hidden = false;
          // ("off" only when its computer was found not running; why there is no picture otherwise is in the hint)
          $("screen-words").title = body.words || body.error || "";
          setText("screen-words", body.screen === "off" ? "Its computer is off."
                                  : "No picture at the moment. Trying again…");
          setText("screen-time", "");
          if (S.largeScreen) $("overlay-img").hidden = true;
          wait = 3000;
        }
        if (S.largeScreen) largeScreenWords();
      } catch {
        $("screen-img").hidden = true; $("screen-words").hidden = false;
        setText("screen-words", "No picture at the moment. Trying again…");
        setText("screen-time", "");
        if (S.largeScreen) { $("overlay-img").hidden = true; largeScreenWords(); }
        wait = 5000;
      } finally { clearTimeout(late); }
    }
    await Promise.race([pause(wait), new Promise((r) => { S.screenNow = r; })]);
  }
}
