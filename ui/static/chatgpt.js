// Run Management, Models: signing in with ChatGPT, for the models that runs use by the user's own plan. The application
// answers all of it (app/chatgpt_sign_in.py). The sign-in itself is on OpenAI's page, in the browser of the PC. No token
// and no password ever comes to this page.
"use strict";

const USAGE_PAGE = "https://chatgpt.com/settings/usage";
const PLAN_EVERY = 2000;
const usageLink = (extra = {}) => el("a", { href: USAGE_PAGE, target: "_blank", rel: "noopener noreferrer", text: "Manage usage", ...extra });
const PLAN_ABOUT = "You sign in on OpenAI's own page and allow this program to use your plan. Your password never comes here, and your chats stay closed to it. Windows keeps the sign-in for your account on this PC. It stands in no backup, and the model cannot see it. Another program of your Windows account could read it.";
const AGREE_ABOUT = "A run goes on without you, so it asks for replies without asking you. All programs that use your plan share its limits. If you let ChatGPT use credits after them, this can cost money. You can end it at any time by signing out here.";
const WELCOME = "You're using your ChatGPT plan. The replies of runs with these models count against it. You can look at that and set a limit for this program in ChatGPT's settings, under Usage.";

// The accounts, and the way in and out. `only`: the account of one model. `changed` gets the accounts after each look.
function planPart({ said, only = null, changed = () => {} }) {
  const node = el("section", { id: "plan-part", class: "part" }, el("p", { class: "muted", text: "…" }));
  let agreed = false, waited = false, timer = null, more = false, last = null, privacy = null;    // (more: another account beside one that is there)
  async function ask(act, body = {}) {
    sayAt(said, "");
    try { show(await post(`/api/chatgpt/${act}`, body, 90000), true); return true; }
    catch (e) { sayAt(said, refusal(e), true); return false; }
  }
  async function read() {
    try { show(await api("/api/chatgpt/state", 20000)); }
    catch (e) { sayAt(said, e.message, true); again(); }
  }
  function again() { clearTimeout(timer); timer = setTimeout(() => { if (node.isConnected) read(); }, PLAN_EVERY); }
  const act = (text, name, onclick) => el("button", { type: "button", class: "small-button", text, "aria-label": `${text}, ${name}`, onclick });
  async function out(one) {
    if (await askFirst(`Sign out ${one.label}? Runs that use this plan wait until you sign in again.`, "Sign out") && await ask("out", { account: one.id })) agreed = false;
  }
  function account(one, now) {
    const state = one.usable ? "Signed in" : one.signed ? "The use of your plan was not allowed" : "Signed out";
    return el("div", { class: "setting run-row" }, el("span", { class: "any-wrap", text: one.label }), el("span", { class: "row" }, el("span", { class: one.usable ? "muted" : "problem", text: state }),
      !one.usable && now.here && !now.waits && act("Sign in again", one.label, () => begin(one)), one.signed && act("Sign out", one.label, () => out(one)),
      !one.signed && !one.used && act("Delete", one.label, () => ask("forget", { account: one.id }))));
  }
  const begin = (one = null) => {
    if (!one?.agreed && !agreed) { more = true; show(last); return sayAt(said, "Say first that runs may use your plan by themselves.", true); }
    return ask("begin", { agreed: true, ...(one ? { account: one.id } : {}) });
  };
  // `own`: this page asked for what ended last. Else it may be long ago.
  function show(now, own = false) {
    const mine = only ? now.accounts.filter((one) => one.id === only) : now.accounts, waits = now.waits;
    const agree = switchField("plan-agree", agreed, (on) => { agreed = on; });
    const open = now.here && !waits, there = mine.some((one) => one.usable), asks = open && (!there || more) && (!only || mine.some((one) => !one.agreed));
    last = now;
    node.replaceChildren(...[el("h3", { class: "with-info" }, "ChatGPT account", infoButton("the sign-in", PLAN_ABOUT)), ...mine.map((one) => account(one, now)),
      asks && cloudRow(now.agree, agree, { about: AGREE_ABOUT }),
      asks && (privacy ||= foldedProgramText("Privacy", "PRIVACY.md", "plan-privacy")),
      waits && el("div", { class: "row" }, el("span", { class: "muted", text: "Go on in the browser of the PC. This page waits for it." }), el("button", { type: "button", id: "plan-cancel", text: "Cancel", onclick: () => ask("cancel") })),
      open && !only && there && !more && el("div", { class: "row" }, el("button", { type: "button", id: "plan-more", text: "Use another account…", onclick: () => { more = true; show(now); } })),
      open && !only && (!there || more) && el("div", { class: "row" }, el("button", { type: "button", id: "plan-sign-in", class: "chatgpt-button", "data-oai-siwc-button": "", text: "Continue with ChatGPT", onclick: () => begin() })),
      !now.here && lineBelow("Sign in at the PC itself. The browser that opens is the one there."),
      el("div", { class: "small muted" }, "What your plan has left, and the permission you gave this program, stand in ChatGPT's settings. ", usageLink())].filter(Boolean));
    if (waits) { waited = true; more = agreed = false; again(); }
    else if (now.last.words && (own || waited)) {
      sayAt(said, now.last.words, !now.last.good);
      if (waited && now.last.first) askFirst(WELCOME, "Got it", true);
      waited = false;
    }
    changed(mine);
  }
  read();
  return node;
}

// On "Add a cloud model": whose plan, and then its models.
function planChoice(said, shown) {
  const pick = el("select", { id: "plan-account" }), row = cloudRow("Account to use", pick), button = shown.querySelector("button");
  const node = el("div", {}, planPart({ said, changed: (all) => {
    const good = all.filter((one) => one.usable), before = pick.value;
    pick.replaceChildren(...good.map((one) => el("option", { value: one.id, text: one.label })));
    pick.value = good.some((one) => one.id === before) ? before : good.at(-1)?.id || "";
    row.hidden = good.length < 2;
    button.disabled = !good.length;
  } }), row, shown);
  return { node, account: () => pick.value };
}
