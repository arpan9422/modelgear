from __future__ import annotations

import json
import time
from types import SimpleNamespace

import httpx
import keyring
import pytest

from modelgear.app import create_app
from modelgear.chat.routes import Message, rebuild
from modelgear.chat.tools import TOOLS, ToolError, Workspace, calculate, run_tool
from modelgear.config import Config, home
from modelgear.security import COOKIE, cookie_value, login_codes
from tests.conftest import KEY, TOKEN, serve
from tests.mock_provider import MockProvider, Reply, message_events, sse
from tests.test_config_and_cli import MemoryKeyring

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"

KEY_PATH = "/ui/api/providers/anthropic/key"


@pytest.fixture
def site():
    before = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    provider = MockProvider()
    keys = {"anthropic": KEY}
    with serve(provider) as upstream:
        config = Config.model_validate({"providers": {"anthropic": {"base_url": upstream}}})
        app = create_app(config, token=TOKEN, keys=keys)
        with serve(app) as url:
            with httpx.Client(base_url=url, timeout=15, verify=False) as client:
                client.cookies.set(COOKIE, cookie_value(TOKEN))
                client.headers["origin"] = url
                yield SimpleNamespace(provider=provider, client=client, url=url, keys=keys)
    keyring.set_keyring(before)


def user(text):
    return {"id": "u", "role": "user", "parts": [{"type": "text", "text": text}]}


def events(response) -> list[dict]:
    lines = [line[6:] for line in response.text.split("\n\n") if line.startswith("data: ")]
    assert lines[-1] == "[DONE]"
    return [json.loads(line) for line in lines[:-1]]


def ask(site, text, *, id="c1", mode="auto", before=()):
    body = {"id": id, "messages": [*before, user(text)], "mode": mode, "trigger": "submit-message"}
    return site.client.post("/ui/api/chat", json=body)


def script(*replies):
    """Answer each model call with the next list of blocks."""
    queue = list(replies)
    return lambda request: Reply.stream(message_events(queue.pop(0), request.json["model"]))


def text_of(found) -> str:
    return "".join(e["delta"] for e in found if e["type"] == "text-delta")


def test_a_tool_round_trip_goes_through_the_router(site):
    call = {"type": "tool_use", "id": "t1", "name": "calculate", "input": {"expression": "6*7"}}
    site.provider.respond = script(
        [{"type": "text", "text": "Let me see."}, call], [{"type": "text", "text": "It is 42."}]
    )
    found = events(ask(site, "what is 6 times 7?"))

    assert text_of(found) == "Let me see.It is 42."
    kinds = [e["type"] for e in found]
    assert kinds.index("tool-input-available") < kinds.index("tool-output-available")
    output = next(e for e in found if e["type"] == "tool-output-available")
    assert (output["toolCallId"], output["output"]) == ("t1", "42")
    assert kinds[0] == "start" and kinds[-1] == "finish"

    first, second = (r.json for r in site.provider.requests)
    assert first["model"] == second["model"] == HAIKU  # a small task, on one model throughout
    assert [m["role"] for m in second["messages"]] == ["user", "assistant", "user"]
    assert second["messages"][1]["content"][1] == call
    assert second["messages"][2]["content"][0]["content"] == "42"
    assert not any(k.startswith("x-modelgear") for k, _ in site.provider.requests[0].headers)

    route = [e["data"] for e in found if e["type"] == "data-route"][-1]
    assert (route["tier"], route["model"]) == ("light", HAIKU)
    assert "reading" in route["reason"] or "same task" in route["reason"]
    assert (route["input"], route["cached"], route["output"]) == (4312, 4000, 42)


def test_the_route_shown_is_the_one_in_the_history(site):
    route = next(e for e in events(ask(site, "design a schema")) if e["type"] == "data-route")
    deadline = time.monotonic() + 5
    while not (rows := site.client.get("/ui/api/requests").json()):
        assert time.monotonic() < deadline
        time.sleep(0.02)
    assert str(rows[0]["id"]) == route["data"]["request"]
    assert rows[0]["reason"] == route["data"]["reason"]


@pytest.mark.parametrize(("mode", "model"), [("heavy", OPUS), ("light", HAIKU)])
def test_the_switch_overrides_the_router(site, mode, model):
    ask(site, "design a schema" if mode == "light" else "what is this?", mode=mode)
    assert site.provider.requests[-1].json["model"] == model


def test_going_back_to_auto(site):
    ask(site, "design a schema", mode="light")
    ask(site, "design another", mode="auto")
    assert [r.json["model"] for r in site.provider.requests] == [HAIKU, OPUS]


def test_later_messages_include_the_earlier_ones_unchanged(site):
    ask(site, "design a")
    ask(site, "design b")
    first, second = (r.json["messages"] for r in site.provider.requests)
    del first[0]["content"][0]["cache_control"]
    assert second[0] == first[0]
    assert [m["role"] for m in second] == ["user", "assistant", "user"]


