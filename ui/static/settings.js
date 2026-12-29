// Settings: the application only.
"use strict";

// One of a few, all in view.
function segments(name, about, options, value, onchange) {
  const inputs = options.map(([key]) => el("input", { type: "radio", name, value: key, onchange: () => onchange(key) }));
  const box = el("div", { id: name, role: "radiogroup", "aria-label": about, class: "segments" }, ...options.map(([, words], i) => el("label", {}, inputs[i], el("span", { text: words }))));
  box.choose = (chosen) => { for (const input of inputs) input.checked = input.value === chosen; };
  box.choose(value);
  return box;
}
const setting = (name, control, ...more) => el("div", { class: "setting" }, el("div", {}, name, ...more), control);

// ---------------------------------------------------------------- only in the application
// "Help": the how-to, from the application's own files (help.js), small at the foot of the list.
// The application says it in /api/life (`app`, and `help` on an added device too): every other viewer sends no such
// thing, and none of this shows.

function setupHelp() {
  document.head.append(el("link", { rel: "stylesheet", href: "/help/help.css" }), el("script", { src: "/help/help.js" }));
  $("sidebar").append(el("button", { id: "sidebar-help", type: "button", "data-place": "help" }, icon("help"), el("span", { text: "Help" })));
}

const APP_WORDS = { keep_awake: ["Keep the PC awake", "While a run works, the PC does not go to sleep. The screen may turn off."],
  start_with_windows: ["Start with Windows", "Opens the program when you sign in. That alone starts no run."],
  look_for_updates: ["Look for new versions", "When you open the window, and once a day while the program is open, it asks the project's page at GitHub which version is the newest. It sends nothing about you, your PC or your runs. GitHub sees your internet address, as every website does. Nothing is installed without your yes."],
  night_mode: ["Night mode", "Starts the run at night when nothing uses the graphics card, and stops and saves it when a game starts or the night ends. It starts only a run that you started by hand before, that was stopped normally and whose internet switch is off. This program must be open then: switch on Start with Windows too. The hours stand in night.json in the data folder."] };
const APP_QUIT_MS = 310_000;                                      // (a stop with the machine takes minutes)

// What is missing is put back, or its own computer added, on a page of the setup.
// (the program reads its place at its start, so it closes the run's page and may start again itself)
async function addOrRepair(say) {
  if (!await askFirst("Open “Repair”? It takes the place of this page until you come back. The run has to be stopped, with its computer.", "Open")) return;
  say("Opening…");
  try {
    if ((await post("/api/app/add", {}, 60000))?.open !== true) throw new Error();
    location.replace("/");
  } catch (e) { say(e.refused ? e.message : "Not confirmed. Load this page again to see how it stands.", true); }
}

