"""The user's own ChatGPT account, whose plan a run may use: "Sign in with ChatGPT" for open source,
locally hosted applications. Written from OpenAI's public pages of December 2026, a preview
(https://developers.openai.com/siwc/token-sharing-open-source), never tried. The sign-in itself is
the application's (app/chatgpt_sign_in.py). Here is what it leaves behind, one file for each account
beside the connections,

    <data>\\storage\\cloud\\<id>.chatgpt

readable by this Windows account on this PC alone, as a key is (cloud.py). It has the name that
OpenAI gave this program for this account, the tokens, and when the user agreed to runs that work by
themselves. A connection has PREFIX and the id in the place of a key, so no token is ever in it.

A token is good for an hour. Whoever needs one renews it, one process at a time (LOCK), because each
renewal makes the one before it useless. A sign-in that is not used for 30 days ends by itself."""

import json
import re
import time
import uuid
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

import httpx

from . import cloud, cloud_failures
from .life_folder import LifeBusy, LifeLock
from .model import ModelUnavailable
from .windows_secret import protect, unprotect

PREFIX = "chatgpt/"
ENDING = ".chatgpt"
HOST, LOCK = "chatgpt.host", "chatgpt.lock"
USE_PLAN = "chatgpt.tokens.use.direct"
RENEW_BEFORE = 300
LAST_MOMENT = 30
LOCK_SECONDS = 45.0
SECONDS = 10.0
FILE_SECONDS = 5.0
OUT_TRIES = (0, 1, 3)
SIGNED_OUT_THERE = {
    *("invalid_grant", "invalid_refresh_token", "token_expired", "refresh_token_expired"),
    *("refresh_token_invalidated", "refresh_token_reused"),
}
PASSING = {httpx.codes.REQUEST_TIMEOUT, httpx.codes.TOO_MANY_REQUESTS}
_SECRET = re.compile(r"[!-~]{1,16384}")


@dataclass(frozen=True)
class Site:
    issuer: str = "https://auth.openai.com"
    authorize: str = "https://auth.openai.com/api/accounts/authorize"
    token: str = "https://auth.openai.com/api/accounts/oauth/token"
    revoke: str = "https://auth.openai.com/api/accounts/oauth/revoke"
    keys: str = "https://auth.openai.com/.well-known/jwks.json"
    api: str = "https://api.openai.com/v1"


SITE = Site()


@dataclass(frozen=True)
class Account:
    id: str
    client: str
    subject: str
    email: str = ""
    made: float = 0.0
    agreed: float = 0.0
    allowed: bool = False
    access: str = ""
    refresh: str = ""
    expires: float = 0.0
    earliest: float = 0.0

    @property
    def signed_in(self) -> bool:
        return bool(self.access)

    @property
    def usable(self) -> bool:
        return self.signed_in and self.allowed and self.agreed > 0

    def due(self, now: float) -> bool:
        wanted = max(self.expires - RENEW_BEFORE, min(self.earliest, self.expires - LAST_MOMENT))
        return now >= wanted


def ref(account: Account) -> str:
    return PREFIX + account.id


def _number(told: dict, name: str) -> float:
    value = told.get(name)
    return float(value) if type(value) in (int, float) and value > 0 else 0.0


def with_tokens(account: Account, told: object, now: float) -> Account | None:
    """The account with what the token endpoint gave. None where that is not what it should be."""
    if not isinstance(told, dict):
        return None
    access, refresh = told.get("access_token"), told.get("refresh_token") or account.refresh
    lasts, scope = _number(told, "expires_in"), told.get("scope")
    if not all(isinstance(one, str) for one in (access, refresh)) or not lasts:
        return None
    if not _SECRET.fullmatch(access) or (refresh and not _SECRET.fullmatch(refresh)):
        return None
    allowed = USE_PLAN in scope.split() if isinstance(scope, str) else account.allowed
    return replace(
        account,
        access=access,
        refresh=refresh,
        expires=now + lasts,
        earliest=_number(told, "earliest_refresh_at"),
        allowed=allowed,
    )


def code_of(told: object) -> str:
    """OpenAI's name for an error, in both ways that it is written."""
    error = told.get("error") if isinstance(told, dict) else None
    if isinstance(error, dict):
        error = error.get("code") or error.get("type")
    return error if isinstance(error, str) else ""


def _in_turn(work: Callable):
    """Windows lets nobody take the place of a file that another process is reading just then, nor
    read one that is being replaced. A renewed token must not get lost over that."""
    until = time.monotonic() + FILE_SECONDS
    while True:
        try:
            return work()
        except PermissionError:
            if time.monotonic() > until:
                raise
            time.sleep(0.02)


