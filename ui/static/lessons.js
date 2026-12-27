// On "Training data": lessons drafted by the run's own model server from the fixed mistakes, and what the owner
// decides on each (ui/lessons.py). Nothing is approved by itself.
"use strict";

const LESSONS = "/api/training/lessons", LESSON_LOOK = 1000;
const LESSON_SHOWN = { open: "To decide", approved: "Approved", rejected: "Rejected" };
const LESSON_FILES = { training: "messages.jsonl", held: "held-out.jsonl" };

const evidencePart = (title, text) => text ? [el("strong", { class: "small", text: title }), el("pre", { tabindex: 0, "aria-label": title, text })] : [];

function lessonFlags(one) {
  const about = (one.counted ? "" : "about ") + counted(one.tokens, "token") + (one.counted ? "" : " (an estimate)");
  return [el("div", { class: "small muted", text: `${about}${one.edited ? ", changed by you" : ""}${one.decision === "approved" ? `, goes into ${LESSON_FILES[one.side]}` : ""}` }),
    one.long && el("div", { class: "problem small", text: "Long: over 1,024 tokens." }),
    one.like.length > 0 && el("div", { class: "problem small", text: `Nearly the same as ${one.like.length > 1 ? "lessons" : "lesson"} ${one.like.join(", ")}.` }),
    one.mistake_in_answer && el("div", { class: "problem small", text: `The answer still holds ${one.mistake_in_answer}. Take it out before you approve.` })].filter(Boolean);
}

// `decided`: is told of each saved decision.
function lessonCard(one, decided) {
  const said = el("div", { role: "status" }), flags = el("div"), buttons = el("div", { class: "row" });
  const field = (name, title, rows) => el("textarea", { id: `lesson-${one.id}-${name}`, rows, maxlength: 40000, "aria-label": `${title} of lesson ${one.id}`, onchange: () => save(one.decision === "approved" ? "open" : one.decision) });
  const task = field("task", "Task", 5), answer = field("answer", "Answer", 9), seen = one.evidence;
  let turn = Promise.resolve();
  // One after the other: leaving a field saves it, and the click that left it may be a decision.
  const save = (decision) => (turn = turn.then(() => send(decision)));
  async function send(decision) {
    if (decision === one.decision && task.value === one.task && answer.value === one.answer) return;
    const before = one.decision;
    try { one = (await post(`${LESSONS}/decide`, { id: one.id, revision: one.revision, decision, task: task.value, answer: answer.value }, 20000)).lesson; }
    catch (e) { return sayAt(said, e.refused ? e.message : "Not confirmed. Open this page again to see how it stands.", true); }
    sayAt(said, one.decision !== before ? { open: "To be decided again.", approved: "Approved.", rejected: "Rejected." }[one.decision] : "Your change is saved.");
    draw();
    decided();
  }
  function draw() {
    flags.replaceChildren(...lessonFlags(one));
    const button = (decision, text, primary) => el("button", { type: "button", class: primary ? "primary" : null, text, "aria-label": `${text} lesson ${one.id}`, onclick: () => save(decision) });
    buttons.replaceChildren(...[one.decision !== "approved" && button("approved", "Approve", true), one.decision !== "rejected" && button("rejected", "Reject"),
      one.decision !== "open" && button("open", "Decide later")].filter(Boolean));
  }
  task.value = one.task;
  answer.value = one.answer;
  draw();
  return el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: `Lesson ${one.id}` }), el("span", { class: "small muted", text: `Context ${num(seen.context)}, items ${seen.items.failed_call} to ${seen.items.result}` })),
    el("div", { class: "lesson" },
      el("div", {}, el("strong", { text: "What it was made from" }), el("div", { class: "small", text: `The mistake: ${one.mistake}` }),
        ...evidencePart("Failed call", seen.failed_call), ...evidencePart(`Error (${seen.why_failed})`, seen.error), ...evidencePart("Done in between", seen.calls_between.join("\n\n")),
        ...evidencePart("Working call", seen.working_call), ...evidencePart(`Result (${seen.outcome})`, seen.result)),
      el("div", {}, el("strong", { text: "The lesson" }), el("label", { class: "small", for: task.id, text: "Task" }), task, el("label", { class: "small", for: answer.id, text: "Answer" }), answer, flags, buttons, said)));
}

