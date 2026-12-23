// The internet of the run's own computer, on or off, on the page of the run (/api/internet).
"use strict";

// "Not confirmed" after switching off counts as open, so it is said as a warning and never shown as off.
function internetRow() {
  const words = el("div", { id: "internet-words", class: "small muted", role: "status" });
  const toggle = el("input", { id: "run-internet", type: "checkbox", role: "switch", disabled: true, onchange: () => change(toggle.checked) });
  const row = el("div", { class: "setting run-row", id: "row-internet" }, el("span", { class: "with-info" }, el("label", { for: toggle.id, text: "Internet" }),
    infoButton("the internet of its computer", "Off cuts at once what is open: a download in its computer breaks off. It can be switched at any time, also while the run works or is stopped.")), toggle, words);
  let asked = 0;
  function show(now) {
    row.hidden = now.has === false;
    toggle.checked = now.on === true;
    toggle.disabled = now.state === "switching";
    say(now.words, now.state === "not confirmed");
    clearTimeout(asked);
    asked = setTimeout(read, now.state === "switching" ? 1000 : 5000);          // (another device may have switched it)
  }
  function say(text, problem) {
    words.className = problem ? "small problem" : "small muted";
    if (words.textContent !== (text || "")) words.textContent = text || "";
  }
  async function read() {
    if (!row.isConnected) return;
    try { show(await api("/api/internet", 10000)); }
    catch (e) { say(`How its internet stands is not known now: ${e.message}`, true); asked = setTimeout(read, 5000); }
  }
  async function change(on) {
    clearTimeout(asked);
    toggle.disabled = true;
    say(on ? "Switching on…" : "Switching off…");
    try { show(await post("/api/internet", { on }, 20000)); }
    catch (e) {
      toggle.checked = !on;
      toggle.disabled = false;
      say(e.refused || e.answer ? e.message : `No answer from the PC. ${on ? "" : "It may still be on. "}Looking again…`, true);
      asked = setTimeout(read, e.refused ? 5000 : 1000);
    }
  }
  asked = setTimeout(read, 0);                              // (once it stands on the page)
  return row;
}
