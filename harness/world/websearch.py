"""Web search: one query asked of sites that allow automated use, each fetched
through the model's own machine, the results kept apart by site.

  mwmbl.org          a small search engine of its own index; free, no key, at
                     most 1,000 requests a month from one address and 1 a second
  en.wikipedia.org   the MediaWiki search API
  stackoverflow.com  the Stack Exchange API (300 requests a day without a key)

With no site named, the first two are asked (DEFAULT_SITES). Stack Overflow
is asked only when named: asked every time, it filled a third of every page of
results with programming questions, whatever was searched for.

With sites chosen (`WebSearch.of`, the setting search_sites) those are the only sites
offered and all of them are asked. Wikipedia is then asked at most once in
CHOSEN_WIKIPEDIA_GAP_SECONDS, and the model is told that it is an encyclopedia,
in the tool's description and where it gives fewer results than were wanted.

A site that fails, or that the harness no longer asks this month, is reported
with the plain fact; the others are still asked. Titles and passages are the
sites' own text: the caller cleans and quotes them as it does any web text.

A site that refuses searches (it answers 429 or 403, or sends a robot check) is
said to do so, as a passing state, and is not asked again for a while:
REFUSED_FIRST_SECONDS, twice that after each further refusal, at most
REFUSED_LONGEST_SECONDS, and from the start again after a search it answers. No
robot check is ever answered or got round. A site that answers with an empty
page, or with a web page instead of results, is told as exactly that (which
need not be a refusal) and is not asked again for ODD_ANSWER_SECONDS, once,
never longer. The same search of the same site within KEPT_SECONDS is answered
from the result kept from the first, which says when it was read. Times are
the life's own clock (world_tools.register gives it)."""
from __future__ import annotations

import html
import json
import re
import time
from dataclasses import dataclass, replace
from http import HTTPStatus
from typing import Any, Callable, Optional, Protocol
from urllib.parse import quote, urlencode

from ..text import in_words, one_line
from .shell import CommandTooLong, measure
from .web import FetchError, Fetcher, Page, SearchHit, SiteResults

RESULTS_PER_SITE = 5
MWMBL_MONTHLY_LIMIT = 1_000
WIKIPEDIA_PAGE = "https://en.wikipedia.org/wiki/"
REFUSED_FIRST_SECONDS = 600
REFUSED_LONGEST_SECONDS = 6 * 3600
ODD_ANSWER_SECONDS = 600
KEPT_SECONDS = 600

CHOSEN_WIKIPEDIA_GAP_SECONDS = 6.0
REFUSING_STATUS = (403, 429)
EMPTY_PAGE = "it answered with an empty page"
WEB_PAGE = "it answered with a web page instead of results"
ROBOT_CHECK = "it answered with a robot check"

_TAG = re.compile(r"<[^<>]*>")
_WEB_ADDRESS = re.compile(r"https?://\S+", re.IGNORECASE)

_ROBOT_CHECK = re.compile(
    r"captcha|are you (?:a )?(?:robot|human)|not a robot|verify (?:that )?you are|"
    r"unusual traffic|challenge-platform|cf-chl|cf_chl|ddos-guard|bot detection", re.IGNORECASE)


@dataclass
class KeptResults(SiteResults):
    """A site's results kept from the same search made earlier (`read_at`, when it
    was read), shown again in place of asking the site."""
    read_at: Optional[float] = None


def _fmt(ts: float, tz: str) -> str:
    from ..wake import fmt_ts
    return fmt_ts(ts, tz)


def _odd_answer(page: Page) -> str:
    """What came back in place of a site's results, when it is plainly something
    else: a robot check (ROBOT_CHECK), an empty page (EMPTY_PAGE), a web page
    (WEB_PAGE); or "" for an answer that only could not be read."""
    body = page.body.strip()
    if body.startswith(b"\xef\xbb\xbf"):
        body = body[3:].lstrip()
    if not body:
        return EMPTY_PAGE
    if body[:1] != b"<":
        return ""
    if _ROBOT_CHECK.search(body[:200_000].decode("utf-8", errors="replace")):
        return ROBOT_CHECK
    return WEB_PAGE


def _status(code: int) -> str:
    try:
        return f"{code} {HTTPStatus(code).phrase}"
    except ValueError:
        return str(code)


