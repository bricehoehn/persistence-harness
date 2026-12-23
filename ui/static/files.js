// Files of any kind with a message, both ways: chosen, dropped or pasted here and sent ahead of their message in pieces;
// those of the model stand under its message, to be saved. Only where the run can take them (`files` in /api/life);
// elsewhere one text and pictures go inside the message itself (composer.js).
"use strict";

const takesFiles = () => S.info?.files?.in === true;
const FILES_AT_ONCE = 500, FILE_TRIES = 8;

// ---- choosing: every file with its place in its folder. One entry is what one sees: a file, or a whole folder.

function addFiles(rows) {
  const { max_bytes: most, max_files: count } = S.info.files;
  for (const { file } of rows.filter(({ file: { size } }) => size > most)) S.problems.push(`${file.name} is ${diskSize(file.size)}. One file may have at most ${diskSize(most)}.`);
  const good = rows.filter(({ file }) => file.size <= most), left = Math.max(0, count - S.files.length);
  if (good.length > left) S.problems.push(`At most ${num(count)} files go with one message: ${num(good.length - left)} left out.`);
  // (two of one name from two folders: the PC would take the second for the first where size and time are equal)
  const free = (path) => { let name = path; for (let n = 2; S.files.some((one) => one.path === name); n++) name = path.replace(/(\.[^.]*)?$/, (end) => ` (${n})${end}`); return name; };
  for (const row of good.slice(0, left)) S.files.push({ ...row, path: row.path.includes("/") ? row.path : free(row.path), url: /^image\/(png|jpeg|gif|webp)$/.test(row.file.type) && !row.path.includes("/") ? URL.createObjectURL(row.file) : "" });
}

