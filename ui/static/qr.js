// A QR code for a short address, drawn here: nothing is loaded for it and nobody is asked. Written from the
// standard (ISO/IEC 18004), only as much as is needed: bytes, versions 1 to 10, error correction level M.
"use strict";

// For each version: words of error correction in a block, and how the words of data are spread over the blocks.
const QR_BLOCKS = [[10, [16]], [16, [28]], [26, [44]], [18, [32, 32]], [24, [43, 43]], [16, [27, 27, 27, 27]], [18, [31, 31, 31, 31]],
  [22, [38, 38, 39, 39]], [22, [36, 36, 36, 37, 37]], [26, [43, 43, 43, 43, 44]]];
const QR_MASKS = [(x, y) => (x + y) % 2, (x, y) => y % 2, (x) => x % 3, (x, y) => (x + y) % 3, (x, y) => (Math.floor(x / 3) + Math.floor(y / 2)) % 2,
  (x, y) => ((x * y) % 2) + ((x * y) % 3), (x, y) => (((x * y) % 2) + ((x * y) % 3)) % 2, (x, y) => (((x + y) % 2) + ((x * y) % 3)) % 2];

function qrTimes(a, b) {                                                // in the field of 256 the code reckons in
  let sum = 0;
  for (let i = 7; i >= 0; i--) sum = (sum << 1) ^ ((sum >> 7) * 0x11d) ^ (((b >> i) & 1) * a);
  return sum;
}

function qrCorrection(data, count) {
  let divisor = [1], root = 1;
  for (let i = 0; i < count; i++) {
    divisor = [...divisor, 0].map((n, at) => n ^ (at ? qrTimes(divisor[at - 1], root) : 0));
    root = qrTimes(root, 2);
  }
  const left = [...data, ...Array(count).fill(0)];
  for (let i = 0; i < data.length; i++) {
    const lead = left[i];
    divisor.forEach((n, at) => { left[i + at] ^= qrTimes(n, lead); });
  }
  return left.slice(data.length);
}

// The words in the order they are drawn in, or null when the text is too long.
function qrWords(bytes) {
  const version = 1 + QR_BLOCKS.findIndex(([, blocks], at) => bytes.length + (at < 9 ? 2 : 3) <= blocks.reduce((a, b) => a + b));
  if (!version) return null;
  const [count, blocks] = QR_BLOCKS[version - 1], room = blocks.reduce((a, b) => a + b);
  const bits = [4, 4, bytes.length, version < 10 ? 8 : 16, ...[...bytes].flatMap((n) => [n, 8]), 0, 4];
  let text = "";
  for (let i = 0; i < bits.length; i += 2) text += bits[i].toString(2).padStart(bits[i + 1], "0");
  const words = text.match(/.{8}/g).map((n) => parseInt(n, 2));
  for (let i = 0; words.length < room; i++) words.push(i % 2 ? 0x11 : 0xec);
  const parts = blocks.map((size) => words.splice(0, size)), ends = parts.map((part) => qrCorrection(part, count)), out = [];
  for (let i = 0; i < Math.max(...blocks); i++) for (const part of parts) if (i < part.length) out.push(part[i]);
  for (let i = 0; i < count; i++) for (const end of ends) out.push(end[i]);
  return { version, words: out };
}

function qrRest(value, divisor, size) {                                 // the check bits of the format and the version
  let left = value << size;
  for (let i = 31 - size; i >= 0; i--) if ((left >>> (i + size)) & 1) left ^= divisor << i;
  return (value << size) | left;
}

// What makes a code hard to read, counted as the standard does; the mask with the least is taken.
function qrFaults(cells) {
  const size = cells.length, lines = [...cells, ...cells.map((_, x) => cells.map((row) => row[x]))].map((line) => line.map(Number).join(""));
  let faults = 0, dark = 0;
  for (const line of lines) {
    for (const run of line.match(/0{5,}|1{5,}/g) || []) faults += run.length - 2;
    for (let x = 0; x + 11 <= size; x++) if (["10111010000", "00001011101"].includes(line.slice(x, x + 11))) faults += 40;
  }
  for (let y = 0; y < size; y++) {
    for (let x = 0; x < size; x++) {
      dark += cells[y][x] ? 1 : 0;
      if (x && y && cells[y][x] === cells[y - 1][x] && cells[y][x] === cells[y][x - 1] && cells[y][x] === cells[y - 1][x - 1]) faults += 3;
    }
  }
  return faults + 10 * Math.floor(Math.abs((dark * 20) / (size * size) - 10));
}