function appNodes() {
  const box = el("div", { id: "app-group" }), said = el("div", { id: "app-said", role: "status" });
  box.append(said);
  const say = (words, problem, by) => sayAt(said, words, problem, by);
  const show = (now) => {
    const toggle = (key) => {
      const [words, about] = APP_WORDS[key];
      const input = el("input", { id: "app-" + key, type: "checkbox", role: "switch", onchange: async () => {
        const wanted = input.checked;
        input.disabled = true;
        try {
          const saved = await post("/api/app", { [key]: wanted }, 10000);
          if (saved?.[key] !== wanted) throw new Error();
          say("", false);
        } catch { input.checked = !wanted; say("Not confirmed. Open Settings again to see how it stands.", true, input.closest(".setting")); }
        finally { input.disabled = false; }
      } });
      input.checked = now[key] === true;
      return setting(el("span", { class: "with-info" }, el("label", { for: input.id, text: words }), infoButton(words.toLowerCase(), about)), input);
    };
    const quit = el("button", { id: "app-quit", type: "button", text: "Quit", "aria-label": "Quit the program", onclick: async () => {
      if (!await askFirst(`Quit the program? A working run is stopped, with its computer.${S.info.afar ? " You cannot open it again from here." : ""}`, "Quit") || quit.disabled) return;
      quit.disabled = true;
      say("Stopping. This can take a few minutes…", false, quit.parentNode);
      try {
        const out = await post("/api/app/quit", {}, APP_QUIT_MS);
        if (out?.gone === true) return say("The program has ended. You can close this page.");
        if (out?.gone !== false || !Array.isArray(out.still)) throw new Error();
        say(`Not ended. Still there: ${out.still.join(", ")}. Use Emergency stop, then try again.`, true);
      } catch (e) { say(e.refused ? e.message : S.info.afar ? "The PC does not answer any more: the program has ended, or the way to it is broken." : "Quit not confirmed. Check the icon beside the clock.", true); }
      quit.disabled = false;
    } });
    const looks = "look_for_updates" in now;                             // (a version without an address to look at does not say it)
    box.replaceChildren(...[factsTable([["Version", now.version], ...(now.places || []).map(({ name, path }) => [name, path])]),
      toggle("keep_awake"), toggle("start_with_windows"), "night_mode" in now && toggle("night_mode"), now.night_mode === true && el("p", { class: "small muted", text: `Night mode: ${now.night_hours}. The PC must be on, awake and signed in to your account.` }), looks && toggle("look_for_updates"), ...(now.notes || []).map((text) => el("p", { class: "small muted", text })),
      setting(el("span", { class: "with-info" }, el("span", { text: "Repair" }), infoButton("repairing", "Puts back a part that is missing, tests an engine of your own again after it was updated, or adds its own computer. Your runs stay as they are.")),
        el("button", { id: "app-add", type: "button", class: now.repair?.length ? "primary" : "", text: "Open…", "aria-label": "Open Repair", onclick: () => addOrRepair((words, problem) => say(words, problem)) }), now.repair?.length > 0 && el("div", { class: "notice", text: `Missing: ${now.repair.join(", ")}` })),
      setting(el("span", { class: "with-info" }, el("span", { text: "New versions" }), infoButton("new versions", looks ? "A new version is downloaded and installed when you press Update now. A run that works is stopped and saved first. The program closes for a moment and opens again. Your runs, models and settings stay. If it fails, the version you have goes on." : now.from_folder ? "This copy runs from its folder. A new version of it comes with git pull there, while the program is closed. The installer of the original program is no update of this copy: it would put a second program on this PC that opens the same runs." : "This version does not look for new ones by itself. They are on the page of the project.")),
        el("span", { class: "row" }, ...(now.from_folder ? [el("span", { class: "small muted", text: "With git pull in its folder" })] : [looks && checkButton(say), remoteLink(now.releases, "Open the page")]))),
      setting(el("span", { class: "with-info" }, el("span", { text: "Quit the program" }), infoButton("quitting", "Stops the run with its computer, then closes the program. Closing the window does that too when nothing works. When something works, it asks.")), quit), said].filter(Boolean));
  };
  api("/api/app", 10000).then(show, () => say("The application's settings could not be read.", true));
  return box;
}

// The long texts of the program, from its own files (app/howto.py), each on a page of its own under Application.
const PROGRAM_TEXTS = [["Terms of use", "TERMS.md"], ["Privacy", "PRIVACY.md"], ["Licence", "LICENSE.txt"], ["Parts used", "THIRD-PARTY.md"]];
const programTexts = () => el("section", { class: "part", id: "program-texts" }, el("h3", { text: "About" }), el("div", { class: "row" }, ...PROGRAM_TEXTS.map((one) => el("button", { type: "button", text: one[0], onclick: () => showProgramText(...one) }))));
function showProgramText(title, file) {
  const body = el("div", { class: "help" }, el("p", { class: "muted", text: "…" }));
  managementPage(el("section", { id: "program-text", class: "wide-page" }, backButton("Application", () => showTab("program")), el("h3", { text: title }), body));
  return readProgramText(body, file);
}
// The same text folded into another page, read when it is opened.
function foldedProgramText(title, file, id) {
  const body = el("div", { class: "help" });
  const box = el("details", { id, class: "read-it" }, el("summary", { text: title }), body);
  box.addEventListener("toggle", () => { if (box.open && !body.children.length) readProgramText(body, file); });
  return box;
}
async function readProgramText(body, file) {
  try {
    const answer = await fetch(`/help/${file}`, { credentials: "same-origin", cache: "no-store" });
    if (!answer.ok) throw new Error();
    // (the licence is laid out by its own lines, the others are written like the help)
    const words = await answer.text(), nodes = file.endsWith(".md") && window.Help?.text(words);
    body.replaceChildren(...(nodes || [el("pre", { class: "block", tabindex: "0", text: words })]));
  } catch { body.replaceChildren(el("p", { class: "problem", text: "This text could not be read. It is in the folder of the program too." })); }
}

