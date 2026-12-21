"""Sends one request to a provider and streams the answer back without changing it."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from dataclasses import dataclass
from urllib.parse import quote

import anyio
import httpx
from starlette.responses import Response

from modelgear.security import error_response
from modelgear.usage import Usage, UsageTap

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
    refused: int | None = None  # the status that made us fall back to the original request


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


class Relay(Response):
    def __init__(
        self,
        client: httpx.AsyncClient,
        request: httpx.Request,
        done: Callable[[Record], None],
        original: httpx.Request | None = None,
        describe: Callable[[int | None], dict[str, str]] | None = None,
    ) -> None:
        """`original` is what the agent really asked for, when `request` is a cheaper version.

        `describe` adds headers about the routing, for agents that show it.
        """
        self.client = client
        self.request = request
        self.done = done
        self.original = original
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

    async def relay(self, scope, receive, send) -> None:
        started = time.monotonic()
        path = scope["path"]
        refused = None
        try:
            upstream = await self.client.send(self.request, stream=True)
            if upstream.status_code >= 400 and self.original:
                # Our change must never be why a request fails, so send what the agent asked for.
                refused = upstream.status_code
                await upstream.aclose()
                upstream = await self.client.send(self.original, stream=True)
        except httpx.HTTPError as error:
            timeout = isinstance(error, httpx.TimeoutException)
            status = 504 if timeout else 502
            what = "did not answer in time" if timeout else "could not be reached"
            message = f"The provider at {self.request.url.host} {what} ({type(error).__name__})"
            self.finish(
                Record(path, status, time.monotonic() - started, None, Usage(), False, refused)
            )
            await error_response(status, "api_error", message)(scope, receive, send)
            return

        streaming = upstream.headers.get("content-type", "").startswith("text/event-stream")
        # The tap reads plain text only. We ask for uncompressed replies; some hosts ignore that.
        readable = upstream.headers.get("content-encoding", "identity") == "identity"
        tap = UsageTap(streaming)
        tail = b"\n\n"
        try:
            headers = clean_headers(upstream.headers.raw, RESPONSE_DROP)
            if self.describe:
                about = self.describe(refused).items()
                headers += [(name.encode(), quote(value).encode()) for name, value in about]
            await send(
                {
                    "type": "http.response.start",
                    "status": upstream.status_code,
                    "headers": [(name.lower(), value) for name, value in headers],
                }
            )
            try:
                async for chunk in upstream.aiter_raw():
                    await send({"type": "http.response.body", "body": chunk, "more_body": True})
                    tail = (tail + chunk)[-4:]
                    if readable:
                        tap.feed(chunk)
            except httpx.HTTPError as error:
                log.warning("provider dropped the connection: %s", type(error).__name__)
                if not (streaming and readable and tail.endswith((b"\n\n", b"\r\n\r\n"))):
                    # Mid-event. Returning without a final body cuts the connection, so the client
                    # sees a failure instead of mistaking half an event for a complete one.
                    return
                await send(
                    {"type": "http.response.body", "body": stream_error(), "more_body": True}
                )
            await send({"type": "http.response.body", "body": b""})
        finally:
            with anyio.CancelScope(shield=True):
                await upstream.aclose()
            tap.finish()
            seconds = time.monotonic() - started
            self.finish(
                Record(
                    path,
                    upstream.status_code,
                    seconds,
                    tap.model,
                    tap.usage,
                    tap.complete,
                    refused,
                )
            )

    def finish(self, record: Record) -> None:
        try:
            self.done(record)
        except Exception as error:  # bookkeeping must never break a reply
            log.warning("could not record a request: %s", type(error).__name__)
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
