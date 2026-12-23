"""The loop guard's view of a reply while it is being written.

It only ever measures repetition from outside: how much of the last stretch is
new, whether whole sentences keep coming back, whether one short string is
repeating. It never judges length and never reacts to particular words.
"""
from __future__ import annotations

import re
import time
from collections import Counter, deque
from dataclasses import dataclass, replace
from functools import cached_property, lru_cache
from typing import Callable, Optional

from .config import Settings, check_guard_window
from .model import TEXT, THINKING, Verdict
from .naming import UNSAID_LINES

NGRAM = 4
NEW_RUN = 5
SENTENCE_MIN_WORDS = 6
SHORT_MIN_WORDS = 4
SHORT_NEW_SHARE = 0.5
SHORT_OTHER_WORDS = 50
SENTENCE_MEMORY = 60
UNIT_MAX_CHARS = 30
UNIT_CHECK_EVERY = 200
UNIT_MIN_SPAN = 40

FACT_PASSAGES = "the last part repeated earlier passages"
FACT_SENTENCE = "the same sentence kept coming back"
FACT_UNIT = "the same short text was repeating over and over"


_WORD = re.compile(r"[㐀-鿿぀-ヿ가-힯]|[^\W_]+(?:'[^\W_]+)?")
_SENTENCE_END = re.compile(r"[.!?。！？\n]+")


_SENTENCE_END_WHOLE = re.compile(r"[!?。！？\n]+|\.+(?!\w)|(?<=[a-z\d])\.(?=[A-Z][a-z])")
_NEXT_GLUED = re.compile(r"(?<=[a-z\d]\.)[A-Z][a-z]")
_INSIDE_NAME = re.compile(r"(?<=\.)\w")
_REST = re.compile(r"\w\S*")
_CLOSING = ")*_`\"'”’"
_WRAPPING = "()*_`\"'“”‘’ "

_CODE_LINE = re.compile(r"[|{}=<>;()\[\]#]|:$")
_INDENTED = re.compile(r" {4}|\t")
_CJK = re.compile(r"[㐀-鿿぀-ヿ가-힯]")
_UNIT = re.compile(r"(.{1,%d}?)\1+$" % UNIT_MAX_CHARS, re.DOTALL)


@dataclass(frozen=True)
class Limits:
    window_words: int
    min_words: int
    new_share: float
    sentence_repeats: int
    unit_repeats: int
    short_sentences: bool = False

    def __post_init__(self) -> None:
        check_guard_window(self.window_words)

    @staticmethod
    def of(s: Settings, stream: str = THINKING) -> "Limits":
        """The limits for one stream: the model's answer has looser ones than the model's thinking."""
        if stream == TEXT:
            return Limits(s.guard_window_words, s.guard_min_words, s.guard_answer_new_share,
                          s.guard_answer_sentence_repeats, s.guard_answer_unit_repeats)
        return Limits(s.guard_window_words, s.guard_min_words, s.guard_new_share,
                      s.guard_sentence_repeats, s.guard_unit_repeats, s.guard_short_sentences)


def _ready_end(piece: str) -> int:
    """End of the prefix through the last whitespace in this piece, or zero."""
    cut = len(piece)
    while cut and not piece[cut - 1].isspace():
        cut -= 1
    return cut


@dataclass(frozen=True)
class _DottedKey:
    """A sentence followed by a name suffix containing at least one more period."""

    sentence: str
    suffix: str
    offset: int
    dots: int

    def __hash__(self) -> int:


        return self.dots

    @cached_property
    def normalized(self) -> str:
        return _as_compared(self.sentence, self.suffix[self.offset :])

    def __eq__(self, other: object) -> bool:
        return (
            isinstance(other, _DottedKey)
            and self.dots == other.dots
            and self.normalized == other.normalized
        )


class _SentenceKeys:
    """Share the suffix through the next whitespace across all cuts inside one name."""

    def __init__(self):
        self.suffix = ""
        self.start = self.stop = self.dots = 0

    def key(self, sentence: str, end: re.Match) -> str | _DottedKey:
        text, pos = end.string, end.end()
        if not _INSIDE_NAME.match(text, pos) or _NEXT_GLUED.match(text, pos):
            return _as_compared(sentence)
        if pos >= self.stop:
            rest = _REST.match(text, pos)
            self.suffix = rest.group()
            self.stop = rest.end()
            self.dots = self.suffix.count(".")
        else:
            self.dots -= text.count(".", self.start, pos)
        self.start = pos
        offset = len(self.suffix) - (self.stop - pos)
        if not self.dots:
            return _as_compared(sentence, self.suffix[offset:])
        return _DottedKey(sentence, self.suffix, offset, self.dots)


