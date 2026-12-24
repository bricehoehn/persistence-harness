"""The client of a cloud model: the guarded stream of the endpoint client, over https, with a key,
and with every request in the record of money before it is sent. What a request looks like and what
its stream says is its form's (cloud_forms.py). Nothing that the other side wrote goes into a log or
a notice from here: it can repeat the key, the context or both."""

import json
import socket
import sqlite3
import ssl
from contextlib import suppress

import httpx

from . import cloud, cloud_failures, cloud_forms, cloud_money, cloud_pictures
from .config import Settings
from .control import host_log
from .endpoint import EndpointModel
from .local_client import LocalModel, _Silence
from .model import ModelDeclined, ModelFatal, ModelReply, ModelUnavailable, NeedsOwner
from .stops import StopRequested


LEAST_REPLY = 5_000
ERROR_BYTES = 64 * 1024
ERROR_SECONDS = 10.0


def _seen_from_the_start(tls: ssl.SSLContext, opened) -> ssl.SSLContext:
    """`opened` gets the encrypted socket before it says its first word. The plain one it is made of
    is given up at that moment, so whoever kept that one has nothing left to cut."""

    class Socket(ssl.SSLSocket):
        def do_handshake(self, *given):
            opened(self)
            super().do_handshake(*given)

    tls.sslsocket_class = Socket
    return tls


