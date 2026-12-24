"use strict";
// A field for hours, minutes and seconds. Its two colons always stand there: only digits are typed,
// and they move in from the right, as on a microwave (100 is 00:01:00, 10000 is 01:00:00).

const hms = (s) => [s / 3600, s / 60 % 60, s % 60].map((n) => pad(Math.floor(n))).join(":");

// The digits as they stand between the colons; more than 59 seconds or minutes may still be there.
function timeText(digits) {
  const d = digits.replace(/\D/g, "").replace(/^0+/, "").slice(0, 12).padStart(6, "0");
  return `${d.slice(0, -4)}:${d.slice(-4, -2)}:${d.slice(-2)}`;
}
// What came whole (pasted, or put there by a program): "1:30" is a minute and a half.
function timeDigits(text) {
  const parts = text.trim().split(":");
  return parts.length > 1 && parts.length < 4 && parts.every((part) => /^\d*$/.test(part)) ? parts.map((part, i) => (i ? part.padStart(2, "0") : part)).join("") : text;
}
function timeSeconds(text) {
  const [h, m, s] = timeText(timeDigits(text)).split(":").map(Number);
  return h * 3600 + m * 60 + s;
}

// Makes a text input such a field. `save(seconds)` when it is left, or Enter is pressed in it.
function timeField(node, save) {
  let before = node.value, whole = false, settled = node.value, entered = false;
  const show = (text) => {
    node.value = text;
    node.setSelectionRange(text.length, text.length);
  };
  const leave = () => { if (node.value !== settled) node.dispatchEvent(new Event("change", { bubbles: true })); };
  node.setAttribute("inputmode", "numeric");
  node.setAttribute("autocomplete", "off");
  node.addEventListener("focus", () => { entered = true; node.select(); });
  // (the click that brings the focus would otherwise undo the selection)
  node.addEventListener("mouseup", (e) => { if (entered) e.preventDefault(); entered = false; });
  node.addEventListener("beforeinput", () => {
    before = node.value;
    whole = node.selectionStart === 0 && node.selectionEnd === before.length;
  });
  node.addEventListener("input", (e) => {
    const kind = e.inputType || "";
    if (kind === "insertText" && e.data != null) show(timeText((whole ? "" : before) + e.data));
    // (one character taken away, a digit or a colon: the last digit goes, wherever the cursor stood)
    else if (kind.startsWith("delete") && !whole && before.length - node.value.length === 1) show(timeText(before.replace(/\D/g, "").slice(0, -1)));
    else show(timeText(kind.startsWith("delete") || kind.startsWith("insertComposition") ? node.value : timeDigits(node.value)));
    before = node.value;
    whole = false;
  });
  // A time that is pasted takes the place of what stood there.
  node.addEventListener("paste", (e) => {
    const text = e.clipboardData?.getData("text") ?? "";
    e.preventDefault();
    if (!/^[\d\s:]*\d[\d\s:]*$/.test(text)) return;
    show(timeText(timeDigits(text)));
    node.dispatchEvent(new Event("input", { bubbles: true }));
  });
  node.addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); leave(); } });
  // (a browser says no change of its own for a value that a script has set)
  node.addEventListener("blur", leave);
  node.addEventListener("change", () => {
    const seconds = timeSeconds(node.value);
    node.value = settled = hms(seconds);
    return save(seconds);
  });
  return node;
}
