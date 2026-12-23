// The page that stands in while the run's page is away. The run may work all the same, so it can be stopped from
// here. It loads itself again until the real page is back, but never while a stop is asked for or followed. After a
// while it says that something is wrong, and what can be done.
"use strict";

const part = (id) => document.getElementById(id);
const KEY = document.querySelector('meta[name="window-token"]').content;
const STOPS = {
  stop: { path: "/api/power/stop", name: "Stop", going: "Stopping…", done: "Stopped and saved.", lost: "No answer from the PC.",
    question: "The run is stopped and saved, and its computer is shut down. You can go on later." },
  emergency: { path: "/api/power/emergency", name: "Emergency stop", going: "Emergency stop…", done: "Everything is stopped.",
    lost: "No answer from the PC. Use Emergency stop at the PC: right-click the icon beside the clock.",
    question: "Every run on this PC is ended at once, without saving first. To end one properly, use Stop." },
};
let busy = false, asked = null, working = false, turn = 0;

async function ask(path, body = { machine: true }) {
  const answer = await fetch(path, { method: "POST", credentials: "same-origin", cache: "no-store",
    headers: { "Content-Type": "application/json", "X-Window-Token": KEY }, body: JSON.stringify(body) });
  const said = await answer.json();
  if (!answer.ok) throw Error(said.error || "");
  return said;
}

function question(which) {
  asked = which;
  part("ask").hidden = !which;
  part("stops").hidden = Boolean(which);
  if (which) {
    part("question").textContent = STOPS[which].question;
    part("yes").textContent = STOPS[which].name;
  }
  part(which ? "no" : "stop").focus();
}

// An emergency stop can be asked for while an ordinary one goes on: what is said is of the later one.
async function stop({ path, going, done, lost }) {
  const mine = turn += 1;
  working = true;
  question(null);
  const say = (words) => { if (mine === turn) part("said").textContent = words; };
  say(going);
  // (the host does it itself: the page server that was asked for this page did not answer)
  for (let next = `${path}?beside`; mine === turn; next = `${path}-progress`) {
    try {
      const now = await ask(next);
      say(now.done ? (now.ok ? done : `Not confirmed. ${now.lines.join(" ")}`) : going);
      if (now.done) break;
    } catch (e) {
      say(`Not confirmed. ${e instanceof TypeError ? lost : e.message || lost}`);
      break;
    }
    await new Promise((later) => setTimeout(later, 2000));
  }
  // (what came of it stays readable for a while)
  setTimeout(() => { if (mine === turn) working = false; }, 20000);
}

if (part("title").dataset.late === "yes") {
  document.title = part("title").textContent = "The page does not open";
  part("late").hidden = false;
}
part("again").addEventListener("click", async () => {
  part("again").disabled = true;
  part("said").textContent = "Looking again…";
  try { await ask("/api/app/retry", {}); } catch { /* the page says how it stands when it is loaded again */ }
});

// ---- another run, while this one cannot be opened

function choice(name, act) {
  const button = document.createElement("button");
  button.type = "button";
  button.textContent = name;
  button.addEventListener("click", act);
  return button;
}

async function open(id) {
  part("runs").hidden = true;
  part("said").textContent = "Opening…";
  try { await ask("/api/app/other-run", { id }); } catch (e) { part("said").textContent = e.message || "No answer from the PC."; }
  setTimeout(() => { busy = false; }, 4000);
}

part("other").addEventListener("click", async () => {
  busy = true;
  part("said").textContent = "";
  try {
    const answer = await fetch("/api/app/other-run", { credentials: "same-origin", cache: "no-store" });
    const said = await answer.json();
    if (!answer.ok) throw Error(said.error);
    if (!said.runs.length) throw Error("There is no other run that can be opened.");
    part("runs").replaceChildren(...said.runs.map(({ id, name }) => choice(name, () => open(id))), choice("Cancel", () => { part("runs").hidden = true; busy = false; }));
    part("runs").hidden = false;
  } catch (e) {
    part("said").textContent = e.message || "No answer from the PC.";
    setTimeout(() => { busy = false; }, 4000);
  }
});

part("stop").addEventListener("click", () => question("stop"));
part("emergency").addEventListener("click", () => question("emergency"));
part("no").addEventListener("click", () => question(null));
part("yes").addEventListener("click", () => stop(STOPS[asked]));
setInterval(() => { if (!busy && !asked && !working) location.reload(); }, 3000);
