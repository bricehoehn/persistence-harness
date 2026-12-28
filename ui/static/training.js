// History, "Training data": what the run recorded, as files for training a LoRA of the same model outside the
// program. It is counted and made at the PC (ui/training.py), and given to no other device.
"use strict";

const TRAINING = "/api/training", TRAINING_LOOK = 700;
const TRAINING_WORDS = { expired: "The file was removed, as it was not downloaded within 30 minutes. Count again to make a new one.",
  downloaded: "Downloaded. The temporary file on the PC is removed. Count again to make a new one." };

const trainingCounts = (c) => factsTable([["Contexts", num(c.contexts)], ["Replies", num(c.replies)], ["Tool calls", num(c.calls)],
  ["Mistakes that were later fixed", el("span", { class: "with-info" }, num(c.fixes), infoButton("fixed mistakes", "A step that failed, and a later one on the same file or command that ran successfully. " +
    "That does not prove that its answer was right. Where it was not clear that both belong together, it is left out."))]]);

function trainingLeftOut(left) {
  const parts = [left.other_model && counted(left.other_model, "reply of another model", "replies of another model"),
    left.unknown_model && counted(left.unknown_model, "reply whose model is not recorded", "replies whose model is not recorded"),
    left.damaged && counted(left.damaged, "damaged record"),
    left.other_ai && counted(left.other_ai, "part of a reply that repeats another AI's words", "parts of replies that repeat another AI's words")].filter(Boolean);
  return parts.length ? el("p", { class: "small muted", text: `Left out: ${parts.join(", ")}.` }) : null;
}