def test_a_failed_message_leaves_no_trace(site):
    site.provider.respond = lambda r: Reply.json({"error": {"message": "slow down"}}, status=429)
    found = events(ask(site, "design a"))
    assert found[-1]["type"] == "error"
    assert "limit" in found[-1]["errorText"] and "slow down" in found[-1]["errorText"]
    site.provider.respond = script([{"type": "text", "text": "ok"}])
    ask(site, "design b")
    (only,) = site.provider.requests[-1].json["messages"]
    assert only["content"][0]["text"] == "design b"


def test_the_provider_s_real_reason_is_shown(site):
    body = {"error": {"message": "Provider returned error"}, "metadata": {"raw": "model is busy"}}
    site.provider.respond = lambda r: Reply.json(body, status=429)
    assert "(model is busy)" in events(ask(site, "design a"))[-1]["errorText"]


def test_failing_after_a_tool_keeps_the_roles_alternating(site):
    call = {"type": "tool_use", "id": "t1", "name": "current_time", "input": {}}
    first = Reply.stream(message_events([call]))
    replies = [first, Reply.json({}, status=500), Reply.stream(message_events([]))]
    site.provider.respond = lambda r: replies.pop(0)
    assert events(ask(site, "design a"))[-1]["type"] == "error"
    assert "empty reply" in events(ask(site, "design b"))[-1]["errorText"]
    messages = site.provider.requests[-1].json["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant", "user"]
    assert [b["type"] for b in messages[-1]["content"]] == ["tool_result", "text"]


def test_a_reply_cut_short_is_reported(site):
    chunks = message_events([{"type": "text", "text": "half"}])[:3]
    site.provider.respond = lambda r: Reply.stream(chunks, drop=True)
    found = events(ask(site, "design a"))
    assert text_of(found) == "half" and found[-1]["type"] == "error"


def test_a_refused_light_model_is_shown_as_heavy(site):
    def respond(request):
        if request.json["model"] == HAIKU:
            return Reply.json({}, status=400)
        return Reply.stream(message_events([{"type": "text", "text": "ok"}]))

    site.provider.respond = respond
    route = next(e for e in events(ask(site, "what is this?")) if e["type"] == "data-route")
    assert route["data"]["tier"] == "heavy" and "error 400" in route["data"]["reason"]


def test_thinking_is_shown_and_sent_back_exactly(site):
    thinking = [
        {"type": "content_block_start", "index": 0}
        | {"content_block": {"type": "thinking", "thinking": "", "signature": ""}},
        {"type": "content_block_delta", "index": 0}
        | {"delta": {"type": "thinking_delta", "thinking": "hmm"}},
        {"type": "content_block_delta", "index": 0}
        | {"delta": {"type": "signature_delta", "signature": "c2ln"}},
        {"type": "content_block_stop", "index": 0},
    ]
    chunks = message_events([{"type": "text", "text": "ok"}])
    chunks[1:1] = [sse(e["type"], e) for e in thinking]
    site.provider.respond = lambda r: Reply.stream(chunks)
    found = events(ask(site, "design a"))
    assert "".join(e["delta"] for e in found if e["type"] == "reasoning-delta") == "hmm"
    ask(site, "design b")
    sent = site.provider.requests[-1].json["messages"][1]["content"]
    assert sent[0] == {"type": "thinking", "thinking": "hmm", "signature": "c2ln"}


def test_stopping_the_page_stops_the_model(site):
    chunks = message_events([{"type": "text", "text": "slow"}])
    site.provider.respond = lambda r: Reply.stream(chunks, delay=1.5)
    body = {"id": "c1", "messages": [user("design a")], "mode": "auto"}
    with site.client.stream("POST", "/ui/api/chat", json=body) as response:
        stream = response.iter_raw()  # kept, because dropping it closes the connection
        next(stream)
        deadline = time.monotonic() + 5
        while not site.provider.requests:
            assert time.monotonic() < deadline
            time.sleep(0.02)
        assert ask(site, "design b").status_code == 409
    deadline = time.monotonic() + 5
    while not site.provider.disconnects:
        assert time.monotonic() < deadline, "the model call kept running"
        time.sleep(0.02)
    site.provider.respond = script([{"type": "text", "text": "ok"}])
    assert text_of(events(ask(site, "design c"))) == "ok"


def test_a_restart_carries_on_from_what_the_page_has(site):
    reply = {"id": "a", "role": "assistant", "parts": [{"type": "text", "text": "hello"}]}
    ask(site, "design it", before=[user("hi"), reply])
    messages = site.provider.requests[-1].json["messages"]
    assert [m["content"][0]["text"] for m in messages] == ["hi", "hello", "design it"]


def test_rebuilt_history_is_always_valid():
    def message(role, text):
        return Message.model_validate({"role": role, "parts": [{"type": "text", "text": text}]})

    history = rebuild(
        [message("assistant", "a"), message("user", "b"), message("user", "c")]
        + [message("assistant", ""), message("assistant", "d"), message("user", "unanswered")]
    )
    assert [m["role"] for m in history] == ["user", "assistant"]
    assert len(history[0]["content"]) == 2


