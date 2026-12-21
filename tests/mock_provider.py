"""A scriptable stand-in for the Anthropic Messages API.

It records every request exactly as received, so tests can prove the proxy changed nothing.
Written as a bare ASGI app so it controls each byte and can break connections on purpose.

Run on its own for manual testing:  python -m tests.mock_provider --port 9999
"""

from __future__ import annotations

import asyncio
import itertools
import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field


@dataclass
class Recorded:
    method: str
    path: str
    query: str
    headers: list[tuple[str, str]]
    body: bytes

    def header(self, name: str) -> str | None:
        return next((v for k, v in self.headers if k == name.lower()), None)

    @property
    def json(self) -> dict:
        return json.loads(self.body)


# Real replies have unique IDs, and Claude Code merges messages that share one.
MESSAGE_IDS = (f"msg_mock_{n}" for n in itertools.count(1))


def sse(event: str, data: dict) -> bytes:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n".encode()


USAGE = {
    "input_tokens": 12,
    "cache_creation_input_tokens": 300,
    "cache_read_input_tokens": 4000,
    "output_tokens": 1,
}


def message_events(blocks: list[dict], model: str = "claude-mock") -> list[bytes]:
    """Build a complete, valid event sequence for text and tool_use blocks."""
    message = {
        "id": next(MESSAGE_IDS),
        "type": "message",
        "role": "assistant",
        "model": model,
        "content": [],
        "stop_reason": None,
        "stop_sequence": None,
        "usage": USAGE,
    }
    events = [sse("message_start", {"type": "message_start", "message": message})]
    for i, block in enumerate(blocks):
        if block["type"] == "tool_use":
            start = {**block, "input": {}}
            delta = {"type": "input_json_delta", "partial_json": json.dumps(block["input"])}
        else:
            start = {"type": "text", "text": ""}
            delta = {"type": "text_delta", "text": block["text"]}
        events += [
            sse(
                "content_block_start",
                {"type": "content_block_start", "index": i, "content_block": start},
            ),
            sse("content_block_delta", {"type": "content_block_delta", "index": i, "delta": delta}),
            sse("content_block_stop", {"type": "content_block_stop", "index": i}),
        ]
    stop = "tool_use" if any(b["type"] == "tool_use" for b in blocks) else "end_turn"
    events += [
        sse(
            "message_delta",
            {
                "type": "message_delta",
                "delta": {"stop_reason": stop, "stop_sequence": None},
                "usage": {"output_tokens": 42},
            },
        ),
        sse("message_stop", {"type": "message_stop"}),
    ]
    return events


@dataclass
class Reply:
    status: int = 200
    headers: dict[str, str] = field(default_factory=dict)
    chunks: list[bytes] = field(default_factory=list)
    delay: float = 0.0  # wait before each chunk after the first
    before_headers: float = 0.0
    drop: bool = False  # cut the connection after the last chunk

    @classmethod
    def stream(cls, chunks: list[bytes], **kw) -> Reply:
        return cls(headers={"content-type": "text/event-stream"}, chunks=chunks, **kw)

    @classmethod
    def json(cls, data: dict, status: int = 200, headers: dict | None = None) -> Reply:
        head = {"content-type": "application/json", **(headers or {})}
        return cls(status=status, headers=head, chunks=[json.dumps(data).encode()])


def default_reply(request: Recorded) -> Reply:
    if request.path.endswith("/count_tokens"):
        return Reply.json({"input_tokens": 123})
    if request.path.endswith("/models"):
        return Reply.json({"data": [{"id": "claude-mock"}]})
    blocks = [{"type": "text", "text": "Hello from the mock."}]
    if request.json.get("stream"):
        return Reply.stream(message_events(blocks))
    return Reply.json(
        {
            "id": next(MESSAGE_IDS),
            "type": "message",
            "role": "assistant",
            "model": "claude-mock",
            "content": blocks,
            "stop_reason": "end_turn",
            "stop_sequence": None,
            "usage": USAGE,
        }
    )


class MockProvider:
    def __init__(self, respond: Callable[[Recorded], Reply] = default_reply) -> None:
        self.respond = respond
        self.requests: list[Recorded] = []
        self.disconnects = 0

    async def __call__(self, scope, receive, send: Callable[[dict], Awaitable[None]]) -> None:
        if scope["type"] != "http":
            return
        body = b""
        while True:
            message = await receive()
            body += message.get("body", b"")
            if not message.get("more_body"):
                break
        request = Recorded(
            scope["method"],
            scope["path"],
            scope["query_string"].decode(),
            [(k.decode(), v.decode()) for k, v in scope["headers"]],
            body,
        )
        self.requests.append(request)

        sending = asyncio.create_task(self._send(self.respond(request), send))
        hangup = asyncio.create_task(receive())
        await asyncio.wait({sending, hangup}, return_when=asyncio.FIRST_COMPLETED)
        if sending.done():
            hangup.cancel()
            sending.result()
        else:
            self.disconnects += 1
            sending.cancel()

    async def _send(self, reply: Reply, send) -> None:
        await asyncio.sleep(reply.before_headers)
        headers = [(k.encode(), v.encode()) for k, v in reply.headers.items()]
        await send({"type": "http.response.start", "status": reply.status, "headers": headers})
        for i, chunk in enumerate(reply.chunks):
            if i:
                await asyncio.sleep(reply.delay)
            await send({"type": "http.response.body", "body": chunk, "more_body": True})
        if not reply.drop:  # returning without a final body makes uvicorn cut the connection
            await send({"type": "http.response.body", "body": b""})


if __name__ == "__main__":
    import argparse

    import uvicorn

    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9999)
    uvicorn.run(MockProvider(), host="127.0.0.1", port=parser.parse_args().port)