class CirclingDetector:
    """Fed one stream of text piece by piece; says when it has started to circle."""

    def __init__(self, limits: Limits):
        self.limits = limits



        self._short_sentence: list[str] = []
        self._short_start = 0
        self._short: deque[tuple[str, int, int, int]] = deque(maxlen=SENTENCE_MEMORY)
        self._pairs: set[tuple[str, str]] = set()
        self._new_pairs = [0]
        self._last_word = ""
        self._in_code = False
        self.chars = 0
        self._pending: list[str] = []
        self._pending_start = 0
        self._words: list[str] = []
        self._starts: list[int] = []
        self._seen: set[tuple[str, ...]] = set()
        self._new: list[bool] = []
        self._new_in_window = 0
        self._sentence: list[str] = []
        self._sentence_start = 0
        self._sentences: deque[tuple[str | _DottedKey, int]] = deque(maxlen=SENTENCE_MEMORY)
        self._sentence_counts: Counter[str | _DottedKey] = Counter()
        self._tail = ""
        self._since_unit_check = 0

    def feed(self, piece: str) -> Verdict | None:
        self.chars += len(piece)
        verdict = self._feed_units(piece)


        cut = _ready_end(piece)
        if not cut:
            if piece:
                self._pending.append(piece)
            return verdict
        self._pending.append(piece[:cut])
        ready = "".join(self._pending)
        self._pending.clear()
        if cut < len(piece):
            self._pending.append(piece[cut:])
        base = self._pending_start
        self._pending_start += len(ready)
        return verdict or self._feed_sentences(ready, base) or self._feed_words(ready, base)



    def _feed_words(self, text: str, base: int) -> Optional[Verdict]:
        for match in _WORD.finditer(text):
            self._words.append(match.group().lower())
            self._starts.append(base + match.start())
            if len(self._words) < NGRAM:
                continue
            gram = tuple(self._words[-NGRAM:])
            new = gram not in self._seen
            self._seen.add(gram)
            self._new.append(new)
            self._new_in_window += new
            if len(self._new) > self.limits.window_words:
                self._new_in_window -= self._new[-self.limits.window_words - 1]
        window = self.limits.window_words
        if len(self._words) >= self.limits.min_words and len(self._new) >= window \
                and self._new_in_window / window < self.limits.new_share:
            return Verdict("circling", FACT_PASSAGES, self._starts[self._loop_start()])
        return None

    def _loop_start(self) -> int:
        """The word where the repeating began. From the start of the measured
        stretch: forward past any new material still in it, or back to the
        last run of new material before it."""
        i = len(self._new) - self.limits.window_words
        if self._new[i]:
            while i < len(self._new) - 1 and self._new[i]:
                i += 1
        else:
            while i > 0 and not all(self._new[max(0, i - NEW_RUN): i]):
                i -= 1
        return i + NGRAM - 1



    def _feed_sentences(self, text: str, base: int) -> Verdict | None:
        pos = 0
        keys = _SentenceKeys()
        for end in _SENTENCE_END.finditer(text):
            self._sentence.append(text[pos : end.start()])
            verdict = self._close_sentence("".join(self._sentence), keys, end)
            self._sentence.clear()
            pos = end.end()
            self._sentence_start = base + pos
            if verdict:
                return verdict
        self._sentence.append(text[pos:])
        return self._feed_short(text, base) if self.limits.short_sentences else None

    def _feed_short(self, text: str, base: int) -> Verdict | None:
        pos = 0
        for end in _SENTENCE_END_WHOLE.finditer(text):
            self._short_sentence.append(text[pos : end.start()])
            verdict = self._close_short("".join(self._short_sentence))
            self._short_sentence.clear()
            pos = end.end()
            self._short_start = base + pos
            if verdict:
                return verdict
        self._short_sentence.append(text[pos:])
        return None

    def _close_sentence(self, sentence: str, keys: _SentenceKeys, end: re.Match) -> Verdict | None:


        words = _WORD.findall(sentence.lower())
        if len(words) < SENTENCE_MIN_WORDS:
            return None
        key = keys.key(sentence, end) if self.limits.short_sentences else " ".join(words)
        if len(self._sentences) == self._sentences.maxlen:
            old, _ = self._sentences[0]
            self._sentence_counts[old] -= 1
            if not self._sentence_counts[old]:
                del self._sentence_counts[old]
        self._sentences.append((key, self._sentence_start))
        self._sentence_counts[key] += 1
        if self._sentence_counts[key] >= self.limits.sentence_repeats:
            first = next(start for k, start in self._sentences if k == key)
            return Verdict("circling", FACT_SENTENCE, first)
        return None

    def _close_short(self, sentence: str) -> Optional[Verdict]:
        """A short sentence (SHORT_MIN_WORDS to SENTENCE_MIN_WORDS - 1 words) coming back is no
        fault by itself: a checklist, a proof by cases or a song does it, with something new
        each time. It is one when little new was said since its last `sentence_repeats`
        returns began: under SHORT_NEW_SHARE of the word pairs written there, the sentence's
        own left out. Lines of code and tables are not counted, nor text in Chinese, Japanese
        or Korean, where a character counts as a word and four make no sentence."""
        words, key = _WORD.findall(sentence.lower()), _as_compared(sentence)
        first = len(self._new_pairs) - 1
        for word in words:
            pair = (self._last_word, word)
            self._new_pairs.append(self._new_pairs[-1] + (pair not in self._pairs))
            self._pairs.add(pair)
            self._last_word = word
        was_code = self._in_code
        if sentence.count("```") % 2:
            self._in_code = not was_code
        if len(words) < SHORT_MIN_WORDS or was_code or self._in_code \
                or _INDENTED.match(sentence) or _CODE_LINE.search(key) or _CJK.search(key):
            return None
        self._short.append((key, self._short_start, first, len(words)))
        if len(words) >= SENTENCE_MIN_WORDS:
            return None
        times = [s for s in self._short if s[0] == key][-self.limits.sentence_repeats:]
        if len(times) < self.limits.sentence_repeats:
            return None
        begin, total = times[0][2], len(self._new_pairs) - 1
        own = sum(n for _, _, _, n in times)
        own_new = sum(self._new_pairs[a + n] - self._new_pairs[a] for _, _, a, n in times)
        other = total - begin - own
        new = self._new_pairs[total] - self._new_pairs[begin] - own_new
        if other < SHORT_OTHER_WORDS or new / other >= SHORT_NEW_SHARE:
            return None
        return Verdict("circling", FACT_SENTENCE, times[0][1])



    def _feed_units(self, piece: str) -> Optional[Verdict]:
        keep = UNIT_MAX_CHARS * (self.limits.unit_repeats + 1)
        self._tail = (self._tail + piece)[-keep:]
        self._since_unit_check += len(piece)
        if self._since_unit_check < UNIT_CHECK_EVERY:
            return None
        self._since_unit_check = 0
        match = _UNIT.search(self._tail)
        if not match:
            return None
        unit, span = match.group(1), match.end() - match.start()
        if span < max(UNIT_MIN_SPAN, len(unit) * self.limits.unit_repeats):
            return None
        if not any(ch.isalpha() for ch in unit):
            return None
        return Verdict("circling", FACT_UNIT, max(0, self.chars - span))


