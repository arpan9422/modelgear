"""Anthropic format to OpenAI format, and back."""

from __future__ import annotations

import json

import pytest

from modelgear import translate
from modelgear.config import Provider
from modelgear.translate import Notes, Stream

GEMINI = "generativelanguage.googleapis.com"


def provider(host="api.groq.com"):
    return Provider(base_url=f"https://{host}/v1", format="openai")


def ask(messages, host="api.groq.com", notes=None, **body):
    data = {"model": "claude", "max_tokens": 100, "messages": messages, **body}
    return translate.request(data, "llama", provider(host), notes or Notes())


def chunk(delta=None, finish=None, **data):
    choices = [{"index": 0, "delta": delta or {}, "finish_reason": finish}]
    return f"data: {json.dumps({'model': 'llama', 'choices': choices, **data})}\n\n".encode()


def call(index, id=None, name=None, arguments=None, **extra):
    function = {k: v for k, v in (("name", name), ("arguments", arguments)) if v is not None}
    part = {"function": function, **extra}
    if index is not None:
        part["index"] = index
    if id:
        part["id"] = id
    return {"tool_calls": [part]}


def play(*chunks, host="api.groq.com", notes=None, size=None):
    """Run chunks through, and rebuild the message as an Anthropic client would."""
    stream = Stream(host, notes or Notes())
    raw = b"".join(chunks)
    pieces = [raw[i : i + size] for i in range(0, len(raw), size)] if size else chunks
    out = b"".join(stream.feed(piece) for piece in pieces) + stream.end()
    events = [json.loads(e.split(b"data: ", 1)[1]) for e in out.split(b"\n\n") if e]
    blocks, open_block = [], None
    for event in events:
        match event["type"]:
            case "content_block_start":
                assert open_block is None and event["index"] == len(blocks)
                open_block = event["index"]
                blocks.append({**event["content_block"], "json": ""})
            case "content_block_delta":
                assert event["index"] == open_block
                delta = event["delta"]
                if delta["type"] == "text_delta":
                    blocks[-1]["text"] += delta["text"]
                else:
                    blocks[-1]["json"] += delta["partial_json"]
            case "content_block_stop":
                assert event["index"] == open_block
                open_block = None
    assert open_block is None or events[-1]["type"] == "error"
    for block in blocks:
        partial = block.pop("json")
        if block["type"] == "tool_use":
            block["input"] = json.loads(partial or "{}")
    return events, blocks


# --- requests ---


def test_a_whole_tool_conversation():
    out = ask(
        [
            {"role": "user", "content": "hi"},
            {
                "role": "assistant",
                "content": [
                    {"type": "thinking", "thinking": "hmm", "signature": "s"},
                    {"type": "text", "text": "Looking."},
                    {"type": "tool_use", "id": "toolu_1", "name": "Read", "input": {"p": "é"}},
                    {"type": "tool_use", "id": "toolu_2", "name": "Read", "input": {}},
                ],
            },
            {
                "role": "user",
                "content": [
                    {"type": "tool_result", "tool_use_id": "toolu_1", "content": "one"},
                    {
                        "type": "tool_result",
                        "tool_use_id": "toolu_2",
                        "is_error": True,
                        "content": [{"type": "text", "text": "gone"}],
                    },
                    {"type": "text", "text": "and now?"},
                ],
            },
            {"role": "system", "content": "The date changed."},
        ],
        system=[{"type": "text", "text": "Be brief.", "cache_control": {"type": "ephemeral"}}],
        tools=[{"name": "Read", "description": "d", "input_schema": {"type": "object"}}],
        tool_choice={"type": "any", "disable_parallel_tool_use": True},
        stop_sequences=["END"],
        stream=True,
        thinking={"type": "adaptive"},
        metadata={"user_id": "x"},
    )
    roles = [m["role"] for m in out["messages"]]
    assert roles == ["system", "user", "assistant", "tool", "tool", "user", "user"]
    assistant = out["messages"][2]
    assert assistant["content"] == "Looking." and "hmm" not in json.dumps(out)
    assert [c["id"] for c in assistant["tool_calls"]] == ["toolu_1", "toolu_2"]
    assert json.loads(assistant["tool_calls"][0]["function"]["arguments"]) == {"p": "é"}
    assert out["messages"][4]["content"] == "Error: gone"
    assert out["tool_choice"] == "required" and out["parallel_tool_calls"] is False
    assert out["stop"] == ["END"] and out["stream_options"] == {"include_usage": True}
    assert out["max_tokens"] == 100 and not {"thinking", "metadata", "system"} & out.keys()


