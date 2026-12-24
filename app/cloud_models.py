"""Models of the big companies, or of another server, on the page "Models": adding one, changing its
key, its daily limit and its prices, taking it off, and what it cost, for the Live view. Answered by
the background host at this PC and on an added device, both with full control.

What a run needs is made by harness/cloud.py: the connection's file, its key kept by Windows, the
limits and prices in the record of money. Here is only what the page asks.

The key comes in once, in the body of a request, and never goes back: the page gets the name of a
piece of work (`ask`) in its place, and the key stays in this program's memory until the model is
added. A provider is asked only by ACTS "list", which sends the key and nothing else, and "test",
which sends the made-up text below and says first what it costs at most."""

import base64
import hashlib
import re
import secrets
import shutil
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable
from contextlib import suppress
from dataclasses import asdict, dataclass
from datetime import datetime
from http import HTTPStatus
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from app import claude_code_here, first_run
from app.cloud_providers import OWN, PROVIDERS, models, offered
from harness import (
    chatgpt_account,
    claude_code,
    claude_code_session,
    cloud,
    cloud_client,
    cloud_failures,
    cloud_hold,
    cloud_money,
    cloud_prices,
    context_limits,
)
from harness.cloud import ConnectionProblem
from harness.config import Settings
from harness.control import Control
from harness.engine_test import _picture
from harness.life_folder import LIFE_FILE
from harness.model import ModelDeclined, ModelFatal, ModelUnavailable, NeedsOwner
from harness.model_choices import label
from ui.identity import FIELD

ROUTE = "/api/cloud"
LOOKS = frozenset({f"{ROUTE}/providers", f"{ROUTE}/now"})
ACTS = ("list", "look", "test", "add", "show", "change", "remove", "again")
ROUTES = LOOKS | {f"{ROUTE}/{act}" for act in ACTS}
NAMED = ("for_run", "from_page")
SIZES = (32_768, 64_000, 128_000, 200_000, 262_144, 400_000, 1_000_000)
PROPOSED = 128_000
TOKENS_A_DAY = 2_000_000
TEST_REPLY = 4_000
MOST_ASKS, ASK_SECONDS = 20, 2 * 3600
LOW_SHARE, ENOUGH_REQUESTS = 0.5, 20
MOST_DOLLARS = 1_000_000_000
WAIT_SECONDS = 120.0
NO_KEY = "Its key is not on this PC any more. Type it again under Settings."
SIGN_IN = "You are signed out of ChatGPT. Sign in again under Settings."
UNBOUNDED_PLAN = (
    "OpenAI takes no longest reply for a plan. With a daily limit in tokens the last reply of a day"
    " can go past it."
)
NOT_UNDERSTOOD = "That request was not understood."
GONE = "This is not there any more. Look at the list again."
OVER = "This page is too old. Begin again with the provider and the key."
UNKNOWN_PRICE = (
    "Its price is not known, so the daily limit counts tokens. Type its price below to have the"
    " limit in dollars."
)


class Refused(Exception):
    """The words are for the user."""

    def __init__(self, words: str, status: int = HTTPStatus.CONFLICT):
        super().__init__(words)
        self.status = status


@dataclass
class Outside:
    """What this reaches beside its own files. The checks put stand-ins here."""

    folder: Callable = cloud.home
    client: Callable = cloud_client.CloudModel
    tls: object = None
    plan: bool = False

    claude_code: claude_code_here.ClaudeCodeHere | None = None
    list_text: Callable = first_run.list_text


@dataclass
class _Ask:
    """One model being added: since the provider was asked for its list."""

    provider: str
    url: str
    key: str
    models: list[dict]
    at: float
    found: dict
    program: str = ""
    signed: str = ""

    @property
    def host(self) -> str:
        return urlsplit(self.url).netloc


@dataclass
class _Chosen:
    connection: cloud.Connection
    limits: cloud_money.Limits
    prices: dict | None
    typed: bool
    listed: dict


def _today() -> str:
    return datetime.now().astimezone().date().isoformat()


def _title(provider: str) -> str:
    return PROVIDERS[provider].title if provider in PROVIDERS else provider


def _leaves(provider: str, host: str) -> str:
    companies = {OWN: host, cloud.PLAN: "OpenAI", cloud.CLAUDE_CODE: "Anthropic"}
    who = companies.get(provider) or _title(provider)
    rest = "Nothing else of this PC is sent."
    if provider == cloud.CLAUDE_CODE:
        rest = (
            "Claude Code adds some lines of its own that cannot be left out, among them your"
            " version of Windows, the date and the name of the model. The model reads them too."
        )
    return (
        f"While a run works, this goes to {who} with every reply: its prompt, the messages and"
        " files you gave it, its thoughts, what its tools gave back and pictures of its computer's"
        f" screen. {who} keeps it by its own rules. {rest}"
    )