class CloudModel(EndpointModel):
    chat_path = "/chat/completions"
    models_path = "/models"
    reports_size = True
    broken_stream = "The provider's answer broke off"

    def __init__(
        self,
        settings: Settings,
        connection: cloud.Connection,
        money: cloud_money.Money,
        *,
        key,
        held=lambda: False,
        transport=None,
        tls: ssl.SSLContext | None = None,
    ):
        """`key`: asked for each request, so a new one is taken up at once. None: there is none."""
        self.connection, self.money, self._key = connection, money, key
        self.form = cloud_forms.of(connection, settings)
        self.chat_path = self.form.path
        self._tls = tls
        self._busy, self._cut = False, None
        self._sent = self._refused_whole = self._begun = False
        self._always_sent = transport is not None
        self._tool_choice = self._reading = None
        found = {name: value for name, value in connection.found.items() if name == "thinking"}
        super().__init__(settings, held=held, transport=transport, found=found, api_key=key)
        self.reports_size, self.keeps_thinking = True, self.form.sends_thinking

    def _address(self, _settings):
        return self.connection.asks["url"]

    def _client(self, transport):
        tls = _seen_from_the_start(
            self._tls or httpx.create_ssl_context(trust_env=False), self._see
        )
        return super()._client(transport, verify=tls)

    @property
    def max_output_tokens(self) -> int:
        """The owner's own number, as it is now, and never more than the model can write."""
        try:
            longest = self.money.longest_reply(self.connection)
        except (sqlite3.Error, OSError):
            longest = self.connection.asks["longest_reply"]
        return min(longest, self.connection.found.get("most_output") or longest)



    def _see(self, sock) -> None:
        self._socket = sock
        self._if_cut()

    def _if_cut(self) -> None:
        if self._cut is not None or self._held():
            self.cancel(self._cut)
            raise ModelUnavailable("The request was stopped")

    def _connected(self, event, info):
        if event == "http11.send_request_headers.started":
            self._if_cut()
            self._sent = True
        super()._connected(event, info)
        if event == "connection.connect_tcp.complete":
            self._if_cut()

    def cancel(self, reason=None):
        """Also before there is a connection: then the request ends as soon as there is one."""
        if not self._busy:
            return
        self._cut = reason or self._cut or ""
        self._cancel_reason = reason or self._cancel_reason
        if (sock := self._socket) is not None:

            with suppress(OSError):
                socket.socket.shutdown(sock, socket.SHUT_RDWR)
            with suppress(OSError):
                sock.close()

    def _begins(self) -> None:
        self._cut, self._busy = None, True
        self._sent, self._reading = self._always_sent, None
        self._refused_whole = self._begun = False

    def _ends(self) -> None:
        self._busy = False
        self._socket = self._cancel_reason = self._cut = self._tool_choice = None



    def _headers(self):
        key = self._key()
        if key is None:
            raise cloud_failures.owner(cloud_failures.KEY)
        return self.form.headers | ({"Authorization": f"Bearer {key}"} if key else {})

    def _sampler(self):
        takes = self.connection.found.get("takes", [])
        return {name: getattr(self.s, name) for name in takes}

    def request_body(self, *, model, system, messages, tools, max_tokens, defused=None, **_):
        if not self.s.supports_images and any(
            b["type"] == "image" for m in messages for b in m["content"]
        ):
            raise ModelFatal("This model is not sent pictures")
        return self.form.request(
            model=model,
            system=system,
            messages=messages,
            tools=tools,
            max_tokens=max_tokens,
            tool_choice=self._tool_choice,
            sampler=self._sampler(),
            defused=defused,
        )

    def _most(self, given: dict) -> int:
        """No text has more tokens than bytes."""
        shown = [given["system"], given["messages"], given["tools"]]
        pictures = sum(b["type"] == "image" for m in given["messages"] for b in m["content"])
        size = len(json.dumps(shown, ensure_ascii=False).encode("utf-8", "replace"))
        return size + pictures * self.s.screenshot_tokens

    def create(
        self, *, max_tokens, input_tokens=None, tool_choice=None, context=None, **given
    ) -> ModelReply:
        """`input_tokens`: the most this request can have, where it is known better than here.
        `context`: its number in the run, whose pictures are then kept as they were sent."""
        self._begins()
        self._tool_choice = tool_choice
        try:
            self._headers()
            if context is not None:
                given["messages"] = cloud_pictures.kept(self.s, context, given["messages"])
            most = self._most(given) if input_tokens is None else input_tokens
            run = self.s.data_dir.parent.name
            wanted = min(max_tokens, self.max_output_tokens)
            least = min(wanted, LEAST_REPLY)
            try:
                entry = self.money.enter(
                    self.connection, run, most, wanted, least, key=self._key()
                )
            except (sqlite3.Error, OSError) as error:
                raise ModelUnavailable(
                    f"The record of money could not be written ({type(error).__name__})"
                ) from None
            return self._asked_for(entry, given)
        finally:
            self._ends()

    def _asked_for(self, entry: cloud_money.Entry, given: dict) -> ModelReply:
        try:
            reply = LocalModel.create(self, max_tokens=entry.longest_reply, **given)
        except BaseException as error:
            if not self._sent or self._refused_whole or isinstance(error, StopRequested):
                self._write(lambda: self.money.not_billed(entry))
            elif self._reading is not None:
                self._book_cut(entry, declined=isinstance(error, ModelDeclined))
            if isinstance(error, ModelUnavailable):
                error.began = self._begun
            elif isinstance(error, (ValueError, OSError)) and self._cut is not None:
                raise ModelUnavailable("The request was stopped") from None
            raise
        self._book(entry, reply)
        if reply.stop_reason == cloud_forms.DECLINED:
            raise ModelDeclined
        return reply

    def _book(self, entry: cloud_money.Entry, reply: ModelReply) -> None:
        """What the reply used, by the provider's own counts. Where they are missing or do not fit
        together the request stays at its highest cost, and the harness guesses the size."""
        used = self._counts
        speeds = {name: value for name, value in reply.usage.items() if name.endswith("_second")}
        if reply.stopped or used is None or not (used["output_tokens"] or not reply.content):
            asked = used or {"input_tokens": 0, "cached_tokens": 0}
            spent = self._write(lambda: self.money.cut_off(entry, asked))
            reply.usage = asked | speeds | {"output_tokens": 0, "cost_usd": spent or 0}
            return
        spent = self._write(lambda: self.money.settle(entry, used))
        reply.usage = used | speeds | {"cost_usd": spent or 0}

    @property
    def _counts(self) -> dict | None:
        """What the provider told so far, None where it cannot be right."""
        used = self._reading.usage
        if used is None:
            return None
        again = used["cached_tokens"] + (used.get("written_tokens") or 0)
        return used if again <= used["input_tokens"] else None

    def _book_cut(self, entry: cloud_money.Entry, *, declined: bool) -> None:
        """A reply without its end. A declined one has all its counts."""
        if (used := self._counts) is None:
            return
        whole = declined and used["output_tokens"]
        book = self.money.settle if whole else self.money.cut_off
        self._write(lambda: book(entry, used))

    @staticmethod
    def _broke_off(error: Exception) -> str:
        """Without the library's words: they can hold what the other side sent."""
        return f"The connection to the provider broke off ({type(error).__name__})"

    def _write(self, change):
        """A reply that came is never lost over it: the request then stands at its highest cost."""
        try:
            return change()
        except (sqlite3.Error, OSError) as error:
            words = f"the record of money could not be written: {type(error).__name__}"
            host_log(self.s.host_log_path, words, self.s.log_max_bytes)
            return None

    def may_go_on(self, facts: dict) -> bool:
        """Whether a run that waits for the limit or a price asks again."""
        try:
            return self.money.may_go_on(self.connection, facts)
        except (sqlite3.Error, OSError):
            return False



    def _refused(self, response):
        """An answer other than a reply. A 400 can also mean a wrong key (xAI): its list of models,
        which costs nothing and has no request in it to be wrong, tells."""
        self._refused_whole = True
        told, raw = None, b""
        silence = _Silence(ERROR_SECONDS)
        silence.watch(response)
        try:
            for piece in response.iter_bytes():
                raw += piece
                if len(raw) > ERROR_BYTES:
                    break
            told = json.loads(raw)
        except (httpx.HTTPError, httpx.StreamError, ValueError, RecursionError):
            pass
        finally:
            silence.end()
        failure = self.form.failure(response.status_code, response.headers, told)
        if (
            isinstance(failure, ModelFatal)
            and response.status_code == httpx.codes.BAD_REQUEST
            and self._key_is_refused()
        ):
            failure = cloud_failures.owner(cloud_failures.KEY)
        raise failure

    def _key_is_refused(self) -> bool:
        try:
            url = self.url + self.models_path
            ask = self.http.stream("GET", url, headers=self._headers(), timeout=ERROR_SECONDS)
            with ask as answer:
                return answer.status_code in (httpx.codes.BAD_REQUEST, httpx.codes.UNAUTHORIZED)
        except httpx.HTTPError:
            return False

    def _chunks(self, response, heard):
        """The plain chunks, from whatever form the provider writes. A stop of our own is looked at
        first: the cut stream then fails too."""
        self._reading = self.form.reading()
        try:
            yield from self._reading.chunks(response, heard)
        except (NeedsOwner, ModelFatal, ModelDeclined):
            if self._cut is not None:
                raise ModelUnavailable("The request was stopped") from None
            raise

    def _reply_events(self, response, heard):
        for event in super()._reply_events(response, heard):
            self._begun = True
            yield event

    def _stream(self, body, watch, silence=None):
        reply = LocalModel._stream(self, body, watch, silence)
        calls = any(b["type"] == "tool_use" for b in reply.content)
        if not reply.stopped and calls != (reply.stop_reason == "tool_use"):
            if reply.stop_reason in ("end_turn", "tool_use", "unknown"):
                raise ModelUnavailable("The provider did not finish a structured tool call")
        empty_cut = bool(reply.stopped) and not reply.content
        block = None if empty_cut else self._reading.kept(reply)
        if block:
            reply.content.append(block)
        return reply

    def _model_records(self):
        self._begins()
        try:
            return super()._model_records()
        finally:
            self._ends()

    def check(self, **_):
        """Nothing is asked: the connection was tested when it was set up, and this comes again
        after every failure."""
        self._headers()
        return self.stamp()

    def stamp(self):
        stamp = super().stamp()
        stamp["engine"] = f"Cloud model ({self.connection.asks['provider']})"
        stamp["settings"]["cloud_connection"] = self.connection.digest
        return stamp