// Another run's machine is still on: a start of this one needs it off (`status.other_machine`).
function showOtherMachine(st) {
  const other = S.info.app && st.other_machine, card = $("other-machine");
  if (S.machineOff) return;                                           // (what its shutdown says stays)
  if (!other?.run_id) { card.hidden = true; card._event = null; return; }
  if (card._event === other.run_id) return;
  card._event = other.run_id;
  card.replaceChildren(el("span", { text: `The computer of ${other.name} is still on. This run cannot start until it is shut down.` }),
    el("button", { type: "button", class: "small-button", text: "Shut down its computer", onclick: () => shutOtherMachine(other) }));
  card.hidden = false;
}

// Not a stop of this run: its own request, and the stop buttons are not touched.
async function shutOtherMachine({ run_id, name }) {
  if (S.machineOff || !await askFirst(`Shut down the computer of ${name}? Work in it ends.`, "Shut down")) return;
  S.machineOff = true;
  const card = $("other-machine"), say = (words) => card.replaceChildren(el("span", { text: words }));
  say(`Shutting down the computer of ${name}…`);
  try {
    let out = await post("/api/app/machine-off", { run_id }, 30000);
    for (;;) {
      if (typeof out?.done !== "boolean" || typeof out.ok !== "boolean") throw new Error();
      if (out.done) break;
      await pause(2000);
      out = await post("/api/app/machine-off-progress", {}, 10000);
    }
    say(out.ok ? `The computer of ${name} is shut down.` : `The computer of ${name} was not shut down. ${(out.lines || []).at(-1) || ""}`);
  } catch (e) { say(e.refused ? e.message : `No answer. Look at Health whether the computer of ${name} is off.`); }
  card._event = null;
  setTimeout(() => { S.machineOff = false; }, 15000);
  poll();
}

