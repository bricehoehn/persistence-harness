// Settings, Devices: the page on the owner's other devices, through Tailscale Serve;
// app/remote.py does it and says how it stands. While something is under way the open page asks every two
// seconds, otherwise only when it is opened or something is pressed.
"use strict";

const REMOTE = "/api/remote";
const REMOTE_STATES = {
  not_installed: ["Tailscale is not installed", "Remote access uses Tailscale, a private network between your own devices. It is another company's service with its own terms, free for personal use. Install it from its website and sign in there, then come back."],
  signed_out: ["Tailscale is signed out", "Open Tailscale from its icon beside the clock and sign in. Then check again."],
  needs_approval: ["This PC waits for approval", "Your Tailscale network admits new devices only after an administrator approves them, on Tailscale's website."],
  off: ["Tailscale is off", "Switch it on from its icon beside the clock. Then check again."],
  starting: ["Tailscale is starting", "Check again in a moment."],
  too_old: ["Tailscale needs an update", "This version has known faults in the part that is used here. Update Tailscale, then check again."],
  not_genuine: ["Tailscale's program could not be verified", "Its signature is not that of Tailscale Inc., so it is not used. Install Tailscale again from its website."],
  no_name: ["This PC has no Tailscale name", "Switch on MagicDNS on Tailscale's website, on its DNS page. Then check again."],
  not_known: ["The state of Tailscale is not known", "It gave no answer that could be read, so nothing is changed. Check again, or update this program."],
  ready: ["Remote access is off", ""],
  on: ["Remote access is on", ""],
  busy: ["One moment", ""],
};
const REMOTE_PROBLEMS = {
  not_available: "Remote access is not part of this version yet.",
  ports_taken: "Tailscale already serves something else on this PC, on both addresses that could be used here. Nothing was changed.",
  changed: "The address is another one now. Look at it, then switch on again.",
  public: "Tailscale Funnel opens this address to the whole internet. The page is closed until that is switched off. This program never uses Funnel.",
  entry_taken: "Another program uses the port this needs (47630), so the address is not set up in Tailscale. Close that program, or restart the PC. If remote access was on, it comes back by itself. If not, switch on again.",
  beside: "Tailscale serves something else at the same address. A page there could act as you, so remote access was switched off. Remove the other entry in Tailscale, or switch on again at the address shown below.",
  serve_not_known: "What Tailscale serves could not be read, so nothing was changed.",
  consent: "Tailscale needs your agreement first. Open its page, agree there, then switch on again.",
  refused: "Windows did not allow this for your account. Run this line in PowerShell as administrator, then check again.",
  refused_off: "Windows did not allow this for your account. Run this line in PowerShell as administrator, then switch off again.",
  renamed: "This PC has another name in Tailscale now. Switch off and on again to use the new address.",
  renamed_off: "Switched off. An entry for the old name of this PC is still in Tailscale. It leads nowhere, and only Tailscale's own command can remove it.",
  still_there: "The entry in Tailscale is still there. The page behind it is closed. Switch off again.",
  missing: "The entry is no longer in Tailscale. Switch on to put it back.",
  not_on: "Remote access is not on.",
  record: "The note of what was switched on could not be read or saved, so nothing was changed.",
  no_answer: "Tailscale's program could not be started.",
  cancelled: "Cancelled.",
  failed: "That did not work. Check again to see how it stands.",
};
const REMOTE_FAULTS = [
  ["The address does not open on the phone", "Is Tailscale on there, with the same account? The first visit can take a minute."],
  ["It worked before", "This PC has to be on, awake and signed in, with this program open."],
  ["The browser warns about the certificate", "HTTPS has to be on in Tailscale, on its DNS page. A new name needs some minutes."],
];

