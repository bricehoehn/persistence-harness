// Commands with "/" in the box to write in: another way to press a button that is there already. One table makes the
// list, the help and the suggestions. A command never reaches the model, and one that is mistyped is not sent: only
// "/" as the very first character counts, and a second "/" in the first word makes it a path.
"use strict";

const COMMANDS = {
  help: { about: "Shows this list", run: () => commandSaid(commandRows()) },
  status: { about: "What it does now", run: () => commandSaid(statusWords()) },
  stop: { about: "Stops the run", run: () => pressPower("stop", "It is not running.") },
  start: { about: "Starts the run", run: () => pressPower(S.status?.running && !$("pc-continue").hidden ? "continue" : "start", "It is running already.") },
  find: { about: "Searches the archive", takes: "words", run: (words) => { $("search").value = words; searchAll(words); } },
  rename: { about: "Gives it another name", takes: "name", offered: () => canRename(), run: async (name) => commandSaid(await renameRun(name)) },
  save: { about: "Saves a checkpoint", offered: () => checkpointsEnabled(), run: () => saveCheckpoint(commandSaid) },
  switch: { about: "Opens the list of your runs", offered: () => hasRuns(), run: () => openDrawer("runs") },
  new: { about: "Opens a new run", offered: () => hasRuns(), run: () => { openDrawer("runs"); return showRun({ new: 1 }); } },
};
// Not a command on purpose: these need their own place, with what they do in view.
const NO_COMMAND = { emergency: "Use the red button at the top.", emergencystop: "Use the red button at the top.", delete: "Deleting is done in Run Management." };

const commandsOn = () => Device.values.commands;
const offeredCommands = () => Object.keys(COMMANDS).filter((name) => COMMANDS[name].offered?.() !== false);

// The first word as a command: null for an ordinary message, a path among them.
function commandIn(text) {
  const found = commandsOn() && /^\/(\S*)([\s\S]*)$/.exec(text);
  if (!found || found[1].includes("/") || (!found[1] && found[2].trim())) return null;
  return { word: found[1].toLowerCase(), rest: found[2].trim() };
}

// True: the text is not a message to send now. It was a command, or it needs a word of the user first.
function handleCommand(text) {
  const found = commandIn(text);
  if (!found) return false;
  const { word, rest } = found, command = offeredCommands().includes(word) ? COMMANDS[word] : null;
  const asMessage = ["Send as a message", () => sendMessage(true)], use = (name) => [`Use /${name}`, () => { $("message").value = `/${name}${COMMANDS[name].takes ? " " : ""}`; messageChanged(); lookForCommand(); $("message").focus(); }];
  closeCommands();
  if (!word) lookForCommand();
  else if (!command) {
    const near = nearestCommand(word);
    commandSaid(NO_COMMAND[word] || (Object.hasOwn(COMMANDS, word) ? `/${word} does not work here.` : `There is no /${word}.${near ? ` Did you mean /${near}?` : ""}`), ...(near && !NO_COMMAND[word] ? [use(near)] : []), asMessage);
  } else if (S.attachment || S.pictures.length || S.files.length) commandSaid(`A command takes no files. /${word} was not carried out.`, asMessage);
  else if (/\n/.test(rest) || (rest && !command.takes)) commandSaid(`/${word} takes no other words.`, use(word), asMessage);
  else if (command.takes && !rest) commandSaid(`Write the ${command.takes} behind it: /${word} ${command.takes}`);
  else {
    $("message").value = "";
    keepText();
    messageChanged();
    commandSaid("");
    Promise.resolve(command.run(rest)).catch((e) => commandSaid(e.message));
  }
  return true;
}

