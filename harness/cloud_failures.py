"""What an answer other than a reply means, the same for every provider and form of request:

    ModelUnavailable   wait and ask again, at least as long as the provider says
    NeedsOwner         hold the run: only the owner can change it
    ModelFatal         this one request was refused
    ModelDeclined      the provider ended the reply by its own rules (cloud_client)

No word of an error page goes on from here: it can repeat what was sent."""

import math
import re
import time
from collections.abc import Mapping
from datetime import UTC
from email.utils import parsedate_to_datetime

import httpx

from .model import ModelDeclined, ModelFatal, ModelUnavailable, NeedsOwner

KEY, ACCESS, CREDIT, PLAN, SIGN_IN = "key", "access", "credit", "plan", "signin"
ACCOUNT, GONE, DECLINED, BROKEN = "account", "gone", "declined", "broken"
CLAUDE_CODE = "claude code"
WORDS = {
    KEY: "The key of this model was refused or is not there. Type it again where the model stands.",
    ACCESS: "The provider does not allow this model with your key. Look on its page at the rights"
    " of the key, its project and your country, or type another key where the model stands.",
    CREDIT: "The provider says that there is no credit left, or that a limit set there is reached.",
    PLAN: "Your plan at the provider allows no more use now.",
    SIGN_IN: "The sign-in with ChatGPT has ended, or this program may not use your plan. Sign in"
    " again where the model stands.",
    ACCOUNT: "The provider holds your account back until something is settled there. Look at your"
    " account on its page.",
    CLAUDE_CODE: "Claude Code on this PC is not signed in, or your plan does not include it. Open it"
    " where the model stands and sign in, then try again.",
    GONE: "The provider does not know this model or address any more.",
    DECLINED: "The provider declined to answer, twice in a row.",
    BROKEN: "Three replies in a row broke off after they had begun. Each of them can cost money.",
}


_NAMES = {
    **dict.fromkeys(
        (
            *("insufficient_quota", "billing_hard_limit_reached", "billing_not_active"),
            *("billing_error", "insufficient_credits", "exceeded_current_quota_error"),
            *("credit_balance_exhausted", "organization_usage_limit_exceeded"),
            *("organization_spend_limit_exceeded", "project_spend_limit_exceeded"),
            *("api_key_spend_limit_exceeded", "payment_required"),

            *("2300", "2302", "2303", "2304", "2307", "2308", "2309", "2310", "2311", "2312"),
            *("2313", "2314"),
        ),
        CREDIT,
    ),
    **dict.fromkeys(
        (
            *("invalid_api_key", "incorrect_api_key", "api_key_invalid", "api_key_expired"),
            *("authentication_error", "invalid_authentication", "unauthenticated"),
        ),
        KEY,
    ),
    **dict.fromkeys(("2305", "2306"), ACCOUNT),
}
_DECLINES = {"content_policy_violation", "content_policy", "content_filter", "refusal"}
_DECLINES |= {"moderation", "content_moderation", "guardrail_blocked"}

_WRONG_KEY = re.compile(r"\W*(incorrect|invalid) api key|\W*api key (not valid|expired)", re.I)
_OWNERS = {
    httpx.codes.UNAUTHORIZED: KEY,
    httpx.codes.FORBIDDEN: ACCESS,
    httpx.codes.PAYMENT_REQUIRED: CREDIT,
    httpx.codes.NOT_FOUND: GONE,
    httpx.codes.GONE: GONE,
}
_PASSING = {
    *(httpx.codes.REQUEST_TIMEOUT, httpx.codes.CONFLICT, httpx.codes.TOO_EARLY),
    httpx.codes.TOO_MANY_REQUESTS,
}
_LONGEST_WAIT = 7 * 86_400
_SERVER_ERRORS = 500
_BAD_REQUEST = 400
_NO_STATUS = 600


def owner(why: str) -> NeedsOwner:
    return NeedsOwner(why, WORDS[why])


def wait_named(headers: Mapping, now: float) -> int:
    """The seconds of a retry-after, which is a number or a date. 0 without one."""
    said = headers.get("retry-after", "").strip()
    try:
        if re.fullmatch(r"[0-9]+(\.[0-9]+)?", said, re.A):
            seconds = float(said)
        else:
            until = parsedate_to_datetime(said)
            seconds = until.replace(tzinfo=until.tzinfo or UTC).timestamp() - now
    except (ValueError, TypeError, OverflowError):
        return 0
    return math.ceil(min(max(seconds, 0), _LONGEST_WAIT))


def _error(told: object) -> dict:
    """The part of an error page that describes the error, wherever this provider puts it."""
    told = told[0] if isinstance(told, list) and told else told
    if not isinstance(told, dict):
        return {}
    error = told.get("error")
    if isinstance(error, dict):
        return error
    words = [told[name] for name in ("error", "detail", "message") if name in told]
    return told | {"message": next((one for one in words if isinstance(one, str)), "")}


def _names(told: object) -> set[str]:
    error = _error(told)
    places = [error, error.get("metadata"), *_listed(error.get("details"))]
    fields = ("code", "type", "status", "reason", "error_type", "error_code")
    said = [one.get(name) for one in places if isinstance(one, dict) for name in fields]
    return {str(one).lower() for one in said if isinstance(one, (str, int))}


def _listed(value: object) -> list:
    return value if isinstance(value, list) else [value]


def by_name(status: int, headers: Mapping, told: object) -> Exception | None:
    """What the provider's own name for the error says, None where that settles nothing."""
    names, error = _names(told), _error(told)
    if status == httpx.codes.PAYMENT_REQUIRED and wait_named(headers, time.time()):
        return _wait(status, headers)
    if why := next((_NAMES[name] for name in sorted(names) if name in _NAMES), None):
        return owner(why)
    if isinstance(error.get("message"), str) and _WRONG_KEY.match(error["message"]):
        return owner(KEY)
    more = error.get("metadata") if isinstance(error.get("metadata"), dict) else {}
    if names & _DECLINES or "flagged_input" in more:
        return ModelDeclined()
    if status == httpx.codes.FORBIDDEN and "limit_source" in more:
        return owner(CREDIT)
    return None


def status_in(chunk: dict) -> int:
    """That of an error in the middle of a stream. Without one it is taken as one that passes."""
    code = _error(chunk).get("code")
    known = type(code) is int and _BAD_REQUEST <= code < _NO_STATUS
    return code if known else _SERVER_ERRORS


def _wait(status: int, headers: Mapping) -> ModelUnavailable:
    failure = ModelUnavailable(f"The provider answered with error {status}")
    failure.wait_seconds = wait_named(headers, time.time())
    return failure


def of(status: int, headers: Mapping, told: object) -> Exception:
    if (named := by_name(status, headers, told)) is not None:
        return named
    if status in _OWNERS:
        return owner(_OWNERS[status])
    if status in _PASSING or status >= _SERVER_ERRORS:
        return _wait(status, headers)
    if status < _BAD_REQUEST:
        return owner(GONE)
    return ModelFatal(f"The provider refused the request with error {status}")
