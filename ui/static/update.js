// A new version of the program (app/updates.py). While there is one, the notice stands on every open page of the owner;
// followAsks (remote.js) brings how it stands every few seconds. Settings, Application has the switch and the look by hand.
"use strict";

const UPDATE = "/api/app/update";
const ANSWER_MS = 20_000;                                         // (then the notice is drawn new, with buttons that work)
let updateShown = "";

const stopsFirst = (run) => run ? `${run} is stopped and saved first. You start it again yourself afterwards.` : "The program closes for a moment and opens again. Your runs and settings stay.";
const UPDATE_WORDS = {
  offer: ({ version, run, words }) => [`Version ${version} is available`, [words, stopsFirst(run)].filter(Boolean).join(" ")],
  loading: ({ version }) => [`Version ${version} is being downloaded`, ""],
  stopping: ({ run }) => [`${run || "The run"} is being stopped and saved`, "This can take a few minutes. Then the new version is installed."],
  installing: ({ version }) => [`Version ${version} is being installed`, "The program closes for a moment and opens again."],
  failed: ({ version, words, run }) => [`Version ${version} was not installed`, [words, run && `If you try again, ${stopsFirst(run)}`].filter(Boolean).join(" ")],
};

// `now`: how it stands, or null. The run named here is the one a yes counts for, and no other.
function updateNode(now, answer) {
  const [title, words] = UPDATE_WORDS[now.state](now), asks = now.state === "offer" || now.state === "failed";
  const button = (text, act, main) => el("button", { type: "button", class: `small-button${main ? " primary" : ""}`, text, onclick: () => answer(act, now.run) });
  // (how far it is stands for the eye only: read out at each step it would never be quiet)
  return el("div", { class: "facts device-ask", role: "group", "aria-label": title }, el("div", {}, el("strong", { text: title }), words && el("div", { text: words }),
    now.state === "loading" && el("div", { class: "small muted", "aria-hidden": "true", text: `${now.percent} % of ${diskSize(now.bytes)}` }),
    now.state === "loading" && el("progress", { max: 100, value: now.percent, "aria-label": "Download of the new version" }),
    asks && now.notes && el("details", {}, el("summary", { text: "What is new" }), el("div", { class: "small notes", text: now.notes }))),
  asks && el("div", { class: "row" }, button(now.state === "offer" ? "Later" : "Close", "later"), button(now.state === "offer" ? "Update now" : "Try again", "now", true)));
}

// While the program is away for the installing nothing is heard, and the last words stay.
function showUpdate(now) {
  if (now && !UPDATE_WORDS[now.state]) now = null;
  const key = now ? JSON.stringify(now) : "", box = $("update-news");
  if (key === updateShown) return;
  updateShown = key;
  const open = box.querySelector("details")?.open;
  box.replaceChildren(...(now ? [updateNode(now, answerUpdate)] : []));
  if (open && box.querySelector("details")) box.querySelector("details").open = true;
  box.hidden = !now;
}

async function answerUpdate(act, run) {
  const box = $("update-news"), buttons = box.querySelectorAll("button");
  for (const button of buttons) button.disabled = true;
  try {
    await post(UPDATE, { act, ...(act === "now" ? { run } : {}) }, 20000);
    const was = updateShown;
    setTimeout(() => { if (updateShown === was) updateShown = " "; }, ANSWER_MS);
  } catch (e) {
    box.querySelector(".problem")?.remove();
    box.append(el("div", { class: "problem", text: e.status ? e.message : "No answer from the PC. Try again." }));
    for (const button of buttons) button.disabled = false;
  }
}

// In Settings. What it finds is offered by the notice, as always.
function checkButton(say) {
  const button = el("button", { id: "app-look", type: "button", text: "Check now", "aria-label": "Check for a new version now", onclick: async () => {
    const tell = (words, problem) => say(words, problem, button.closest(".setting"));
    button.disabled = true;
    tell("Checking…");
    try {
      let now = await post(UPDATE, { act: "look" }, 20000);
      for (let turns = 0; !now.update && !now.said && turns < 45; turns++) { await pause(2000); now = await api(UPDATE, 10000); }
      showUpdate(now.update);
      if (now.update) tell(now.update.state === "offer" ? `Version ${now.update.version} is available.` : "");
      else tell(now.said || "No answer came. Try again.", !now.said);
    } catch (e) { tell(e.status ? e.message : "No answer from the PC. Try again.", true); }
    button.disabled = false;
  } });
  return button;
}