def _as_compared(sentence: str, rest: str = "") -> str:
    """A sentence as it is compared with Settings.guard_short_sentences: with its signs and
    numbers ("a < b" and "a = b" are two), without the marks around it."""
    whole = sentence + ("." + rest if rest else "")
    return " ".join(whole.lower().split()).strip(_WRAPPING)


class ReplyWatcher:
    """Watches both streams of one reply. Also lets the loop interrupt a reply
    (for the PC-in-use switch, or a stop by hand) without waiting
    for it to end: `interruption` says why it must be cut off now, or None."""

    def __init__(self, settings: Settings,
                 interruption: Optional[Callable[[], Optional[str]]] = None,
                 on_piece: Optional[Callable[[str, str], None]] = None):
        self.s = settings
        self.enabled = settings.guard_enabled
        self._detectors: dict[str, CirclingDetector] = {}
        self._interruption = interruption
        self._pieces = 0
        self.last_piece: Optional[float] = None
        self.first_piece: Optional[float] = None
        self._on_piece = on_piece

    def __call__(self, stream: str, piece: str) -> Optional[Verdict]:
        self._pieces += 1
        self.last_piece = time.monotonic()
        if self.first_piece is None:
            self.first_piece = self.last_piece
        if self._on_piece is not None:
            self._on_piece(stream, piece)
        if self._interruption and self._pieces % 50 == 0:
            why = self._interruption()
            if why:
                return Verdict("hold", why)
        if not self.enabled:
            return None
        detector = self._detectors.get(stream)
        if detector is None:
            detector = self._detectors[stream] = CirclingDetector(Limits.of(self.s, stream))
        verdict = detector.feed(piece)
        return replace(verdict, stream=stream) if verdict else None

    def restart(self, stream: str) -> None:
        """Measure a stream afresh from here: its thinking was ended in place, and
        what the server still sends of it is judged on its own."""
        self._detectors.pop(stream, None)


