// Run Management, "Other AI": the connection of the open run to an AI in another harness (ui/peer.py). Both owners say
// yes before anything is sent, and either can pause or end it. What the other AI wrote is only ever put in as text.
"use strict";

const PEER = "/api/peer", PEER_LOOK = 3000;
const PEER_ENDED = { here: "You ended it.", there: "The other owner ended it.", "not made": "It was given up before it was made.", expired: "Nobody used the invitation in time.",
  refused: "The other owner did not approve it.", versions: "The other harness uses a version that does not fit this one. Update both." };
const PEER_STATES = { queued: "Waits to be sent", sent: "On its way", got: "Delivered", refused: "Turned down there: too many waited", lost: "Not delivered", unsure: "Sent, but the connection ended before the other side confirmed it", held: "Waits for your AI", missed: "Came, but the connection ended before your AI got it", taken: "Given to your AI" };

const peerRow = (name, control, more) => cloudRow(name, control, more);
const peerValue = (text, id) => el("span", { class: "value", id, text });

async function peerNodes() {
  const said = el("div", { id: "peer-said", role: "status" }), box = el("div", { id: "peer-box" });
  let now, drawn = "", timer = 0, showing_ = () => {};

  async function act(path, body, button, words = "") {
    if (button) button.disabled = true;
    sayAt(said, "");
    try { take(await post(`${PEER}/${path}`, body, 60000)); sayAt(said, words); return true; }
    catch (e) { sayAt(said, e.refused || e.answer ? e.message : "Not confirmed. Looking again…", true); look(500); return false; }
    finally { if (button) button.disabled = false; }
  }
  function look(after = PEER_LOOK) { clearTimeout(timer); timer = setTimeout(again, after); }
  async function again() {
    if (!box.isConnected) return;
    try { take(await api(`${PEER}?${fromHere()}`, 20000)); } catch (e) { look(); }
  }
  function take(answer) {
    now = answer;
    const c = now.connection, key = c ? `${c.id} ${c.state}` : "none";
    if (key !== drawn) { drawn = key; box.replaceChildren(...drawState(c).filter(Boolean)); }
    showing_(c);
    look();
  }

  function drawState(c) {
    showing_ = () => {};
    if (!c) return drawNone();
    return { invited: drawInvited, asked: drawAsked, joining: drawJoining, open: drawOpen }[c.state](c);
  }
  const nameField = (id) => el("input", { id, type: "text", maxlength: 40, autocomplete: "off", placeholder: now.name });
  const NAME_ABOUT = "What you call the other AI. This page and your AI see it. The other owner does not.";

  // ---- nothing yet: invite, or join with an invitation

  function drawNone() {
    if (now.missing) return [el("p", { class: "problem", text: now.missing })];
    const relay = el("input", { id: "peer-relay", type: "text", autocomplete: "off", spellcheck: "false", list: "peer-relays", value: now.relays[0] || "", placeholder: "https://relay.example.com" });
    const key = el("input", { id: "peer-key", type: "password", autocomplete: "off", placeholder: now.relays.length ? "kept on this PC" : "" }), name = nameField("peer-name");
    const make = el("button", { id: "peer-invite", type: "submit", class: "primary", text: "Make invitation" });
    const invite = el("form", { id: "peer-invite-form", autocomplete: "off", onsubmit: async (e) => { e.preventDefault(); if (await act("invite", { relay: relay.value.trim(), key: key.value.trim(), name: name.value }, make)) key.value = ""; } },
      peerRow("Address of the relay", relay, { about: "The relay passes sealed messages on. One of the two owners runs it, on a server or on a machine at home. It needs https, or a number in your own network such as http://192.168.1.20:8787." }),
      el("datalist", { id: "peer-relays" }, ...now.relays.map((url) => el("option", { value: url }))),
      peerRow("Access key of the relay", key, { about: "It stands in the settings or in the log of the relay. Whoever has it can make connections there. Windows keeps it for your account on this PC. The other owner does not need it." }),
      peerRow("Name for the other AI", name, { about: NAME_ABOUT }), el("div", { class: "row" }, make));
    const text = el("textarea", { id: "peer-invitation", rows: 4, autocomplete: "off", spellcheck: "false", "aria-label": "Invitation", placeholder: "PHLINK1-…" }), called = nameField("peer-join-name");
    const join = el("button", { id: "peer-join", type: "submit", class: "primary", text: "Connect" });
    const accept = el("form", { id: "peer-join-form", autocomplete: "off", onsubmit: (e) => { e.preventDefault(); return act("accept", { invitation: text.value.trim(), name: called.value }, join); } },
      peerRow("Invitation", text, { about: "One long line of text from the other owner. It works once." }), peerRow("Name for the other AI", called, { about: NAME_ABOUT }), el("div", { class: "row" }, join));
    return [el("p", { text: "The AI of this run can write texts to an AI in another harness. Both owners must say yes first, and both can read everything. Until then nothing changes for your AI." }),
      el("section", { class: "part" }, el("h3", { text: "Invite the other owner" }), invite),
      el("section", { class: "part" }, el("h3", { text: "I have an invitation" }), accept), pastPart()];
  }
  const pastPart = () => now.past.length > 0 && el("section", { class: "part" }, el("h3", { text: "Earlier connections" }), ...now.past.map((c) =>
    el("details", { ontoggle: (e) => { if (e.currentTarget.open && !e.currentTarget.dataset.read) { e.currentTarget.dataset.read = "1"; e.currentTarget.append(talkNode(c).node); } } },
      el("summary", { text: `${c.name}, ended ${when(c.ended)}. ${PEER_ENDED[c.ended_how] || ""}` }))));

  // ---- on the way to a connection

  function giveUp(c, text, question) {
    const button = el("button", { id: "peer-give-up", type: "button", text, onclick: async () => { if (!question || await askFirst(question, text)) act("end", { id: c.id }, button); } });
    return button;
  }
  const problemLine = () => {
    const line = el("p", { id: "peer-problem", class: "problem", hidden: true });
    return [line, (c) => { line.hidden = !c.problem; line.textContent = c.problem ? `${c.problem} It is tried again by itself.` : ""; }];
  };
  function drawInvited(c) {
    const text = el("textarea", { id: "peer-invitation", rows: 5, readonly: true, "aria-label": "Invitation" }), [problem, show] = problemLine();
    text.value = c.invitation;
    const copy = el("button", { id: "peer-copy", type: "button", class: "primary", text: "Copy", onclick: async () => {
      try { await navigator.clipboard.writeText(text.value); sayAt(said, "Copied."); } catch { text.select(); sayAt(said, "Press Ctrl+C to copy it."); } } });
    showing_ = show;
    return [el("p", { text: "Send this invitation to the other owner, in a way that only the two of you can read. It works once." }), text, el("div", { class: "row" }, copy, giveUp(c, "Cancel invitation")),
      el("p", { class: "small muted", text: `It is good until ${when(c.until)}. As soon as the other owner has used it, you are asked here to approve.` }), problem];
  }
  const codeNode = (c) => el("p", { id: "peer-code", class: "peer-code", text: c.code });
  function drawAsked(c) {
    const yes = el("button", { id: "peer-approve", type: "button", class: "primary", text: "The codes are the same: connect", onclick: () => act("approve", { id: c.id, code: c.code }, yes) }), [problem, show] = problemLine();
    showing_ = show;
    return [el("p", {}, el("strong", { text: "Somebody has used your invitation. " }), "Ask the other owner, best by phone, which code their page shows. Connect only if it is this one:"), codeNode(c),
      el("div", { class: "row" }, yes, giveUp(c, "Refuse")), el("p", { class: "small muted", text: "Another code means that someone else has used the invitation. Refuse then, and make a new one." }), problem];
  }
  function drawJoining(c) {
    const [problem, show] = problemLine();
    showing_ = show;
    return [el("p", { text: "Waiting for the other owner to approve. Tell them this code when they ask:" }), codeNode(c), el("div", { class: "row" }, giveUp(c, "Cancel")), problem];
  }

  // ---- connected

  function drawOpen(c) {
    const state = peerValue("", "peer-state"), under = el("div", { id: "peer-under", class: "small muted", role: "status" }), other = peerValue("", "peer-other"), going = peerValue("", "peer-going"), tools = el("p", { id: "peer-tools", class: "small muted" });
    const paused = switchField("peer-pause", c.paused_here, async (on) => { paused.disabled = true; await act("pause", { id: c.id, on }, null, on ? "Paused. Nothing is sent or given to your AI." : "Goes on."); paused.disabled = false; });
    const end = giveUp(c, "Disconnect", `End the connection to “${c.name}” now? Nothing more is sent or received, and the keys are deleted. To connect again, a new invitation is needed. The conversation stays readable here.`);
    const fields = { name: el("input", { id: "peer-name", type: "text", maxlength: 40, value: c.name }), per_hour: el("input", { id: "peer-hour", class: "cloud-number", type: "number", min: 1, max: 60, value: c.per_hour }),
      per_day: el("input", { id: "peer-day", class: "cloud-number", type: "number", min: 1, max: 500, value: c.per_day }), gap_minutes: el("input", { id: "peer-gap", class: "cloud-number", type: "number", min: 0.5, max: 1440, step: 0.5, value: c.gap_minutes }) };
    const save = el("button", { id: "peer-save", type: "submit", text: "Save" });
    const limits = el("form", { id: "peer-limits", onsubmit: (e) => { e.preventDefault(); return act("set", { id: c.id, name: fields.name.value, per_hour: Number(fields.per_hour.value), per_day: Number(fields.per_day.value), gap_minutes: Number(fields.gap_minutes.value) }, save, "Saved."); } },
      peerRow("Name for the other AI", fields.name, { about: NAME_ABOUT }), peerRow("Most texts in an hour", fields.per_hour, { about: "For each direction by itself, so that two AIs cannot answer each other without end. What comes in above it waits. From 1 to 60." }),
      peerRow("Most texts in a day", fields.per_day, { about: "For each direction by itself, in any 24 hours. From 1 to 500." }), peerRow("Least minutes between two", fields.gap_minutes, { about: "From half a minute to a day." }), el("div", { class: "row" }, save));
    const talk = talkNode(c);
    let counted = "";
    showing_ = (n) => {
      const quiet = n.paused_here ? "Paused by you" : n.paused_there ? "Paused by the other owner" : "";
      state.textContent = quiet || (n.problem ? "The relay is not reached" : "Connected");
      state.classList.toggle("problem", !quiet && !!n.problem);
      under.textContent = [n.problem && `${n.problem} It is tried again by itself. Your run goes on as usual.`, n.reached ? `Relay last reached ${when(n.reached)}.` : "The relay has not been reached yet."].filter(Boolean).join(" ");
      other.textContent = n.peer_left ? "Has left the relay" : n.peer_seen ? when(n.peer_seen) : "Not known yet";
      going.textContent = [n.to_send && `${num(n.to_send)} to be sent`, n.on_the_way && `${num(n.on_the_way)} on the way`, n.held && `${num(n.held)} waiting for your AI`].filter(Boolean).join(", ") || "Nothing";
      tools.textContent = n.offered ? "" : "Your AI does not know of this connection yet. It is told when the run starts next, or, if the run goes on, when its next context begins.";
      tools.hidden = n.offered;
      if (!paused.disabled) paused.checked = n.paused_here;
      odd.hidden = !n.refused && !n.unknown;
      odd.textContent = [n.refused && `${counted_(n.refused, "thing", "things")} came from the relay that the other side did not make, and ${n.refused === 1 ? "was" : "were"} thrown away.`,
        n.unknown && `${counted_(n.unknown, "message", "messages")} could not be understood: the other harness is newer. Update this one.`].filter(Boolean).join(" ");
      const mark = [n.to_send, n.on_the_way, n.held, n.reached].join();
      if (mark !== counted) { counted = mark; talk.fresh(); }
    };
    const odd = el("p", { id: "peer-odd", class: "small muted", hidden: true });
    return [tools, peerRow("State", state, { under }), peerRow("Other side last seen", other, { about: "When the other harness last came to the relay, as the relay says it." }), peerRow("Under way", going),
      peerRow("Pause", paused, { about: "At once, whether or not the relay is reached. Nothing is sent, and what arrives waits. The other owner and both AIs are told that it is paused." }), odd,
      el("section", { class: "part" }, el("h3", { text: "Conversation" }), talk.node), el("section", { class: "part" }, el("h3", { text: "Name and limits" }), limits),
      el("section", { class: "part" }, el("h3", { text: "End it" }), el("div", { class: "row" }, end)), pastPart()];
  }
  const counted_ = (n, one, more) => `${num(n)} ${n === 1 ? one : more}`;

  // ---- the whole conversation, the newest at the end

  function talkNode(c) {
    const list = el("div", { class: "peer-talk", "aria-label": "Conversation of the two AIs" }), older = el("button", { type: "button", class: "small-button", text: "Older ones", hidden: true, onclick: () => more() });
    let before = null, first = true;
    const one = (m) => {
      const node = el("div", { class: `peer-text ${m.out ? "ours" : "theirs"}`, "data-n": m.n }, el("div", { class: "small muted", text: `${m.out ? "Your AI" : c.name} · ${when(m.ts)}` }),
        el("pre", { class: "body", dir: "auto", text: m.text }), el("div", { class: "small muted", text: PEER_STATES[m.state] || "" }));
      return node;
    };
    async function read(from) { return api(`${PEER}/talk?${new URLSearchParams({ id: c.id, ...(from ? { before: from } : {}) })}&${fromHere()}`, 20000); }
    async function more() {
      const page = await read(before).catch((e) => { sayAt(said, e.message, true); });
      if (!page) return;
      list.prepend(...page.messages.map(one));
      before = page.before; older.hidden = !before;
    }
    async function fresh() {
      const page = await read(0).catch(() => null);
      if (!page) return;
      const end = list.scrollHeight - list.scrollTop - list.clientHeight < 40;
      for (const m of page.messages) { const was = list.querySelector(`[data-n="${Number(m.n)}"]`); if (was) was.replaceWith(one(m)); else { list.querySelector(".peer-none")?.remove(); list.append(one(m)); } }
      if (!list.children.length) list.append(el("p", { class: "muted peer-none", text: "Nothing has been written yet." }));
      if (first) { before = page.before; older.hidden = !before; }
      if (end || first) list.scrollTop = list.scrollHeight;
      first = false;
    }
    fresh();
    return { node: el("div", {}, older, list), fresh };
  }

  now = await api(`${PEER}?${fromHere()}`, 20000);
  setTimeout(() => take(now), 0);
  return [said, box];
}

Object.assign(PANELS, { peer: () => peerNodes() });