async function trainingNodes() {
  const now = await api(`${TRAINING}?${fromHere()}`, 20000);
  if (now.waiting || !now.contexts) return [el("p", { class: "muted", text: NOTHING_YET })];
  const said = el("div", { id: "training-said", role: "status" }), shown = el("div", { id: "training-made" });

  const which = el("select", { id: "training-contexts", onchange: changed }, el("option", { value: "all", text: "All" }), el("option", { value: "range", text: "A range" }));
  const number = (id, label, value) => el("input", { id, class: "cloud-number", type: "number", min: 1, step: 1, value, "aria-label": label, onchange: changed });
  const first = number("training-first", "First context", now.first), last = number("training-last", "Last context", now.last);
  const range = el("div", { class: "row", hidden: true }, "from", first, "to", last);
  const model = el("select", { id: "training-model", onchange: changed }, el("option", { value: "now", text: now.model ? `Only ${now.model}` : "Only the model answering now" }), el("option", { value: "all", text: "All models" }));
  if (!now.model) { model.value = "all"; model.disabled = true; }
  const mine = switchField("training-messages", false, changed);
  const other = switchField("training-peer", false, changed);
  const make = el("button", { id: "training-count", type: "submit", class: "primary", text: "Count" });
  const form = el("form", { id: "training-form", onsubmit: (e) => { e.preventDefault(); return begin(); } },
    cloudRow("Contexts", which, { under: range }),
    cloudRow("Replies of", model, { about: "One context can hold replies of more than one model, so each reply is looked at by itself. The model answering now is the one that wrote the newest reply.",
      under: now.model ? null : lineBelow("This archive does not say which model answers now.") }),
    cloudRow("Include my messages to the model", mine, { about: "Off: your messages are left out wherever the model was shown them, also inside the results of tools and in text carried over from an earlier context.",
      under: lineBelow("The model's own replies may still quote your messages, also when this is off.") }),
    now.peer && cloudRow("Include the other AI's texts", other, { about: "Texts that an AI in another harness sent to this one. Off: they are left out wherever the model was shown them. On: they are given only as what a tool gave back, never as this model's own words." }),
    el("div", { class: "row" }, make));

  // What was counted belongs to the choices it was made with.
  function changed() {
    range.hidden = which.value !== "range";
    if (shown.dataset.state === "working") return;
    shown.replaceChildren();
    sayAt(said, "");
  }
  function chosen() {
    const ends = which.value === "range" ? [first, last].map((n) => n.value === "" ? null : Number(n.value)) : [null, null];
    return { first: ends[0], last: ends[1], every_model: model.value === "all", messages: mine.checked, peer: other.checked };
  }
  async function begin() {
    make.disabled = true;
    sayAt(said, "");
    try { show((await post(`${TRAINING}/make`, chosen(), 20000)).made); }
    catch (e) { make.disabled = false; sayAt(said, e.refused ? e.message : "Not confirmed. Open this page again to see how it stands.", true); }
  }
  async function cancel() {
    try { show((await post(`${TRAINING}/cancel`, {}, 10000)).made); sayAt(said, "Cancelled."); }
    catch (e) { sayAt(said, e.message, true); }
  }
  async function again() {
    if (!shown.isConnected) return;                                      // (the page was left: the PC goes on, and it is shown at the next opening)
    try { show((await api(`${TRAINING}?${fromHere()}`, 20000)).made); }
    catch (e) { sayAt(said, `${e.message}. Open this page again to see how it stands.`, true); make.disabled = false; }
  }
  function show(made) {
    shown.dataset.state = made.state;
    make.disabled = made.state === "working";
    if (made.state === "working") {
      shown.replaceChildren(el("p", { text: made.of ? `Reading context ${num(made.done)} of ${num(made.of)}…` : "Reading…" }),
        el("div", { class: "row" }, el("button", { id: "training-cancel", type: "button", text: "Cancel", onclick: cancel })));
      setTimeout(again, TRAINING_LOOK);
    } else if (made.state === "ready") {
      const link = el("a", { id: "training-download", class: "button primary", href: `${TRAINING}/download?number=${made.number}&${fromHere()}`, download: true, text: "Download training data",
        onclick: () => setTimeout(watch, TRAINING_LOOK) });
      shown.replaceChildren(...[trainingCounts(made.counts), trainingLeftOut(made.counts.left_out), made.counts.replies ? el("div", { class: "row" }, link, el("span", { class: "muted", text: `.zip, ${diskSize(made.bytes)}` }))
        : el("p", { text: "There is no reply with these choices, so there is nothing to download." })].filter(Boolean));
    } else if (made.state === "failed") shown.replaceChildren(el("p", { class: "problem", text: made.why }));
    else shown.replaceChildren(...(TRAINING_WORDS[made.state] ? [el("p", { text: TRAINING_WORDS[made.state] })] : []));
  }
  // After the click on the link: until the PC has handed all of it on.
  async function watch() {
    if (!shown.isConnected || shown.dataset.state !== "ready") return;
    const { made } = await api(`${TRAINING}?${fromHere()}`, 20000).catch(() => ({}));
    if (made && made.state !== "ready") show(made); else setTimeout(watch, 3 * TRAINING_LOOK);
  }

  show(now.made);
  return [el("p", { text: "Files made from this run for training a LoRA of the same model, for example in Unsloth. Training happens outside this program. Nothing is uploaded." }),
    form, said, shown,
    el("h3", { text: "What is in the file" }),
    el("ul", {}, el("li", {}, el("strong", { text: "conversations.jsonl" }), ": each context as a conversation, with thinking, tool calls and results. These are far too long to train on directly. They are for review. Pictures are replaced by a short text."),
      el("li", {}, el("strong", { text: "fixes.jsonl" }), ": each step that failed and that a later step fixed, with the error, the thinking in between and the step that ran successfully."),
      el("li", {}, el("strong", { text: "README.txt" }), ": what each file is, the model, the date, your choices and the counts.")),
    el("p", { text: "Private: it holds the text of this run. For you only, not for sharing." }),
    part("Lessons", () => lessonNodes(chosen))];
}

Object.assign(PANELS, { training: () => trainingNodes() });
