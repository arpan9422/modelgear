"""Screenshots for models that cannot see them: routed to one that can, or described in words."""

from __future__ import annotations

import asyncio
import json

import pytest

from modelgear.config import Config, Target
from modelgear.images import Describer, Sight, has_images
from tests.mock_provider import MockProvider, Reply
from tests.test_groups import OPUS, broken, network, openai_reply, wait_for, where

PICTURE = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QUJD"}}
OTHER = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "WFla"}}


def with_picture(text="why does the button look wrong?", *extra):
    content = [{"type": "text", "text": text}, PICTURE, *extra]
    return [{"role": "user", "content": content}]


def from_a_tool():
    """How Claude Code sends a screenshot it took itself: inside a tool result."""
    return [
        {"role": "user", "content": "check the page"},
        {
            "role": "assistant",
            "content": [{"type": "tool_use", "id": "t1", "name": "shot", "input": {}}],
        },
        {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": "t1", "content": [PICTURE]},
                {"type": "text", "text": "and this one"},
                {**PICTURE, "cache_control": {"type": "ephemeral"}},
            ],
        },
    ]


def ask(net, messages, session="s"):
    headers = {"x-modelgear-kind": "main", "x-modelgear-session": session}
    headers["x-modelgear-task"] = f"{session}-{len(messages)}"
    data = {"model": OPUS, "max_tokens": 50, "messages": messages}
    return net.client.post("/v1/messages", json=data, headers=headers)


def eye(text="A red button sits 40 px left of its label."):
    def respond(request):
        return Reply.json(
            {
                "id": "m",
                "type": "message",
                "role": "assistant",
                "model": "eye",
                "content": [{"type": "text", "text": text}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 9, "output_tokens": 9},
            }
        )

    return MockProvider(respond)


# --- which models can see ---


def config(**images):
    return Config.model_validate(
        {
            "providers": {
                "groq": {"base_url": "https://api.groq.com/openai/v1", "format": "openai"},
                "openrouter": {"base_url": "https://openrouter.ai/api"},
                "anthropic": {"base_url": "https://api.anthropic.com"},
            },
            "groups": {
                "heavy": {"models": ["anthropic/*"]},
                "light": {"models": ["groq/gpt-oss-20b"]},
            },
            "images": images,
        }
    )


@pytest.mark.parametrize(
    ("target", "sees"),
    [
        ("groq/openai/gpt-oss-120b", False),
        ("openrouter/nvidia/nemotron-3.5-super-vl:free", True),
        ("openrouter/nvidia/nemotron-3.5-lightning:free", False),
        ("openrouter/google/gemma-4-26b-a4b-it:free", True),
        ("openrouter/deepseek/deepseek-vl2", True),
        ("openrouter/deepseek/deepseek-v4", False),
        ("anthropic/claude-haiku-5-5", True),
        ("anthropic/*", True),
        ("openrouter/someone/new-model", None),
    ],
)
def test_models_are_judged_by_name(target, sees):
    assert Sight().sees(config(), Target.parse(target), "claude-opus-5-5") is sees


def test_a_providers_list_and_the_users_word_come_before_names():
    sight = Sight()
    rows = [
        {"id": "someone/new-model", "architecture": {"input_modalities": ["text", "image"]}},
        {"id": "x/model-vl", "architecture": {"input_modalities": ["text"]}},
    ]
    sight.learn("openrouter.ai", rows)
    assert sight.sees(config(), Target.parse("openrouter/someone/new-model")) is True
    assert sight.sees(config(), Target.parse("openrouter/x/model-vl")) is False
    told = config(can_see=["openrouter/x/model-vl"], cannot_see=["anthropic/claude-haiku-5-5"])
    assert sight.sees(told, Target.parse("openrouter/x/model-vl")) is True
    assert sight.sees(told, Target.parse("anthropic/claude-haiku-5-5")) is False


