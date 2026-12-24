"""Claude through the user's own Claude Code: the client of a cloud model (cloud_client.py) with
another way to send (claude_code_program.py). The request, the reading of the reply, the record of
what was used, the holds and the page are those of every cloud model. The provider is PROVIDER, the
form of its requests Claude's own.

The user is signed in inside Claude Code. The harness has no key, and what the plan allows counts
for everything he does with Claude. Nothing is paid by the reply, so tokens are counted.

Where the harness has less in its hands than with a key:

- The program adds a few lines of its own to what the model reads. They cannot be left out. Each
  version is measured before a run uses it, and the lines stand in the record of every reply.
- It sends the marks for the cache, the kind of thinking and other fields by its own choice.
- A reply that would make it go on by itself is ended as soon as its end is known. The program is
  ended within the same moment, but nobody can promise that no request of its own had begun."""

import math
import time

from . import (
    chatgpt_client,
    claude_code_check,
    claude_code_program,
    cloud,
    cloud_failures,
    cloud_forms,
)
from .claude_code_program import ClaudeCode, NotFound
from .cloud_client import CloudModel
from .model import ModelFatal, ModelUnavailable, NeedsOwner

PROVIDER = cloud.CLAUDE_CODE
_LONGEST_WAIT = 7 * 86_400
_OWNERS = {
    "authentication_failed": cloud_failures.CLAUDE_CODE,
    "oauth_org_not_allowed": cloud_failures.CLAUDE_CODE,
    "account_on_hold": cloud_failures.ACCOUNT,
    "billing_error": cloud_failures.CREDIT,
    "model_not_found": cloud_failures.GONE,
}
_BY_STATUS = {402: cloud_failures.CREDIT, 404: cloud_failures.GONE}
_REFUSED = (400, 413, 422)
_TOO_LONG = ("prompt_too_long", "blocking_limit", "image_error")


def failure(told: dict, now: float) -> Exception:
    """What the program's own name for an error means. No word of its text goes on from here."""
    error, status, limit = told.get("error"), told.get("status"), told.get("limit") or {}
    if why := _OWNERS.get(error) or _BY_STATUS.get(status):
        return cloud_failures.owner(why)
    if limit.get("status") == "rejected":
        if limit.get("errorCode") == "credits_required":
            return cloud_failures.owner(cloud_failures.PLAN)
        until = limit.get("resetsAt")
        if type(until) in (int, float) and until > now:
            waits = ModelUnavailable("The provider's plan allows no more use now")
            waits.wait_seconds = math.ceil(min(until - now, _LONGEST_WAIT))
            return waits
    if status in _REFUSED or told.get("reason") in _TOO_LONG:
        return ModelFatal("The provider refused the request")
    return ModelUnavailable("The provider did not answer")


class _Form(cloud_forms.Messages):
    headers = {}

    def failure(self, _status, _headers, told) -> Exception:
        return failure(told if isinstance(told, dict) else {}, time.time())


class ClaudeCodeModel(CloudModel):
    def __init__(self, settings, connection, money, *, key, held=lambda: False, extra=None, **_):
        """`extra`: more of the program's environment, for the checks."""
        named = connection.found.get("program", "")
        self.program = ClaudeCode(settings.data_dir, named, extra, sent=self._went_out)
        super().__init__(settings, connection, money, key=key, held=held, transport=self.program)
        self._always_sent = False
        self.form = _Form(connection, settings)
        self._known: claude_code_check.Found | None = None

    def _went_out(self) -> None:
        self._if_cut()
        self._sent = True

    def cancel(self, reason=None):
        """The program is ended, with the reply that it is writing."""
        busy = self._busy
        super().cancel(reason)
        if busy:
            self.program.cut()

    def create(self, **given):
        self._look()
        try:
            return super().create(**given)
        except NotFound as why:
            raise self._owners(why) from None

    def _model_records(self):
        try:
            return super()._model_records()
        except NotFound as why:
            raise self._owners(why) from None

    @staticmethod
    def _owners(why: Exception) -> NeedsOwner:
        return NeedsOwner(cloud_failures.CLAUDE_CODE, str(why))

    def _look(self) -> None:
        """What this version of the program does with a request. It can bring itself up to date
        at any time, so this is looked at before each reply."""
        try:
            path = claude_code_program.find_for_a_run(self.program.named)
            if self._known is None or self._known.which != claude_code_check.which(path):
                self._known = claude_code_check.look(path)
        except NotFound as why:
            raise self._owners(why) from None

    def check(self, **_):
        self._look()
        return super().check()

    def stamp(self):
        stamp = super().stamp()
        if self._known is not None:
            stamp["program"] = {"version": self._known.version, "adds": self._known.adds}
        return stamp


def kind(connection: cloud.Connection) -> type[CloudModel]:
    """The client that a connection needs."""
    if connection.asks["provider"] == PROVIDER:
        return ClaudeCodeModel
    return chatgpt_client.kind(connection)
