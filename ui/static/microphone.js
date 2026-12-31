// Dictation on the page: the microphone beside the text box, and Settings, Dictation, where its speech model is added.
// dictation.js records and gets the text; app/dictation.py on the PC turns the sound into words. What is dictated goes
// into the box as if it had been typed, and is never sent by itself.
"use strict";

let dictation = null;                                                  // (null: this program has none)
const dictating = () => !!dictation && dictation.now.state !== "off";
const chosenSpeech = (now = S.dictation) => now.models.find((one) => one.id === now.model);
const languageName = (code) => { try { return new Intl.DisplayNames(["en"], { type: "language" }).of(code); } catch { return code; } };

async function setupDictation() {
  try { S.dictation = await api("/api/dictation", 10000); } catch { return; }
  if (!canWrite()) return;
  const button = $("dictate"), line = $("dictating");
  dictation = makeDictation({ key: () => TOKEN, told: alertLine, done: intoText, changed({ state, seconds, level, left }) {
    const on = state === "recording";
    button.classList.toggle("on", on);
    button.setAttribute("aria-pressed", String(on));
    button.title = on ? "Stop dictation" : "Dictate";
    button.disabled = state === "asking" || state === "working";
    line.hidden = state === "off";
    setText("dictating-words", { asking: "Allow the microphone…", recording: "Listening", working: "Transcribing…" }[state] || "");
    setText("dictating-time", on ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, "0")}${left < 60 ? `, ${left} s left` : ""}` : "");
    $("dictating-level").hidden = !on;
    $("dictating-level").value = on ? Math.min(1, level * 1.5) : 0;
  } });
  button.hidden = false;
  button.addEventListener("click", () => {
    if (Half.other?.dictating()) Half.other.endDictation();               // (one microphone)
    if (!dictating()) setText("sent-line", "");
    const { model, language } = S.dictation, known = chosenSpeech()?.languages || [];
    if (!dictating() && !model) return openDictation("Dictation needs a speech model on this PC. Nothing you say leaves your devices.");
    const own = (navigator.language || "").split("-")[0], spoken = language || (known.includes(own) ? own : "");
    if (!dictating() && !spoken) return openDictation("Choose the language you speak.");
    dictation.press(spoken);                                           // (in the press itself: a phone allows the microphone only there)
    if (!language) post("/api/dictation/settings", { language: spoken }, 10000).then((now) => { S.dictation = now; }, () => {});
  });
  $("dictating-cancel").addEventListener("click", () => { dictation.drop(); $("message").focus(); });
  addEventListener("pagehide", () => dictation.drop());
  document.addEventListener("visibilitychange", () => { if (document.hidden) dictation.end(); });       // (nobody sees that the microphone is on)
}

// Where the cursor stands, behind what is marked: it comes later than the press, so it takes nothing away.
function intoText(text) {
  const box = $("message"), at = box.selectionEnd ?? box.value.length, before = box.value.slice(0, at), after = box.value.slice(at);
  const put = `${before && !/\s$/.test(before) ? " " : ""}${text}${after && !/^\s/.test(after) ? " " : ""}`;
  box.value = before + put + after;
  const other = document.activeElement;
  if (!other || [box, document.body, $("dictate")].includes(other)) {     // (else it is at another field or a question: there it stays)
    box.focus();
    box.setSelectionRange?.(before.length + put.length, before.length + put.length);
  }
  messageChanged();
  keepText();
}

// ---- Settings, Dictation

const endDictation = () => dictation?.end(), dropDictation = () => dictation.drop();

let dictationNotice = "";
function openDictation(words) { if (Half.run) return Half.other.openDictation(words); dictationNotice = words; openDrawer("dictation"); }

async function dictationPage() {
  const said = el("div", { id: "dictation-said", role: "status" }), body = el("div"), page = el("div", { id: "dictation-page" }, el("p", { class: "muted", text: "Write a message by speaking, with the microphone beside the text box. What you say is turned into text on this PC, goes nowhere else and is not kept." }), said, body);
  let again = 0, review = null;
  const act = async (path, given, words = "") => {
    try { show(await post(`/api/dictation/${path}`, given, 60000)); sayAt(said, words); return true; }
    catch (e) { if (e.answer?.review) { review = e.answer.review; await read(); sayAt(said, "Something has changed meanwhile. Look at it once more.", true); } else { sayAt(said, refusal(e), true); read(); } return false; }
  };
  const choice = (id, words, options, value, key, about) => {
    const box = el("select", { id, onchange: () => act("settings", { [key]: box.value }) }, ...options.map(([one, text]) => el("option", { value: one, text })));
    box.value = value;
    return setting(el("span", { class: "with-info" }, el("label", { for: id, text: words }), about && infoButton(words.toLowerCase(), about)), box);
  };
  function settings(now) {
    const model = chosenSpeech(now), there = now.models.filter((one) => one.added);
    if (!model) return [];
    const every = el("input", { id: "dictation-every", type: "checkbox", role: "switch", onchange: () => act("settings", { every_word: every.checked }) });
    every.checked = now.every_word;
    const languages = model.languages.map((code) => [code, languageName(code)]).sort((a, b) => a[1].localeCompare(b[1]));
    return [there.length > 1 && choice("dictation-model", "Speech model", there.map((one) => [one.id, one.title]), now.model, "model"),
      choice("dictation-language", "Language you speak", [...(now.language ? [] : [["", "Choose…"]]), ...languages], now.language, "language"),
      model.cleans && setting(el("span", { class: "with-info" }, el("label", { for: every.id, text: "Word for word" }), infoButton("word for word", "Every word as it was spoken, with “um” and false starts. Off: without them.")), every)];
  }
  const model = (one, now) => el("li", { class: "card" }, el("div", { class: "card-head" }, el("strong", { class: "card-name", text: one.title }), one.added ? el("span", { class: "tag", text: "Added" }) : one.recommended && el("span", { class: "tag", text: "Recommended" }),
    el("span", { class: "card-actions" }, one.added ? el("button", { type: "button", text: "Delete", "aria-label": `Delete ${one.title}`, onclick: async () => { if (await askFirst(`Delete ${one.title}, ${gb(one.bytes)}?`, "Delete")) act("remove", { id: one.id }, `${one.title} is deleted.`); } })
      : !now.adding && review?.id !== one.id && el("button", { type: "button", text: "Add…", "aria-label": `Add ${one.title}`, onclick: () => look(one) }))),
  el("div", { class: "muted", text: [one.words, one.added ? gb(one.bytes) : one.bytes_left ? `${gb(one.bytes_left)} to download` : "Already on this PC"].filter(Boolean).join(" · ") }), review?.id === one.id && !now.adding && reviewNode(one));
  async function look(one) {
    sayAt(said, "");
    try { ({ review } = await post("/api/dictation/look", { id: one.id }, 60000)); await read(); body.querySelector("#dictation-add")?.focus(); } catch (e) { sayAt(said, refusal(e), true); }
  }
  // (before the yes: exactly what is loaded, from whom, and where it goes)
  const reviewNode = (one) => el("div", { class: "checkpoint-ask", role: "group", "aria-label": `Add ${one.title}` }, downloadList(review.items), spaceWords(review.space), ...[review.words || []].flat().filter(Boolean).map((words) => el("p", { class: "muted", text: words })),
    el("div", { class: "row" }, el("button", { type: "button", text: "Cancel", onclick: () => { review = null; read(); } }),
      el("button", { id: "dictation-add", type: "button", class: "primary", disabled: review.space?.enough === false, text: review.bytes_left ? `Download ${gb(review.bytes_left)} and add` : "Add", onclick: async (e) => { e.currentTarget.disabled = true; const { id, key } = review; review = null; await act("add", { id, key }); } })));
  function show(now) {
    S.dictation = now;
    const at = document.activeElement?.id;
    body.replaceChildren(...settings(now).filter(Boolean), now.adding ? el("ul", { class: "cards" }, jobCard(now.adding, (path, _given, words) => act(path, {}, words))) : "",
      el("section", { class: "part" }, el("h3", { text: "Speech models" }), el("ul", { id: "speech-models", class: "cards" }, ...now.models.map((one) => model(one, now)))));
    if (at && body.querySelector(`#${CSS.escape(at)}`)) body.querySelector(`#${CSS.escape(at)}`).focus({ preventScroll: true });
    clearTimeout(again);
    if (now.adding) again = setTimeout(() => { if (page.isConnected) read(); }, 1000);
  }
  async function read() {
    try { show(await api("/api/dictation", 20000)); }
    catch (e) { sayAt(said, e.message, true); again = setTimeout(() => { if (page.isConnected) read(); }, 5000); }
  }
  await read();
  if (dictationNotice) sayAt(said, dictationNotice);
  dictationNotice = "";
  return [page];
}

Object.assign(PANELS, { dictation: dictationPage });
