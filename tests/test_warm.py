"""Keeping Claude's prompt cache alive while the agent is quiet."""

from __future__ import annotations

import asyncio
import json
import sqlite3
import time

import httpx
import pytest

from modelgear.config import home
from modelgear.warm import quiet
from tests.mock_provider import Reply, message_events

HEADERS = {
    "x-claude-code-request-class": "main",
    "x-claude-code-session-id": "s1",
    "x-claude-code-prompt-id": "p1",
    "anthropic-beta": "some-beta",
}
BODY = {
    "model": "claude-opus-5-5",
    "max_tokens": 4000,
    "stream": True,
    "output_config": {"effort": "high"},
    "system": [{"type": "text", "text": "Hi", "cache_control": {"type": "ephemeral"}}],
    "messages": [{"role": "user", "content": "plan the hard migration of our système"}],
}


def usage(read=0, write=0):
    return {
        "input_tokens": 5,
        "cache_creation_input_tokens": write,
        "cache_read_input_tokens": read,
        "output_tokens": 0,
    }


@pytest.fixture
def warm(stack):
    """The proxy, with a provider that holds a big cache and a clock the test can move."""
    keeper = stack.app.state.warm
    keeper.hosts.add("127.0.0.1")
    now = [time.time()]
    keeper.clock = lambda: now[0]
    stack.status = 200

    def respond(request):
        if request.json["max_tokens"] == 0:
            data = {"type": "message", "content": [], "usage": usage(read=stack.held)}
            return Reply.json(data, status=stack.status)
        events = message_events([{"type": "text", "text": "ok"}])
        first = events[0].replace(
            b'"cache_read_input_tokens": 4000', b'"cache_read_input_tokens": 50000'
        )
        return Reply.stream([first, *events[1:]])

    stack.held = 50_300
    stack.provider.respond = respond
    stack.keeper = keeper

    def wait(seconds):
        """Let time pass, then do what the background task does every few seconds."""
        now[0] += seconds

        async def tick():
            async with httpx.AsyncClient() as client:
                for key, kept in keeper.due():
                    await stack.app.state.renew(client, key, kept)

        before = len(stack.provider.requests)
        asyncio.run(tick())
        return stack.provider.requests[before:]

    stack.wait = wait
    return stack


def ask(stack, headers=HEADERS, **change):
    reply = stack.client.post("/v1/messages", headers=headers, json={**BODY, **change})
    assert reply.status_code == 200
    deadline = time.monotonic() + 5  # the bookkeeping runs just after the reply
    while not stack.app.state.records and time.monotonic() < deadline:
        time.sleep(0.01)


def test_repeats_the_last_request_without_asking_for_an_answer(warm):
    ask(warm)
    assert warm.wait(200) == []
    (sent,) = warm.wait(75)
    expected = {**BODY, "max_tokens": 0}
    del expected["stream"]
    assert sent.json == expected
    real = warm.provider.requests[0]
    for name in ("x-api-key", "anthropic-beta", "anthropic-version"):
        assert sent.header(name) == real.header(name)
    assert sent.path == real.path


def test_goes_on_for_half_an_hour_and_then_stops(warm):
    ask(warm)
    assert sum(len(warm.wait(270)) for _ in range(20)) == 6
    assert not warm.keeper.kept


def test_never_renews_a_cache_that_may_have_gone(warm):
    """After the computer slept, repeating the request would store everything again."""
    ask(warm)
    assert warm.wait(296) == []
    assert not warm.keeper.kept


def test_stops_when_the_cache_was_gone(warm):
    ask(warm)
    warm.held = 0
    assert len(warm.wait(270)) == 1
    assert warm.wait(270) == []


def test_a_refusal_is_not_repeated(warm):
    ask(warm)
    warm.status = 400
    assert len(warm.wait(270)) == 1
    warm.status = 200
    ask(warm)
    assert warm.wait(270) == []


@pytest.mark.parametrize(
    "headers, change",
    [
        ({**HEADERS, "x-claude-code-request-class": "subagent"}, {}),
        ({**HEADERS, "x-claude-code-request-class": "auxiliary"}, {}),
        (
            HEADERS,
            {
                "system": [
                    {
                        "type": "text",
                        "text": "x",
                        "cache_control": {"type": "ephemeral", "ttl": "1h"},
                    }
                ]
            },
        ),
    ],
    ids=["subagent", "side request", "hour-long cache"],
)
def test_leaves_other_requests_alone(warm, headers, change):
    ask(warm, headers, **change)
    assert not warm.keeper.kept


def test_other_providers_and_small_chats_are_left_alone(warm):
    warm.keeper.hosts.discard("127.0.0.1")
    ask(warm)
    assert not warm.keeper.kept
    warm.keeper.hosts.add("127.0.0.1")
    warm.provider.respond = lambda r: Reply.stream(message_events([{"type": "text", "text": "ok"}]))
    ask(warm)  # 4,300 tokens
    assert not warm.keeper.kept


def test_can_be_turned_off(warm):
    config = warm.app.state.router.config
    ask(warm)
    config.routing.keep_warm = 0
    assert warm.wait(270) == []
    ask(warm)
    assert not warm.keeper.kept


def test_what_it_cost_is_saved_but_not_the_conversation(warm):
    ask(warm)
    warm.wait(270)
    path = home() / "modelgear.db"
    deadline = time.monotonic() + 5
    row = None
    while row is None and time.monotonic() < deadline:
        with sqlite3.connect(path) as db:
            db.row_factory = sqlite3.Row
            row = db.execute("SELECT * FROM requests WHERE kind = 'keep-warm'").fetchone()
        time.sleep(0.02)
    assert (row["cache_read"], row["output"]) == (50_300, 0)
    assert "kept the cache alive" in row["reason"]
    for file in home().iterdir():
        if file.is_file():
            assert b"hard migration" not in file.read_bytes()


@pytest.mark.parametrize(
    "change",
    [
        {"thinking": {"type": "enabled", "budget_tokens": 2000}},
        {"output_config": {"format": {"type": "json_schema"}}},
        {"tool_choice": {"type": "any"}},
        {"thread": {"id": "t"}},
    ],
)
def test_knows_what_the_api_would_refuse(change):
    assert quiet(json.dumps({**BODY, **change}).encode()) is None
    assert quiet(json.dumps(BODY).encode()) is not None
