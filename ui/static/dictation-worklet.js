// The microphone's sound as the speech program wants it: one channel, 16,000 numbers of 16 bits a second.
// Runs beside the page (AudioWorklet), so that a busy page loses nothing. Told anything, it gives what is left and ends.
"use strict";

const WANTED = 16000, WIDTH = 16, CHUNK = WANTED / 4;      // (the page gets a piece four times a second)
const common = (a, b) => (b ? common(b, a % b) : a);

// One row of weights for each place a wanted moment can have between two that were measured.
function weights(rate) {
  const step = common(rate, WANTED), rows = WANTED / step, up = rate / step;
  const pass = Math.min(1, WANTED / rate) * 0.9, half = Math.ceil(WIDTH * Math.max(1, rate / WANTED));
  const table = Array.from({ length: rows }, (_, row) => {
    const at = row / rows;
    const line = Float32Array.from({ length: 2 * half }, (_, n) => {
      const x = n - half + 1 - at, r = x / half;
      if (Math.abs(r) >= 1) return 0;
      const sinc = x ? Math.sin(Math.PI * pass * x) / (Math.PI * x) : pass;
      return sinc * (0.42 + 0.5 * Math.cos(Math.PI * r) + 0.08 * Math.cos(2 * Math.PI * r));
    });
    const sum = line.reduce((a, b) => a + b, 0);
    return line.map((w) => w / sum);
  });
  return { table, rows, up, half };
}

class Dictation extends AudioWorkletProcessor {
  constructor() {
    super();
    Object.assign(this, weights(sampleRate));
    this.kept = new Float32Array(this.half);             // (silence before the first moment)
    this.next = (this.half - 1) * this.rows;             // where the next wanted moment lies in `kept`, in parts of a row
    this.out = new Int16Array(CHUNK);
    this.filled = 0;
    this.ended = false;
    this.port.onmessage = () => {
      this.takes(new Float32Array(this.half));
      this.gives();
      this.port.postMessage(null);
      this.ended = true;
    };
  }

  process([input]) {
    if (this.ended) return false;
    if (input[0]) this.takes(input[0]);
    return true;
  }

  takes(more) {
    const all = new Float32Array(this.kept.length + more.length);
    all.set(this.kept);
    all.set(more, this.kept.length);
    for (;; this.next += this.up) {
      const at = Math.floor(this.next / this.rows), from = at - this.half + 1;
      if (at + this.half >= all.length) break;
      const line = this.table[this.next % this.rows];
      let sum = 0;
      for (let n = 0; n < line.length; n++) sum += line[n] * all[from + n];
      this.out[this.filled++] = Math.max(-32768, Math.min(32767, Math.round(sum * 32767)));
      if (this.filled === CHUNK) this.gives();
    }
    const done = Math.max(0, Math.floor(this.next / this.rows) - this.half + 1);
    this.kept = all.slice(done);
    this.next -= done * this.rows;
  }

  gives() {
    if (!this.filled) return;
    const piece = this.out.slice(0, this.filled).buffer;
    this.filled = 0;
    this.port.postMessage(piece, [piece]);
  }
}

registerProcessor("dictation", Dictation);