def leaves(settings: dict) -> str:
    """The same for a run whose model is changed to that of these settings."""
    if not (digest := settings.get("cloud_connection")):
        return ""
    asks = cloud.read(cloud.home(), digest).asks
    return _leaves(asks["provider"], urlsplit(asks["url"]).netloc)


def _dollars(nano: float) -> float:
    return nano / cloud_money._NANO


def _usable(account: chatgpt_account.Account | None) -> bool:
    return account is not None and account.usable


def row(entry: dict) -> dict:
    """What app/models.py shows of a cloud model in its list, and nothing for another one."""
    if not (digest := entry.get("cloud_connection")):
        return {}
    try:
        connection = cloud.read(cloud.home(), digest)
    except ConnectionProblem as problem:
        return {"engine": "Cloud", "cloud": {}, "problem": str(problem)}
    asks = connection.asks
    key = cloud.key_of(connection)
    problem = "" if key is not None else NO_KEY
    by_account = asks["provider"] == cloud.PLAN
    if by_account and not _usable(chatgpt_account.Accounts(cloud.home()).read(key)):
        problem = SIGN_IN
    host = urlsplit(asks["url"]).netloc
    title = host if asks["provider"] == OWN else _title(asks["provider"])
    about = {"host": host} | ({"plan": True} if cloud.is_plan(connection) else {})
    about |= {"program": True} if asks["provider"] == cloud.CLAUDE_CODE else {}
    return {"engine": title, "cloud": about, "problem": problem}


