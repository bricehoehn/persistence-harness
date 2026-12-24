// Puts the page to work: its first answers, the one request a second, and what the keys do. Loaded last.
"use strict";

// ---------------------------------------------------------------- the one request a second

async function poll() {
  if (!S.ready || S.polling) return;
  if (S.left) return pollElsewhere();
  S.polling = true;
  const gone = new Promise((done) => { S.goneFrom = done; });              // (the rhythm goes on when the page is left)
  // Only a poll started after the switch was acknowledged can unlock it.
  const refreshPc = S.pcBusy === "refresh";
  const observation = S.observation;
  try {
    const r = await Promise.race([api(`/api/poll?after=${S.lastId}&${fromHere()}`, 10000), gone]);
    if (!r) return;
    readObservation(r.observation, observation);
    readApproval(r.approval_pending);
    readAutomation(r.automation);
    S.failures = 0;
    S.shut = false;
    showConnection(null);
    S.heard = Date.now() / 1000;
    if (r.last < S.lastId) return leaveRun(true);        // (the archive was put back: its numbers begin again)
    S.lastId = nextAfter(S.lastId, r);
    if (!S.awayLoading) store.set("lastSeen", S.lastId);
    if (refreshPc) S.pcBusy = false;
    Activity.take(r.items);
    heldItems(r.items);
    showStatus(r.status);
    if (!S.held.length && !r.more) settleReplies();
    if (r.more) setTimeout(poll, 50);
    if (S.outdated) loadWhenCalm();
  } catch (e) {
    S.failures += 1;
    if (detailVisible("health")) followState();
    S.shut = keyEnded(e);
    showConnection(e);
    readObservation(null, observation);
    readApproval(null);
    if (S.powerKind === "start") closeConfirm(false);       // (a question about a stop stays: the viewer may just be changing)
    $("power-start").disabled = true;
    syncPcButton();
    setText("state", Moved.trouble(e) ? "Another run is shown now" : "Reconnecting…");
    setText("doing", "");
    $("dot").className = "wrong";
    $("status-line").title = "Unable to reach the PC. Showing the last known status.";
  } finally {
    S.polling = false;
  }
}

function schedule() {
  const wait = document.hidden ? 10000 : (S.failures ? Math.min(10000, 1000 * S.failures) : 1000);
  setTimeout(async () => { if (!S.shut || S.left) await poll(); schedule(); }, wait);
}

async function initialRead(path, warn) {
  for (;;) {
    try { return await api(path, 10000); }
    catch (e) { warn(e); await pause(3000); }
  }
}