class Counts(Protocol):
    """Where the requests of each month are counted, so the count outlasts a
    restart (the life's store)."""
    def get(self, key: str, default: Any = None) -> Any: ...
    def set(self, key: str, value: Any) -> None: ...


class _Uncounted(dict):
    """Counts kept in memory only, until the harness gives the store."""
    def set(self, key: str, value: Any) -> None:
        self[key] = value




def _plain(text: Any) -> str:
    """A value from a site's JSON answer as one line of text."""
    return one_line(str(text or ""))


def _from_html(text: Any) -> str:
    """Text the site sent with HTML tags and entities in it, as plain text."""
    return _plain(html.unescape(_TAG.sub("", str(text or ""))))


def mwmbl_url(query: str, n: int, page: int = 1) -> str:


    return "https://api.mwmbl.org/api/v2/search/?" + urlencode({"q": query})


def parse_mwmbl(body: bytes) -> list[SearchHit]:
    return [SearchHit(_plain(r.get("title")), r["url"], _plain(r.get("content")))
            for r in json.loads(body)["results"] if _WEB_ADDRESS.fullmatch(str(r.get("url")))]


def wikipedia_url(query: str, n: int, page: int = 1) -> str:
    return "https://en.wikipedia.org/w/api.php?" + urlencode({
        "action": "query", "list": "search", "srsearch": query, "srlimit": n,
        **({"sroffset": (page - 1) * n} if page > 1 else {}),
        "format": "json", "formatversion": 2})


def parse_wikipedia(body: bytes) -> list[SearchHit]:
    hits = []
    for r in json.loads(body)["query"]["search"]:
        title = _plain(r["title"])

        url = WIKIPEDIA_PAGE + quote(title.replace(" ", "_"), safe=";@$!*(),/~:")
        hits.append(SearchHit(title, url, _from_html(r.get("snippet"))))
    return hits


def stackoverflow_url(query: str, n: int, page: int = 1) -> str:
    return "https://api.stackexchange.com/2.3/search/advanced?" + urlencode({
        "order": "desc", "sort": "relevance", "q": query, "site": "stackoverflow",
        "pagesize": n, **({"page": page} if page > 1 else {})})


def parse_stackoverflow(body: bytes) -> list[SearchHit]:
    return [SearchHit(_from_html(r["title"]), r["link"], "")
            for r in json.loads(body)["items"] if _WEB_ADDRESS.fullmatch(str(r.get("link")))]


@dataclass(frozen=True)
class Source:
    site: str
    url: Callable[[str, int, int], str]
    parse: Callable[[bytes], list[SearchHit]]
    monthly_limit: int | None = None
    min_gap_seconds: float = 0.0


    pages: bool = True

    about: str = ""


SOURCES = (
    Source("mwmbl.org", mwmbl_url, parse_mwmbl, MWMBL_MONTHLY_LIMIT, 1.0, pages=False),
    Source("en.wikipedia.org", wikipedia_url, parse_wikipedia),
    Source("stackoverflow.com", stackoverflow_url, parse_stackoverflow),
)
DEFAULT_SITES = ("mwmbl.org", "en.wikipedia.org")

_CHOSEN = {
    "en.wikipedia.org": {
        "min_gap_seconds": CHOSEN_WIKIPEDIA_GAP_SECONDS,
        "about": "an encyclopedia",
    }
}


def _few(source: Source, found: int, wanted: int, page: int) -> str:
    """The harness's own words under a first page that came back short, or ""."""
    if not source.about or page > 1 or found >= wanted:
        return ""
    if not found:
        return (
            f"{source.site} is {source.about}: finding nothing there says nothing about "
            f"the rest of the web"
        )
    results = "result" if found == 1 else "results"
    return (
        f"{source.site} held only {found} {results} for these words; it is {source.about}, "
        f"not a search of the whole web"
    )


def _month(ts: float, tz: str = "UTC") -> str:
    """The month of a moment in the zone times are shown in (shown_timezone)."""
    from ..text import shown_moment
    return f"{shown_moment(ts, tz):%Y-%m}"


def _next_month(ts: float, tz: str = "UTC") -> float:
    """When the count of the month (a month in the zone times are shown in) starts again."""
    from ..text import day_bounds, shown_moment
    day = shown_moment(ts, tz)
    year, month = (day.year + 1, 1) if day.month == 12 else (day.year, day.month + 1)
    return day_bounds(f"{year:04d}-{month:02d}-01", tz)[0]




