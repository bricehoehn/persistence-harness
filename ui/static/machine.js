// Settings, Environment: the machine of this run, its processors, memory and disk. Until the first start they can
// be chosen, where the PC allows it; the PC checks and saves (ui/machine.py). Read when the page is opened.
"use strict";

const machineGb = (mb) => `${num(Math.round(mb / 1024 * 100) / 100)} GB`;
const DISK_USED = { this: "This run", other: "Another run", none: "No run yet" };

async function machinePage() {
  const asked = `/api/machine?${fromHere()}`;
  const page = el("div", { id: "machine-page" }), said = el("div", { id: "machine-said", role: "status" }), shown = el("div");
  const say = (words, problem) => sayAt(said, words, problem);
  const show = ({ machine }) => shown.replaceChildren(...(machine ? machineNodes(machine, save) : [el("p", { text: "This run has no machine." })]));
  let busy = false;

  async function save(body) {
    if (busy) return null;
    busy = true;
    say("Saving…");
    const form = shown.querySelector("form"), focusAgain = holdFocus(form), fields = [...form.querySelectorAll("input"), ...form.querySelectorAll("button")];
    for (const field of fields) field.disabled = true;
    try {
      const now = await post("/api/machine", body, 30000);
      rememberEdit(null, "machine");
      show(now);
      say("Saved.");
    } catch (e) {
      for (const field of fields) field.disabled = false;
      const words = e.refused || e.status === 503 ? e.message : "Not confirmed. Open this page again to see how it stands.";
      say(words, true);
      if (e.status !== 409) return focusAgain();
      // What was typed stays, in a new form beside the state as it is now.
      try { show(await api(asked, 30000)); say(words, true); } catch { focusAgain(); }
    } finally { busy = false; }
    return null;
  }
  show(await api(asked, 30000));
  page.append(el("button", { type: "button", class: "quiet", text: "Back to Settings", onclick: () => openDrawer("settings") }), shown, said);
  return [page];
}

function machineNodes(m, save) {
  const own = (key, words) => !m.read ? "Not available" : m.resources ? words(m.resources[key])
    : m.standard ? `${words(m.standard[key])}, the standard of this PC` : "Standard of this PC, number not recorded";
  const fixed = !m.fixed ? "Not yet. A choice is fixed at the first start" : !m.read ? "Not available"
    : m.resources ? "Yes, since the first start" : "No number was fixed at the first start";
  if (!m.revision) rememberEdit(null, "machine");
  return [el("h3", {}, "Machine", infoButton("the machine", "The virtual machine the model works in. It has a disk of its own. " +
    "Processors and memory are chosen before the first start of the run and stay the same after it. The disk size is what it takes up on this PC now.")),
  factsTable([["Processors", own("cpus", num)], ["Memory", own("memory_mb", machineGb)], ["Fixed", fixed],
    ["Disk", `${m.disk.name}, ${m.disk.bytes === null ? "size not available" : diskSize(m.disk.bytes)}`],
    ["Disk belongs to", m.disk.assigned ? "This run only" : "Not confirmed"],
    ["Disk last used by", DISK_USED[m.disk.last_used_by] || "Not available"]]),
  ...m.problems.map((text) => el("p", { class: "problem", text })),
  ...(S.info.afar && !m.fixed ? [el("p", { class: "muted", text: "Processors and memory can only be chosen at the PC." })]
    : m.revision ? [machineForm(m, save)] : m.fixed || m.problems.length ? []
    : [el("p", { class: "muted", text: "Processors and memory cannot be chosen in this window." })])];
}

function machineForm(m, save) {
  const { least, most, cpus: all, free_mb: free, kept_mb: kept } = m.host, now = m.resources || m.standard;
  const first = now ? [String(now.cpus), String(now.memory_mb / 1024)] : ["", ""], typed = S.machineEditor?.typed() || first;
  const field = (id, low, high, step, value) => el("input", { id, type: "number", required: true, min: low, max: high, step, value });
  const cpus = field("machine-cpus", least.cpus, most.cpus, 1, typed[0]);
  const memory = field("machine-memory", least.memory_mb / 1024, most.memory_mb / 1024, "any", typed[1]);
  const button = el("button", { id: "machine-save", type: "submit", class: "primary", text: "Save" });
  const form = el("form", { id: "machine-form", class: "draft-page", autocomplete: "off", oninput: changed, onsubmit: (e) => {
    e.preventDefault();
    if (button.disabled || !form.reportValidity()) return null;
    return save({ revision: m.revision, cpus: Number(cpus.value), memory_mb: Math.round(Number(memory.value) * 1024) });
  } },
  el("label", {}, "Processors", cpus, el("span", { class: "muted", text: all === null ? "The processors of this PC could not be read."
    : `${num(least.cpus)} to ${num(most.cpus)}. This PC has ${num(all)}, and one is kept free.` })),
  el("div", { class: "with-info" }, el("label", {}, "Memory (GB)", memory, el("span", { class: "muted", text: `${num(least.memory_mb / 1024)} to ${num(most.memory_mb / 1024)}. ` +
    (free === null ? "The free memory of this PC could not be read." : `${machineGb(free)} is free on this PC now.`) })),
  infoButton("the memory of the machine", `A start needs this much free memory and ${machineGb(kept)} more, which stays free for this PC. This is checked again at the start.`)),
  el("div", { class: "row" }, button, m.resources && el("button", { id: "machine-standard", type: "button", text: "Use the standard of this PC",
    onclick: () => save({ revision: m.revision, restore_default: true }) })));
  form.typed = () => [cpus.value, memory.value];
  function changed() {
    const dirty = cpus.value !== first[0] || memory.value !== first[1];
    button.disabled = !dirty;
    rememberEdit(dirty ? form : null, "machine");
  }
  changed();
  return form;
}
