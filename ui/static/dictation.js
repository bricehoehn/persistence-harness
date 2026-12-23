// Dictation: records, sends the sound to the PC while one speaks, and gives the text back. No button, no look and no
// words in the box: those belong to the page. Nothing is sent as a message here. See app/dictation.py.
"use strict";

// key: () => the page's key. changed: ({state, seconds, level, left}) => shows it. told: (words) => says why there is no text.
// done: (text) => puts it into the box. states: off, asking (for the microphone), recording, working.
function makeDictation({ key, changed, told, done }) {
  const MOST = 128 * 1024, OFTEN = 32000, TRIES = 12, AGAIN = 1000, LOOK = 300, WITHIN = 8000;      // (bytes; OFTEN: one second of sound. MOST goes within WITHIN on a slow line too)
  const OFF = { state: "off", seconds: 0, level: 0, left: 0 };
  const LOST = "The PC cannot be reached, so what you said last is lost.";
  let now = OFF, one = null;                           // the dictation at work, nothing else is ever spoken into

  const wait = (ms) => new Promise((run) => setTimeout(run, ms));
  const show = (more) => { now = { ...now, ...more }; changed(now); };

  async function ask(path, body, query = "") {
    const raw = body instanceof Uint8Array;
    const r = await fetch(`/api/dictation/${path}${query}`, {
      method: "POST", signal: AbortSignal.timeout(WITHIN), keepalive: path === "drop", credentials: "same-origin", cache: "no-store", body: raw ? body : JSON.stringify(body),
      headers: { "Content-Type": raw ? "application/octet-stream" : "application/json", "X-Window-Token": key() },
    });
    const said = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(said.error || `The PC answered ${r.status}.`), { status: r.status, ...said });
    return said;
  }
  // The way to the PC can be away for a moment, on a phone above all. A refusal is not asked again.
  async function surely(mine, path, body, query) {
    for (let n = 1; ; n++) {                             // (a line that says nothing: three times, less than the PC waits)
      try { return await ask(path, body, query); }
      catch (e) {
        if (e.status && e.status !== 503) throw e;
        if (e.name === "TimeoutError") n += 3;
        if (n >= TRIES || one !== mine) throw new Error(LOST);
        await wait(AGAIN);
      }
    }
  }

  function noMicrophone(e) {
    const why = {
      NotAllowedError: "The microphone is not allowed for this page. Allow it in the settings of the browser or of Windows, then press again.",
      NotFoundError: "No microphone was found.",
      NotReadableError: "The microphone cannot be used now. Perhaps another program has it.",
    };
    return why[e.name] || `The microphone could not be opened. (${e.name || "Error"})`;
  }

  async function open(mine) {
    if (!navigator.mediaDevices?.getUserMedia || !window.AudioWorkletNode) {
      throw new Error("This browser gives no microphone here. Open the page at its https address, in a newer browser.");
    }
    mine.sound = new AudioContext();                     // (at once: a phone allows it only in the press itself)
    const asked = navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: false, noiseSuppression: true, autoGainControl: true } });
    asked.then((got) => { mine.line = got; if (one !== mine) shut(mine); }, () => {});
    try { await asked; } catch (e) { throw new Error(noMicrophone(e)); }
    await Promise.all([mine.sound.resume(), mine.sound.audioWorklet.addModule("/static/dictation-worklet.js")]);
    if (one !== mine) return;
    mine.node = new AudioWorkletNode(mine.sound, "dictation", { numberOfOutputs: 0 });
    mine.node.port.onmessage = ({ data }) => heard(mine, data);
    mine.sound.createMediaStreamSource(mine.line).connect(mine.node);
    for (const track of mine.line.getTracks()) track.addEventListener("ended", () => { if (one === mine) end(); });
    show({ state: "recording" });
  }

  function heard(mine, piece) {
    if (one !== mine) return;
    if (piece === null) { mine.flushed(); return; }
    mine.pieces.push(new Uint8Array(piece));
    mine.waiting += piece.byteLength;
    mine.all += piece.byteLength;
    const loudest = new Int16Array(piece).reduce((most, v) => Math.max(most, Math.abs(v)), 0);
    const seconds = Math.floor(mine.all / OFTEN);
    if (now.state === "recording") show({ seconds, level: loudest / 32768, left: mine.most - seconds });
    if (seconds >= mine.most) end();
    if (mine.waiting >= OFTEN) send(mine);
  }

  // One piece after the other, each until the PC has it.
  function send(mine) {
    mine.sending = mine.sending.then(async () => {
      while (mine.pieces.length && one === mine && mine.id) {
        const some = [];
        let size = 0;
        while (mine.pieces.length && size + mine.pieces[0].length <= MOST) { size += mine.pieces[0].length; some.push(mine.pieces.shift()); }
        mine.waiting -= size;
        const body = new Uint8Array(size);
        let at = 0;
        for (const piece of some) { body.set(piece, at); at += piece.length; }
        const got = await surely(mine, "sound", body, `?id=${mine.id}&n=${mine.n}`);
        mine.n = got.n;
        if (got.state === "failed" && now.state === "recording") end();
      }
    }).catch((e) => fail(mine, e));
  }

  function shut(mine) {
    for (const track of mine.line?.getTracks() || []) track.stop();
    if (mine.sound && mine.sound.state !== "closed") mine.sound.close().catch(() => {});
    mine.line = null;
  }

  function over(mine) {
    if (one !== mine) return false;
    one = null;
    shut(mine);
    if (mine.id) ask("drop", { id: mine.id }).catch(() => {});
    show(OFF);
    return true;
  }
  function fail(mine, e) { if (over(mine)) told(e.message); }

  async function start(language) {
    if (one) return;
    const mine = one = { pieces: [], waiting: 0, all: 0, n: 0, most: 600, id: "", sending: Promise.resolve() };
    const flushed = new Promise((run) => { mine.flushed = run; });
    mine.last = flushed;
    show({ ...OFF, state: "asking" });
    // Both at once: the speech program is opened while the browser asks for the microphone.
    const begun = ask("start", language ? { language } : {}).then((got) => {
      if (one !== mine) { ask("drop", { id: got.id }).catch(() => {}); return; }
      mine.id = got.id;
      mine.most = got.seconds;
      if (mine.pieces.length) send(mine);
    });
    mine.begun = begun;
    try { await Promise.all([begun, open(mine)]); } catch (e) { fail(mine, e); }
  }

  async function end() {
    const mine = one;
    if (!mine || now.state !== "recording") return;
    show({ state: "working", level: 0 });
    try {
      mine.node.port.postMessage("end");
      await Promise.race([mine.last, wait(1000)]);         // (a phone may have stopped the sound by itself)
      shut(mine);
      await mine.begun;
      send(mine);
      await mine.sending;
      let got;
      while (one === mine && (got = await surely(mine, "text", { id: mine.id, n: mine.n })).state === "working") await wait(LOOK);
      if (!over(mine)) return;
      if (got.text) done(got.text);
      if (got.why) told(got.why);
    } catch (e) { fail(mine, e); }
  }

  return {
    get now() { return now; },
    start, end,
    press: (language) => (one ? end() : start(language)),
    drop: () => { if (one) over(one); },
  };
}
