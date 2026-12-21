from __future__ import annotations

import gzip
import json
import time

import httpx
import pytest

from tests.conftest import KEY, TOKEN
from tests.mock_provider import Reply, message_events, sse

# Odd spacing, key order, unicode and unknown fields: all must survive untouched.
RAW_BODY = (
    '{"stream": true,   "model":"claude-opus-5-5","zzz_future_field":{"b":1,"a":[2]},'
    '"system":[{"type":"text","text":"x-anthropic-billing-header: v=1"},'
    '{"type":"text","text":"caf\\u00e9 नमस्ते",'
    '"cache_control":{"type":"ephemeral"}}],'
    '"tools":[{"name":"Edit","input_schema":{"type":"object"},"defer_loading":true}],'
    '"messages":[{"role":"user","content":"hi"},'
    '{"role":"assistant","content":[{"type":"thinking","thinking":"","signature":"c2ln"}]},'
    '{"role":"system","content":[]}],"max_tokens":1e3}'
).encode()


def wait_for(condition, seconds: float = 5) -> None:
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, "condition never became true"
        time.sleep(0.02)


def test_body_and_query_reach_provider_byte_for_byte(stack):
    r = stack.client.post("/v1/messages?beta=true&x=%2F", content=RAW_BODY)
    assert r.status_code == 200
    seen = stack.provider.requests[-1]
    assert seen.body == RAW_BODY
    assert (seen.path, seen.query) == ("/v1/messages", "beta=true&x=%2F")


def test_unknown_headers_pass_and_credentials_are_swapped(stack):
    stack.client.post(
        "/v1/messages",
        content=RAW_BODY,
        headers={
            "anthropic-beta": "future-2030-01-01,other-2026-01-01",
            "anthropic-new-thing": "1",
            "x-claude-code-session-id": "s1",
            "x-api-key": TOKEN,
            "cookie": "a=b",
            "connection": "keep-alive, x-hop",
            "x-hop": "secret",
        },
    )
    seen = stack.provider.requests[-1]
    assert seen.header("anthropic-beta") == "future-2030-01-01,other-2026-01-01"
    assert seen.header("anthropic-new-thing") == "1"
    assert seen.header("x-claude-code-session-id") == "s1"
    assert seen.header("x-api-key") == KEY
    for dropped in ("authorization", "cookie", "x-hop"):
        assert seen.header(dropped) is None
    assert TOKEN not in str(seen.headers)


def test_stream_is_relayed_unchanged_and_not_buffered(stack):
    events = message_events([{"type": "text", "text": "one"}])
    events.insert(1, sse("ping", {"type": "ping"}))
    stack.provider.respond = lambda _: Reply.stream(events, delay=0.15)
    arrivals, received = [], b""
    with stack.client.stream("POST", "/v1/messages", content=RAW_BODY) as r:
        assert r.headers["content-type"] == "text/event-stream"
        for chunk in r.iter_raw():
            arrivals.append(time.monotonic())
            received += chunk
    assert received == b"".join(events)
    assert arrivals[-1] - arrivals[0] > 0.5, "events arrived together, so something buffered them"


def test_usage_is_recorded_from_a_stream_split_at_every_byte(stack):
    raw = b"".join(message_events([{"type": "text", "text": 'say "usage" न'}]))
    stack.provider.respond = lambda _: Reply.stream([raw[i : i + 1] for i in range(len(raw))])
    assert stack.client.post("/v1/messages", content=RAW_BODY).content == raw
    wait_for(lambda: stack.app.state.records)
    record = stack.app.state.records[-1]
    assert (record.status, record.model, record.complete) == (200, "claude-mock", True)
    assert record.usage.input == 12
    assert record.usage.cache_write == 300
    assert record.usage.cache_read == 4000
    assert record.usage.output == 42


def test_non_streaming_reply_and_usage(stack):
    r = stack.client.post("/v1/messages", json={"model": "m", "messages": []})
    assert r.json()["content"][0]["text"] == "Hello from the mock."
    wait_for(lambda: stack.app.state.records)
    assert stack.app.state.records[-1].usage.cache_read == 4000


def test_count_tokens_and_models(stack):
    r = stack.client.post("/v1/messages/count_tokens?beta=true", json={"messages": []})
    assert r.json() == {"input_tokens": 123}
    r = stack.client.get("/v1/models?limit=1000")
    assert r.json()["data"][0]["id"] == "claude-mock"
    assert stack.provider.requests[-1].query == "limit=1000"


@pytest.mark.parametrize("status", [400, 401, 429, 500, 529])
def test_errors_come_back_unmodified(stack, status):
    error = {
        "type": "error",
        "error": {"type": "x", "message": "bound to a different conversation"},
    }
    headers = {
        "retry-after": "7",
        "x-should-retry": "false",
        "request-id": "req_1",
        "anthropic-ratelimit-unified-status": "rejected",
        "set-cookie": "cf=1",
    }
    stack.provider.respond = lambda _: Reply.json(error, status, headers)
    r = stack.client.post("/v1/messages", content=RAW_BODY)
    assert r.status_code == status
    assert r.content == json.dumps(error).encode()
    for name in ("retry-after", "x-should-retry", "request-id"):
        assert r.headers[name] == headers[name]
    assert r.headers["anthropic-ratelimit-unified-status"] == "rejected"
    assert "set-cookie" not in r.headers
    assert len(stack.provider.requests) == 1, "the proxy must not retry on its own yet"


def test_compressed_reply_is_still_readable(stack):
    body = gzip.compress(b'{"ok":true}')
    headers = {"content-type": "application/json", "content-encoding": "gzip"}
    stack.provider.respond = lambda _: Reply(headers=headers, chunks=[body])
    assert stack.client.post("/v1/messages", content=RAW_BODY).json() == {"ok": True}


def test_drop_between_events_becomes_a_stream_error(stack):
    events = message_events([{"type": "text", "text": "one"}])[:3]
    stack.provider.respond = lambda _: Reply.stream(events, drop=True, delay=0.05)
    r = stack.client.post("/v1/messages", content=RAW_BODY)
    assert r.content.startswith(b"".join(events))
    tail = r.content[len(b"".join(events)) :]
    assert tail.startswith(b"event: error\ndata: ") and tail.endswith(b"\n\n")
    assert json.loads(tail.split(b"data: ")[1])["error"]["type"] == "api_error"


def test_drop_inside_an_event_cuts_the_connection(stack):
    """Finishing cleanly here would hand the client half an event as if it were whole."""
    stack.provider.respond = lambda _: Reply.stream([b'event: ping\ndata: {"ty'], drop=True)
    with pytest.raises(httpx.RemoteProtocolError):
        stack.client.post("/v1/messages", content=RAW_BODY)


@pytest.mark.parametrize("phase", ["before headers", "mid-stream"])
def test_client_hangup_stops_the_provider_call(stack, phase):
    events = message_events([{"type": "text", "text": "one"}])
    early = phase == "before headers"
    stack.provider.respond = lambda _: Reply.stream(
        events, delay=30, before_headers=30 if early else 0
    )
    if early:
        with pytest.raises(httpx.ReadTimeout):
            stack.client.post("/v1/messages", content=RAW_BODY, timeout=0.5)
    else:
        with stack.client.stream("POST", "/v1/messages", content=RAW_BODY) as r:
            next(r.iter_raw())
    wait_for(lambda: stack.provider.disconnects == 1)


def test_oversized_body_is_refused(stack):
    stack.app.state.max_body = 100
    r = stack.client.post("/v1/messages", content=b"x" * 101)
    assert r.status_code == 413
    assert not stack.provider.requests