class CloudModels:
    """`listed`: the models of the page (app/models.py), which has the list of models."""

    def __init__(self, data: Path, page: Callable, listed, outside: Outside | None = None):
        self.data, self._page, self._listed = data, page, listed
        self.out = outside or Outside()
        self._asks: dict[str, _Ask] = {}
        self._turn = threading.RLock()

    def answer(self, method: str, path: str, body=None, _asker=None) -> tuple[int, dict]:
        """Whoever calls this has made sure that the user asks, at the PC or on an added device."""
        act = path.rpartition("/")[2]
        try:
            if (method == "GET") != (path in LOOKS):
                raise Refused("This is asked in another way.", HTTPStatus.METHOD_NOT_ALLOWED)
            if method == "GET":
                return HTTPStatus.OK, self.now() if act == "now" else self.providers()
            if act == "again":
                return HTTPStatus.OK, self._again((body or {}).get(FIELD))
            given = {name: value for name, value in (body or {}).items() if name not in NAMED}
            return HTTPStatus.OK, getattr(self, f"_do_{act}")(given)
        except (Refused, claude_code_here.Refused, ConnectionProblem) as why:
            return getattr(why, "status", HTTPStatus.CONFLICT), {"error": str(why)}
        except (ValueError, TypeError, KeyError, AttributeError):
            return HTTPStatus.BAD_REQUEST, {"error": NOT_UNDERSTOOD}
        except (OSError, cloud_money.sqlite3.Error) as error:
            words = f"That did not work just now. ({type(error).__name__})"
            return HTTPStatus.CONFLICT, {"error": words}

    @property
    def _folder(self) -> Path:
        return self.out.folder()

    @property
    def _money(self) -> cloud_money.Money:
        return cloud_money.Money(self._folder)



    def known(self) -> list[cloud.Connection]:
        """The connections set up on this PC, the newest first."""
        found = []
        with suppress(OSError):
            for file in self._folder.glob("*.json"):
                with suppress(ConnectionProblem, OSError):
                    found.append((file.stat().st_mtime, cloud.read(self._folder, file.stem)))
        return [one for _, one in sorted(found, key=lambda pair: -pair[0])]

    def _with_key(self, url: str) -> tuple[cloud.Connection, str] | None:
        """The newest connection to this address that has a key, and that key."""
        for one in self._with_keys():
            if one.asks["url"] == url and (key := cloud.key_of(one, self._folder)):
                return one, key
        return None

    def _offered(self) -> dict:
        return offered(self.out.plan, self.out.claude_code is not None)

    def _account(self, given: dict) -> str:
        """The account of a plan, as it stands in the place of a key."""
        account = chatgpt_account.Accounts(self._folder).read(given["account"])
        if not _usable(account):
            raise Refused(SIGN_IN)
        return chatgpt_account.ref(account)

    def providers(self) -> dict:
        def shown(name, one):
            said = {"id": name, "title": one.title, "keys": one.keys, "note": one.note}
            said |= {"thinking": one.thinking, "host": urlsplit(one.url).netloc}
            said |= {"plan": name == cloud.PLAN, "program": name == cloud.CLAUDE_CODE}
            return said | {"saved": bool(one.url and self._with_key(one.url))}

        there = [shown(name, one) for name, one in self._offered().items()]
        return {"providers": there, "saved_keys": self._saved_keys()}

    def _saved_keys(self) -> list[dict]:
        """Each key that is kept here, once, by the name of a model that has it. Which one is taken
        is the user's to say."""
        names = {one.get("cloud_connection"): one["name"] for one in self._listed._entries()}
        found = {}
        for one in sorted(self._with_keys(), key=lambda one: one.digest not in names):
            if key := cloud.key_of(one, self._folder):
                asks = one.asks
                said = {"id": one.digest, "name": names.get(one.digest) or asks["model"]}
                said |= {"provider": asks["provider"], "url": asks["url"]}
                found.setdefault((asks["url"], key), said)
        return list(found.values())

    def _with_keys(self) -> list[cloud.Connection]:
        """Without those of a plan: what stands there is no key."""
        return [one for one in self.known() if not cloud.is_plan(one)]

    def _saved(self, digest: str, url: str) -> str:
        for one in self._with_keys():
            if one.digest == digest and one.asks["url"] == url:
                if key := cloud.key_of(one, self._folder):
                    return key
        raise Refused("This key is not on this PC any more. Type one.")

    def _do_list(self, given: dict) -> dict:
        name, key = given["provider"], given.get("key", "").strip()
        if name == cloud.PLAN and self.out.plan:
            key = self._account(given)
        provider = self._offered()[name]
        url = provider.url or cloud.address(given.get("url", "").strip())
        if not key and given.get("saved"):
            key = self._saved(given["saved"], url)
        if not key and name not in (OWN, cloud.CLAUDE_CODE):
            raise Refused("Type your key first.")
        if key and (len(key) > cloud.LONGEST_KEY or not re.fullmatch(r"[!-~]+", key)):
            raise Refused("This is not a key: it has spaces or special letters in it.")
        ask, said = _Ask(name, url, key, [], time.monotonic(), {}), ""
        if name == cloud.CLAUDE_CODE:
            ask.key, ask.program = "", self.out.claude_code.ready()
        try:
            with (client := self._client(self._listing(ask), key, provider)).http:
                ask.models = models(name, client._model_records(), _today())
                if name == cloud.CLAUDE_CODE:
                    ask.signed = client.program.said
        except NeedsOwner as why:
            if why.why != cloud_failures.GONE:
                raise Refused(self._owners(ask, why)) from None
            said = f"{ask.host} gave no list of its models."
        except ModelUnavailable:
            if name != OWN:
                raise Refused(
                    f"No answer from {ask.host}. Look at your internet connection, then try again."
                ) from None
            said = f"No answer from {ask.host}. Look at the address, and whether the server is on."
        except ModelFatal:
            said = f"{ask.host} gave no list of its models."
        if said:
            said += " You can type the name of a model all the same."
        handle = secrets.token_urlsafe(16)
        with self._turn:
            kept = sorted(self._asks.items(), key=lambda pair: pair[1].at)[1 - MOST_ASKS :]
            self._asks = {**dict(kept), handle: ask}
        shown = [
            {key: one[key] for key in ("id", "name", "context", "pictures", "tools", "prices")}
            for one in ask.models
        ]
        host = "Claude Code on this PC" if name == cloud.CLAUDE_CODE else ask.host
        return {"ask": handle, "host": host, "models": shown, "said": said}

    @staticmethod
    def _owners(ask: _Ask, why: NeedsOwner) -> str:
        if why.why == cloud_failures.KEY:
            return f"{ask.host} refused this key. Copy it once more from the page of your keys."
        return str(why)

    @staticmethod
    def _listing(ask: _Ask) -> cloud.Connection:
        return cloud.make(
            {
                "provider": ask.provider,
                "url": ask.url,
                "form": PROVIDERS[ask.provider].form,
                "model": "list",
                "context": PROPOSED,
            },
            found={"program": ask.program} if ask.program else None,
        )

    def _client(self, connection: cloud.Connection, key: str, provider=None, limits=None):
        """The client a run would have. `provider`: for its list of models. `limits`: those typed
        for the model, which a test keeps to and does not keep."""
        base = claude_code.kind(connection) if cloud.is_plan(connection) else self.out.client

        class Client(base):
            heard = frozenset()
            models_path = provider.models if provider else base.models_path

            def _headers(self):
                return super()._headers() | (provider.headers if provider else {})

            def _own_fields(self, events):
                def noted():
                    for event in events:
                        for choice in event.get("choices") or []:
                            said = choice.get("delta") or {}
                            self.heard |= {name for name, value in said.items() if value}
                        yield event

                return super()._own_fields(noted())


        folder = self._folder / "Test" / "data"
        values = cloud.profile(connection) | {"first_chunk_timeout_seconds": WAIT_SECONDS}
        settings = Settings(folder, folder, **values)
        money = cloud_money.Money(self._folder, trial=limits or cloud_money.Limits())
        return Client(settings, connection, money, key=lambda: key, tls=self.out.tls)



    def _asked(self, given: dict) -> _Ask:
        with self._turn:
            ask = self._asks.get(given["ask"])
            if ask is None or time.monotonic() - ask.at > ASK_SECONDS:
                raise Refused(OVER)
            return ask

    def _chosen(self, ask: _Ask, given: dict) -> _Chosen:
        """What the page asks for, with a proposal for everything it does not say."""
        name = given["model"].strip()
        listed = next((one for one in ask.models if one["id"] == name), {})
        found = dict(ask.found.get(name, {}))
        if listed.get("takes"):
            found["takes"] = listed["takes"]
        if listed.get("longest_reply"):
            found["most_output"] = listed["longest_reply"]
        if listed.get("adaptive") is False:
            found["adaptive"] = False
        if ask.program:
            found["program"] = ask.program
        context = given.get("context") or min(listed.get("context") or PROPOSED, PROPOSED)
        if type(context) is not int or context < context_limits.MIN_WINDOW:
            least = f"{context_limits.MIN_WINDOW:,}"
            raise Refused(f"A run needs a context of at least {least} tokens.")
        longest = given.get("longest_reply") or min(
            listed.get("longest_reply") or cloud.LONGEST_REPLY, cloud.LONGEST_REPLY, context // 2
        )
        pictures = given.get("pictures")
        if pictures is None:
            pictures = bool(listed.get("pictures"))
        asks = {
            "provider": ask.provider,
            "url": ask.url,
            "form": PROVIDERS[ask.provider].form,
            "model": name,
            "context": context,
            "vision": pictures,
            "longest_reply": longest,
        }
        agreed, typed = listed.get("prices") or cloud_prices.listed(ask.provider, name), False
        if given.get("prices") is not None:
            agreed, typed = self._typed(given["prices"]), True
        elif "prices" not in given and agreed is None and not cloud.encrypted(ask.url):
            agreed, typed = cloud_prices.FREE, True
        connection = cloud.make(asks, agreed, found)
        prices = agreed if typed else self._money.prices(connection)
        plan = cloud.is_plan(connection)
        limits = self._limits(given.get("limits"), self._limits_of(ask), prices, plan)
        context_limits.check(Settings(self.data, self.data, **cloud.profile(connection)))
        return _Chosen(connection, limits, prices, typed, listed)

    @staticmethod
    def _typed(prices: dict) -> dict:
        """The user's own: the three or four numbers, or {} for what costs nothing."""
        if not prices:
            return cloud_prices.FREE
        given = {name: prices[name] for name in cloud_prices.NAMES if prices.get(name) is not None}
        given.setdefault("cached", given["input"])
        given.setdefault("write", given["input"])
        return cloud_prices.checked({"dated": _today(), **given})

    def _limits_of(self, ask: _Ask) -> cloud_money.Limits:
        """Those set for the same key already."""
        for one in self.known():
            same = one.asks["url"] == ask.url and cloud.key_of(one, self._folder) == ask.key
            if same:
                return self._money.limits(one)
        return cloud_money.Limits()

    @staticmethod
    def _limits(given: dict | None, now, prices, plan: bool) -> cloud_money.Limits:
        """A plan has no limit in tokens until the user sets one."""
        given = given or {}
        tokens = given.get("tokens", now.tokens)
        if prices is None and tokens is None and not plan:
            tokens = TOKENS_A_DAY
        limits = cloud_money.Limits(
            given.get("dollars", now.dollars),
            tokens,
            given.get("after_midnight", now.after_midnight) is True,
        )
        if type(limits.dollars) not in (int, float) or not 0 < limits.dollars <= MOST_DOLLARS:
            raise Refused("The daily limit has to be more than 0 dollars.")
        if limits.tokens is not None and (type(limits.tokens) is not int or limits.tokens <= 0):
            raise Refused("The daily limit in tokens has to be a whole number above 0.")
        return limits

    def _review(self, ask: _Ask, chosen: _Chosen) -> dict:
        asks, prices, listed = chosen.connection.asks, chosen.prices, chosen.listed
        most = listed.get("context")
        sizes = {size for size in SIZES if size <= (most or SIZES[-1])} | {asks["context"]}
        sizes |= {most} if most and most >= context_limits.MIN_WINDOW else set()
        cost, tokens = self._test_cost(chosen)
        return {
            "model": asks["model"],
            "name": label(listed.get("name") or asks["model"].rpartition("/")[2]),
            "provider": ask.host if ask.provider == OWN else _title(ask.provider),
            "context": {
                "value": asks["context"],
                "most": most,
                "least": context_limits.MIN_WINDOW,
                "choices": sorted(sizes),
                **self._full(asks["context"], prices),
            },
            "pictures": {"on": asks["vision"], "known": listed.get("pictures")},
            "longest_reply": asks["longest_reply"],
            "plan": cloud.is_plan(chosen.connection),
            "program": ask.signed,
            "prices": prices,
            "typed": chosen.typed,
            "limits": asdict(chosen.limits),
            "thinking": PROVIDERS[ask.provider].thinking,
            "leaves": _leaves(ask.provider, ask.host),
            "warnings": self._warnings(ask, chosen),
            "test": {"dollars": cost, "tokens": tokens},
        }

    @staticmethod
    def _full(size: int, prices: dict | None) -> dict:
        """What one full request costs: all of it new, and with its beginning read again."""
        if prices is None:
            return {"dollars": None, "again": None}
        cost = cloud_money.cost
        again = cost(prices, size, 0, cached=size)
        return {"dollars": _dollars(cost(prices, size, 0)), "again": _dollars(again)}

    @staticmethod
    def _warnings(ask: _Ask, chosen: _Chosen) -> list[str]:
        """None of them holds anything back."""
        asks, prices, listed, words = chosen.connection.asks, chosen.prices, chosen.listed, []
        if listed.get("tools") is False:
            words.append(
                "By the provider's list this model cannot call tools. A run does everything by"
                " tools, so it will most likely not work."
            )
        if (most := listed.get("context")) and asks["context"] > most:
            words.append(f"By the provider's list this model holds {most:,} tokens at most.")
        if not cloud.encrypted(ask.url):
            words.append(
                "The way to this server is not encrypted. Others in your network could read what is"
                " sent, the key too."
            )
        if cloud.is_plan(chosen.connection):
            return [*words, *([UNBOUNDED_PLAN] if ask.provider == cloud.PLAN else [])]
        if not PROVIDERS[ask.provider].bounded:
            words.append(
                f"{_title(ask.provider)} does not limit how long a reply is thought about. A reply,"
                " also that of the test, can cost more than is said here and pass the daily limit."
            )
        if prices is None:
            words.append(UNKNOWN_PRICE)
        else:
            reply = min(cloud_client.LEAST_REPLY, asks["longest_reply"])
            one = _dollars(cloud_money.cost(prices, asks["context"], reply))
            if one > chosen.limits.dollars:
                words.append(
                    f"One request with a full context can cost ${one:,.2f}, more than the daily"
                    " limit. The run would pause before it."
                )
        return words

    def _do_look(self, given: dict) -> dict:
        ask = self._asked(given)
        return {"review": self._review(ask, self._chosen(ask, given))}



    @staticmethod
    def _question(words: str, picture: Path | None = None) -> dict:
        content = [{"type": "text", "text": words}]
        if picture:
            content.append({"type": "image", "path": str(picture), "media_type": "image/png"})
        schema = {"type": "object", "properties": {"value": {"type": "string"}}}
        tool = {"name": "check", "description": "Report a value."}
        return {
            "system": [{"type": "text", "text": "This is a check."}],
            "messages": [{"role": "user", "content": content}],
            "tools": [tool | {"input_schema": schema | {"required": ["value"]}}],
        }

    def _questions(self, connection: cloud.Connection, picture: Path) -> list[dict]:
        found = [self._question("Call check once with value set to ready.")]
        if connection.asks["vision"]:
            words = "Call check once with value set to the colour of this picture, in one word."
            found.append(self._question(words, picture))
        return found

    def _test_cost(self, chosen: _Chosen) -> tuple[float | None, int]:
        """(dollars, tokens) at most."""
        connection, cost, tokens = chosen.connection, 0, 0
        reply = min(TEST_REPLY, connection.asks["longest_reply"])
        with (client := self._client(connection, "")).http:
            for one in self._questions(connection, Path("picture.png")):
                given = client._most(one)
                tokens += given + reply
                cost += cloud_money.cost(chosen.prices, given, reply) if chosen.prices else 0
        return _dollars(cost) if chosen.prices else None, tokens

    def _do_test(self, given: dict) -> dict:
        ask = self._asked(given)
        chosen, rows, spent, tokens = self._chosen(ask, given), [], 0.0, 0
        connection, model = chosen.connection, chosen.connection.asks["model"]

        def say(good: bool, what: str, text: str) -> None:
            rows.append({"what": what, "good": good, "text": text})

        with tempfile.TemporaryDirectory(prefix="check-") as folder:
            picture = Path(folder) / "picture.png"
            picture.write_bytes(base64.b64decode(_picture()))
            for number, question in enumerate(self._questions(connection, picture)):
                try:
                    reply, heard, took = self._one(chosen, ask.key, question)
                except Refused as why:
                    if number:
                        given = given | {"pictures": False}
                        words = "Its test picture was refused, so pictures are switched off."
                        say(False, "Pictures", words)
                        break
                    return {"good": False, "rows": [], "said": str(why)}
                spent += reply.usage.get("cost_usd") or 0
                tokens += reply.usage.get("input_tokens", 0) + reply.usage.get("output_tokens", 0)
                calls = [one["input"] for one in reply.content if one["type"] == "tool_use"]
                value = str(calls[0].get("value", "")).lower() if calls else ""
                if number:
                    given = given | {"pictures": "red" in value}
                    say(*self._saw(given["pictures"]))
                    continue
                say(True, "Answer", f"It answered in {took:.0f} seconds.")
                say(*self._used(bool(calls), reply.stop_reason))
                found = self._thinking(reply, heard) if ask.provider == OWN else ""
                say(True, "Thinking", self._thought(ask.provider, reply, found))
                ask.found[model] = {"thinking": found} if found else {}
        known = chosen.prices is not None
        words = f"The test cost ${spent:,.4f}." if known else "Its cost is not known."
        if cloud.is_plan(connection):
            whose = "ChatGPT" if ask.provider == cloud.PLAN else "Claude"
            words = f"The test used {tokens:,} tokens of your {whose} plan."

        made_up = self._folder / "Test" / "data" / claude_code_session.FOLDER
        shutil.rmtree(made_up, ignore_errors=True)
        good = all(one["good"] for one in rows)
        review = self._review(ask, self._chosen(ask, given))
        return {"good": good, "rows": rows, "said": words, "review": review}

    @staticmethod
    def _used(called: bool, stopped: str) -> tuple[bool, str, str]:
        if called:
            return True, "Tools", "It used a tool as it was asked to."
        if stopped == "max_tokens":
            return False, "Tools", "It was still thinking when the test ended. Try it once more."
        words = "It did not use the tool. A run does everything by tools, so it may not work."
        return False, "Tools", words

    @staticmethod
    def _saw(good: bool) -> tuple[bool, str, str]:
        if good:
            return True, "Pictures", "It saw the colour of a test picture."
        words = "It did not see the colour of a test picture, so pictures are switched off."
        return False, "Pictures", words

    @staticmethod
    def _thinking(reply, heard: frozenset) -> str:
        """Where this model writes its thinking (cloud.THINKING), "" where the client looks."""
        text = "".join(one["text"] for one in reply.content if one["type"] == "text")
        if "reasoning" in heard and "reasoning_content" not in heard:
            return "reasoning"
        if text.lstrip().startswith("<think>"):
            return "tags"
        return "closing" if "</think>" in text else ""

    @staticmethod
    def _thought(provider: str, reply, found: str) -> str:
        if found or any(one["type"] == "thinking" for one in reply.content):
            return "Its thinking came with the reply."
        return "No thinking came with this short reply."

    def _one(self, chosen: _Chosen, key: str, question: dict):
        """(the reply, the fields it came in, its seconds). Refused in plain words."""
        connection, began = chosen.connection, time.monotonic()
        client = self._client(connection, key, limits=chosen.limits)
        reply = min(TEST_REPLY, connection.asks["longest_reply"])
        try:
            with client.http:
                given = {"model": connection.asks["model"], **question}
                answer = client.create(**given, max_tokens=reply)
        except NeedsOwner as why:
            words = str(why)
            if why.why == cloud_failures.GONE:
                words = "The provider does not know this model, or your key may not use it."
            raise Refused(words) from None
        except ModelUnavailable as why:
            said = str(why)
            if not said.startswith("The provider"):
                said = "The connection to the provider broke off"
            raise Refused(f"{said}. Try again in a moment.") from None
        except ModelDeclined:
            raise Refused("The provider declined to answer the test.") from None
        except ModelFatal as why:
            raise Refused(f"{why}.") from None
        except httpx.HTTPError as why:
            raise Refused(f"The test did not work ({type(why).__name__}).") from None
        return answer, client.heard, time.monotonic() - began



    def _do_add(self, given: dict) -> dict:
        ask = self._asked(given)
        chosen = self._chosen(ask, given)
        connection, asks = chosen.connection, chosen.connection.asks
        wanted = given.get("name", "").strip() or self._review(ask, chosen)["name"]
        with self._turn, first_run.LIST:
            entries = self._listed._entries()
            entry = {
                "id": hashlib.sha256(connection.digest.encode()).hexdigest()[:32],
                "name": wanted,
                "inference": cloud.profile(connection)["inference"],
                "model": asks["model"],
                "server_url": asks["url"],
                "context_tokens": asks["context"],
                "cloud_connection": connection.digest,
            }
            there = next((one for one in entries if one.get("id") == entry["id"]), None)
            others = [one for one in entries if one is not there]
            entry["name"] = self._free(label(wanted), asks["context"], others)
            text = self._checked([*others, entry])
            cloud.write(self._folder, connection, ask.key)
            self._save_money(connection, chosen.limits, chosen.prices if chosen.typed else None)
            first_run.write(self.data / "storage" / first_run.CATALOG, text)
            self._listed._fresh()
            self._asks.pop(given["ask"], None)
        return {"added": entry["name"]}

    def _checked(self, entries: list[dict]) -> str:
        try:
            return self.out.list_text(entries)
        except ValueError:
            raise Refused("The list of models did not take it. Nothing was added.") from None

    @staticmethod
    def _free(name: str, context: int, others: list[dict]) -> str:
        taken = {one["name"].casefold() for one in others}
        size = f"{name} {round(context / 1000)}K"
        more = (f"{size} {number}" for number in range(2, len(taken) + 3))
        return next(one for one in (name, size, *more) if one.casefold() not in taken)

    def _save_money(self, connection, limits, prices) -> None:
        self._money.set_limits(connection, limits)
        if prices is not None:
            self._money.correct(connection, prices)



    def _of(self, given: dict) -> tuple[dict, cloud.Connection]:
        for entry in self._listed._entries():
            if entry.get("id") == given["id"] and entry.get("cloud_connection"):
                return entry, cloud.read(self._folder, entry["cloud_connection"])
        raise Refused(GONE)

    def _do_show(self, given: dict) -> dict:
        entry, connection = self._of(given)
        asks, prices = connection.asks, self._money.prices(connection)
        host = urlsplit(asks["url"]).netloc
        return {
            "id": entry["id"],
            "name": entry["name"],
            "provider": host if asks["provider"] == OWN else _title(asks["provider"]),
            "model": asks["model"],
            "context": asks["context"],
            "pictures": asks["vision"],
            "longest_reply": self._money.longest_reply(connection),
            "thinking": getattr(PROVIDERS.get(asks["provider"]), "thinking", ""),
            "leaves": _leaves(asks["provider"], host),
            "key": cloud.key_of(connection, self._folder) is not None,
            "plan": self._plan(connection),
            "prices": prices,
            "listed": connection.prices or cloud_prices.listed(asks["provider"], asks["model"]),
            "limits": asdict(self._money.limits(connection)),
            "today": self._spent(connection),
        }

    def _plan(self, connection: cloud.Connection) -> dict | None:
        """Whose plan it is. None: it has a key."""
        if not cloud.is_plan(connection):
            return None
        if connection.asks["provider"] == cloud.CLAUDE_CODE:
            return {"program": connection.found.get("program", "")}
        name = cloud.key_of(connection, self._folder)
        account = chatgpt_account.Accounts(self._folder).read(name)
        return {"account": account.id if account else "", "usable": _usable(account)}

    def _limits_now(self, connection, prices, given: dict | None = None) -> cloud_money.Limits:
        plan = cloud.is_plan(connection)
        return self._limits(given, self._money.limits(connection), prices, plan)

    def _do_change(self, given: dict) -> dict:
        """The key, the limits, the prices or the longest reply: only what is named."""
        _, connection = self._of(given)
        asks, money = connection.asks, self._money
        if cloud.is_plan(connection) and ("key" in given or "prices" in given):
            raise Refused(NOT_UNDERSTOOD)
        if key := given.get("key", "").strip():
            old = cloud.key_of(connection, self._folder)
            for one in self.known():
                same = old and one.asks["url"] == asks["url"]
                if one == connection or (same and cloud.key_of(one, self._folder) == old):
                    cloud.write(self._folder, one, key)
        if "prices" in given:
            typed = given["prices"]
            prices = None if typed is None else self._typed(typed)
            money.correct(connection, prices)
        if "limits" in given:
            prices = money.prices(connection)
            limits = self._limits_now(connection, prices, given["limits"])
            money.set_limits(connection, limits)
        if "longest_reply" in given:
            most = asks["context"]
            if type(given["longest_reply"]) is not int or not 1 <= given["longest_reply"] <= most:
                raise Refused(f"The longest reply goes from 1 to {most:,} tokens, the context.")
            money.set_longest_reply(connection, given["longest_reply"])
        self._listed._fresh()
        return self._do_show(given)

    def _do_remove(self, given: dict) -> dict:
        """The list lets go of it as of any other model. Its key goes too, also when a run has the
        model: the page said that it cannot go on then. With the last model of a key it goes from
        everything that is not in the list."""
        _, connection = self._of(given)
        status, said = self._listed.answer("POST", "/api/models/remove", given)
        if status != HTTPStatus.OK:
            raise Refused(said["error"], status)
        stays = said.get("stays", [])
        listed = {one.get("cloud_connection") for one in self._listed._entries()}
        if connection.digest in listed:
            return said | {"stays": stays}
        url, key = connection.asks["url"], cloud.key_of(connection, self._folder)
        same = [one for one in self.known() if key and one.asks["url"] == url]
        same = [one for one in same if cloud.key_of(one, self._folder) == key]
        if any(one.digest in listed for one in same):
            if not cloud.is_plan(connection):
                stays.append("The other models with the same key keep it.")
            same = []
        for one in {connection.digest, *(one.digest for one in same)}:
            (self._folder / f"{one}.key").unlink(missing_ok=True)
        if not self._needed(connection.digest):
            (self._folder / f"{connection.digest}.json").unlink(missing_ok=True)
        return said | {"stays": stays}

    def _needed(self, digest: str) -> bool:
        """Also when that cannot be told."""
        if any(one.get("cloud_connection") == digest for one in self._listed._entries()):
            return True
        try:
            for run in first_run._runs(self.data, sure=True):
                with suppress(FileNotFoundError, NotADirectoryError):
                    values = tomllib.loads((run / LIFE_FILE).read_text("utf-8-sig"))
                    if values.get("cloud_connection") == digest:
                        return True
        except (OSError, ValueError, first_run.NotKnown):
            return True
        return False



    def _spent(self, connection: cloud.Connection) -> dict:
        today, money = self._money.today(connection), self._money
        share, prices = today["cached_share"], money.prices(connection)
        cheaper = prices is None or prices["cached"] < prices["input"]
        cheaper = cheaper and not cloud.is_plan(connection)
        low = share is not None and share < LOW_SHARE and today["requests"] >= ENOUGH_REQUESTS
        return today | {"limits": asdict(today["limits"]), "reused_low": bool(low and cheaper)}

    def now(self) -> dict:
        """Of the run whose page is open, or {} when its model is no cloud model."""
        page = self._page()
        s = page.life.s if page is not None else None
        if s is None or not s.cloud:
            return {}
        try:
            connection = cloud.of(s)
        except ConnectionProblem as problem:
            return {"problem": str(problem)}
        said = self._spent(connection) | {"plan": cloud.is_plan(connection)}
        said["program"] = connection.asks["provider"] == cloud.CLAUDE_CODE
        so_far = self._money.of_run(s.data_dir.parent.name)
        model = hashlib.sha256(connection.digest.encode()).hexdigest()[:32]
        here = any(one.get("id") == model for one in self._listed._entries())
        waits = self._waits(page.life)
        of = page.identity.value()
        return said | {"run": so_far, "id": model if here else "", "waits": waits, "of": of}

    @staticmethod
    def _waits(life) -> dict | None:
        """Why the run asks its model nothing now, and until when, if it is one that goes on."""
        return cloud_hold.waiting(life.state) if life.harness_alive() else None

    def _again(self, run) -> dict:
        """The owner's word that this run asks its model again. Another one can be open by now."""
        page = self._page()
        if page is not None and (refused := page.identity.refusal(run)):
            raise Refused(refused[1], refused[0])
        life = page.life if page is not None else None
        if life is None or not life.s.cloud or not self._waits(life):
            raise Refused("The run does not wait any more.")
        Control(life.s.control_dir).ask_go_on()
        return {}