class WebSearch:
    """Asks the default sources in turn, or the one source named. A machine
    that cannot be reached is not caught here: then no site could be asked."""

    def __init__(self, fetcher: Fetcher, *, sources: tuple[Source, ...] = SOURCES,
                 default: tuple[str, ...] = DEFAULT_SITES,
                 per_site: int = RESULTS_PER_SITE, clock: Callable[[], float] = time.time,
                 pause: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic, tz: str = "UTC"):
        self.fetcher = fetcher
        self.tz = tz

        self._kept: dict[tuple[str, str, int], tuple[float, list[SearchHit]]] = {}
        self.sources = {s.site: s for s in sources}
        unknown = [name for name in default if name not in self.sources]
        if unknown or not default:
            raise ValueError(f"the default sites must be some of the sources: {unknown}")
        self.default = default
        self.per_site = per_site
        self.counts: Counts = _Uncounted()
        self.clock, self.pause, self.monotonic = clock, pause, monotonic
        self._last_asked: dict[str, float] = {}
        self.site = in_words(list(default))
        self.sites = tuple(self.sources)
        self.limits = " ".join(f"{s.site} is asked at most {s.monthly_limit:,} times a month."
                               for s in sources if s.monthly_limit)
        if all(self.sources[name].about for name in default):

            said = [
                f"{name} is {self.sources[name].about}: this searches its articles, "
                f"not the whole web."
                for name in default
            ]
            self.limits = " ".join([self.limits, *said]).strip()

    @classmethod
    def of(cls, fetcher: Fetcher, only: tuple[str, ...], **more: Any) -> WebSearch:
        """With no `only`, the usual search. Else only those sites are offered, and all of
        them are asked when none is named (a name that is no source raises ValueError)."""
        if not only:
            return cls(fetcher, **more)
        known = {s.site: s for s in SOURCES}
        sources = tuple(
            replace(known[name], **_CHOSEN.get(name, {})) for name in only if name in known
        )
        return cls(fetcher, sources=sources, default=tuple(only), **more)

    def keep_counts_in(self, counts: Counts) -> None:
        """Count the requests of each month here from now on (the life's store)."""
        self.counts = counts

    def search(self, query: str, site: Optional[str] = None, page: int = 1) -> list[SiteResults]:
        """The default sites' results, or only those of `site` (one of `sites`): page
        `page` of them, each page the next `per_site` results of each site."""
        names = self.default if site is None else (site,)
        self._check_length(query, [self.sources[name] for name in names], page)
        return [self._ask(self.sources[name], query, page) for name in names]

    def _check_length(self, query: str, sources: list[Source], page: int) -> None:
        """Raise CommandTooLong, before any site is asked or counted, when the address of one
        of `sources` for this query is too long to be sent to the model's machine (the fetcher's
        line_length, where it has one): with the share and room of the query (shell.measure)
        for the site it passes most."""
        length_of = getattr(self.fetcher, "line_length", None)
        if length_of is None:
            return
        worst = None
        for source in sources:
            def line(q: str, source: Source = source) -> int:
                return length_of(source.url(q, self.per_site, page))
            share, room = measure(line, query)
            if share > room and (worst is None or share - room > worst[1] - worst[2]):
                worst = (line(query), share, room)
        if worst is not None:
            raise CommandTooLong(*worst)

    def _ask(self, source: Source, query: str, page: int = 1) -> SiteResults:
        now = self.clock()
        self._prune(now)
        kept = self._kept.get((source.site, query, page))
        if kept is not None and 0 <= now - kept[0] < KEPT_SECONDS:
            return KeptResults(
                source.site,
                list(kept[1]),
                read_at=kept[0],
                page=page,
                note=_few(source, len(kept[1]), self.per_site, page),
            )
        held = self._held(source, now)
        if held:
            return SiteResults(source.site, [], held)
        if source.monthly_limit is not None:
            refused = self._count(source)
            if refused:
                return SiteResults(source.site, [], refused)
        wait = self._last_asked.get(source.site, -1e9) + source.min_gap_seconds - self.monotonic()
        if wait > 0:
            self.pause(wait)
        self._last_asked[source.site] = self.monotonic()
        try:
            answer = self.fetcher.fetch(source.url(query, self.per_site, page))
        except FetchError as e:
            if getattr(e, "status", 0) in REFUSING_STATUS:
                return self._refused(source, f"it answered {_status(e.status)}")
            return SiteResults(source.site, [], f"no results could be had: {e}",
                               failure_quoted=(f"no results could be had: {e.quoted}"
                                               if e.quoted is not None else ""))
        try:
            hits = source.parse(answer.body)
        except (ValueError, KeyError, TypeError, AttributeError):
            what = _odd_answer(answer)
            if what == ROBOT_CHECK:
                return self._refused(source, what)
            if what:
                return self._odd(source, what)
            return SiteResults(source.site, [], "no results could be had: its answer could "
                                                "not be read")
        if self.counts.get(self._refusal_key(source)) is not None:
            self.counts.set(self._refusal_key(source), None)
        if not source.pages and page > 1:
            start = (page - 1) * self.per_site
            if hits and len(hits) <= start:
                return SiteResults(source.site, [], f"it gives one list of results for a "
                                   f"search, with no further pages; for this search it held "
                                   f"{len(hits)}, so page {page} has none", page=page)
            hits = hits[start:]
        hits = hits[:self.per_site]
        self._kept[(source.site, query, page)] = (self.clock(), hits)
        return SiteResults(
            source.site, list(hits), page=page, note=_few(source, len(hits), self.per_site, page)
        )



    def _prune(self, now: float) -> None:
        """Forget kept results that can no longer answer a search."""
        for key in [k for k, (at, _) in self._kept.items() if not 0 <= now - at < KEPT_SECONDS]:
            del self._kept[key]

    @staticmethod
    def _refusal_key(source: Source) -> str:
        return f"web_refused:{source.site}"

    @staticmethod
    def _odd_key(source: Source) -> str:
        return f"web_odd_answer:{source.site}"

    def _held(self, source: Source, now: float) -> str:
        """Why the site is not asked now (it refused searches lately, or answered
        with something other than results), or ""."""
        refused = self.counts.get(self._refusal_key(source))
        if refused and refused["at"] <= now < refused["until"]:
            return (f"not asked: it refused searches at {_fmt(refused['at'], self.tz)}; it is "
                    f"asked again after {_fmt(refused['until'], self.tz)}")
        odd = self.counts.get(self._odd_key(source))
        if odd and odd["at"] <= now < odd["until"]:
            return (f"not asked: {odd['what']} at {_fmt(odd['at'], self.tz)}; it is asked again "
                    f"after {_fmt(odd['until'], self.tz)}")
        return ""

    def _odd(self, source: Source, what: str) -> SiteResults:
        """The site answered with an empty page or a web page instead of results:
        told as that, and not asked again for ODD_ANSWER_SECONDS (never longer, and
        nothing to do with a refusal's growing wait)."""
        now = self.clock()
        until = now + ODD_ANSWER_SECONDS
        self.counts.set(self._odd_key(source), {"at": now, "until": until, "what": what})
        return SiteResults(source.site, [], f"no results could be had: {what}; it is asked "
                                            f"again after {_fmt(until, self.tz)}")

    def _refused(self, source: Source, why: str) -> SiteResults:
        """The site refused this search: it is not asked again for a while, twice as
        long as last time while it keeps refusing."""
        now = self.clock()
        before = self.counts.get(self._refusal_key(source))
        gap = (min(before["gap"] * 2, REFUSED_LONGEST_SECONDS) if before
               else REFUSED_FIRST_SECONDS)
        self.counts.set(self._refusal_key(source), {"at": now, "until": now + gap, "gap": gap})
        return SiteResults(source.site, [], f"no results could be had: it is refusing searches "
                                            f"for now ({why}); it is asked again after "
                                            f"{_fmt(now + gap, self.tz)}")

    def _count(self, source: Source) -> str:
        """Count one more request to the source this month, or say why it is not
        sent. A request counts whether or not it then succeeds."""
        now = self.clock()
        key = f"web_requests:{source.site}"
        kept = self.counts.get(key) or {}
        n = kept.get("n", 0) if kept.get("month") == _month(now, self.tz) else 0
        if n >= source.monthly_limit:
            attempts = "attempt" if n == 1 else "attempts"
            return (
                f"not asked: monthly limit reached ({n:,} search {attempts} counted this month); "
                f"the count starts again at {_fmt(_next_month(now, self.tz), self.tz)}"
            )
        self.counts.set(key, {"month": _month(now, self.tz), "n": n + 1})
        return ""