async function start() {
  for (const kind of ["mousedown", "click"]) document.addEventListener(kind, dropSecondClick, true);
  $("changed-load").addEventListener("click", loadByHand);
  for (const kind of ["pointerdown", "keydown", "input", "click"]) addEventListener(kind, () => { S.touched = performance.now(); S.callOff?.(); }, true);
  addEventListener("input", (e) => { if (e.target.id !== "message" && e.target.matches("textarea, input:not([type]), input[type=text], input[type=number], input[type=search]")) typedInto.add(e.target); }, true);
  const place = Tab.take("place"), dismissSidebar = setupSidebar();
  for (const b of document.querySelectorAll("#views button")) b.addEventListener("click", () => onceReady(() => (b.dataset.view === "stream" ? toMessages() : showView("screen"))));
  const warn = (e) => { setText("state", "No answer from the PC. Trying again…"); S.failures += 1; showConnection(e); };
  $("connection-info").append(infoButton("stopping without this page", loadedWith("app")
    ? "On the PC, “Stop the run” and “Emergency stop” at the program's icon beside the clock work without this page. Emergency stop is in the Start menu too."
    : "On the PC, “Stop the model” and “Emergency stop” in the program's folder work without this page."));
  $("connection-try").addEventListener("click", poll);
  // A page whose key has ended asks once more when there is a reason to: a page of the viewer was opened in this
  // browser, which gave it the new key, or the owner comes back to this one.
  addEventListener("storage", (e) => { if (e.key === OPENED && S.shut) poll(); });
  addEventListener("focus", () => { if (S.shut) poll(); });
  try { localStorage.setItem(OPENED, `${Page.start} ${Date.now()}`); } catch { /* full or off */ }
  S.info = await initialRead("/api/life", warn);
  readObservation(S.info.observation);
  $("approval-review").addEventListener("click", openApproval);
  $("approval-hide").addEventListener("click", () => {
    $("approval-alert").hidden = true;
    (showing($("sidebar-runs")) ? $("sidebar-runs") : $("sidebar-toggle")).focus();
  });
  readApproval(S.info.approval_pending);
  setupPower();
  setupName();
  showName();
  S.stay = follower($("stream"), $("newer"), (on) => { if (on) S.pendingNewer = 0; newerButton(); }, atNewest);
  Device.around = keepReading;
  if (!Object.hasOwn(Device.saved, "notify") && store.get("notify", false)) Device.set({ notify: true });       // (it was kept for each run before)
  $("tab-screen").hidden = !hasScreen();
  if (noRun()) { document.body.classList.add("no-run"); $("large").append(...noRunNodes()); }
  if (S.info.bookmarks) loadMarks().catch(() => {});       // (a bookmark's own editor and page say what is wrong)
  showView(place?.view || store.get("view", "stream"));
  setupFilters();
  setupTips();
  if (S.info.help) setupHelp();
  if (S.info.help) window.Phone?.register();       // (`help`: the application says it, on an added device too)
  setupComposer();
  takeOutgoing();
  showKept();
  if (S.info.help) { followAsks(); setupDictation(); followCost(); }
  keepMessage();
  setupPc();
  const lastSeen = store.get("lastSeen", null);
  const observation = S.observation;
  const first = await initialRead(`/api/poll?after=999999999999&${fromHere()}`, warn);
  readObservation(first.observation, observation);
  readApproval(first.approval_pending);
  S.lastId = first.last;
  showStatus(first.status);
  if (lastSeen !== null && lastSeen < S.lastId) loadAway(lastSeen);
  else {
    if (lastSeen === S.lastId) S.unchangedItem = lastSeen;
    store.set("lastSeen", S.lastId);
  }
  S.ready = true;
  S.failures = 0;
  showConnection(null);
  schedule();
  screenLoop();
  liveLoop();

  $("skip-stream").addEventListener("click", () => $(canWrite() ? "message" : "stream").focus());
  $("stream").addEventListener("scroll", () => {
    const st = $("stream");
    if (st.scrollTop < 200) loadOlder();
    if (S.mode === "stream" && !S.atEnd && st.scrollHeight - st.scrollTop - st.clientHeight < 40) loadNewerPage();
  });
  $("newer").addEventListener("click", () => { $("search").value = ""; if (atNewest()) S.stay.set(true); else loadNewest(); });
  const searchButton = $("search-open");
  const closeSearch = () => {
    if (searchButton.getAttribute("aria-expanded") !== "true") return;
    searchButton.setAttribute("aria-expanded", "false");
    searchButton.focus();
  };
  searchButton.addEventListener("click", () => {
    searchButton.setAttribute("aria-expanded", "true");
    $("search").focus();
  });
  $("search-close").addEventListener("click", closeSearch);
  $("search-form").addEventListener("submit", (e) => {
    e.preventDefault();
    closeSearch();
    search($("search").value);
  });
  $("stream-tools").addEventListener("focusout", (e) => {
    if (e.relatedTarget && !$("stream-tools").contains(e.relatedTarget)) searchButton.setAttribute("aria-expanded", "false");
  });
  $("search").addEventListener("input", () => { if (!$("search").value && S.mode === "search") loadNewest(); });      // (emptied: back to the stream)
  if (checkpointsEnabled()) {
    $("checkpoint-open").hidden = false;
    $("checkpoint-open").addEventListener("click", () => saveCheckpoint(checkpointSaid));
  }
  // (the charts are drawn in the colours of the moment)
  document.addEventListener("appearance", () => { if (detailVisible("details") && document.querySelector("#panel canvas")) showTab("details", true); });
  arrows("views", (b) => showView(b.dataset.view));
  arrows("pages", (b) => showTab(b.dataset.page));
  // The filter closes at a click elsewhere, as a menu does.
  document.addEventListener("click", (e) => { if (!$("filter-box").contains(e.target)) $("filter-box").open = false; });
  $("overlay").addEventListener("click", closeLarge);
  $("overlay").addEventListener("keydown", (e) => { if (e.key === "Tab") e.preventDefault(); });        // (nothing else to go to)
  $("screen-img").addEventListener("click", () => enlarge($("screen-img").src, true));
  $("screen-img").addEventListener("keydown", (e) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); enlarge($("screen-img").src, true); } });
  // Notices take no room: they lie under the row of tabs, of the Live view or of the page over it, centred over what is read (style.css).
  const position = () => {
    const strip = $("strip").getBoundingClientRect(), row = $($("drawer").hidden ? "views-row" : "pages").getBoundingClientRect(), news = $("news");
    news.style.setProperty("--news-top", Math.ceil(row.height ? Math.max(strip.bottom, row.bottom) : strip.bottom) + 4 + "px");
    const half = Math.min(440, innerWidth - 24) / 2 + 12;
    news.style.setProperty("--news-mid", row.width ? Math.round(Math.min(Math.max(row.left + row.width / 2, half), innerWidth - half)) + "px" : "50%");
    $("ask").style.setProperty("--news-top", Math.ceil(strip.bottom) + 8 + "px");
    lookForSeen();
    placeLarge();
  };
  const said = () => { for (const n of $("news").children) settleNews(n); position(); };
  const placing = new ResizeObserver(position);
  placing.observe($("views-row")); placing.observe($("pages"));
  placing.observe($("news")); placing.observe($("strip"));
  // (a card can change what it is without changing the size of the area)
  if (globalThis.MutationObserver) {
    new MutationObserver(said).observe($("news"), { subtree: true, childList: true, characterData: true, attributeFilter: ["class", "hidden"] });
  }
  for (const id of ["changed", "connection"]) $(`${id}-hide`).addEventListener("click", () => { $(id).dataset.gone = ""; });
  said();
  addEventListener("resize", position);
  addEventListener("resize", placeLarge);
  addEventListener("resize", () => writeTo());
  addEventListener("scroll", placeLarge, { passive: true });
  addEventListener("scroll", position, { passive: true });
  $("stream").addEventListener("scroll", lookForSeen, { passive: true });
  addEventListener("resize", lookForSeen);
  addEventListener("scroll", lookForSeen, { passive: true });          // (the page itself, on a small screen)
  addEventListener("blur", () => seenEdges.clear());
  document.addEventListener("visibilitychange", () => seenEdges.clear());
  document.addEventListener("visibilitychange", lookForSeen);
  addEventListener("focus", lookForSeen);
  document.addEventListener("keydown", confirmByEnter, true);
  document.addEventListener("click", askElsewhere, true);
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    if (S.powerKind) closeConfirm();
    else if (answerAsk) answerAsk(false);
    else if (dictating() && $("drawer").hidden) dictation.drop();
    else if (Tip.from) Tip.hide();
    else if (!$("overlay").hidden) closeLarge();
    else if (dismissSidebar()) return;
    else if (searchButton.getAttribute("aria-expanded") === "true") closeSearch();
    else if ($("filter-box").open) { $("filter-box").open = false; $("filter-box").firstElementChild.focus(); }
    else if (!$("drawer").hidden) escapeQuestion() || closeDrawer();
  });
  document.addEventListener("visibilitychange", () => { if (!document.hidden) poll(); });
  resumePlace(place);
  S.early?.();
  if (!hasRuns()) return;
  resumeStart().catch(() => {});                           // (the list of the runs says how it stands too)
  if (noRun() && !place?.page) openDrawer("runs");
  if (first.status.awaiting_archive && !place?.page) showOpenRun();        // (never started: there is nothing else to see yet)
}

// The arrow keys, Home and End between the tabs of one row.
function arrows(id, go) {
  $(id).addEventListener("keydown", (e) => {
    const tabs = [...document.querySelectorAll(`#${id} button`)].filter((b) => !b.hidden), i = tabs.indexOf(document.activeElement);
    const to = { ArrowRight: i + 1, ArrowLeft: i - 1 + tabs.length, Home: 0, End: tabs.length - 1 }[e.key];
    if (to === undefined || i < 0) return;
    e.preventDefault();
    const next = tabs[to % tabs.length];
    next.focus(); go(next);
  });
}

// (the last file of the page: everything it uses is there, or the page loads itself again: whole.js)
if (!globalThis.Whole?.missing) start().catch((e) => { setText("state", `The page could not start: ${e.message}`); });