// In the application the program itself tells, also with the page closed (app/notices.py). Each device has its own switch;
// at the PC it is the icon beside the clock that tells.
async function noticesHere() {
  let now = await api("/api/notices", 10000);
  const { afar } = S.info, can = !afar || ("Notification" in window && "PushManager" in window && !!navigator.serviceWorker);
  const why = el("div", { id: "notices-why", class: "small muted" }), said = el("div", { id: "notices-said", role: "status" }), others = el("p", { class: "small muted" });
  const blocked = () => afar && can && Notification.permission === "denied";
  const input = el("input", { id: "notices-on", type: "checkbox", role: "switch", "aria-describedby": "notices-why", onchange: () => change(input.checked) });
  const test = el("button", { id: "notices-test", type: "button", text: "Send a test", onclick: async () => {
    test.disabled = true;
    try { show(await post("/api/notices/test", {}, 30000)); sayAt(said, "Sent. It shows in a moment."); } catch (e) { sayAt(said, e.refused ? e.message : "No answer from the PC.", true); }
    test.disabled = !now.on;
  } });
  function show(next) {
    now = next;
    input.checked = now.on && can && !blocked();
    input.disabled = !can || blocked();
    test.disabled = !input.checked;
    const also = now.devices.filter((device) => device.on && device.name !== S.info.device).map((device) => device.name);
    others.textContent = also.length ? `Also on: ${also.join(", ")}.` : "";
    why.textContent = !can ? /iPhone|iPad|Macintosh/.test(navigator.userAgent) ? "Here they work only in the app on the home screen or in the Dock. Settings, Devices puts it there." : "This browser has none."
      : blocked() ? "Blocked in the browser's own settings for this page." : "";
  }
  async function change(on) {
    input.disabled = true;
    sayAt(said, "");
    try {
      if (afar && on && await Notification.requestPermission() !== "granted") throw Object.assign(new Error("The browser did not allow it."), { refused: true });
      const body = { on };
      if (afar) {
        const push = (await Promise.race([navigator.serviceWorker.ready, pause(10000)]))?.pushManager;
        if (on && !push) throw new Error();
        await (await push?.getSubscription())?.unsubscribe();            // (one made for an earlier key would never work)
        if (on) body.subscription = (await push.subscribe({ userVisibleOnly: true, applicationServerKey: Uint8Array.from(atob(now.key.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0)) })).toJSON();
      }
      show(await post("/api/notices", body, 20000));
    } catch (e) { show(now); sayAt(said, e.refused ? e.message : "Not changed: no answer from the browser's notification service or from the PC.", true); }
  }
  show(now);
  return [setting(el("span", { class: "with-info" }, el("label", { for: input.id, text: "Notifications" }), infoButton("notifications", "Also while this page is closed, as long as the program works. Only these: a message to you, something that needs your yes, something that went wrong, a download that is ready, and a device that was added. " +
    "They never hold the text of a message. The service of your browser's maker carries them, and learns only that there is one.")), input), why, setting("Test", test), others, said];
}

