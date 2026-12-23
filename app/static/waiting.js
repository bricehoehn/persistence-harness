// The page that stands in while the run's page is away. The run may work all the same, so it can be stopped from
// here. It loads itself again until the real page is back, but never while a stop is asked for or followed.
"use strict";

const part = (id) => document.getElementById(id);
const KEY = document.querySelector('meta[name="window-token"]').content;
let busy = false;

async function ask(path) {
  const answer = await fetch(path, { method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Window-Token": KEY }, body: JSON.stringify({ machine: true }) });
  const said = await answer.json();
  if (!answer.ok) throw Error(said.error || "");
  return said;
}

function question(open) {
  busy = open;
  part("ask").hidden = !open;
  part("stop").hidden = open;
  (open ? part("no") : part("stop")).focus();
}

async function stop() {
  busy = true;
  part("ask").hidden = true;
  part("said").textContent = "Stopping…";
  let path = "/api/power/stop";
  for (;;) {
    try {
      const now = await ask(path);
      part("said").textContent = now.done ? (now.ok ? "The run and its machine are stopped." : `Not confirmed. ${now.lines.join(" ")}`) : "Stopping…";
      if (now.done) break;
      path = "/api/power/stop-progress";
    } catch (e) {
      part("said").textContent = `Not confirmed. ${e.message || "No answer from the PC."}`;
      break;
    }
    await new Promise((done) => setTimeout(done, 2000));
  }
  // (what came of it stays readable for a while)
  setTimeout(() => location.reload(), 20000);
}

part("stop").addEventListener("click", () => question(true));
part("no").addEventListener("click", () => question(false));
part("yes").addEventListener("click", stop);
setInterval(() => { if (!busy) location.reload(); }, 3000);
