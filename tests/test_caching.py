"""Prompt caching: providers reuse work only when a request starts exactly like the last one."""

from __future__ import annotations

import pytest

from modelgear import translate
from modelgear.config import Provider

PICTURE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}


def conversation():
    """A Claude Code style conversation: tools, thinking, tool results, an image, reminders."""
    return {
        "model": "claude-opus-5-5",
        "max_tokens": 4000,
        "system": [
            {
                "type": "text",
                "text": "You are a coding agent.",
                "cache_control": {"type": "ephemeral"},
            }
        ],
        "tools": [
            {"name": "Read", "description": "Read a file", "input_schema": {"type": "object"}}
        ],
        "stream": True,
        "messages": [
            {"role": "user", "content": [{"type": "text", "text": "fix the bug"}]},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "look first", "signature": "sig"},
                    {"type": "text", "text": "Reading it."},
                    {
                        "type": "tool_use",
                        "id": "toolu_1",
                        "name": "Read",
                        "input": {"path": "a.py"},
                    },
                ],
            },
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_1",
                        "content": [{"type": "text", "text": "print(1)"}, PICTURE],
                    },
                    {
                        "type": "text",
                        "text": "<system-reminder>x</system-reminder>",
                        "cache_control": {"type": "ephemeral"},
                    },
                ],
            },
        ],
    }


def next_turn(data):
    """What the agent sends next: everything before, unchanged, then the new turn."""
    later = {**data, "messages": [dict(m) for m in data["messages"]]}
    last = later["messages"][-1]
    # Claude Code moves its cache marker to the newest message.
    last["content"] = [
        {k: v for k, v in b.items() if k != "cache_control"} for b in last["content"]
    ]
    later["messages"] += [
        {
            "role": "assistant",
            "content": [
                {"type": "tool_use", "id": "toolu_2", "name": "Read", "input": {"path": "b.py"}}
            ],
        },
        {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "toolu_2", "content": "ok"}],
        },
    ]
    return later


@pytest.mark.parametrize(
    "base_url",
    [
        "https://api.groq.com/openai/v1",
        "https://generativelanguage.googleapis.com/v1beta/openai",
        "https://api.deepseek.com/v1",
        "https://api.mistral.ai/v1",
        "https://api.openai.com/v1",
    ],
)
def test_a_translated_conversation_starts_the_same_way_every_turn(base_url):
    provider = Provider(base_url=base_url, format="openai")
    notes = translate.Notes()
    first = translate.request(conversation(), "m", provider, notes)
    notes.save(
        "toolu_2",
        {"host": provider.host, "extra": {"google": {"thought_signature": "t"}}, "reasoning": "r"},
    )
    second = translate.request(next_turn(conversation()), "m", provider, notes)
    assert second["tools"] == first["tools"]
    assert second["messages"][: len(first["messages"])] == first["messages"]
    assert len(second["messages"]) > len(first["messages"])


# --- staying on one model, hints, and saying why a cache was missed ---

from modelgear.app import CACHE_KEY_HOSTS, session_header  # noqa: E402
from tests.mock_provider import MockProvider, Reply  # noqa: E402
from tests.test_groups import network, openai_reply, wait_for, where  # noqa: E402


def say(net, messages, task="t", session="s"):
    headers = {"x-modelgear-kind": "main", "x-modelgear-session": session, "x-modelgear-task": task}
    body = {"model": "claude-opus-5-5", "max_tokens": 50, "messages": messages}
    return net.client.post("/v1/messages", json=body, headers=headers)


def reply_with(usages):
    """A provider whose replies report the given token counts, one after another."""
    return MockProvider(replies(usages))


def replies(usages):
    def respond(request):
        usage = usages.pop(0) if usages else {"input_tokens": 10, "output_tokens": 1}
        return Reply.json(
            {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "x",
                "content": [{"type": "text", "text": "ok"}],
                "stop_reason": "end_turn",
                "usage": {"output_tokens": 1, **usage},
            }
        )

    return respond


def failing_once():
    calls = []

    def respond(request):
        calls.append(1)
        if len(calls) == 1:
            return Reply.json({"error": {"message": "busy"}}, 529)
        return replies([])(request)

    return MockProvider(respond)


def test_a_conversation_stays_on_the_model_that_answered_it():
    groups = {"heavy": ["a/one", "b/two"], "light": ["a/one", "b/two"]}
    with network(groups, a=failing_once(), b=reply_with([])) as net:
        first = [{"role": "user", "content": "please refactor the whole thing carefully"}]
        assert where(say(net, first))[1:] == ("b", "two")  # a was busy
        net.app.state.health.forget("a")  # a is fine again
        later = [
            *first,
            {"role": "assistant", "content": "ok"},
            {"role": "user", "content": "go on"},
        ]
        again = say(net, later)
        assert where(again)[1:] == ("b", "two")
        assert "kept%20on%20two%20to%20reuse%20its%20cache" in again.headers["x-modelgear-reason"]
        # A new conversation starts on the first model again.
        assert where(say(net, first, session="other"))[1:] == ("a", "one")


def test_a_missed_cache_is_explained():
    usages = [
        {"input_tokens": 3000, "cache_creation_input_tokens": 2000},
        {"input_tokens": 100, "cache_read_input_tokens": 5000},
        {"input_tokens": 5200},
    ]
    with network({"heavy": ["a/one"], "light": ["a/one"]}, a=reply_with(usages)) as net:
        one = [{"role": "user", "content": "please refactor the whole thing carefully"}]
        two = [*one, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "go on"}]
        say(net, one)
        say(net, two)
        edited = [{"role": "user", "content": "something else entirely"}, *two[1:]]
        say(net, edited)
        reasons = [row["reason"] for row in wait_for(net, 3)]
        assert "cache missed" not in reasons[1]
        assert reasons[0].endswith("cache missed: message 1 of the conversation changed")


def test_cache_markers_moving_to_the_newest_message_is_not_a_change():
    from modelgear.router import MARKER

    marked = '{"type": "text", "text": "a", "cache_control": {"type": "ephemeral", "ttl": "1h"}}'
    assert MARKER.sub("", marked) == '{"type": "text", "text": "a"}'


def test_hints_go_only_where_they_are_accepted():
    from modelgear.config import Provider

    openrouter = Provider(base_url="https://openrouter.ai/api")
    groq = Provider(base_url="https://api.groq.com/openai/v1", format="openai")
    assert session_header(openrouter, "abc") == [(b"x-session-id", b"abc")]
    assert session_header(groq, "abc") == [] and session_header(openrouter, None) == []
    assert "api.groq.com" not in CACHE_KEY_HOSTS
    assert "generativelanguage.googleapis.com" not in CACHE_KEY_HOSTS


def test_openai_format_requests_carry_the_hint_only_where_accepted():
    groups = {"heavy": ["o/big"], "light": ["o/big"]}
    with network(groups, o=MockProvider(openai_reply)) as net:
        say(net, [{"role": "user", "content": "hi"}])
        assert "prompt_cache_key" not in net.o.requests[-1].json  # a local test server