async function remotePage() {
  const said = el("div", { id: "remote-said", role: "status" }), shown = el("div", { id: "remote-now" });
  const page = el("div", { id: "remote-page" });
  let timer = 0, asking = false;

  async function check(act, body) {
    if (asking) return;
    asking = true;
    clearTimeout(timer);
    for (const button of shown.querySelectorAll("button")) button.disabled = true;
    try {
      show(await (act ? post(`${REMOTE}/${act}`, body || {}, 60000) : api(REMOTE, 60000)));
      sayAt(said, "");
    } catch (e) {
      sayAt(said, e.status ? e.message : "No answer from the PC. Check again.", true);
      for (const button of shown.querySelectorAll("button")) button.disabled = false;
    } finally { asking = false; }
  }
  function show(now) {
    // (a page that is not open any more asks no further)
    const busy = now.state === "busy", key = JSON.stringify(now);
    if (show.last !== key) {
      const held = shown.contains(document.activeElement);
      shown.replaceChildren(...remoteNodes(now, check));
      const devices = shown.querySelector("#remote-devices");
      if (devices) remoteDevices(devices, now.state === "on" && now.address);
      if (held) shown.querySelector("a.button, button:not(.info)")?.focus();
    } else for (const button of shown.querySelectorAll("button")) button.disabled = false;
    show.last = key;
    if (busy) timer = setTimeout(() => { if (page.isConnected) check(); }, 2000);
  }
  show(await api(REMOTE, 60000));
  page.append(shown, said);
  return [page];
}

function remoteLink(href, text) { return el("a", { class: "button", href, target: "_blank", rel: "noopener noreferrer", text }); }

function remoteNodes(now, check) {
  const button = (text, act, attrs) => el("button", { type: "button", text, onclick: async () => {
    if (act === "off" && S.info.afar && !await askFirst("Switch off remote access? It closes the page on this device too. Only at the PC can it be switched on again.", "Switch off")) return;
    check(act);
  }, ...attrs });
  const [title, words] = REMOTE_STATES[now.state] || REMOTE_STATES.not_known;
  const problem = now.problem, kind = problem && (problem.kind === "tailscale" ? null : problem.kind);
  const nodes = [el("h3", {}, "Remote Access", infoButton("remote access", "Opens this page on your own phone, tablet or laptop. The way there is private and encrypted, " +
    "through your Tailscale network. A new device asks first, and sees nothing until you allow it.")),
  el("p", { id: "remote-state" }, el("strong", { text: title }))];
  if (words) nodes.push(el("p", { text: words }));
  if (kind) nodes.push(el("p", { class: "problem", text: REMOTE_PROBLEMS[kind] || REMOTE_PROBLEMS.failed }));
  if (kind === "beside") nodes.push(el("p", {}, "The other entry: ", el("code", { text: problem.path })));
  if (problem?.command) nodes.push(copyLine(problem.command, "the line for PowerShell"));
  if (problem?.link) nodes.push(remoteLink(problem.link, "Open Tailscale's page"));
  if (now.state === "busy") return [...nodes, ...remoteBusy(now, button)];
  if (now.state === "on") return [...nodes, ...remoteOn(now, button)];
  const again = button("Check again");
  if (now.state === "not_installed") nodes.push(el("div", { class: "row" }, remoteLink("https://tailscale.com/download/windows", "Open tailscale.com"), again));
  else if (now.state === "ready" && now.available && now.address) nodes.push(...remoteBefore(now, check), el("div", { class: "row" }, again, leftover()), el("div", { id: "remote-devices" }));
  else nodes.push(el("div", { class: "row" }, again, leftover()));
  if (!now.available && !kind) nodes.push(el("p", { class: "muted", text: REMOTE_PROBLEMS.not_available }));
  return nodes;
  function leftover() { return (now.wanted || kind === "still_there" || kind === "refused_off") && button("Switch off", "off", { id: "remote-off" }); }
}

function remoteBusy(now, button) {
  const what = { on: "Remote access is being switched on.", off: "Remote access is being switched off.", test: "The address is being tried. The first time can take a minute." };
  if (!now.link) return [el("p", { text: what[now.doing] || "Tailscale is being asked." }), now.doing === "on" && button("Cancel", "cancel")].filter(Boolean);
  return [el("p", { text: "Tailscale needs your agreement once. Open its page and agree there. This goes on by itself afterwards." }),
    el("div", { class: "row" }, remoteLink(now.link, "Open Tailscale's page"), button("Cancel", "cancel"))];
}

// Before anything is switched on: which address, what becomes public, and who can reach it.
function remoteBefore(now, check) {
  return [el("p", {}, "This will be the address: ", el("strong", { id: "remote-address", text: now.address })),
    el("ul", {},
      el("li", { text: `The name of this PC in Tailscale, "${now.name}", goes into a public list of certificates, together with the name of your network. Anyone can read that list. If you do not want this, change the name in Tailscale first.` }),
      el("li", { text: "Only devices in your Tailscale network, and people you shared this PC with there, can reach the address. They see nothing until you allow them here." }),
      ...(now.address.endsWith(":8443") ? [el("li", { text: "Something else is served at the ordinary address of this PC. A browser sends it the key of your device, too. Switch on only if you trust it." })] : []),
      el("li", { text: "When this program is closed, the address is taken away. It comes back at the next start." })),
    el("div", { class: "row" }, el("button", { type: "button", id: "remote-on", class: "primary", text: "Switch on", onclick: () => check("on", { address: now.address }) }))];
}

