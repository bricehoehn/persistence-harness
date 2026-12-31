"""The three forms of a request to a provider, as the client (cloud_client.py) uses them: `of` gives
the one of a connection. Each has `path` and `headers`, makes the body of a request and the reading
of its reply, and says what an answer other than a reply means (cloud_failures.py).

A reading gives plain chunks (`chunks`), the counts of what was used as far as they came (`usage`,
None where they are not to be relied on), and after the reply the block that goes back with it
(`kept`), which stands behind the reply's own blocks in the record, of the kind model.KEPT."""

import hashlib

from . import cloud_chat, cloud_failures, cloud_messages, cloud_responses
from .cloud import PLAN, Connection
from .config import Settings
from .local_client import DONE, _events
from .model import KEPT, ModelDeclined, ModelFatal, ModelReply, ModelUnavailable

DECLINED = "content_filter"


def _raised(failure) -> Exception:
    """A form's Failure as every other part of the program knows it. A plan that is used up until a
    time that the provider names is waited for, without the owner."""
    waits = failure.kind == cloud_messages.OWNER and failure.why == cloud_failures.PLAN
    if waits and failure.wait_seconds:
        return _wait(failure)
    if failure.kind == cloud_messages.OWNER:
        return cloud_failures.owner(failure.why)
    if failure.kind == cloud_messages.DECLINED:
        return ModelDeclined()
    if failure.kind == cloud_messages.REFUSED:
        return ModelFatal("The provider refused the request")
    return _wait(failure)


def _wait(failure) -> ModelUnavailable:
    unavailable = ModelUnavailable("The provider did not finish its answer")
    unavailable.wait_seconds = failure.wait_seconds
    return unavailable


class _Form:
    headers: dict = {}
    sends_thinking = False

    def __init__(self, connection: Connection, settings: Settings):
        self.asks, self.found = connection.asks, connection.found
        self.line_role = settings.line_role

        run = f"{connection.digest}/{settings.data_dir.parent.name}"
        self.place = hashlib.sha256(run.encode()).hexdigest()[:32]

    def failure(self, status, headers, told) -> Exception:
        """What the provider's name for the error says comes first, whatever status it came with."""
        return cloud_failures.by_name(status, headers, told) or self._failure(status, headers, told)

    def _failure(self, status, headers, told) -> Exception:
        return cloud_failures.of(status, headers, told)


class _Reading:
    def __init__(self, reply):
        self.reply = reply





class Chat(_Form):
    path = "/chat/completions"

    def __init__(self, connection, settings):
        super().__init__(connection, settings)
        self.how = cloud_chat.ways(self.asks["provider"], self.found)
        self.sends_thinking = self.how.back == cloud_chat.CONTENT

    def request(self, **given) -> dict:
        return cloud_chat.request(
            self.how,
            effort=self.found.get("effort"),
            place=self.place,
            line_role=self.line_role,
            **given,
        )

    def reading(self):
        known = self.asks["provider"] in cloud_chat.WAYS
        return _ChatReading(cloud_chat.Reply(self.how, known=known))


class _ChatReading(_Reading):
    def chunks(self, response, heard):
        def adapt(chunk):
            if chunk.get("error"):
                status = cloud_failures.status_in(chunk)
                raise cloud_failures.by_name(status, {}, chunk) or cloud_failures.of(
                    status, {}, chunk
                )
            return self.reply.adapt(chunk)

        yield from _events(response, heard, adapt)

    @property
    def usage(self):
        return cloud_chat.used(self.reply.use, self.reply.how)

    def kept(self, reply: ModelReply):
        return self.reply.kept(reply.content, stopped=bool(reply.stopped))





class Responses(_Form):
    path = cloud_responses.PATH

    def request(self, *, sampler, defused=None, **given) -> dict:
        form = cloud_responses.Form(
            plan=self.asks["provider"] == PLAN,
            effort=self.found.get("effort"),
            pictures=self.asks["vision"],
            sampler=sampler,
            cache_key=self.place,
            line_role=self.line_role,
        )
        return form.request(**given)

    def _failure(self, status, headers, told):
        return _raised(cloud_responses.refused(status, headers, told))

    def reading(self):
        return _ResponsesReading(cloud_responses.Reply())


class _ResponsesReading(_Reading):
    def chunks(self, response, heard):
        try:
            yield from self.reply.chunks(response.iter_bytes(), heard)
        except cloud_responses.Failure as failure:
            raise _raised(failure) from None

    @property
    def usage(self):
        return self.reply.usage

    def kept(self, reply: ModelReply):
        return self.reply.kept(reply.content)





class Messages(_Form):
    path = cloud_messages.PATH
    headers = cloud_messages.HEADERS

    def request(self, *, messages, sampler=None, defused=None, **given) -> dict:
        """No sampling value: this version of the API takes none."""
        return cloud_messages.request(
            messages=[self._with_kept(message) for message in messages],
            events=self.line_role == "events",
            thinking=self.found.get("adaptive", True),
            effort=self.found.get("effort"),
            **given,
        )

    @staticmethod
    def _with_kept(message: dict) -> dict:
        kept = next((block for block in message["content"] if block["type"] == KEPT), None)
        if kept is None:
            return message
        content = [block for block in message["content"] if block is not kept]
        return message | {"content": content, "kept": kept}

    def _failure(self, status, headers, told):
        return _raised(cloud_messages.failure(status, headers, told))

    def reading(self):
        return _MessagesReading(cloud_messages.Reading())


class _MessagesReading(_Reading):
    def chunks(self, response, heard):
        """Line by line, so that a stop leaves nothing in `kept` that the harness did not read."""
        try:
            for piece in response.iter_bytes():
                heard()
                for line in piece.splitlines(keepends=True):
                    for event in self.reply.feed(line):
                        yield event
                        if event.get(DONE):
                            return
            self.reply.end()
        except cloud_messages.Failure as failure:
            raise _raised(failure) from None

    @property
    def usage(self):
        return self.reply.usage if self.reply.usage["input_tokens"] else None

    def kept(self, reply: ModelReply):
        kept = self.reply.kept(reply.content)
        return {"type": KEPT, **kept} if kept and kept["items"] else None


_FORMS = {"chat": Chat, "messages": Messages, "responses": Responses}


def of(connection: Connection, settings: Settings) -> _Form:
    return _FORMS[connection.asks["form"]](connection, settings)
