// The page of a device that was not added yet: sends the code from the PC and a name. The code of the QR picture
// comes behind the # of the address, which no server is sent, and is taken out of the address at once.
"use strict";

const field = (id) => document.getElementById(id);
const given = /^#add=([0-9A-Za-z]{8})$/.exec(location.hash);
if (location.hash) history.replaceState(null, "", "/");
if (given) field("code").value = given[1].replace(/^.{4}/, "$&-");
(given ? field("name") : field("code")).focus();

// An empty box answers with words on this page, not with the browser's own bubble.
field("pair").addEventListener("invalid", (e) => {
  e.preventDefault();
  if (e.target !== field("pair").querySelector(":invalid")) return;              // (the first one alone)
  field("said").textContent = e.target === field("code") ? "Enter the code from the PC." : "Give this device a name.";
  e.target.focus();
}, true);
field("pair").addEventListener("input", () => { field("said").textContent = ""; });

field("pair").addEventListener("submit", async (e) => {
  e.preventDefault();
  field("add").disabled = true;
  field("said").textContent = "";
  try {
    const answer = await fetch("/api/pair", {
      method: "POST", credentials: "same-origin", cache: "no-store", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ code: field("code").value, name: field("name").value.trim() }),
    });
    if (answer.ok) { location.reload(); return; }
    field("said").textContent = (await answer.json().catch(() => ({}))).error || "The PC did not take it. Try again.";
  } catch { field("said").textContent = "No answer from the PC. Try again."; }
  field("add").disabled = false;
});