class Accounts:
    """Those of this PC. `token` is what a run asks for before each request."""

    def __init__(self, folder: Path, *, tls=None, clock: Callable[[], float] = time.time):
        self.folder, self._tls, self.clock = Path(folder), tls, clock



    def _path(self, account_id: str) -> Path:
        if not re.fullmatch("[0-9a-f]{32}", account_id):
            raise ValueError("not an account")
        return self.folder / f"{account_id}{ENDING}"

    def read(self, name: str | None) -> Account | None:
        """By its id or by what stands in a connection. None when it cannot be read here."""
        try:
            path = self._path((name or "").removeprefix(PREFIX))
            raw = _in_turn(path.read_bytes)
            account = Account(**json.loads(unprotect(raw)))
            return account if account.id == path.stem else None
        except (OSError, ValueError, TypeError):
            return None

    def all(self) -> list[Account]:
        """The oldest first."""
        found = (self.read(path.stem) for path in self.folder.glob(f"*{ENDING}"))
        return sorted(filter(None, found), key=lambda one: (one.made, one.id))

    def _write(self, account: Account) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        raw = protect(json.dumps(vars(account)).encode())
        _in_turn(lambda: cloud._replace(self._path(account.id), raw))

    def _alone(self) -> LifeLock:
        self.folder.mkdir(parents=True, exist_ok=True)
        return LifeLock(self.folder / LOCK, wait=LOCK_SECONDS)

    def save(self, account: Account) -> None:
        """After a sign-in."""
        with self._alone():
            self._write(account)

    def forget(self, account_id: str) -> None:
        with self._alone():
            self._path(account_id).unlink(missing_ok=True)

    def host(self) -> str:
        """The name of this PC towards OpenAI: a number without meaning, made once. Another PC
        cannot read the file, so a copied folder gets a name of its own there."""
        path = self.folder / HOST
        try:
            return unprotect(path.read_bytes()).decode("ascii")
        except (OSError, ValueError):
            name = f"urn:uuid:{uuid.uuid4()}"
            self.folder.mkdir(parents=True, exist_ok=True)
            cloud._replace(path, protect(name.encode()))
            return name



    def client(self) -> httpx.Client:
        """No proxy of the system and no redirect: what is sent here is as good as a password."""
        tls = self._tls or httpx.create_ssl_context(trust_env=False)
        return httpx.Client(trust_env=False, follow_redirects=False, timeout=SECONDS, verify=tls)

    def post(self, url: str, form: dict) -> tuple[int, object]:
        """(status, the answer read as JSON, or None). httpx.HTTPError without an answer."""
        with self.client() as client:
            answer = client.post(url, data=form)
        try:
            return answer.status_code, answer.json()
        except (ValueError, RecursionError):
            return answer.status_code, None



    def token(self, name: str | None) -> str:
        """One that is good now. NeedsOwner when the user has to sign in again, ModelUnavailable
        when OpenAI cannot be reached and the old one has ended."""
        account = self._usable(name)
        if not account.due(self.clock()):
            return account.access
        try:
            with self._alone():
                account = self._usable(name)
                return self._renewed(account) if account.due(self.clock()) else account.access
        except (LifeBusy, OSError):
            return self._old(account)

    def _usable(self, name: str | None) -> Account:
        account = self.read(name)
        if account is None or not account.usable:
            raise cloud_failures.owner(cloud_failures.SIGN_IN)
        return account

    def _old(self, account: Account) -> str:
        if self.clock() < account.expires - LAST_MOMENT:
            return account.access
        raise ModelUnavailable("The sign-in with ChatGPT could not be renewed")

    def _renewed(self, account: Account) -> str:
        form = {
            "grant_type": "refresh_token",
            "client_id": account.client,
            "refresh_token": account.refresh,
            "resource": SITE.api,
        }
        try:
            if account.refresh:
                status, told = self.post(SITE.token, form)
            else:
                status, told = httpx.codes.BAD_REQUEST, {"error": "invalid_grant"}
        except httpx.HTTPError:
            return self._old(account)
        if status == httpx.codes.OK and (new := with_tokens(account, told, self.clock())):
            with suppress(OSError):
                self._write(new)
            if not new.usable:
                raise cloud_failures.owner(cloud_failures.SIGN_IN)
            return new.access
        if status != httpx.codes.OK and code_of(told) in SIGNED_OUT_THERE:
            self._write(replace(account, access="", refresh=""))
            raise cloud_failures.owner(cloud_failures.SIGN_IN)
        try:
            return self._old(account)
        except ModelUnavailable:
            wrong = httpx.codes.BAD_REQUEST <= status < httpx.codes.INTERNAL_SERVER_ERROR
            if wrong and status not in PASSING:
                raise cloud_failures.owner(cloud_failures.SIGN_IN) from None
            raise

    def doubt(self, name: str, token: str) -> None:
        """OpenAI refused this token before its time: the next request asks for another."""
        with suppress(LifeBusy, OSError), self._alone():
            account = self.read(name)
            if account is not None and account.access == token:
                self._write(replace(account, expires=0.0, earliest=0.0))



    def sign_out(self, account_id: str) -> bool:
        """The tokens and the consent go from this PC in any case. Whether OpenAI confirmed that
        the sign-in has ended there too. The name it gave this program stays for the next time."""
        with self._alone():
            account = self.read(account_id)
            if account is None:
                return True
            told = not account.refresh or self._revoked(account)
            self._write(replace(account, access="", refresh="", agreed=0.0, allowed=False))
            return told

    def _revoked(self, account: Account) -> bool:
        form = {"token": account.refresh, "token_type_hint": "refresh_token"}
        for wait in OUT_TRIES:
            time.sleep(wait)
            try:
                status, _ = self.post(SITE.revoke, form | {"client_id": account.client})
            except httpx.HTTPError:
                continue
            if status < httpx.codes.INTERNAL_SERVER_ERROR:
                return status == httpx.codes.OK
        return False