// `chosen`: the choices at the top of the page.
async function lessonNodes(chosen) {
  const said = el("div", { id: "lessons-said", role: "status" }), job = el("div", { id: "lessons-job" }), files = el("div"), list = el("ul", { class: "cards" }), more = el("div", { class: "row" });
  const find = el("button", { id: "lessons-find", type: "button", text: "Find lessons", onclick: () => ask("find", chosen()) });
  const which = el("select", { id: "lessons-shown", "aria-label": "Lessons shown", onchange: () => fill() }, ...Object.entries(LESSON_SHOWN).map(([value, text]) => el("option", { value, text })));
  const under = el("div", {}, el("div", { class: "row" }, el("label", { for: which.id, text: "Shown" }), which), list, more);
  let working = false, drafts = -1, filled = 0, timer = 0;

  async function ask(what, body) {
    find.disabled = true;
    sayAt(said, "");
    try { show(await post(`${LESSONS}/${what}`, body, 20000)); }
    catch (e) { find.disabled = false; sayAt(said, e.refused ? e.message : "Not confirmed. Open this page again to see how it stands.", true); }
  }
  async function look() {
    if (!job.isConnected) return;                                        // (the page was left: the PC goes on)
    try { show(await api(`${LESSONS}?${fromHere()}`, 20000)); }
    catch (e) { sayAt(said, `${e.message}. Open this page again to see how it stands.`, true); }
  }
  function show(now) {
    const { counts, job: at } = now, all = counts.open + counts.approved + counts.rejected;
    const was = working;
    working = at.state === "working";
    find.disabled = working || !!now.why_not;
    const line = working ? (at.of == null ? "Reading the fixed mistakes…" : `Asking about ${num(at.done + 1)} of ${num(at.of)}…`)
      : at.state === "done" ? (at.of ? "Done." : "There is no fixed mistake with these choices that was not asked about yet.") : at.why || "";
    const rest = [counts.waiting && !working && `${counted(counts.waiting, "fixed mistake")} not asked about yet. "Find lessons" goes on there`,
      counts.none && `No useful lesson in ${num(counts.none)}`, counts.failed && `${counted(counts.failed, "answer")} could not be read and ${counts.failed > 1 ? "are" : "is"} asked for again next time`].filter(Boolean);
    job.replaceChildren(...[line && el("p", { class: at.state === "failed" ? "problem" : null, text: line }),
      working && el("div", { class: "row" }, el("button", { id: "lessons-stop", type: "button", text: "Stop", onclick: () => ask("stop", {}) })),
      !working && now.why_not && now.why_not !== line && el("p", { text: now.why_not }), rest.length > 0 && el("p", { class: "small muted", text: `${rest.join(". ")}.` })].filter(Boolean));
    for (const option of which.options) option.textContent = `${LESSON_SHOWN[option.value]} (${num(counts[option.value])})`;
    under.hidden = !all;
    const ready = now.files.training + now.files.held;
    files.replaceChildren(...(ready ? [el("div", { class: "row" }, el("a", { id: "lessons-download", class: "button primary", href: `${LESSONS}/download?${fromHere()}`, download: true, text: "Download approved lessons" }),
      el("span", { class: "muted", text: `.zip: ${LESSON_FILES.training} with ${num(now.files.training)}, ${LESSON_FILES.held} with ${num(now.files.held)}` }))] : []),
      ...(now.files.apart ? [el("p", { class: "small muted", text: `Left out: ${counted(now.files.apart, "approved lesson")} nearly the same as one in the other file.` })] : []));
    // New drafts join the end. What is on the page already, and may be half typed, stays as it is.
    if (all !== drafts && (drafts < 0 || filled < 10)) add();
    else if (all !== drafts) moreButton();
    drafts = all;
    clearTimeout(timer);
    if (working) timer = setTimeout(look, LESSON_LOOK); else if (was) sayAt(said, "");
  }
  const moreButton = () => more.replaceChildren(el("button", { type: "button", text: "Show more", onclick: add }));
  let last = 0, adding = Promise.resolve();
  function fill() {
    adding = adding.then(() => { list.replaceChildren(); last = filled = 0; });
    return add();
  }
  function add() {
    return (adding = adding.then(async () => {
      const page = await api(`${LESSONS}/list?show=${which.value}&after=${last}&${fromHere()}`, 20000);
      for (const one of page.lessons) { list.append(lessonCard(one, look)); last = one.id; }
      filled += page.lessons.length;
      if (page.more) moreButton(); else more.replaceChildren(...(list.firstElementChild ? [] : [el("p", { class: "muted", text: "None." })]));
    }).catch((e) => sayAt(said, e.message, true)));
  }

  const first = await api(`${LESSONS}?${fromHere()}`, 20000);
  setTimeout(() => show(first));                                         // (once it stands on the page)
  return [el("p", { text: "The run's own model server drafts a lesson from each fixed mistake of the contexts chosen above: a task, and a correct answer. You read each one beside what it was made from, and approve, change or reject it. Nothing is approved by itself." }),
    el("p", { class: "small muted", text: "Only while no run is live. Starting a run stops it, and it can go on later. The model of the run is never told of it, and nothing is uploaded." }),
    el("div", { class: "row" }, find), job, said, files, under];
}