# --- who may use the page ---


def test_the_page_needs_signing_in(site):
    stranger = httpx.Client(base_url=site.url, verify=False)
    assert stranger.get("/ui/api/state").status_code == 401
    assert stranger.get("/login?code=wrong").headers.get("set-cookie") is None
    cookie = stranger.get(f"/login?code={login_codes(TOKEN)[0]}").headers["set-cookie"]
    assert "HttpOnly" in cookie and "samesite=strict" in cookie.lower()
    assert TOKEN not in cookie
    assert stranger.get("/ui/api/state").status_code == 200


@pytest.mark.parametrize("origin", ["http://localhost:3000", "http://127.0.0.1:1", None])
def test_other_local_pages_cannot_use_the_cookie(site, origin):
    del site.client.headers["origin"]
    headers = {"origin": origin} if origin else {}
    r = site.client.put(KEY_PATH, json={"key": "sk-attacker"}, headers=headers)
    assert r.status_code == 403
    assert site.keys["anthropic"] == KEY


def test_the_cookie_does_not_open_the_proxy(site):
    assert site.client.get("/v1/models").status_code == 401


def test_assets_cannot_reach_other_files(site):
    for path in ("/assets/..%2findex.html", "/assets/..%5c..%5croutes.py", "/assets/%2e%2e"):
        assert site.client.get(path).status_code == 404


def test_the_page_may_not_load_anything_from_elsewhere(site):
    response = site.client.get("/")
    if response.status_code == 200:
        policy = response.headers["content-security-policy"]
        assert "default-src 'self'" in policy and "connect-src 'self'" in policy
        assert "http" not in policy


def test_a_saved_key_is_used_at_once_and_never_shown(site):
    assert site.client.delete(KEY_PATH).status_code == 200
    assert site.client.get("/ui/api/state").json()["providers"][0]["keySource"] is None
    assert ask(site, "hi").status_code == 401
    assert site.client.put(KEY_PATH, json={"key": "sk-new-secret"}).status_code == 200
    ask(site, "hi")
    assert site.provider.requests[-1].header("x-api-key") == "sk-new-secret"
    assert "sk-new-secret" not in site.client.get("/ui/api/state").text
    refused = site.client.put(KEY_PATH, json={"key": "sk-ant-oat01-x"})
    assert refused.status_code == 400 and "subscription" in refused.text


# --- tools ---


@pytest.mark.parametrize(
    ("expression", "answer"),
    [("(1499*12)*1.18", "21225.84"), ("2**10", "1024"), ("sqrt(16)", "4.0"), ("-7 // 2", "-4")],
)
def test_calculate(expression, answer):
    assert calculate(expression) == answer


@pytest.mark.parametrize(
    "expression",
    ["__import__('os').system('dir')", "().__class__", "9**9**9", "1/0", "open('x')", "'a'*9", ""]
    + ["[1][0]", "x", "True", "10**1000**1000", "(-8)**0.5 < 1", "sqrt(-1)", "f(" * 90],
)
def test_calculate_refuses_everything_else(expression):
    with pytest.raises(ToolError):
        calculate(expression)


def test_files_stay_in_their_folder(tmp_path):
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    space = Workspace(tmp_path / "files")
    assert space.list_files() == "The folder is empty."
    space.write_file("notes/a.md", "नमस्ते")
    assert space.read_file("notes/a.md") == "नमस्ते"
    assert "notes/a.md" in space.list_files()
    for name in ("../secret.txt", "a/../../secret.txt", str(outside), "x.txt:stream", "", "."):
        with pytest.raises(ToolError):
            space.read_file(name)
        with pytest.raises(ToolError):
            space.write_file(name, "x")
    assert outside.read_text() == "secret"


@pytest.mark.parametrize(
    ("name", "arguments"),
    [("shell", {}), ("read_file", {}), ("read_file", {"name": 3}), ("current_time", {"x": "1"})]
    + [("calculate", "1+1"), ("read_file", {"name": "missing.txt"})],
)
def test_bad_tool_calls_are_explained_not_raised(tmp_path, name, arguments):
    with pytest.raises(ToolError):
        run_tool(name, arguments, Workspace(tmp_path / "files"))


def test_every_tool_works(tmp_path):
    space = Workspace(tmp_path / "files")
    samples = {"expression": "1+1", "name": "a.txt", "content": "hi"}
    for tool in sorted(TOOLS, key=lambda t: t["name"] != "write_file"):
        fields = tool["input_schema"]["required"]
        assert run_tool(tool["name"], {f: samples[f] for f in fields}, space)


def test_chat_text_is_not_saved(site):
    ask(site, "what is zebra-secret?")
    time.sleep(0.2)
    for file in home().rglob("*"):
        if file.is_file():
            assert b"zebra" not in file.read_bytes()
