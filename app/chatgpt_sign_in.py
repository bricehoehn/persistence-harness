"""Sign in with ChatGPT, for the models that a run uses by the user's own ChatGPT plan. OpenAI's way
for open source, locally hosted applications, from its public pages of December 2026, a preview
(https://developers.openai.com/siwc/token-sharing-open-source/sign-in). Nothing of this
application is registered beforehand: the user names it at OpenAI in the first sign-in.

  1. The page asks for the user's yes to runs that use the plan by themselves (AGREE).
  2. This opens OpenAI's page in the browser of this PC and listens on 127.0.0.1 for its answer, on
     a port of its own, for WAIT_SECONDS.
  3. The browser comes back with a code. It is exchanged for the tokens, and the proof of whose
     account it is (the ID token) is checked and thrown away.
  4. The tokens are kept by harness/chatgpt_account.py. No page, log or run gets one.

Only at the PC: the browser that signs in has to be on it. Signing out also works on an added
device. Nothing of it is offered unless app/product.json has "chatgpt_plan": true, because who
offers it accepts OpenAI's terms (https://openai.com/policies/sign-in-with-chatgpt-terms)."""

import base64
import hashlib
import hmac
import json
import re
import secrets
import socket
import threading
import time
import webbrowser
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from socketserver import TCPServer
from urllib.parse import parse_qs, urlencode, urlsplit

import httpx

from harness import chatgpt_account, cloud
from harness.chatgpt_account import Account, Accounts
from harness.life_folder import LifeBusy

ROUTE = "/api/chatgpt"
LOOKS = frozenset({f"{ROUTE}/state"})
ACTS = ("begin", "cancel", "out", "forget")
ROUTES = LOOKS | {f"{ROUTE}/{act}" for act in ACTS}
NEW_CLIENT = "dynamic_agent_client"
CALLBACK = "/auth/callback"
SCOPES = "openid profile email offline_access resource.invoke " + chatgpt_account.USE_PLAN
WAIT_SECONDS = 15 * 60
HEAD_SECONDS = 10.0
LEEWAY = 60
LEAST_KEY_BITS = 2048
SHA256 = bytes.fromhex("3031300d060960864801650304020105000420")
AGREE = (
    "Runs may use my ChatGPT plan by themselves, for every reply, also at night and while I am not"
    " at the PC."
)
ONLY_HERE = "Sign in at the PC itself. The browser that opens is the one there."
NOT_OFFERED = "This version does not use ChatGPT plans."
NOT_IN = "The sign-in did not work. Nothing was changed. Try it once more."
NOT_ALLOWED = (
    "You are signed in, but the use of your plan was not allowed. Sign in again and allow it, or"
    " use a key of the OpenAI API."
)
ANOTHER = "This was another account than the one you wanted to sign in again. Nothing was changed."
DECLINED = "You did not allow it. Nothing was changed."
TOO_LATE = "Nobody finished the sign-in in the browser."
NO_BROWSER = "The browser did not open. Choose a standard browser in Windows, then try again."


class Refused(Exception):
    """The words are for the user."""


@dataclass
class _Attempt:
    account: Account | None
    agreed: float
    redirect: str = ""
    state: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    nonce: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    verifier: str = field(default_factory=lambda: secrets.token_urlsafe(64))
    used: bool = False
    over: threading.Event = field(default_factory=threading.Event)





def _raw(text: str) -> bytes:
    if not re.fullmatch(r"[A-Za-z0-9_-]+", text):
        raise ValueError
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _signed(told: bytes, signature: bytes, key: dict) -> bool:
    """RSA with SHA-256 (RS256), by its rule: the one right block is made and compared."""
    n, e = (int.from_bytes(_raw(key[name]), "big") for name in ("n", "e"))
    size = (n.bit_length() + 7) // 8
    if n.bit_length() < LEAST_KEY_BITS or len(signature) != size:
        return False
    end = SHA256 + hashlib.sha256(told).digest()
    right = b"\0\1" + b"\xff" * (size - len(end) - 3) + b"\0" + end
    found = pow(int.from_bytes(signature, "big"), e, n).to_bytes(size, "big")
    return hmac.compare_digest(found, right)


