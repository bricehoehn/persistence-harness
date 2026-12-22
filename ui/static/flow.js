// Two rules of the page that need no page: when each character of the live text appears, and
// whether a box stays at its newest line. app.js puts them to work.
"use strict";

// Plays the pieces of a reply as they were produced, a moment later (BEHIND): the characters of a
// piece are spread evenly over the time to the next piece. Never reorders, never adds. What is
// overdue (the line was slow) is caught up faster, a share of it at each step, never in one jump.
const BEHIND_MS = 150;         // room for the looks and the network on top of the fastest delivery
const TYPICAL_MS = 21;         // a piece whose next one is not here yet
const LONGEST_MS = 200;        // ... and the longest time one piece is spread over
const AT_ONCE = 12;            // characters shown in one step before it counts as catching up
const CATCH_UP = 0.15;

class Player {
  constructor() { this.queue = []; this.offset = Infinity; }

  // `pieces`: [kind, when it came in ms, text]; `sent`: the sender's clock as it sent them;
  // `local`: the clock here as they came.
  take(pieces, sent, local) {
    this.offset = Math.min(this.offset, local - sent);
    for (const [kind, at, text, over] of pieces) {
      const chars = Array.from(text);              // (whole characters: a pair is never split)
      if (chars.length) this.queue.push({ kind, at, over, chars, shown: 0 });
    }
  }

  get waiting() { return this.queue.length > 0; }

  due(local) {
    const now = local - this.offset - BEHIND_MS;
    let due = 0;
    for (let i = 0; i < this.queue.length; i++) {
      const p = this.queue[i], next = this.queue[i + 1];
      const over = p.over || (next ? Math.min(LONGEST_MS, Math.max(0, next.at - p.at)) : TYPICAL_MS);
      const share = over ? (now - p.at) / over : (now >= p.at ? 1 : 0);
      const n = Math.min(p.chars.length, Math.max(0, Math.ceil(share * p.chars.length)));
      due += Math.max(0, n - p.shown);
      if (n < p.chars.length) break;
    }
    return due;
  }

  // What appears now: [kind, text], in order.
  step(local) {
    const due = this.due(local);
    return this.out(due <= AT_ONCE ? due : Math.max(AT_ONCE, Math.ceil(due * CATCH_UP)));
  }

  rest() { return this.out(Infinity); }

  out(n) {
    const out = [];
    while (n > 0 && this.queue.length) {
      const p = this.queue[0];
      const part = p.chars.slice(p.shown, p.shown + n);
      p.shown += part.length; n -= part.length;
      if (out.length && out[out.length - 1][0] === p.kind) out[out.length - 1][1] += part.join("");
      else out.push([p.kind, part.join("")]);
      if (p.shown >= p.chars.length) this.queue.shift();
    }
    return out;
  }
}

// Whether a box stays at its newest line. Any move up by the reader lets go at once, however
// small; only coming back down to the end takes hold again.
class Stay {
  constructor() { this.on = true; this.last = 0; }

  scrolled(top, height, shown) {
    const left = height - top - shown;
    if (top < this.last - 0.5) { if (left > 1) this.on = false; }
    else if (left <= 8) this.on = true;
    this.last = top;
    return this.on;
  }

  // (the wheel is heard before the box has moved)
  wheel(dy, height, shown) {
    if (dy < 0 && height > shown + 1) this.on = false;
    return this.on;
  }
}

// Where the next question for new items starts: after the newest of the life, or, while there are more
// than one answer holds, after the last one that came. So none is ever passed over.
function nextAfter(had, answer) {
  const got = answer.items.length ? answer.items[answer.items.length - 1].id : 0;
  return Math.max(had, got, answer.more ? 0 : answer.last);
}

// A message counts as seen once it has been on the screen in full, as in a mail app: all of it at
// once or through contiguous visible intervals of a tall message. A gap or
// change of height begins a new interval, in either scroll direction.
function seenOf(was, top, bottom, from, to) {
  if (to <= from || bottom <= top || bottom <= from || top >= to) return null;
  const height = bottom - top;
  let low = Math.max(0, from - top), high = Math.min(height, to - top);
  if (was && Math.abs(was.height - height) < 1 && low <= was.high + 1 && high >= was.low - 1) {
    low = Math.min(low, was.low);
    high = Math.max(high, was.high);
  }
  const seen = { top: low <= 1, end: high >= height - 1 };
  if (height > to - from && !(seen.top && seen.end)) Object.assign(seen, { low, high, height });
  return seen;
}
