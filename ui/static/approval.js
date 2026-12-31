// A tool call that waits for a yes, and Watch only.
"use strict";

// What each of two models waits with, and what was last decided there. One is told of at a time: it stays until it is
// answered or gone, unless its notice was put away when another came.
const Asked = new Map(), Decided = new Map();

function readApproval(id, half = Half) {
  if (!validDigest(id) || id === Decided.get(half)) id = null;
  const fresh = id && Asked.get(half) !== id, { approval } = S;
  if (id) Asked.set(half, id); else Asked.delete(half);
  if (!approval && !id) return;
  if (approval && Asked.get(approval.half) === approval.id
      && !(fresh && $("approval-alert").hidden && ($("drawer").hidden || !$("approval-panel")))) return;
  const next = fresh ? [half, id] : [...Asked][0];
  S.approval = next ? { half: next[0], id: next[1] } : null;
  id = S.approval?.id;
  $("approval-alert").hidden = !id;
  if (Half.twin) $("approval-alert").dataset.whose = S.approval?.half.label || "";
  $("sidebar-runs").classList.toggle("pending", !!id);
  $("sidebar-runs").title = id ? "Run Management · Tool approval pending" : "";
  $("sidebar-runs").setAttribute("aria-label", id ? "Run Management · Tool approval pending" : "Run Management");
  nameToggle();
  $("approval-panel")?.syncApproval?.();
}

function openApproval() {
  if (!S.approval) return;
  $("approval-alert").hidden = true;
  openDrawer("approval");
}

async function approvalPage() {
  const request = S.approval, path = "/api/approval", its = () => Halves.at(request?.half);
  const status = el("div", { id: "approval-status", role: "status" });
  const view = el("section", { id: "approval-panel", class: "draft-page" }, el("h3", { text: `Tool approval${Half.twin && request ? ` for ${request.half.whose}` : ""}` }), status);
  let item;
  if (request) {
    try { item = (await its().api(path, 10000)).pending; }
    catch { status.textContent = "No answer from the PC. Open this again."; return [view]; }
  }
  const identifier = (value) => typeof value === "string" && /^[a-zA-Z0-9_-]{1,128}$/.test(value);
  if (!request || request !== S.approval || item?.request_id !== request.id ||
      typeof item.run_id !== "string" || !/^[0-9a-f]{32}$/.test(item.run_id) ||
      !Number.isSafeInteger(item.context) || item.context <= 0 || !identifier(item.call_id) || !identifier(item.tool) ||
      typeof item.inputs_json !== "string" || !/^[ -~]{2,65536}$/.test(item.inputs_json) ||
      !Number.isFinite(item.expires_at) || !Number.isFinite(new Date(item.expires_at * 1000).getTime())) {
    status.textContent = "This request is no longer pending.";
    return [view];
  }
  const deny = el("button", { id: "approval-deny", type: "button", text: "Deny", onclick: () => decide(false) });
  const opened = performance.now();
  const allow = el("button", { id: "approval-allow", type: "button", text: "Allow once", onclick: (e) => {
    if (!e?.detail || performance.now() - opened >= 500) return decide(true);
  } });
  const actions = el("div", { class: "row" }, deny, allow);
  const inputs = el("pre", { id: "approval-inputs", text: item.inputs_json });
  view.append(el("h3", { text: item.tool }),
    el("div", { class: "small muted", text: `Run ${item.run_id} · Context ${item.context} · Call ${item.call_id}` }),
    el("div", { text: "Expires " + new Date(item.expires_at * 1000).toISOString().slice(11, 19) + " UTC" }), inputs,
    ...(item.tool === "set_watch" ? [el("strong", { text: "A watch can run its shell command repeatedly without asking again." })] : []),
    el("div", { class: "muted", text: "This decision covers one call. Other tools, including shell and desktop access, may still allow the same action." }),
    status, actions);
  let finished = false, busy = false;
  function finish(text) {
    finished = true;
    deny.disabled = allow.disabled = actions.hidden = true;
    status.textContent = text;
  }
  const expired = () => Date.now() >= item.expires_at * 1000;
  function sync() {
    if (finished || busy) return;
    if (request !== S.approval || expired()) return finish("Request expired or no longer pending.");
    deny.disabled = allow.disabled = !S.observation || observationBlocked();
    status.textContent = allow.disabled ? "Watch only is on: turn it off on the page of the run to decide." : "";
  }
  view.syncApproval = sync;
  sync();
  setTimeout(sync, Math.max(0, Math.ceil(item.expires_at * 1000 - Date.now())));
  async function decide(approved) {
    const visible = () => !document.hidden && !$("drawer").hidden && $("panel").contains(view);
    sync();
    if (finished || busy || allow.disabled || !visible()) return;
    const mode = S.observation;
    busy = deny.disabled = allow.disabled = true;
    status.textContent = "Checking request…";
    try {
      const { pending } = await its().api(path, 10000);
      if (request !== S.approval || expired() || !visible() || !mode || mode !== S.observation || observationBlocked() ||
          inputs.textContent !== item.inputs_json || !["request_id", "run_id", "context", "call_id", "tool", "inputs_json", "expires_at"]
            .every((key) => pending?.[key] === item[key])) {
        return finish("Request or viewer changed. No decision sent.");
      }
    } catch { return finish("Could not confirm the request. No decision sent."); }
    // A lost acknowledgement must not resubmit a one-time decision.
    Decided.set(request.half, request.id);
    readApproval(null, request.half);
    status.textContent = "Recording decision…";
    try {
      const receipt = await its().post(path, { request_id: request.id, allow: approved }, 10000);
      if (receipt?.recorded !== true || receipt.error) throw new Error();
      finish(approved ? "Permission recorded for this call. Execution is unconfirmed." : "Denial recorded for this call.");
    } catch (e) {
      finish(e.refused ? "Decision refused. The request may have expired or changed." : "Decision unconfirmed. Do not repeat it.");
    }
  }
  return [view];
}

