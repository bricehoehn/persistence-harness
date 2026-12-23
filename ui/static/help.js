// "Help": the how-to, shown section by section. The text is the program's own file (/help/HOW-TO.md) and is
// only ever set as text: what looks like a tag in it stays letters. Nothing is loaded from outside; an address
// in the text is a link to press. Used by the run's page (in its drawer) and by the setup's page (in a box).
"use strict";

window.Help = (() => {
  const PICTURE = /^!\[([^\]]*)\]\((how-to\/pictures\/[a-z0-9-]+\.png)\)$/;
  const INLINE = /(\*\*[^*]+\*\*|`[^`]+`|\[[^\]]+\]\([^)\s]+\)|https?:\/\/[^\s<>()]*[^\s<>().,:;!?"'])/;
  let loaded = null;

  function el(tag, attrs, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value === false || value === null || value === undefined) continue;
      if (key === "text") node.textContent = value;
      else if (key === "class") node.className = value;
      else if (key.startsWith("on")) node[key] = value;
      else node.setAttribute(key, value === true ? "" : value);
    }
    node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false && c !== ""));
    return node;
  }
  // (as the links in the file name their sections)
  const slug = (title) => title.toLowerCase().replace(/[^a-z0-9 -]/g, "").trim().replace(/ /g, "-");

  // The file as its title, its opening words and its sections of blocks.
  function parse(text) {
    const doc = { title: "Help", sections: [{ title: "", lines: [] }] };
    for (const line of String(text).replace(/\r/g, "").split("\n")) {
      if (line.startsWith("# ")) doc.title = line.slice(2).trim();
      else if (line.startsWith("## ")) doc.sections.push({ title: line.slice(3).trim(), lines: [] });
      else doc.sections.at(-1).lines.push(line);
    }
    const [intro, ...sections] = doc.sections;
    doc.intro = blocks(intro.lines).filter((b) => b.type !== "ol");      // (its list of sections is the page's own)
    doc.sections = sections.map((s) => ({ title: s.title, slug: slug(s.title), blocks: blocks(s.lines) }));
    return doc;
  }
  function blocks(lines) {
    const out = [];
    let open = null;                                                     // the paragraph or item being read
    const last = () => out.at(-1);
    for (const raw of lines) {
      const line = raw.trim(), indented = /^\s{2,}/.test(raw);
      if (!line) { open = null; continue; }
      const list = last()?.type === "ol" || last()?.type === "ul" ? last() : null;
      const picture = PICTURE.exec(line), head = /^#+\s+(.*)/.exec(line);
      const number = !indented && /^(\d+)\.\s+(.*)/.exec(line), dash = !indented && /^[-*]\s+(.*)/.exec(line);
      const into = indented && list ? list.items.at(-1) : null;
      if (picture) {
        const found = { type: "picture", alt: picture[1], src: picture[2] };
        if (into) into.push(found); else out.push(found);
        open = null;
      } else if (head) { out.push({ type: "head", text: head[1] }); open = null; }
      else if (number || dash) {
        const type = number ? "ol" : "ul";
        const to = list?.type === type ? list : (out.push({ type, start: number ? Number(number[1]) : 1, items: [] }), last());
        open = { type: "words", text: number ? number[2] : dash[1] };
        to.items.push([open]);
      } else if (line.startsWith("|")) {
        const cells = line.replace(/^\||\|$/g, "").split("|").map((c) => c.trim());
        const table = last()?.type === "table" ? last() : (out.push({ type: "table", rows: [] }), last());
        if (!cells.every((c) => /^:?-+:?$/.test(c))) table.rows.push(cells);
        open = null;
      } else if (into) {
        if (!open || line.startsWith("You see")) into.push(open = { type: "words", text: line });
        else open.text += ` ${line}`;
      } else if (open && !indented && open.paragraph) open.text += ` ${line}`;
      else out.push(open = { type: "words", text: line, paragraph: true });
    }
    return out;
  }

  function inline(text, go) {
    return text.split(INLINE).map((part, i) => {
      if (i % 2 === 0) return part;
      if (part.startsWith("**")) return el("strong", null, inline(part.slice(2, -2), go));
      if (part.startsWith("`")) return el("code", { text: part.slice(1, -1) });
      const link = /^\[([^\]]+)\]\(([^)\s]+)\)$/.exec(part);
      if (link && link[2].startsWith("#")) return el("button", { type: "button", class: "help-link", onclick: () => go(link[2].slice(1)), text: link[1] });
      const address = link ? link[2] : part;
      return /^https?:\/\//.test(address) ? el("a", { href: address, target: "_blank", rel: "noopener noreferrer", text: link ? link[1] : part }) : part;
    });
  }
  function built(block, go) {
    if (block.type === "words") return el("p", null, inline(block.text, go));
    if (block.type === "head") return el("h4", null, inline(block.text, go));
    if (block.type === "picture") return el("img", { src: `/help/${block.src}`, alt: block.alt, loading: "lazy" });
    if (block.type === "table") return el("table", null, el("tbody", null, block.rows.map((row, r) =>
      el("tr", null, row.map((cell) => el(r ? "td" : "th", null, inline(cell, go)))))));
    return el(block.type, { start: block.start > 1 ? block.start : null }, block.items.map((item) => el("li", null, item.map((b) => built(b, go)))));
  }

  // Fill `box` with the list of sections, or with the one named. `moved` is told after each change.
  async function show(box, at = null, moved = () => {}) {
    box.classList.add("help");
    box.replaceChildren(el("p", { class: "muted", text: "Loading…" }));
    try {
      loaded ||= fetch("/help/HOW-TO.md", { cache: "no-store" }).then((r) => {
        if (!r.ok) throw new Error();
        return r.text();
      }).then(parse);
      const doc = await loaded;
      const go = (name, asked = true) => {
        const i = doc.sections.findIndex((s) => s.slug === name), s = doc.sections[i];
        const button = (cls, words, to) => el("button", { type: "button", class: cls, onclick: () => go(to), text: words });
        box.replaceChildren(...(s ? [
          button("help-all", "All sections", null),
          el("h3", { tabindex: "-1", text: s.title }), ...s.blocks.map((b) => built(b, go)),
          el("div", { class: "help-turn" }, i > 0 && button("help-back", `Back: ${doc.sections[i - 1].title}`, doc.sections[i - 1].slug),
            i + 1 < doc.sections.length && button("help-next", `Next: ${doc.sections[i + 1].title}`, doc.sections[i + 1].slug)),
        ] : [
          el("h3", { tabindex: "-1", text: doc.title }), ...doc.intro.map((b) => built(b, go)),
          el("nav", { "aria-label": "Sections" }, doc.sections.map((x) => button("help-section", x.title, x.slug))),
        ]));
        if (asked) box.querySelector("h3").focus({ preventScroll: true });
        moved();
      };
      go(at, false);
    } catch {
      loaded = null;
      box.replaceChildren(el("p", { class: "problem", text: "The help could not be read. Close this and open it again." }));
    }
  }
  // Another long text of the program, whole.
  const text = (words) => blocks(String(words).replace(/\r/g, "").split("\n")).map((b) => built(b, () => {}));
  return { show, parse, text };
})();