def test_models_that_see_go_first_and_blind_ones_wait_for_descriptions():
    names = ["groq/gpt-oss-120b", "openrouter/someone/new", "openrouter/a/b-vl"]
    targets = [Target.parse(n) for n in names]
    ranked = Sight().rank(config(), targets, OPUS)
    assert [str(t) for t in ranked] == ["openrouter/a/b-vl", "openrouter/someone/new"]
    described = Sight().rank(config(describe_with="openrouter/a/b-vl"), targets, OPUS)
    assert [str(t) for t in described] == [names[2], names[1], names[0]]
    blind = [Target.parse("groq/gpt-oss-120b")]
    assert Sight().rank(config(), blind, OPUS) == blind  # nothing better: try it anyway


def test_images_are_found_in_tool_results_too():
    assert has_images({"messages": from_a_tool()})
    assert not has_images({"messages": [{"role": "user", "content": "hi"}]})


# --- describing ---


def test_each_image_is_described_once_and_the_rest_is_untouched():
    asked = []

    async def look(block):
        asked.append(block)
        return f"picture of {block['source']['data']}"

    async def run():
        describer = Describer()
        messages = [*from_a_tool(), {"role": "user", "content": [OTHER]}]
        data = {"model": "m", "messages": messages, "tools": []}
        first, note = await describer.replace(data, "p/eye", look)
        again, note_again = await describer.replace(data, "p/eye", look)
        return data, first, note, again, note_again

    data, first, note, again, note_again = asyncio.run(run())
    assert len(asked) == 2 and asked[0] == PICTURE  # without cache_control
    assert first == again and note == "2 images described by p/eye"
    assert note_again == "2 images described by p/eye (2 remembered)"
    assert first["messages"][0] is data["messages"][0] and first["tools"] is data["tools"]
    result = first["messages"][2]["content"]
    assert result[0]["content"][0]["type"] == "text"
    assert "p/eye described it:]\npicture of QUJD" in result[0]["content"][0]["text"]
    assert result[2]["cache_control"] == {"type": "ephemeral"} and result[2]["type"] == "text"
    assert data["messages"][2]["content"][2]["type"] == "image"  # the original is not changed
    assert not has_images(first)


def test_one_image_asked_for_twice_at_once_is_described_once():
    calls = 0

    async def look(block):
        nonlocal calls
        calls += 1
        await asyncio.sleep(0.05)
        return "same"

    async def run():
        describer = Describer()
        data = {"messages": with_picture()}
        return await asyncio.gather(
            describer.replace(data, "p/eye", look), describer.replace(data, "p/eye", look)
        )

    (one, _), (two, _) = asyncio.run(run())
    assert calls == 1 and one == two


def test_a_failed_description_says_so_and_is_tried_again_next_time():
    results = [RuntimeError("busy"), "fine now"]

    async def look(block):
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        return result

    async def run():
        describer = Describer()
        data = {"messages": with_picture()}
        return await describer.replace(data, "p/eye", look), await describer.replace(
            data, "p/eye", look
        )

    (failed, note), (worked, _) = asyncio.run(run())
    text = failed["messages"][0]["content"][1]["text"]
    assert "could not have it described (busy)" in text and note == "1 image not described: busy"
    assert "fine now" in worked["messages"][0]["content"][1]["text"]


# --- through the router ---


def test_a_screenshot_goes_to_a_model_that_can_see():
    groups = {"heavy": ["o/gpt-oss-120b", "a/eye-vl"], "light": ["o/gpt-oss-20b"]}
    with network(groups, o=MockProvider(openai_reply), a=MockProvider()) as net:
        assert where(ask(net, [{"role": "user", "content": "rename x"}], "one"))[1] == "o"
        reply = ask(net, with_picture(), "two")
        assert reply.status_code == 200 and where(reply) == ("heavy", "a", "eye-vl")
        assert "can%20see%20goes%20first" in reply.headers["x-modelgear-reason"]
        (seen,) = net.a.requests
        assert seen.json["messages"] == with_picture()  # unchanged