function observationBlocked() {
  const mode = S.observation;
  return !!(mode && (mode.enabled || mode.pending || mode.unknown));
}

function showObservation(toggle, status) {
  const mode = S.observation;
  const wait = !!(mode.pending || mode.unknown);
  toggle.checked = mode.enabled;
  if (wait && document.activeElement === toggle) toggle.focusAgain = holdFocus(toggle.parentNode);
  toggle.disabled = wait;
  if (!wait) { toggle.focusAgain?.(); toggle.focusAgain = null; }
  status.textContent = mode.pending ? "…" : mode.unknown ? "No answer yet. Looking again…" : "";
}

function setObservation(mode) {
  S.observation = mode;
  $("approval-panel")?.syncApproval?.();
  setText("observation-mark", mode.enabled ? (Half.twin ? "Watch only" : "Watch only · ") : "");
  const toggle = $("observation-toggle");
  if (toggle) showObservation(toggle, $("observation-status"));
  for (const half of Halves.parts()) half.observed();
}

// A poll that predates a change can report a newer revision, but cannot clear an uncertain result.
function readObservation(value, atRequest) {
  const mode = S.observation;
  if (typeof value?.enabled !== "boolean" || !Number.isSafeInteger(value.revision) || value.revision < 0) {
    if (mode && mode === atRequest && !mode.unknown) setObservation({ ...mode, unknown: true });
    return;
  }
  const confirmed = mode?.unknown && mode === atRequest && mode.revision === value.revision && mode.enabled === value.enabled;
  if (!mode || value.revision > mode.revision || confirmed) {
    setObservation({ enabled: value.enabled, revision: value.revision, pending: mode?.pending });
  }
}

// The switch, on the page of the run.
function watchNodes() {
  const toggle = el("input", { id: "observation-toggle", type: "checkbox", role: "switch", onchange: changeObservation, "aria-describedby": "observation-status" });
  const status = el("div", { id: "observation-status", role: "status", class: "small" });
  showObservation(toggle, status);
  return el("div", { class: "setting run-row", id: "row-watch" }, el("span", { class: "with-info" }, el("label", { for: toggle.id, text: "Watch only" }),
    infoButton("Watch only", "Nothing you do by accident reaches the run: no message, no start, no switch, no going back to a checkpoint. Work in progress continues. Stop and Emergency stop always work." +
      (S.info.automation ? " Scheduled messages that fall due are put on hold." : ""))), toggle, status);
}

async function changeObservation() {
  const mode = S.observation;
  if (!mode || mode.pending || mode.unknown) return;
  const enabled = !mode.enabled;
  setObservation({ ...mode, pending: true });
  let result;
  try { result = await post("/api/observation", { enabled, revision: mode.revision }, 10000); }
  catch { /* The next regular poll checks the shared state. */ }
  if (S.observation.revision > mode.revision) setObservation({ ...S.observation, pending: false });
  else if (result?.enabled === enabled && result.revision === mode.revision + 1) setObservation({ enabled, revision: result.revision });
  else setObservation({ ...mode, unknown: true });
}

Object.assign(PANELS, {
  approval: () => approvalPage(),
});