def test_images_are_passed_on_even_from_a_tool():
    image = {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "QQ"}}
    result = {"type": "tool_result", "tool_use_id": "t", "content": [image]}
    out = ask([{"role": "user", "content": [result]}])
    tool, user = out["messages"]
    assert tool["role"] == "tool" and "next message" in tool["content"]
    assert user["content"][0]["image_url"]["url"] == "data:image/png;base64,QQ"


def test_provider_quirks():
    history = [
        {"role": "assistant", "content": [{"type": "tool_use", "id": "toolu_1", "name": "f"}]}
    ]
    assert "max_completion_tokens" in ask([], host="api.openai.com")
    assert "max_tokens" not in ask([], max_tokens=64_000)
    mistral = ask(history, host="api.mistral.ai", stream=True)
    assert len(mistral["messages"][0]["tool_calls"][0]["id"]) == 9
    assert "stream_options" not in mistral


@pytest.mark.parametrize(
    "body",
    [
        {"tools": [{"type": "web_search_20250305", "name": "web_search"}], "messages": []},
        {"messages": [{"role": "user", "content": [{"type": "document", "source": {}}]}]},
    ],
)
def test_what_cannot_be_translated_is_named(body):
    assert translate.blocker(body)
    assert translate.blocker({"messages": [{"role": "user", "content": "hi"}]}) is None


# --- replies ---

USAGE = {
    "prompt_tokens": 100,
    "completion_tokens": 7,
    "prompt_tokens_details": {"cached_tokens": 80},
}
TEXT = [
    chunk({"role": "assistant", "content": ""}),
    chunk({"content": "Hel"}),
    chunk({"content": "lo ☕"}),
    chunk(finish="stop"),
    f"data: {json.dumps({'choices': [], 'usage': USAGE})}\n\n".encode(),
    b"data: [DONE]\n\n",
]


@pytest.mark.parametrize("size", [None, 1, 7, 64])
def test_text_split_anywhere(size):
    events, blocks = play(*TEXT, size=size)
    assert blocks == [{"type": "text", "text": "Hello ☕"}]
    assert [events[0]["type"], events[-1]["type"]] == ["message_start", "message_stop"]
    last = events[-2]
    assert last["delta"]["stop_reason"] == "end_turn"
    assert (last["usage"]["input_tokens"], last["usage"]["cache_read_input_tokens"]) == (20, 80)
    assert last["usage"]["output_tokens"] == 7


@pytest.mark.parametrize("size", [None, 1, 50])
def test_parallel_tool_calls_with_mixed_fragments(size):
    events, blocks = play(
        chunk({"content": "ok"}),
        chunk(call(0, "a", "Read", "")),
        chunk(call(0, arguments='{"p":')),
        chunk(call(1, "b", "Grep", '{"q"')),
        chunk(call(0, arguments='"x"}')),
        chunk(call(1, arguments=':"y"}')),
        chunk(finish="tool_calls"),
        b"data: [DONE]\n\n",
        size=size,
    )
    assert [(b["type"], b.get("name"), b.get("input")) for b in blocks] == [
        ("text", None, None),
        ("tool_use", "Read", {"p": "x"}),
        ("tool_use", "Grep", {"q": "y"}),
    ]
    assert events[-2]["delta"]["stop_reason"] == "tool_use"


