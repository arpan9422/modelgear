"""Sends a request to the first model that answers, and streams the reply back unchanged.

Only replies from OpenAI-format providers are changed, into the format the agent speaks.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING
from urllib.parse import quote

import anyio
import httpx
from starlette.responses import Response

from modelgear import translate
from modelgear.config import Target
from modelgear.health import UNREACHABLE, Health
from modelgear.security import error_response
from modelgear.usage import Usage, UsageTap

if TYPE_CHECKING:
    from modelgear.live import Flight

log = logging.getLogger("modelgear")

HOP_BY_HOP = {
    "connection",
    "keep-alive",
    "proxy-authenticate",
    "proxy-authorization",
    "proxy-connection",
    "te",
    "trailer",
    "transfer-encoding",
    "upgrade",
}
# Ours to set, or private to the client's machine. Everything else is forwarded, because agents
# gain new headers with each release and dropping one breaks the feature it belongs to.
REQUEST_DROP = HOP_BY_HOP | {
    "host",
    "content-length",
    "accept-encoding",
    "authorization",
    "x-api-key",
    "cookie",
    "expect",
}
RESPONSE_DROP = HOP_BY_HOP | {"set-cookie"}


@dataclass
class Record:
    """What we keep about a request: never its content."""

    path: str
    status: int
    seconds: float
    model: str | None
    usage: Usage
    complete: bool
    refused: int | None = None  # the first failure that made us try another model
    group: str | None = None  # where the answer came from
    target: Target | None = None
    signatures: list[str] = field(default_factory=list)
    failures: list[Failure] = field(default_factory=list)
    note: str = ""  # anything done to the request on the way, such as describing images


@dataclass
class Attempt:
    """One model that may answer, and the request written for it."""

    group: str
    target: Target
    request: httpx.Request | None  # None until `prepare` has run
    stream: Callable[[], translate.Stream] | None = None  # set for OpenAI-format providers
    reply: Callable[[bytes], bytes] | None = None
    # Work to do before sending, only if this model's turn comes, such as describing images.
    # Gives the attempt to send instead.
    prepare: Callable[[], Awaitable[Attempt]] | None = None
    note: str = ""


@dataclass
class Failure:
    attempt: Attempt
    status: int  # 0 when the provider could not be reached
    message: str = ""


def clean_headers(headers: list[tuple[bytes, bytes]], drop: set[str]) -> list[tuple[bytes, bytes]]:
    named = {
        token.strip().lower()
        for name, value in headers
        if name.lower() == b"connection"
        for token in value.decode("latin-1").split(",")
    }
    return [
        (name, value)
        for name, value in headers
        if (lower := name.decode("latin-1").lower()) not in drop
        and lower not in named
        and not lower.startswith("x-modelgear-")
    ]


# The request itself is wrong, so another heavy model would most likely say the same. Agents also
# read these errors, for example to shorten a chat that has grown too long. A 413 moves on: a
# request too large for one model's allowance or context may fit another.
OUR_FAULT = {400, 422}


class Relay(Response):
    def __init__(
        self,
        client: httpx.AsyncClient,
        attempts: list[Attempt],
        done: Callable[[Record], None],
        health: Health | None = None,
        describe: Callable[[Attempt, list[Failure]], dict[str, str]] | None = None,
        flight: Flight | None = None,
        keep_text: bool = False,
    ) -> None:
        """`describe` adds headers about the routing, for agents that show it. `flight` follows
        the request for the live view, which then also writes its log line."""
        self.client = client
        self.flight = flight
        self.keep_text = keep_text
        self.attempts = attempts
        self.done = done
        self.health = health or Health()
        self.describe = describe
        self.background = None

    async def __call__(self, scope, receive, send) -> None:
        # Watch for the client leaving at every stage, even before the provider has answered.
        # Otherwise a cancelled turn keeps generating, and the user keeps paying.
        async with anyio.create_task_group() as group:

            async def watch() -> None:
                while (await receive())["type"] != "http.disconnect":
                    pass
                group.cancel_scope.cancel()

            group.start_soon(watch)
            await self.relay(scope, receive, send)
            group.cancel_scope.cancel()

    async def first_answer(self) -> tuple[Attempt, httpx.Response | None, list[Failure]]:
        """Try each model until one accepts. The last one's error is the one the agent sees."""
        failures: list[Failure] = []
        unreachable = set()
        attempt, upstream = self.attempts[0], None
        for i, attempt in enumerate(self.attempts):
            rest = self.attempts[i + 1 :]
            if attempt.target.provider in unreachable:
                continue
            if self.flight:
                self.flight.trying(attempt.group, attempt.target)
            if attempt.prepare:
                attempt = await attempt.prepare()
            assert attempt.request is not None  # noqa: S101 - written by prepare above
            self.health.quotas.sent(attempt.target)
            try:
                upstream = await self.client.send(attempt.request, stream=True)
            except httpx.HTTPError as error:
                timeout = isinstance(error, httpx.TimeoutException)
                what = "did not answer in time" if timeout else "could not be reached"
                host = attempt.request.url.host
                message = f"The provider at {host} {what} ({type(error).__name__})"
                failures.append(Failure(attempt, 504 if timeout else UNREACHABLE, message))
                self.health.failed(attempt.target, UNREACHABLE)
                if self.flight:
                    self.flight.failed(attempt.target, UNREACHABLE)
                unreachable.add(attempt.target.provider)
                upstream = None
                continue
            status = upstream.status_code
            self.health.quotas.heard(attempt.target, upstream.headers)
            if status < 400:
                break
            self.health.failed(attempt.target, status, upstream.headers.get("retry-after"))
            if self.flight:
                self.flight.failed(attempt.target, status)
            rest = [a for a in rest if a.target.provider not in unreachable]
            if not rest or (attempt.group == "heavy" and status in OUR_FAULT):
                break
            failures.append(Failure(attempt, status))
            if status == 429:
                try:  # some say which allowance ran out
                    self.health.quotas.refused(attempt.target, await upstream.aread())
                except httpx.HTTPError:
                    pass
            await upstream.aclose()
        return attempt, upstream, failures

    async def relay(self, scope, receive, send) -> None:
        started = time.monotonic()
        attempt, upstream, failures = await self.first_answer()
        refused = failures[0].status or 502 if failures else None

        def record(status: int, model: str | None, usage: Usage, complete: bool, signed=()):
            seconds = time.monotonic() - started
            group, target = attempt.group, attempt.target
            return Record(
                scope["path"],
                status,
                seconds,
                model,
                usage,
                complete,
                refused,
                group,
                target,
                list(signed),
                failures,
                attempt.note,
            )

        if upstream is None:
            attempt, status = failures[-1].attempt, failures[-1].status or 502
            self.finish(record(status, None, Usage(), False))
            await error_response(status, "api_error", failures[-1].message)(scope, receive, send)
            return

        ok = upstream.status_code < 400
        streaming = upstream.headers.get("content-type", "").startswith("text/event-stream")
        translated = attempt.stream is not None
        live = attempt.stream() if translated and streaming and ok else None
        # The tap reads plain text only. We ask for uncompressed replies; some hosts ignore that.
        readable = translated or upstream.headers.get("content-encoding", "identity") == "identity"
        tap = UsageTap(streaming and ok if translated else streaming, keep_text=self.keep_text)
        if self.flight:
            self.flight.tap = tap
        status = upstream.status_code
        tail = b"\n\n"
        try:
            whole = None
            if translated:
                headers = [(b"content-type", b"text/event-stream" if live else b"application/json")]
                if wait := upstream.headers.get("retry-after"):
                    headers.append((b"retry-after", wait.encode()))
                if live is None:
                    status, whole = await self.translated(attempt, upstream)
            else:
                headers = clean_headers(upstream.headers.raw, RESPONSE_DROP)
            if self.describe:
                about = self.describe(attempt, failures).items()
                headers += [(name.encode(), quote(value).encode()) for name, value in about]
            await send(
                {
                    "type": "http.response.start",
                    "status": status,
                    "headers": [(name.lower(), value) for name, value in headers],
                }
            )

            async def write(chunk: bytes) -> None:
                nonlocal tail
                if chunk:
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
                    tail = (tail + chunk)[-4:]
                    if readable:
                        tap.feed(chunk)

            if whole is not None:
                await write(whole)
            elif live:
                try:
                    async for chunk in upstream.aiter_bytes():
                        await write(live.feed(chunk))
                        if live.done:
                            break
                except httpx.HTTPError as error:
                    log.warning("provider dropped the connection: %s", type(error).__name__)
                await write(live.end())
            else:
                try:
                    async for chunk in upstream.aiter_raw():
                        await write(chunk)
                except httpx.HTTPError as error:
                    log.warning("provider dropped the connection: %s", type(error).__name__)
                    if not (streaming and readable and tail.endswith((b"\n\n", b"\r\n\r\n"))):
                        # Mid-event. Returning without a final body cuts the connection, so the
                        # client sees a failure instead of mistaking half an event for a whole one.
                        return
                    await write(stream_error())
            await send({"type": "http.response.body", "body": b""})
        finally:
            with anyio.CancelScope(shield=True):
                await upstream.aclose()
            tap.finish()
            if status < 400:
                self.health.worked(attempt.target)
            self.finish(record(status, tap.model, tap.usage, tap.complete, tap.signatures))

    async def translated(self, attempt: Attempt, upstream: httpx.Response) -> tuple[int, bytes]:
        """A whole reply, or an error, in the agent's format."""
        try:
            body = await upstream.aread()
            if upstream.status_code >= 400:
                if upstream.status_code == 429:
                    self.health.quotas.refused(attempt.target, body)
                return upstream.status_code, translate.error(upstream.status_code, body)
            return 200, attempt.reply(body)
        except (httpx.HTTPError, ValueError) as error:
            log.warning("unreadable reply from %s: %s", attempt.target.provider, error)
            message = json.dumps({"error": "The provider sent a reply that could not be read"})
            return 502, translate.error(502, message.encode())

    def finish(self, record: Record) -> None:
        try:
            self.done(record)
        except Exception as error:  # bookkeeping must never break a reply
            log.warning("could not record a request: %s", type(error).__name__)
        if self.flight:
            return  # the live view writes a fuller line
        u = record.usage
        log.info(
            "%s status=%d model=%s in=%d cache_write=%d cache_read=%d out=%d %.1fs%s",
            record.path,
            record.status,
            record.model or "-",
            u.input,
            u.cache_write,
            u.cache_read,
            u.output,
            record.seconds,
            "" if record.complete or record.status != 200 else " (cut short)",
        )


def stream_error() -> bytes:
    message = "The provider dropped the connection before the reply finished"
    data = {"type": "error", "error": {"type": "api_error", "message": message}}
    return f"event: error\ndata: {json.dumps(data)}\n\n".encode()