def test_without_a_model_that_sees_images_are_described():
    groups = {"heavy": ["o/gpt-oss-120b"], "light": ["o/gpt-oss-20b"]}
    images = {"describe_with": "d/eye-vl"}
    with network(groups, images=images, o=MockProvider(openai_reply), d=eye()) as net:
        reply = ask(net, from_a_tool(), "one")
        assert reply.status_code == 200 and where(reply)[1] == "o"
        assert "1%20image%20described%20by%20d/eye-vl" in reply.headers["x-modelgear-reason"]
        sent = json.dumps(net.o.requests[-1].json)
        assert "image_url" not in sent and "A red button sits 40 px left" in sent
        (looked,) = net.d.requests
        assert looked.path == "/v1/messages" and looked.json["model"] == "eye-vl"
        assert looked.json["messages"][0]["content"][0] == PICTURE
        assert looked.header("x-api-key") == "key-for-tests"
        # The next turn sends the same screenshot again; it is not described again.
        again = ask(
            net,
            [
                *from_a_tool(),
                {"role": "assistant", "content": "ok"},
                {"role": "user", "content": "now?"},
            ],
            "one",
        )
        assert again.status_code == 200 and len(net.d.requests) == 1
        assert json.dumps(net.o.requests[-1].json).count("A red button") == 2
        rows = wait_for(net, 2)
        assert "described by d/eye-vl" in rows[0]["reason"]
        assert "A red button" not in (net.app.state.records[0].__repr__())


def test_descriptions_wait_until_a_blind_model_is_really_used():
    groups = {"heavy": ["a/eye-vl", "o/gpt-oss-120b"], "light": ["o/gpt-oss-20b"]}
    images = {"describe_with": "d/eye-vl"}
    with network(
        groups, images=images, a=MockProvider(), o=MockProvider(openai_reply), d=eye()
    ) as net:
        assert where(ask(net, with_picture()))[1] == "a"
        assert not net.d.requests


def test_when_describing_fails_the_request_still_goes():
    groups = {"heavy": ["o/gpt-oss-120b"], "light": ["o/gpt-oss-20b"]}
    images = {"describe_with": "d/eye-vl"}
    with network(groups, images=images, o=MockProvider(openai_reply), d=broken(500)) as net:
        reply = ask(net, with_picture())
        assert reply.status_code == 200
        assert "could not have it described" in json.dumps(net.o.requests[-1].json)
        assert (
            "not%20described%3A%20d/eye-vl%20answered%20with%20error%20500"
            in reply.headers["x-modelgear-reason"]
        )


def test_an_openai_format_model_can_describe():
    def looking(request):
        if request.path.endswith("/chat/completions") and request.json["model"] == "gemma-4-vl":
            message = {"role": "assistant", "content": "A blue page."}
            return Reply.json({"choices": [{"message": message, "finish_reason": "stop"}]})
        return openai_reply(request)

    groups = {"heavy": ["o/gpt-oss-120b"], "light": ["o/gpt-oss-20b"]}
    with network(groups, images={"describe_with": "o/gemma-4-vl"}, o=MockProvider(looking)) as net:
        assert ask(net, with_picture()).status_code == 200
        look, answer = net.o.requests
        assert look.json["messages"][1]["content"][0]["type"] == "image_url"
        assert "A blue page." in json.dumps(answer.json)


# --- the control page ---


def test_the_page_shows_and_sets_the_describer():
    groups = {"heavy": ["o/gpt-oss-120b", "a/eye-vl"], "light": ["o/gpt-oss-20b"]}
    with network(groups, o=MockProvider(openai_reply), a=MockProvider()) as net:
        state = net.client.get("/ui/api/state").json()
        assert [m["images"] for m in state["groups"][0]["models"]] == [False, True]
        assert state["images"] == {"describeWith": None, "ready": False}
        refused = net.client.put("/ui/api/images", json={"describe_with": "o/gpt-oss-20b"})
        assert refused.status_code == 400 and "cannot see images" in refused.text
        chosen = net.client.put("/ui/api/images", json={"describe_with": "a/eye-vl"})
        assert chosen.json()["images"] == {"describeWith": "a/eye-vl", "ready": True}
        assert net.client.delete("/ui/api/providers/a").status_code == 200
        assert net.client.get("/ui/api/state").json()["images"]["describeWith"] is None
        off = net.client.put("/ui/api/images", json={"describe_with": None})
        assert off.status_code == 200