// The one name nearest to what was typed: one letter added, missing, wrong or changed about, two in a longer name.
function nearestCommand(word) {
  const steps = (a, b) => {
    const row = Array.from({ length: a.length + 1 }, (_, i) => [i, ...Array(b.length).fill(0)]);
    for (let j = 0; j <= b.length; j++) row[0][j] = j;
    for (let i = 1; i <= a.length; i++) for (let j = 1; j <= b.length; j++) {
      row[i][j] = Math.min(row[i - 1][j] + 1, row[i][j - 1] + 1, row[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
      if (i > 1 && j > 1 && a[i - 1] === b[j - 2] && a[i - 2] === b[j - 1]) row[i][j] = Math.min(row[i][j], row[i - 2][j - 2] + 1);
    }
    return row[a.length][b.length];
  };
  const [best] = offeredCommands().map((name) => [name, steps(word, name)]).sort((a, b) => a[1] - b[1]);
  return best[1] <= Math.max(1, Math.floor(best[0].length / 3)) ? best[0] : "";
}

// What a command says back, or why nothing was sent. It goes with the next key.
function commandSaid(words, ...buttons) {
  const box = $("command-said");
  box.replaceChildren(...[words].flat().filter(Boolean).map((part) => (part instanceof Node ? part : el("div", { text: part }))),
    ...(buttons.length ? [el("div", { class: "row" }, ...buttons.map(([text, onclick]) => el("button", { type: "button", class: "small-button", text, onclick: () => { commandSaid(""); onclick(); } })))] : []));
  box.hidden = !words || !words.length;
}
const commandName = (name) => [`/${name}`, COMMANDS[name].takes && el("span", { text: ` ${COMMANDS[name].takes}…` })].filter(Boolean);
const commandRows = () => [el("dl", {}, ...offeredCommands().flatMap((name) => [el("dt", {}, ...commandName(name)), el("dd", { text: COMMANDS[name].about })]))];

function statusWords() {
  const st = S.status || {}, { words, more } = headline(st), speed = st.running && st.speed ? `, ${st.speed} tok/s` : "";
  return [`${its()}: ${words}${more ? `, ${more}` : ""}`, `Context: ${$("ctx-words").textContent}${speed}`,
    st.unread ? `${counted(st.unread, "message")} not read` : "", S.unread ? `${counted(S.unread, "alert")} in Health` : ""].filter(Boolean);
}
function pressPower(kind, otherwise) {
  const button = $(kind === "continue" ? "pc-continue" : `power-${kind}`);
  if (button.disabled || button.hidden) commandSaid(kind === "start" && !S.status?.running ? "It cannot be started at the moment." : otherwise);
  else button.click();
}

// ---- the list while one types: each letter narrows it, choosing writes the command into the box

function lookForCommand() {
  const found = commandIn($("message").value), typed = found && /^\/\S*$/.test($("message").value) ? found.word : null;
  commandSaid("");
  if (typed === null) return closeCommands();
  const names = offeredCommands(), fits = [...names.filter((name) => name.startsWith(typed)), ...names.filter((name) => typed && !name.startsWith(typed) && COMMANDS[name].about.toLowerCase().includes(typed))];
  const box = $("command-list");
  box.replaceChildren(...(fits.length ? fits.map((name) => el("div", { role: "option", id: `command-${Half.run && "other-"}${name}`, "data-name": name, onclick: () => writeCommand(name) },
    el("strong", {}, ...commandName(name)), el("span", { class: "muted", text: COMMANDS[name].about })))
    : [el("div", { class: "muted", text: "No such command." })]));
  box.hidden = false;
  $("message").setAttribute("aria-expanded", "true");
  markCommand(typed && fits.length ? 0 : -1);
}
function closeCommands() {
  $("command-list").hidden = true;
  S.commandAt = -1;
  $("message").setAttribute("aria-expanded", "false");
  $("message").removeAttribute("aria-activedescendant");
}
const listedCommands = () => [...$("command-list").children].filter((n) => n.dataset.name);
function markCommand(at) {
  const all = listedCommands();
  S.commandAt = at;
  all.forEach((n, i) => n.setAttribute("aria-selected", String(i === at)));
  if (all[at]) { $("message").setAttribute("aria-activedescendant", all[at].id); all[at].scrollIntoView({ block: "nearest" }); }
  else $("message").removeAttribute("aria-activedescendant");
}
function writeCommand(name) {
  $("message").value = `/${name}${COMMANDS[name].takes ? " " : ""}`;
  closeCommands();
  messageChanged();
  keepText();
  $("message").focus();
}
// Enter or Tab with the list open takes the marked one. A command typed whole is for the send button.
function takeCommand() {
  if ($("command-list").hidden) return false;
  const chosen = listedCommands()[S.commandAt]?.dataset.name;
  if (!chosen || `/${chosen}` === $("message").value.toLowerCase()) return false;
  writeCommand(chosen);
  return true;
}
function setupCommands() {
  $("message").addEventListener("keydown", (e) => {
    if ($("command-list").hidden) return;
    const all = listedCommands().length, to = { ArrowDown: S.commandAt + 1, ArrowUp: S.commandAt - 1 }[e.key];
    if (to !== undefined && all) { e.preventDefault(); markCommand((to + all) % all); }
    else if (e.key === "Tab" && !e.shiftKey && takeCommand()) e.preventDefault();
    else if (e.key === "Escape") { e.stopPropagation(); closeCommands(); }
  });
  // (a press on the list leaves the focus in the box, however long it takes)
  $("command-list").addEventListener("mousedown", (e) => e.preventDefault());
  $("message").addEventListener("blur", () => setTimeout(closeCommands, 150));
}