function remoteOn(now, button) {
  const nodes = [copyLine(now.address, "the address"),
    el("div", { class: "row" }, button("Test", "test"), button("Check again"), button("Switch off", "off", { id: "remote-off" }))];
  if (now.reached !== null) {
    nodes.push(el("p", { id: "remote-reached", class: now.reached ? "" : "problem", text: now.reached
      ? "The address works as far as this PC can tell. Now open it on your phone."
      : "The address did not answer as it should. A new address can need some minutes. Then test again." }));
  }
  nodes.push(el("details", {}, el("summary", { text: "If it does not work" }), el("dl", {}, ...REMOTE_FAULTS.flatMap(([what, help]) => [el("dt", { text: what }), el("dd", { text: help })]))));
  nodes.push(el("div", { id: "remote-devices" }));
  return nodes;
}

// ---- the devices that were added (app/devices.py): each can do everything that can be done at the PC

const DEVICES = "/api/devices";

// `address`: where a new device goes, or false while remote access is off. While a code is open, the list is read
// again every two seconds, to see the device come.
async function remoteDevices(box, address) {
  const list = el("ul", { id: "device-list", class: "event-list" }), adding = el("div", { id: "device-adding" }), said = el("div", { id: "device-said", role: "status" });
  let timer = 0, last = "", listed = "", looks = 0;
  async function get(act, body) {
    clearTimeout(timer);
    try {
      const now = await (act ? post(`${DEVICES}/${act}`, body || {}, 20000) : api(DEVICES, 20000));
      if (act) sayAt(said, "");
      show(now);
      return true;
    } catch (e) { sayAt(said, e.status ? e.message : "No answer from the PC. Open this page again.", true); return false; }
  }
  function show(now) {
    // (only when it is another one: a question open in it stays)
    const rows = JSON.stringify(now.devices.map(({ last: _, ...device }) => device));
    if (rows !== listed) {
      list.replaceChildren(...now.devices.map((device) => deviceRow(device, now.now, get, said)));
      if (!now.devices.length) list.append(el("li", { class: "muted", text: "No devices yet." }));
    }
    listed = rows;
    const key = JSON.stringify([now.offer?.code, now.added]);
    if (key !== last) {
      const held = adding.contains(document.activeElement);
      adding.replaceChildren(...(!address ? [] : now.offer ? deviceCode(now.offer, address, get) : deviceAdd(get)));
      if (held) adding.querySelector("button")?.focus();
      if (now.added && last) sayAt(said, `${now.added} was added.`);
    }
    last = key;
    if (now.offer || looks-- > 0) timer = setTimeout(() => { if (box.isConnected) get(); }, 2000);
  }
  box.replaceChildren(el("h3", {}, "Devices", infoButton("devices", "Each of them can do everything you can do at the PC. It has a key of its own, which stays in that browser; an app on the home screen can have one apart. " +
    "Remove shuts a device out at once, also a page that is open there. A lost device: remove it here, and in Tailscale too.")), list, adding, said);
  box.read = () => { looks = 15; return get(); };                       // (one was let in, here or elsewhere: it comes a moment later)
  await get();
}

function deviceRow(device, now, get, said) {
  const remove = el("button", { type: "button", class: "small-button", "aria-label": `Remove ${device.name}`, text: "Remove" });
  const row = el("li", {}, el("div", { class: "access-row" }, el("div", {}, el("strong", { text: `${device.name}${device.here ? " (this device)" : ""}` }),
    el("div", { class: "small muted", text: [device.kind, device.icon && "also as an app", device.here ? "in use now" : `last here ${span(Math.max(0, now - device.last))} ago`].filter(Boolean).join(" · ") })), remove));
  remove.addEventListener("click", () => {
    const close = () => { box.remove(); remove.disabled = false; remove.focus(); };
    const cancel = el("button", { type: "button", text: "Cancel", onclick: close });
    const box = el("div", { class: "checkpoint-ask", role: "group", "aria-label": `Remove ${device.name}?`, onkeydown: onEscape(close) },
      el("strong", { text: `Remove ${device.name}?` }), el("div", { text: device.here ? "This is the device in your hands: the page closes here at once. To come back it has to ask again." : "It is shut out at once. To come back it has to ask again." }),
      el("div", { class: "row" }, cancel, el("button", { type: "button", class: "danger", text: "Remove", onclick: async (e) => {
        e.currentTarget.disabled = true;
        if (await get("remove", { id: device.id })) sayAt(said, `${device.name} was removed.`);
      } })));
    remove.disabled = true;
    row.append(box);
    cancel.focus();
  });
  return row;
}