def identity(token: object, keys: object, client: str, nonce: str, now: float) -> dict:
    """What a checked ID token says. ValueError (or its like) for any other."""
    head, body, signature = token.split(".")
    told = json.loads(_raw(head))
    if told["alg"] != "RS256":
        raise ValueError
    fits = [
        key
        for key in keys["keys"]
        if key.get("kty") == "RSA" and key.get("kid") == told.get("kid") and "n" in key
    ]
    if not any(_signed(f"{head}.{body}".encode(), _raw(signature), key) for key in fits):
        raise ValueError
    claims = json.loads(_raw(body))
    meant = claims["aud"] if isinstance(claims["aud"], list) else [claims["aud"]]
    good = (
        claims["iss"] == chatgpt_account.SITE.issuer
        and client in meant
        and (len(meant) == 1 or claims.get("azp") == client)
        and claims["exp"] > now - LEEWAY
        and hmac.compare_digest(claims["nonce"], nonce)
        and isinstance(claims["sub"], str)
        and claims["sub"]
    )
    if not good:
        raise ValueError
    return claims





class _Listener(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(self, answer: Callable[[dict], str]):
        self.answer = answer
        super().__init__(("127.0.0.1", 0), _Answer)

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address

    def handle_error(self, request, client_address):
        """Nothing is written down: the address of the answer has the code in it."""


class _Answer(BaseHTTPRequestHandler):
    timeout = HEAD_SECONDS

    def do_GET(self):
        at = urlsplit(self.path)
        words, status = "There is nothing here.", HTTPStatus.NOT_FOUND
        host = f"127.0.0.1:{self.server.server_port}"
        if at.path == CALLBACK and self.headers.get("host") == host:
            words, status = self.server.answer(at.query), HTTPStatus.OK
        page = (
            '<!doctype html><html lang="en"><meta charset="utf-8"><title>Sign-in</title>'
            '<body style="font:16px system-ui;margin:4em auto;max-width:32em">'
            f"<p>{words}</p><p>You can close this page and go back to the program.</p>"
        ).encode()
        self.send_response(status)
        self.send_header("content-type", "text/html; charset=utf-8")
        self.send_header("content-length", str(len(page)))
        self.send_header("cache-control", "no-store")
        self.send_header("referrer-policy", "no-referrer")
        self.send_header("content-security-policy", "default-src 'none'; style-src 'unsafe-inline'")
        self.end_headers()
        self.wfile.write(page)

    def log_message(self, *_):
        """(the same)"""


class SignIn:
    """`name`: what the application calls itself at OpenAI. `known`: the connections of this PC
    (app/cloud_models.py). `changed`: called when an account came or went. `accounts`, `browser`:
    the checks put stand-ins there."""

    def __init__(
        self,
        offered: bool,
        name: str,
        known: Callable[[], list[cloud.Connection]],
        changed: Callable[[], object] = lambda: None,
        accounts: Callable[[], Accounts] | None = None,
        browser: Callable[[str], bool] = webbrowser.open,
    ):
        self.offered, self.name, self._known, self._changed = offered, name, known, changed
        self._accounts = accounts or (lambda: Accounts(cloud.home()))
        self._browser = browser
        self._turn = threading.RLock()
        self._now: _Attempt | None = None
        self._last: dict = {}

    def answer(self, method: str, path: str, body=None, asker=None) -> tuple[int, dict]:
        """Whoever calls this has made sure that the user asks. `asker`: None at the PC."""
        act = path.rpartition("/")[2]
        if (method == "GET") != (path in LOOKS):
            return HTTPStatus.METHOD_NOT_ALLOWED, {"error": "This is asked in another way."}
        try:
            if not self.offered:
                raise Refused(NOT_OFFERED)
            if act == "begin" and asker is not None:
                raise Refused(ONLY_HERE)
            if method != "GET" and (last := getattr(self, f"_do_{act}")(body or {})):
                self._last = last
            return HTTPStatus.OK, self.state(here=asker is None)
        except Refused as why:
            return HTTPStatus.CONFLICT, {"error": str(why)}
        except (ValueError, TypeError, KeyError):
            return HTTPStatus.BAD_REQUEST, {"error": "That request was not understood."}
        except (OSError, LifeBusy) as error:
            words = f"That did not work just now. ({type(error).__name__})"
            return HTTPStatus.CONFLICT, {"error": words}

    def state(self, *, here: bool) -> dict:
        """No token and no name that OpenAI gave: the accounts by their address."""
        rows, seen = [], {}
        for one in self._accounts().all():
            label = one.email or "ChatGPT account"
            seen[label] = number = seen.get(label, 0) + 1
            rows.append(
                {
                    "id": one.id,
                    "label": f"{label} ({number})" if number > 1 else label,
                    "signed": one.signed_in,
                    "usable": one.usable,
                    "agreed": one.agreed > 0,
                    "used": self._uses(one) != [],
                }
            )
        waits = self._now is not None
        return {"accounts": rows, "waits": waits, "last": self._last, "here": here, "agree": AGREE}

    def _uses(self, account: Account) -> list[cloud.Connection]:
        name, folder = chatgpt_account.ref(account), self._accounts().folder
        return [
            one
            for one in self._known()
            if cloud.is_plan(one) and cloud.key_of(one, folder) == name
        ]



    def _do_begin(self, given: dict) -> None:
        """`account`: the one to sign in again. Without it a new one."""
        accounts, account = self._accounts(), None
        if given.get("account"):
            account = accounts.read(given["account"])
            if account is None:
                raise Refused("This account is not there any more.")
        agreed = account.agreed if account else 0.0
        if not agreed:
            if given.get("agreed") is not True:
                raise Refused("Say first that runs may use your plan by themselves.")
            agreed = time.time()
        attempt = _Attempt(account, agreed)
        listener = _Listener(lambda query: self._came(attempt, query))
        attempt.redirect = f"http://127.0.0.1:{listener.server_port}{CALLBACK}"
        with self._turn:
            self._end()
            self._now, self._last = attempt, {}
        for work in (listener.serve_forever, lambda: self._until_over(attempt, listener)):
            threading.Thread(target=work, daemon=True).start()
        if not self._browser(self._address(attempt, accounts.host())):
            self._over(attempt, {})
            raise Refused(NO_BROWSER)

    def _address(self, attempt: _Attempt, host: str) -> str:
        """It has nothing secret in it: `state` and the challenge are only good for this once. No
        ID token is sent as a hint, so none has to be kept, and the user picks the account."""
        account = attempt.account
        challenge = hashlib.sha256(attempt.verifier.encode()).digest()
        asked = {
            "client_id": account.client if account else NEW_CLIENT,
            "ext_agent_host_id": host,
            "response_type": "code",
            "redirect_uri": attempt.redirect,
            "scope": SCOPES,
            "resource": chatgpt_account.SITE.api,
            "state": attempt.state,
            "nonce": attempt.nonce,
            "code_challenge_method": "S256",
            "code_challenge": base64.urlsafe_b64encode(challenge).rstrip(b"=").decode(),
        }
        if account is None:
            asked["agent_name_hint"] = self.name
        elif account.email:
            asked["login_hint"] = account.email
        if account and account.signed_in and not account.allowed:
            asked["prompt"] = "consent"
        return f"{chatgpt_account.SITE.authorize}?{urlencode(asked)}"

    def _until_over(self, attempt: _Attempt, listener: _Listener) -> None:
        if not attempt.over.wait(WAIT_SECONDS):
            self._over(attempt, {"good": False, "words": TOO_LATE})
        listener.shutdown()
        listener.server_close()

    def _over(self, attempt: _Attempt, last: dict) -> None:
        with self._turn:
            attempt.used = True
            if self._now is attempt:
                self._now, self._last = None, last
        attempt.over.set()

    def _end(self) -> None:
        if self._now is not None:
            self._over(self._now, {})

    def _do_cancel(self, _given: dict) -> None:
        with self._turn:
            self._end()

    def _came(self, attempt: _Attempt, query: str) -> str:
        """The browser came back. The words for its page. An answer without the right `state` is
        not OpenAI's, and changes nothing."""
        try:
            fields = parse_qs(query, keep_blank_values=True, max_num_fields=20)
        except ValueError:
            return NOT_IN
        told = {name: values[0] for name, values in fields.items() if len(values) == 1}
        with self._turn:
            right = hmac.compare_digest(told.get("state", "").encode(), attempt.state.encode())
            if not right or attempt.used:
                return "This sign-in is over, or it was not begun here."
            attempt.used = True
        try:
            last = self._finish(attempt, told)
        except Refused as why:
            last = {"good": False, "words": str(why)}
        except (httpx.HTTPError, OSError, LifeBusy, ValueError, TypeError, KeyError):
            last = {"good": False, "words": NOT_IN}
        except (AttributeError, RecursionError):
            last = {"good": False, "words": NOT_IN}
        self._over(attempt, last)
        return last["words"]

    def _finish(self, attempt: _Attempt, told: dict) -> dict:
        site, before = chatgpt_account.SITE, attempt.account
        if told.get("iss", site.issuer) != site.issuer:
            raise Refused(NOT_IN)
        if "error" in told:
            raise Refused(DECLINED if told["error"] == "access_denied" else NOT_IN)
        client = told.get("client_id") or (before.client if before else "")
        if before and client != before.client:
            raise Refused(ANOTHER)
        if not re.fullmatch(r"[\w.-]{1,200}", client, re.A) or client == NEW_CLIENT:
            raise Refused(NOT_IN)
        accounts = self._accounts()
        form = {
            "grant_type": "authorization_code",
            "client_id": client,
            "code": told["code"],
            "code_verifier": attempt.verifier,
            "redirect_uri": attempt.redirect,
            "resource": site.api,
        }
        status, given = accounts.post(site.token, form)
        if status != HTTPStatus.OK:
            raise Refused(NOT_IN)
        with accounts.client() as asks:
            keys = asks.get(site.keys).json()
        now = time.time()
        claims = identity(given["id_token"], keys, client, attempt.nonce, now)
        if before and claims["sub"] != before.subject:
            raise Refused(ANOTHER)
        account = before or self._new(client, claims, now)
        return self._keep(accounts, account, claims, given, attempt)

    @staticmethod
    def _new(client: str, claims: dict, now: float) -> Account:
        name = hashlib.sha256(json.dumps([client, claims["sub"]]).encode()).hexdigest()[:32]
        return Account(name, client, claims["sub"], made=now)

    def _keep(self, accounts, account, claims, given, attempt) -> dict:
        email = claims.get("email")
        good = isinstance(email, str) and len(email) <= 320 and email.isprintable()

        account = replace(account, email=email if good else "", agreed=attempt.agreed)
        account = replace(account, allowed=False, refresh="")
        account = chatgpt_account.with_tokens(account, given, time.time())
        with self._turn:
            if account is None or self._now is not attempt:
                raise Refused(NOT_IN)
            accounts.save(account)
        if not account.allowed:
            return {"good": False, "words": NOT_ALLOWED, "account": account.id}

        for one in self._uses(account):
            cloud.write(accounts.folder, one, chatgpt_account.ref(account))
        self._changed()
        first = attempt.account is None
        words = "You are signed in with ChatGPT."
        return {"good": True, "words": words, "account": account.id, "first": first}



    def _do_out(self, given: dict) -> dict:
        told = self._accounts().sign_out(given["account"])
        self._changed()
        words = "You are signed out, and the sign-in is deleted from this PC."
        if not told:
            words += " OpenAI could not be told. Take the permission away on ChatGPT's page too."
        return {"good": told, "words": words}

    def _do_forget(self, given: dict) -> dict:
        accounts = self._accounts()
        account = accounts.read(given["account"])
        if account is not None:
            if account.signed_in:
                raise Refused("Sign out first.")
            if self._uses(account):
                raise Refused("A model still uses this account. Delete the model first.")
            accounts.forget(account.id)
        return {"good": True, "words": "The account is deleted from this PC."}