// Rows of true (dark) and false, or null when the text is too long. `only`: this mask, for the tests.
function qrCells(text, only) {
  const made = qrWords(new TextEncoder().encode(text));
  if (!made) return null;
  const { version, words } = made, size = 17 + 4 * version;
  const cells = Array.from({ length: size }, () => Array(size).fill(false)), fixed = cells.map((row) => [...row]);
  const set = (x, y, dark) => { if (cells[y]?.[x] === undefined) return; cells[y][x] = !!dark; fixed[y][x] = true; };
  for (let i = 0; i < size; i++) { set(6, i, i % 2 === 0); set(i, 6, i % 2 === 0); }
  for (const [cx, cy] of [[3, 3], [size - 4, 3], [3, size - 4]]) {      // the three large corners
    for (let y = -4; y <= 4; y++) for (let x = -4; x <= 4; x++) set(cx + x, cy + y, ![2, 4].includes(Math.max(Math.abs(x), Math.abs(y))));
  }
  const at = version === 1 ? [] : version < 7 ? [6, size - 7] : [6, (size - 1) / 2, size - 7];
  for (const cy of at) {
    for (const cx of at) {
      if ((cx === 6 && cy === 6) || (cx === 6 && cy === size - 7) || (cx === size - 7 && cy === 6)) continue;
      for (let y = -2; y <= 2; y++) for (let x = -2; x <= 2; x++) set(cx + x, cy + y, Math.max(Math.abs(x), Math.abs(y)) !== 1);
    }
  }
  if (version >= 7) {
    const bits = qrRest(version, 0x1f25, 12);
    for (let i = 0; i < 18; i++) for (const turn of [0, 1]) {
      const near = Math.floor(i / 3), far = size - 11 + (i % 3);
      set(turn ? near : far, turn ? far : near, (bits >> i) & 1);
    }
  }
  const format = (mask) => {                                            // (level M is 00)
    const bits = qrRest(mask, 0x537, 10) ^ 0x5412, bit = (i) => (bits >> i) & 1;
    for (let i = 0; i < 15; i++) {
      set(8, i < 6 ? i : i < 8 ? i + 1 : size - 15 + i, bit(i));
      set(i < 8 ? size - 1 - i : i === 8 ? 7 : 14 - i, 8, bit(i));
    }
    set(8, size - 8, true);
  };
  format(0);
  let next = 0;
  for (let right = size - 1; right > 0; right -= 2) {                   // two columns at a time, up and down
    if (right === 6) right = 5;
    const up = ((right + 1) & 2) === 0;
    for (let step = 0; step < size; step++) {
      for (const x of [right, right - 1]) {
        const y = up ? size - 1 - step : step;
        if (!fixed[y][x]) { cells[y][x] = !!((words[next >> 3] >> (7 - (next & 7))) & 1); next++; }
      }
    }
  }
  const free = fixed.map((row) => row.map((is) => !is)), plain = cells.map((row) => [...row]);
  let best = null, least = Infinity;
  for (const mask of only === undefined ? QR_MASKS.keys() : [only]) {
    for (let y = 0; y < size; y++) for (let x = 0; x < size; x++) if (free[y][x]) cells[y][x] = plain[y][x] !== (QR_MASKS[mask](x, y) === 0);
    format(mask);
    const faults = qrFaults(cells);
    if (faults < least) { least = faults; best = cells.map((row) => [...row]); }
  }
  return best;
}

// Always dark on white, with the white edge the readers need, whatever the page looks like.
function qrPicture(text, words) {
  const cells = qrCells(text);
  if (!cells) return null;
  const made = (tag, attrs) => {
    const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    return node;
  };
  const size = cells.length + 8, picture = made("svg", { class: "qr", viewBox: `0 0 ${size} ${size}`, role: "img", "aria-label": words, "shape-rendering": "crispEdges" });
  picture.append(made("rect", { width: size, height: size, fill: "#fff" }),
    made("path", { fill: "#000", d: cells.flatMap((row, y) => row.map((dark, x) => (dark ? `M${x + 4} ${y + 4}h1v1h-1z` : ""))).join("") }));
  return picture;
}