@pytest.mark.parametrize("index", [0, None])
def test_calls_that_are_all_numbered_alike(index):
    """Ollama has sent index 0 for each, and Gemini none at all."""
    _, blocks = play(
        chunk(call(index, "a", "Read", '{"p":1}')),
        chunk(call(index, "b", "Read", '{"p":2}')),
        chunk(finish="stop"),
    )
    assert [b["input"] for b in blocks] == [{"p": 1}, {"p": 2}]
    assert len({b["id"] for b in blocks}) == 2


def test_gemini_signatures_come_back():
    notes = Notes()
    signed = {"google": {"thought_signature": "sig"}}
    _, blocks = play(
        chunk(call(None, "a", "Read", "{}", extra_content=signed)),
        chunk(finish="stop"),
        host=GEMINI,
        notes=notes,
    )
    history = [{"role": "assistant", "content": blocks}]
    assert ask(history, GEMINI, notes)["messages"][0]["tool_calls"][0]["extra_content"] == signed
    # Another model's call has no signature, so Google's stand-in is used. Others get neither.
    stand_in = ask(history, GEMINI)["messages"][0]["tool_calls"][0]["extra_content"]
    assert stand_in["google"]["thought_signature"].startswith("skip_")
    assert "extra_content" not in ask(history, notes=notes)["messages"][0]["tool_calls"][0]


def test_reasoning_keeps_the_connection_alive_but_is_not_shown():
    events, blocks = play(
        chunk({"reasoning_content": "secret thoughts"}),
        chunk({"content": "42"}),
        chunk(finish="stop"),
    )
    assert events[1]["type"] == "ping" and blocks == [{"type": "text", "text": "42"}]
    assert "secret" not in json.dumps(events)


@pytest.mark.parametrize(
    ("chunks", "message"),
    [
        ([chunk({"content": "half"})], "dropped the connection"),
        ([b'data: {"error": {"message": "overloaded"}}\n\n'], "overloaded"),
        ([], "dropped the connection"),
        ([b"data: [DONE]\n\n"], "empty reply"),
    ],
)
def test_a_broken_stream_is_reported_not_hidden(chunks, message):
    events, _ = play(*chunks)
    assert events[-1]["type"] == "error" and message in events[-1]["error"]["message"]


def test_a_reply_at_the_length_limit_says_so():
    events, _ = play(chunk({"content": "x"}), chunk(finish="length"))
    assert events[-2]["delta"]["stop_reason"] == "max_tokens"


def test_a_reply_in_one_piece():
    function = {"name": "Read", "arguments": '{"p": 1}'}
    message = {"content": "ok", "tool_calls": [{"id": "x", "function": function}]}
    data = {"model": "llama", "choices": [{"message": message, "finish_reason": "stop"}]}
    out = json.loads(translate.reply(json.dumps({**data, "usage": USAGE}).encode(), "h", Notes()))
    assert [b["type"] for b in out["content"]] == ["text", "tool_use"]
    assert out["content"][1]["input"] == {"p": 1} and out["stop_reason"] == "tool_use"
    for bad in (b"<html>", b"{}", b"[]", b'{"choices": []}'):
        with pytest.raises(ValueError):
            translate.reply(bad, "h", Notes())


@pytest.mark.parametrize(
    ("status", "body", "kind", "text"),
    [
        (429, b'{"error": {"message": "slow down"}}', "rate_limit_error", "slow down"),
        (400, b'[{"error": {"message": "bad key"}}]', "invalid_request_error", "bad key"),
        (403, b'{"detail": "no"}', "permission_error", "no"),
        (500, b"<html>oops</html>", "api_error", "oops"),
        (
            400,
            b'{"error": "maximum context length is 8192"}',
            "invalid_request_error",
            "prompt is too long",
        ),
        (503, b"", "api_error", "503"),
    ],
)
def test_errors_keep_their_meaning(status, body, kind, text):
    out = json.loads(translate.error(status, body))
    assert (
        out["type"] == "error" and out["error"]["type"] == kind and text in out["error"]["message"]
    )