def count_clause(n: int, limit: int, counted: bool = True, unsaid: bool = False) -> str:
    """Where one stop of the guard stands in the count that ends a context early.
    Said in the line of every stop when it is shown (the description has no
    sentence about the guard), so each line stands on its own. `n`: the counted
    stops in this context so far, this one included. `unsaid`: naming.unsaid."""
    if unsaid:
        return UNSAID_LINES["stop" if counted else "stop_not_counted"].format(n=n)
    if not counted:
        return "this context is already ending, so this stop is not counted"
    if n < limit:
        return (f"this is stop {n} of {limit} for repetition in this context; at {limit} "
                f"the context ends early")
    if n == limit:
        return (f"this is stop {n} of {limit} for repetition in this context, so the "
                f"context ends early")
    return f"this is stop {n} for repetition in this context, which is ending early"


def stop_note(fact: str, calls_not_run: bool = False, count: str = "") -> str:
    """The line the model is shown when the guard stopped a reply. The whole reply was
    stopped, whichever stream the trouble was in (thinking that is only ended in
    place is told as such elsewhere); calls already written in it were not run.
    `count`: the stop's place in the count (count_clause)."""
    calls = "; the calls in it were not run" if calls_not_run else ""
    counted = f"; {count}" if count else ""
    return f"[the harness stopped your reply: {fact}{calls}{counted}]"


def thinking_note(fact: str, count: str) -> str:
    """The note the model is shown when the guard ended the thinking of a reply in place
    (the reply then went on to its answer)."""
    return f"the harness ended the thinking in your last reply: {fact}; {count}"


def reset_note(n: int, unsaid: bool = False) -> str:
    """The line at the start of the next context, after a context the guard ended."""
    if unsaid:
        return UNSAID_LINES["stops_before"].format(n=n)
    return f"[your last context was ended early by the harness after {n} stops for repetition]"




_FED = re.compile(r"\s*\S{1,8}|\s+")


def left_out_mark(chars: int) -> str:
    """The last line of an earlier thought that is shown only in part. It says how much is not
    shown and where it is, and nothing of what stood there: some of it was said only there."""
    return (f"[left out here: the rest of this thought, {chars:,} characters; the archive has the "
            f"whole thought]")


@lru_cache(maxsize=4096)
def shown_thought(thought: str, limits: Limits) -> str:
    """A finished thought as later requests show it with Settings.thought_repeats_left_out
    (off for every life until the owner decides): one the repetition stop finds circling, up
    to the first of the returns it counted, that sentence included (for a repeated passage or
    short text: up to where it began to repeat), and a line saying how much is left out. Any other thought as it is. What is left out is judged by the thought's
    text alone, whether the harness had ended it or not; the stored request, the archive and
    the owner's page keep it whole. The same thought always gives the same text, so a
    request still begins as the one before."""
    detector = CirclingDetector(replace(limits, short_sentences=True))
    verdict = None
    for piece in _FED.finditer(thought + "\n"):
        verdict = detector.feed(piece.group())
        if verdict:
            break
    if verdict is None:
        return thought
    at = verdict.clean_chars
    if verdict.fact == FACT_SENTENCE:

        word = _WORD.search(thought, at)
        end = _SENTENCE_END_WHOLE.search(thought, word.start() if word else at)
        at = len(thought) if end is None else end.end()
        while at < len(thought) and thought[at] in _CLOSING:
            at += 1
    shown = thought[:at].rstrip()
    mark = left_out_mark(len(thought) - len(shown))
    if len(thought) - len(shown) <= len(mark):
        return thought
    return f"{shown}\n\n{mark}" if shown else mark
