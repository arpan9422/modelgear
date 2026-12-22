"""The live view of requests, and the log line each one leaves."""

from __future__ import annotations

import logging
import time

from tests.mock_provider import MockProvider, Reply
from tests.test_groups import broken, network, openai_reply
from tests.test_images import ask


def slow_stream(request):
    reply = openai_reply(request)
    reply.delay = 0.3
    return reply


def wait(net, check, seconds=5):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        found = net.client.get("/ui/api/live").json()
        if check(found):
            return found
        time.sleep(0.05)
    raise AssertionError(f"live view never matched: {found}")


def test_the_live_view_follows_a_request_and_keeps_it_after(caplog):
    caplog.set_level(logging.INFO, logger="modelgear")
    groups = {"heavy": ["b/big", "o/small"], "light": ["o/small"]}
    with network(groups, b=broken(429), o=MockProvider(slow_stream)) as net:
        import threading

        sent = threading.Thread(
            target=lambda: net.client.post(
                "/v1/messages",
                json={
                    "model": "claude-opus-5-5",
                    "max_tokens": 50,
                    "stream": True,
                    "messages": [{"role": "user", "content": "private words"}],
                },
                headers={
                    "x-modelgear-kind": "main",
                    "x-modelgear-session": "s",
                    "x-modelgear-task": "t",
                },
            )
        )
        sent.start()
        running = wait(net, lambda v: v["running"] and v["running"][0]["provider"] == "o")
        running = running["running"][0]
        assert running["provider"] == "o" and running["model"] == "small"
        assert running["phase"] in ("waiting", "writing") and running["estimated"]
        sent.join(10)
        done = wait(net, lambda v: v["finished"] and not v["running"])["finished"][0]
        assert done["status"] == 200 and done["phase"] == "done" and done["output"] == 7
        assert done["first"] is not None and done["first"] <= done["seconds"]
        assert done["prompt"] == "" and done["reply"] == ""  # text is off by default
        logged = "\n".join(r.getMessage() for r in caplog.records)
        assert "-> heavy: o/small  ok in" in logged and "tokens: " in logged
        assert "tried first: b/big (error 429)" in logged
        assert done["tried"] == [{"model": "b/big", "status": 429}]
        assert "private words" not in logged


def test_text_shows_only_when_turned_on(caplog):
    caplog.set_level(logging.INFO, logger="modelgear")
    groups = {"heavy": ["o/big"], "light": ["o/small"]}
    with network(groups, o=MockProvider(openai_reply)) as net:
        assert net.client.put("/ui/api/logs", json={"text": True}).json()["logs"] == {"text": True}
        ask(net, [{"role": "user", "content": "what is in the box?"}])
        done = wait(net, lambda v: v["finished"])["finished"][0]
        assert done["prompt"] == "what is in the box?" and done["reply"] == "Hello"
        logged = "\n".join(r.getMessage() for r in caplog.records)
        assert "asked: what is in the box?" in logged and "reply: Hello" in logged
        rows = net.client.get("/ui/api/requests").json()
        assert "what is in the box" not in str(rows)


def test_thinking_tokens_and_cost_are_counted():
    def thinking(request):
        return Reply.json(
            {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [
                    {"type": "thinking", "thinking": "hmm", "signature": "s"},
                    {"type": "text", "text": "done"},
                ],
                "stop_reason": "end_turn",
                "usage": {
                    "input_tokens": 1000,
                    "output_tokens": 500,
                    "output_tokens_details": {"thinking_tokens": 400},
                },
            }
        )

    with network(
        {"heavy": ["a/claude-haiku-5-5"], "light": ["a/claude-haiku-5-5"]}, a=MockProvider(thinking)
    ) as net:
        ask(net, [{"role": "user", "content": "hi"}])
        done = wait(net, lambda v: v["finished"])["finished"][0]
        assert done["thinking"] == 400 and done["output"] == 500
        assert abs(done["cost"] - (1000 * 0.10 + 500 * 0.50) / 1e6) < 1e-9
        rows = net.client.get("/ui/api/requests").json()
        assert rows[0]["thinking"] == 400 and rows[0]["first"] is not None