const deviceAdd = (get) => [el("p", { class: "small muted", text: "On the new device, switch on Tailscale with your account and open the address above. It asks here, and you press Allow." }),
  el("div", { class: "row" }, el("button", { type: "button", id: "device-add", text: "Use a QR code", onclick: () => get("add") }))];

// The square and the link beside it are the same: the code stands behind the "#", which no browser sends anywhere.
// Both go with the code. The link is shown and copied only: it is not kept, and not in any record.
function deviceCode(offer, address, get) {
  const shown = `${offer.code.slice(0, 4)}-${offer.code.slice(4)}`, link = `${address}/#add=${offer.code}`;
  const picture = qrPicture(link, "QR code with the link");
  return [el("div", { class: "checkpoint-ask", role: "group", "aria-label": "Add a device" },
    el("strong", { text: "On the new device" }),
    el("div", { text: `${picture ? "Scan the square with its camera, or open this link there." : "Open this link there."} Tailscale has to be on there, with your account.` }),
    el("div", { class: "device-code" }, picture, el("div", { class: "device-ways" }, copyLine(link, "the link for the new device", "Copy link"),
      el("div", {}, el("div", { class: "small muted", text: "Or open the address above there and type this code:" }), el("output", { id: "device-code", text: shown })))),
    el("div", { class: "small muted", text: `It works once, until ${new Date(Date.now() + offer.seconds * 1000).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}. Five wrong tries end it.` }),
    el("div", { class: "row" }, el("button", { type: "button", text: "Cancel", onclick: () => get("cancel") })))];
}

// A new device that asks to be let in. `answer(act, {id})`: true once the PC has it. (Its name is foreign text.)
function askNode(ask, answer) {
  const decide = (act) => async () => { for (const button of buttons) button.disabled = true; if (!await answer(act, { id: ask.id })) for (const button of buttons) button.disabled = false; };
  const buttons = [el("button", { type: "button", class: "small-button", text: "No", "aria-label": `Do not allow ${ask.name}`, onclick: decide("refuse") }),
    el("button", { type: "button", class: "small-button primary", text: "Allow", "aria-label": `Allow ${ask.name}`, onclick: decide("allow") })];
  return el("div", { class: "facts device-ask", role: "group", "aria-label": `${ask.name} wants to connect` }, el("div", {}, el("strong", { text: `${ask.name} wants to connect` }),
    el("div", { text: `It shows the number ${ask.number}. It can then do everything you can do here.` }),
    el("div", { class: "small muted", text: ask.named_by === "tailscale" ? ask.kind : `${ask.kind} · name not confirmed by Tailscale` })), el("div", { class: "row" }, ...buttons));
}

// That question stands on every open page of the owner, wherever he is in it. The program is asked while the page is
// seen, which also tells it that this device needs no notification just then. The same answer says how a new version stands.
const ASKS_MS = 3000;
function followAsks() {
  const box = $("device-wants");
  let last = "";
  function show(asking) {
    const key = JSON.stringify(asking.map(({ seconds: _, ...ask }) => ask));
    if (key === last) return;
    last = key;
    document.getElementById("remote-devices")?.read?.();
    box.replaceChildren(...asking.map((ask) => askNode(ask, answer)));
    box.hidden = !asking.length;
  }
  async function answer(act, body) {
    try { show((await post(`${DEVICES}/${act}`, body, 20000)).asking); return true; }
    catch (e) { last = ""; box.append(el("div", { class: "problem", text: e.status ? e.message : "No answer from the PC. Try again." })); return false; }
  }
  (async function look() {
    if (S.left) return;
    if (!document.hidden && !S.shut) try { const now = await api("/api/app/now", 10000); show(now.asking); showUpdate(now.update); } catch (e) { if (e.status === 404) return; }
    setTimeout(look, ASKS_MS);
  })();
}