// What is chosen for this device: every choice is made at once and kept in this browser (Device, theme.js).
function deviceNodes(page) {
  const shows = [], status = el("div", { id: "device-status", role: "status", class: "small" });
  const can = "Notification" in window, granted = () => can && Notification.permission === "granted";
  const show = () => { for (const each of shows) each(); };
  const set = (changes, by, words = "") => {
    Device.set(changes);
    sayAt(status, Device.kept ? words : `${words} This browser does not keep it after the page is closed.`.trim(), !Device.kept, by);
  };
  const row = (input) => input.closest(".setting");
  function choice(key, words, options) {
    const box = segments("device-" + key, words, options, Device.values[key], (value) => set({ [key]: value }, row(box)));
    shows.push(() => box.choose(Device.values[key]));
    return setting(words, box);
  }
  function toggle(key, words, about, ready = () => true) {
    const input = el("input", { type: "checkbox", role: "switch", id: "device-" + key, onchange: () => set({ [key]: input.checked }, row(input)) });
    shows.push(() => { input.checked = Device.values[key]; input.disabled = !ready(); });
    return setting(el("span", { class: "with-info" }, el("label", { for: input.id, text: words }), about ? infoButton(words.toLowerCase(), about) : null), input);
  }
  // (that the browser blocks them is a state, so it is said openly; what they are for is behind the "i")
  const why = el("div", { id: "why-notify", class: "small muted" });
  const notes = el("input", { type: "checkbox", role: "switch", id: "device-notify", "aria-describedby": "why-notify", disabled: !can });
  notes.addEventListener("change", async () => {
    if (notes.checked && !granted() && await Notification.requestPermission() !== "granted") notes.checked = false;
    set({ notify: notes.checked }, row(notes));
  });
  shows.push(() => {
    notes.checked = Device.values.notify && granted();
    why.textContent = !can ? "This browser has none." : Notification.permission === "denied" ? "Blocked in the browser's own settings for this page." : "";
  });
  const quiet = el("select", { id: "device-quiet", onchange: () => set({ quiet: Number(quiet.value) }, row(quiet)) },
    ...Device.ALLOWED.quiet.map((n) => el("option", { value: n, text: !n ? "Off" : n < 60 ? `${n} minutes` : counted(n / 60, "hour") })));
  shows.push(() => { quiet.value = String(Device.values.quiet); });
  const file = el("input", { type: "file", hidden: true, accept: ".json,application/json", onchange: async () => {
    const [chosen] = file.files;
    file.value = "";
    if (!chosen) return;
    let found = null;
    try { found = chosen.size <= Device.MOST_BYTES ? Device.imported(await chosen.text()) : null; } catch { /* not read: as not valid */ }
    if (!found) return sayAt(status, "Nothing was changed. That is not a preferences file of this page.", true, file.parentNode);
    const off = found.notify && !granted();
    set({ ...found, notify: found.notify && !off }, file.parentNode, "Preferences imported." + (off ? " Desktop notifications stay off until you turn them on here." : ""));
  } });
  function save() {
    const href = URL.createObjectURL(new Blob([Device.exported()], { type: "application/json" }));
    el("a", { href, download: "page-preferences.json" }).click();
    setTimeout(() => URL.revokeObjectURL(href), 0);
  }
  const on = () => Device.values.notify && granted();
  const pages = {
    look: () => [choice("theme", "Theme", [["light", "Light"], ["dark", "Dark"], ["system", "System"]]),
      choice("size", "Text size", [["small", "Small"], ["standard", "Standard"], ["large", "Large"], ["largest", "Largest"]]),
      choice("width", "Text width", [["standard", "Standard"], ["wide", "Wide"], ["full", "Full"]]),
      choice("density", "Spacing", [["comfortable", "Comfortable"], ["compact", "Compact"]])],
    notices: () => [setting(el("span", { class: "with-info" }, el("label", { for: notes.id, text: "Desktop notifications" }),
      infoButton("desktop notifications", "While this page is open. What goes wrong always shows on the page, whatever is chosen here.")), notes, why),
    toggle("messages", "New messages", "", on), toggle("alerts", "Alerts", "", on), ...pages.activity()],
    activity: () => [el("h3", {}, "Activity notices", infoButton("activity notices", "Short notes at the top of the page, for you only. Nothing is done to the run and the model is never told. Pausing is ordinary and is not counted.")),
    setting(el("label", { for: quiet.id, text: "When nothing new came for" }), quiet),
    toggle("repeats", "When a call or text repeats", "The same call, or the same text, at least 5 times in the last 10.")],
    program: () => [setting(el("span", { class: "with-info" }, el("span", { text: "Preferences file" }), infoButton("the preferences file", `The choices under Appearance, the ${S.info?.help ? "activity notices" : "notifications"}, and “Commands with /” on the page of a run, are kept in this browser. ` +
      "The file takes them to another device. Nothing of a run is in it.")), el("span", { class: "row" }, el("button", { type: "button", text: "Export", "aria-label": "Export preferences", onclick: save }), el("button", { type: "button", text: "Import", "aria-label": "Import preferences", onclick: () => file.click() }), file)),
    setting(el("span", { text: "Restore defaults" }), restore)],
  };
  const restore = el("button", { id: "device-restore", type: "button", text: "Restore", "aria-label": "Restore defaults", onclick: async () => {
    if (await askFirst(`Set theme, text size, text width, spacing, ${S.info?.help ? "activity notices" : "notifications"} and commands back to what they were at first?`, "Restore")) set(Device.defaults(), restore, "Defaults restored.");
  } });
  const nodes = [...pages[page](), status];
  Device.shown = show;                                                   // (also when they are chosen in another tab)
  show();
  return nodes;
}

Object.assign(PANELS, {
  look: () => deviceNodes("look"),
  notices: () => (S.info.help ? [part("", noticesHere), ...deviceNodes("activity")] : deviceNodes("notices")),
  devices: () => [...(S.info.app ? [part("", remotePage)] : []), ...(S.info.help ? window.Phone?.nodes() || [] : []), part("", accessPage)],
  program: () => [...(S.info.app ? [appNodes()] : S.info.app_version ? [factsTable([["Version", S.info.app_version]])] : []), ...deviceNodes("program"), ...(S.info.help ? [programTexts()] : [])],
  help() {
    if (!window.Help) return [el("p", { class: "problem", text: "The help could not be read. Load the page again." })];
    const box = el("div");
    Help.show(box);
    return [box];
  },
});