// What was dropped, folders too. (The entries are asked for at once: they are gone after the event.)
function droppedFiles(transfer) {
  const entries = [...(transfer.items || [])].map((item) => item.webkitGetAsEntry?.()).filter(Boolean);
  if (!entries.some((entry) => entry.isDirectory)) return Promise.resolve([...transfer.files].map((file) => ({ file, path: file.name })));
  const inside = async (entry) => {
    if (entry.isFile) return [{ file: await new Promise((ok, fail) => entry.file(ok, fail)), path: entry.fullPath.replace(/^\//, "") }];
    const reader = entry.createReader(), all = [];
    for (;;) {                                                          // (a hundred at a time, until none comes)
      const some = await new Promise((ok, fail) => reader.readEntries(ok, fail));
      if (!some.length) break;
      for (const one of some) all.push(...await inside(one));
    }
    return all;
  };
  return Promise.all(entries.map((entry) => inside(entry).catch(() => { S.problems.push(`${entry.name} could not be read and was left out.`); return []; }))).then((all) => all.flat());
}

function fileEntries(files) {
  const entries = new Map();
  for (const one of files) {
    const at = one.path.indexOf("/"), key = at < 0 ? one : one.path.slice(0, at), entry = entries.get(key) || { name: at < 0 ? one.path : key, folder: at >= 0, size: 0, files: [], url: one.url };
    entry.size += one.file.size;
    entry.files.push(one);
    entries.set(key, entry);
  }
  return [...entries.values()];
}
const letGo = (files) => { for (const { url } of files) if (url) URL.revokeObjectURL(url); };

// ---- sending: they go ahead of their message, each in order. Its number is the name of what belongs together, so
// what is there already is not sent again after a break.

async function sendFiles(out) {
  const rows = out.files, whole = rows.reduce((sum, { file }) => sum + file.size, 0), there = [], done = new Set();
  let before = 0;
  const say = (have) => { out.going = `Sending… ${diskSize(before + have)} of ${diskSize(whole)}`; if (out.goingNode) out.goingNode.textContent = out.going; };
  for (let i = 0; i < rows.length; i += FILES_AT_ONCE) {
    const some = rows.slice(i, i + FILES_AT_ONCE).map(({ file, path }) => ({ path, size: file.size, modified: file.lastModified }));
    there.push(...(await onceMore(out, () => post("/api/files/begin", { batch: out.id, files: some }, 60000))).files);
  }
  for (const [i, { file }] of rows.entries()) {
    const { n } = there[i];
    let have = done.has(n) ? file.size : there[i].have;                  // (the same file twice is one)
    say(have);
    while (have < file.size) {
      let data;
      try { data = await toBase64(file.slice(have, have + S.info.files.piece_bytes)); } catch { throw new Error(`${file.name} cannot be read any more.`); }
      have = (await onceMore(out, () => post("/api/files/piece", { batch: out.id, n, at: have, data }, 120000))).have;
      say(have);
    }
    done.add(n);
    before += file.size;
  }
}
// One request until the PC has answered it. A refusal is not asked again, but for one that says how far it has come.
async function onceMore(out, ask) {
  for (let n = 1; ; n++) {
    if (out.cancelled) throw new Error("cancelled.");
    try { return await ask(); }
    catch (e) {
      if (e.answer?.reason === "at") return e.answer;
      if (e.refused || n === FILE_TRIES) throw e;
      await pause(Math.min(n * 1000, 8000));
    }
  }
}
// (what was begun and is not wanted any more: the PC would keep it for some days)
const dropFiles = (batch) => post("/api/files/drop", { batch }, 20000).catch(() => {});

// ---- a message with files

const picturesOf = (at, name) => { const src = `/api/files/show/${at}?${fromHere()}`; return el("button", { type: "button", class: "thumb", title: "Show it large", onclick: () => enlarge(src) }, el("img", { src, alt: name, loading: "lazy" })); };
const fileAbout = (one) => [one.folder ? counted(one.count, "file") : one.kind, diskSize(one.size)].filter(Boolean).join(" · ");
function fileRow(one, picture, ...more) {
  return el("div", { class: "file-row" }, picture || icon(one.folder ? "folder" : "file"), el("div", {}, el("div", { class: "file-name", text: one.name, title: one.path || one.name }), el("div", { class: "small muted", text: fileAbout(one) }), ...more));
}
// Those the user sent. `name`: the message's own name at the PC.
const sentFiles = (name, files) => files.map((one) => fileRow(one, one.show && picturesOf(`in/${encodeURIComponent(name)}/${one.n}`, one.name),
  (one.words || one.needs?.length > 0) && el("div", { class: "small", text: one.words || `Its computer does not have: ${one.needs.join(", ")}` })));

// Those of the model. Nothing is ever opened here: they are saved, and a program only after its warning.
function modelFiles(id, files) {
  return files.map((one) => {
    if (!one.there) return fileRow(one, null, el("div", { class: "small muted", text: "Deleted from this PC" }));
    const save = el("a", { class: "button small-button", href: `/api/files/get/${id}/${one.n}?${fromHere()}`, download: one.name, text: "Save", "aria-label": `Save ${one.name}`, onclick: async (e) => {
      if (!one.program || save.sure) { save.sure = false; return; }
      e.preventDefault();
      if (await askFirst(one.words || "This file is a program. Save it only if you trust it.", "Save")) { save.sure = true; save.click(); }
    } });
    const remove = el("button", { type: "button", class: "small-button quiet", text: "Delete", "aria-label": `Delete ${one.name}`, onclick: async () => {
      if (!await askFirst(`Delete “${one.name}” from this PC? The model keeps its own file, and checkpoints made before keep theirs.`, "Delete")) return;
      try { one.there = (await post("/api/files/forget", { item: id, n: one.n }, 20000)).there === true; row.replaceWith(...modelFiles(id, [one])); }
      catch (e) { row.children[1].append(el("div", { class: "problem", text: e.refused ? e.message : "Not confirmed. Try again." })); }
    } });
    const row = fileRow(one, one.show && picturesOf(`${id}/${one.n}`, one.name));
    row.append(el("div", { class: "row" }, save, remove));
    return row;
  });
}
function messageFiles(item) {
  const m = mailKnown.get(item.id), files = item.files || m?.files || [];
  return item.kind === "mail_out" ? modelFiles(item.id, files) : m ? sentFiles(m.file, files) : [];
}
