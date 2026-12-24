"""Several providers at once: groups, fallback, resting models, task groups and the control page."""

from __future__ import annotations

import itertools
import json
import time
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import numpy as np
import pytest

from modelgear.app import create_app
from modelgear.classifier import Guess, by_words
from modelgear.config import Config, Target, TaskGroup, home, load_config
from modelgear.health import Health
from modelgear.security import COOKIE, cookie_value
from modelgear.tasks import TaskMatcher, script
from tests.conftest import TOKEN, serve
from tests.mock_provider import MockProvider, Reply, message_events
from tests.test_translate import TEXT

OPUS = "claude-opus-5-5"


def openai_reply(request):
    if request.path.endswith("/models"):
        rows = [{"id": "models/big"}, {"id": "small"}, {"id": "text-embedding-3"}]
        return Reply.json({"data": rows})
    if request.json.get("stream"):
        return Reply.stream(TEXT)
    message = {"role": "assistant", "content": "Hello"}
    return Reply.json({"model": "m", "choices": [{"message": message, "finish_reason": "stop"}]})


@contextmanager
def network(groups, *, tasks=None, keys=None, classify=by_words, images=None, **providers):
    """Any number of fake providers behind one modelgear."""
    urls, stack = {}, []
    try:
        for name, provider in providers.items():
            server = serve(provider)
            urls[name] = server.__enter__()
            stack.append(server)
        settings = {
            name: {"base_url": url + "/v1", "format": "openai"}
            if name[0] == "o"
            else {"base_url": url}
            for name, url in urls.items()
        }
        config = Config.model_validate(
            {
                "providers": settings,
                "groups": {
                    n: g if isinstance(g, dict) else {"models": g} for n, g in groups.items()
                },
                "tasks": tasks or {},
                "images": images or {},
            }
        )
        keys = dict.fromkeys(providers, "key-for-tests") if keys is None else keys
        app = create_app(config, token=TOKEN, keys=keys, classify=classify)
        with serve(app) as url:
            cookies = {COOKIE: cookie_value(TOKEN)}
            headers = {"x-api-key": TOKEN, "origin": url}
            with httpx.Client(
                base_url=url, headers=headers, cookies=cookies, timeout=15, verify=False
            ) as client:
                yield SimpleNamespace(client=client, app=app, url=url, **providers)
    finally:
        for server in reversed(stack):
            server.__exit__(None, None, None)


TASKS = itertools.count()  # a clock can give two quick requests the same time


def send(net, text="what is this?", session="s", stream=False, **body):
    headers = {"x-modelgear-kind": "main", "x-modelgear-session": session}
    headers["x-modelgear-task"] = f"{session}-{next(TASKS)}"
    messages = body.pop("messages", [{"role": "user", "content": text}])
    data = {"model": OPUS, "max_tokens": 50, "messages": messages, "stream": stream, **body}
    return net.client.post("/v1/messages", json=data, headers=headers)


def broken(status, **headers):
    return MockProvider(lambda r: Reply.json({"error": {"message": "no"}}, status, headers))


def where(reply):
    head = reply.headers
    return head["x-modelgear-tier"], head["x-modelgear-provider"], head["x-modelgear-model"]


# --- fallback ---


def test_an_openai_provider_answers_an_anthropic_request():
    with network(
        {"heavy": ["a/big"], "light": ["o/small"]}, a=MockProvider(), o=MockProvider(openai_reply)
    ) as net:
        reply = send(net, stream=True)
        assert where(reply) == ("light", "o", "small")
        assert reply.headers["content-type"] == "text/event-stream"
        assert "Hel" in reply.text and reply.text.rstrip().endswith('{"type": "message_stop"}')
        (seen,) = net.o.requests
        assert seen.path == "/v1/chat/completions" and seen.json["model"] == "small"
        assert seen.header("authorization") == "Bearer key-for-tests"
        assert seen.header("x-modelgear-kind") is None and seen.header("x-api-key") is None
        whole = send(net, session="two").json()
        assert whole["content"] == [{"type": "text", "text": "Hello"}]
        rows = wait_for(net, 2)
        assert rows[1]["provider"] == "o" and rows[1]["output"] == 7 and rows[1]["complete"]


def wait_for(net, count):
    for _ in range(100):
        rows = net.client.get("/ui/api/requests").json()
        if len(rows) >= count:
            return rows
        time.sleep(0.02)
    raise AssertionError("requests were not saved")


@pytest.mark.parametrize("status", [400, 401, 404, 429, 500, 529])
def test_the_next_model_in_the_group_answers(status):
    groups = {"heavy": ["a/big"], "light": ["b/small", "o/small"]}
    with network(groups, a=MockProvider(), b=broken(status), o=MockProvider(openai_reply)) as net:
        reply = send(net)
        assert reply.status_code == 200 and where(reply) == ("light", "o", "small")
        assert f"error%20{status}" in reply.headers["x-modelgear-reason"]
        assert not net.a.requests


def test_when_a_whole_group_fails_heavy_answers_and_keeps_the_task():
    groups = {"heavy": ["a/big"], "light": ["b/small", "c/small"]}
    with network(groups, a=MockProvider(), b=broken(500), c=broken(429)) as net:
        assert where(send(net)) == ("heavy", "a", "big")
        (row,) = wait_for(net, 1)
        assert (row["tier"], row["provider"], row["refused"]) == ("heavy", "a", 500)


def test_a_provider_that_is_down_is_skipped_and_then_rested():
    groups = {"heavy": ["a/big"], "light": ["b/small", "b/other", "o/small"]}
    with network(groups, a=MockProvider(), b=MockProvider(), o=MockProvider(openai_reply)) as net:
        provider = net.app.state.router.config.providers["b"]
        object.__setattr__(provider, "base_url", "http://127.0.0.1:9")
        reply = send(net)
        assert (
            where(reply)[1] == "o"
            and "could%20not%20be%20reached" in reply.headers["x-modelgear-reason"]
        )
        started = time.monotonic()
        assert where(send(net, session="two"))[1] == "o"
        assert time.monotonic() - started < 1  # not tried again so soon
        light = net.client.get("/ui/api/state").json()["groups"][1]
        assert [bool(m["resting"]) for m in light["models"]] == [True, True, False]


def test_a_bad_heavy_request_is_not_repeated_elsewhere():
    """The agent needs this error, for example to shorten the chat."""
    groups = {"heavy": ["a/big", "b/big"], "light": ["a/small"]}
    with network(groups, a=broken(400), b=MockProvider()) as net:
        assert send(net, "design a compiler").status_code == 400
        assert not net.b.requests


def test_heavy_models_back_each_other_up_and_the_last_error_is_shown():
    groups = {"heavy": ["a/big", "o/big"], "light": ["a/small"]}
    slow = MockProvider(
        lambda r: Reply.json({"error": {"message": "full"}}, 429, {"retry-after": "7"})
    )
    with network(groups, a=broken(500), o=slow) as net:
        reply = send(net, "design a compiler")
        assert reply.status_code == 429 and reply.headers["retry-after"] == "7"
        assert reply.json()["error"] == {"type": "rate_limit_error", "message": "full"}
        heavy = net.client.get("/ui/api/state").json()["groups"][0]
        assert heavy["models"][1]["resting"]["seconds"] <= 7


def test_providers_without_a_key_are_passed_over():
    groups = {"heavy": ["a/big"], "light": ["b/small", "a/small"]}
    with network(groups, keys={"a": "key-for-tests"}, a=MockProvider(), b=MockProvider()) as net:
        assert where(send(net)) == ("light", "a", "small")
    with network(groups, keys={}, a=MockProvider(), b=MockProvider()) as net:
        reply = send(net)
        assert reply.status_code == 401 and "No API key" in reply.json()["error"]["message"]


def test_what_no_model_can_take_is_explained():
    groups = {"heavy": ["o/big"], "light": ["o/small"]}
    search = [{"type": "web_search_20250305", "name": "web_search"}]
    with network(groups, o=MockProvider(openai_reply)) as net:
        reply = send(net, tools=search)
        assert reply.status_code == 400 and "web_search" in reply.json()["error"]["message"]
        count = net.client.post("/v1/messages/count_tokens", json={"model": OPUS, "messages": []})
        assert count.json()["input_tokens"] > 0
        assert net.client.get("/v1/models").json()["data"][0]["id"] == "o/big"


def test_an_agents_own_small_requests_use_the_light_group():
    groups = {"heavy": ["a/big"], "light": ["a/small"]}
    with network(groups, a=MockProvider()) as net:
        send(net, "design a compiler", model="claude-haiku-5-5")
        assert net.a.requests[0].json["model"] == "small"


def test_thinking_signed_elsewhere_is_left_out():
    def thinker(request):
        events = message_events([{"type": "text", "text": "hi"}])
        delta = {"type": "signature_delta", "signature": "from-b"}
        data = {"type": "content_block_delta", "index": 0, "delta": delta}
        signed = f"event: content_block_delta\ndata: {json.dumps(data)}\n\n".encode()
        return Reply.stream([*events[:2], signed, *events[2:]])

    def thought(signature):
        return {"type": "thinking", "thinking": "x", "signature": signature}

    groups = {"heavy": ["a/big"], "light": ["b/small"]}
    with network(groups, a=MockProvider(), b=MockProvider(thinker)) as net:
        assert where(send(net, stream=True))[1] == "b"
        wait_for(net, 1)
        said = [thought("from-b"), thought("from-a"), {"type": "text", "text": "hi"}]
        history = [
            {"role": "user", "content": "what is this?"},
            {"role": "assistant", "content": said},
            {"role": "user", "content": "design a compiler"},
        ]
        send(net, messages=history)
        kept = net.a.requests[0].json["messages"][1]["content"]
        assert [b.get("signature") for b in kept] == ["from-a", None]


# --- taking turns ---


def test_conversations_take_turns_and_then_stay_put():
    groups = {"heavy": ["a/big"], "light": {"models": ["a/one", "b/two"], "use": "turns"}}
    with network(groups, a=MockProvider(), b=MockProvider()) as net:
        models = [where(send(net, session=s))[2] for s in ("s1", "s2", "s3", "s1", "s2", "s3")]
        assert models == ["one", "two", "one", "one", "two", "one"]


def test_resting():
    now = [100.0]
    health = Health(clock=lambda: now[0])
    one, two = Target("a", "one"), Target("a", "two")
    health.failed(one, 429, "20")
    assert health.order([one, two]) == [two, one]
    now[0] += 21
    assert health.order([one, two]) == [one, two]
    health.failed(one, 400)
    assert health.rest(one) is None
    health.failed(one, 401)
    assert health.rest(two)  # a refused key stops the whole provider
    health.worked(two)
    assert health.rest(one) is None


# --- task groups ---


class Judge:
    """Embeds a text as counts of a few words, which is enough to test the plumbing."""

    status, near, center = "trained", 0.35, np.zeros(3)

    def embed(self, text):
        return np.array([text.lower().count(w) for w in ("solve", "email", "sql")], float)

    def __call__(self, text):
        return by_words(text)


def matcher(**tasks):
    found = TaskMatcher(Judge())
    found.configure({n: TaskGroup(examples=e, group="light") for n, e in tasks.items()})
    return found


def test_messages_match_the_closest_examples():
    match = matcher(maths=["solve this"], mail=["an email"], hindi=["नमस्ते, मदद चाहिए"])
    assert match("solve x + 1").task == "maths"
    assert match("email my boss").task == "mail"
    assert match("मुझे यह समझाओ").task == "hindi"
    assert match("这个函数做什么") is None and match("") is None


def test_matching_waits_for_the_language_model():
    match = matcher(maths=["solve this"], hindi=["नमस्ते"])
    match.classifier = by_words
    assert match("solve x") is None and match("मदद").task == "hindi"


def test_which_letters_a_text_uses():
    assert script("मुझे React में मदद चाहिए") == "DEVANAGARI"
    assert script("fix the naïve café code") is None and script("123") is None


def test_a_task_group_sends_its_messages_to_its_models():
    groups = {"heavy": ["a/big"], "light": ["a/small"], "maths": ["b/prover"]}
    tasks = {"sums": {"examples": ["solve this equation"], "group": "maths"}}
    with network(groups, tasks=tasks, classify=Judge(), a=MockProvider(), b=MockProvider()) as net:
        reply = send(net, "solve why this proof fails")
        assert where(reply) == ("maths", "b", "prover")
        assert "sums" in reply.headers["x-modelgear-reason"]
        assert where(send(net, "yes, go ahead"))[0] == "maths"
        assert where(send(net, "design a compiler"))[0] == "heavy"
        assert where(send(net, "solve it: drop table users", session="x"))[0] == "heavy"


# --- the control page ---


def test_connect_use_and_remove_a_provider(monkeypatch):
    saved = {}
    monkeypatch.setattr("modelgear.control.save_key", saved.__setitem__)
    monkeypatch.setattr("modelgear.control.delete_key", lambda name: saved.pop(name, None))
    monkeypatch.setattr(
        "modelgear.control.find_key",
        lambda n, c: (saved[n], "system keychain") if n in saved else None,
    )
    new = MockProvider(openai_reply)
    with (
        serve(new) as url,
        network({"heavy": ["a/big"], "light": ["a/small"]}, a=MockProvider()) as net,
    ):
        api = net.client
        body = {"name": "mine", "base_url": url + "/v1", "key": "sk-very-secret"}
        added = api.post("/ui/api/providers", json=body)
        assert added.status_code == 200 and "sk-very-secret" not in added.text
        assert added.json()["providers"][1]["ready"] and saved == {"mine": "sk-very-secret"}
        assert api.post("/ui/api/providers", json=body).status_code == 400
        names = api.get("/ui/api/providers/mine/models").json()["models"]
        assert [m["id"] for m in names] == ["big", "small"]  # no embedding model
        # OpenRouter would list only Claude models if it saw this header.
        assert "anthropic-version" not in new.requests[-1].headers
        assert api.post("/ui/api/test", json={"target": "mine/small"}).json()["ok"]

        assert api.put("/ui/api/groups/light", json={"models": ["mine/small"]}).status_code == 200
        assert where(send(net)) == ("light", "mine", "small")  # without a restart
        assert load_config().groups["light"].models == ["mine/small"]
        assert "sk-very-secret" not in (home() / "config.yaml").read_text()

        only = api.delete("/ui/api/providers/mine")
        assert only.status_code == 400 and "light" in only.json()["error"]["message"]
        api.put("/ui/api/groups/light", json={"models": ["mine/small", "a/small"]})
        assert api.delete("/ui/api/providers/mine").status_code == 200 and not saved
        assert load_config().groups["light"].models == ["a/small"]


def test_groups_and_tasks_can_be_changed():
    groups = {"heavy": ["a/big"], "light": ["a/small"]}
    with network(groups, classify=Judge(), a=MockProvider()) as net:
        api = net.client
        assert api.put("/ui/api/groups/maths", json={"models": ["a/m"], "use": "turns"}).is_success
        task = {"examples": ["solve this", " solve this ", ""], "group": "maths"}
        state = api.put("/ui/api/tasks/sums", json=task).json()
        assert state["tasks"] == [{"name": "sums", "examples": ["solve this"], "group": "maths"}]
        tried = api.post("/ui/api/try", json={"text": "solve x"}).json()
        assert (tried["tier"], tried["model"]) == ("maths", "a/m") and not net.a.requests
        assert "sums" in api.delete("/ui/api/groups/maths").json()["error"]["message"]
        assert api.delete("/ui/api/tasks/sums").is_success
        assert api.delete("/ui/api/groups/maths").is_success
        assert not api.delete("/ui/api/groups/heavy").is_success
        assert api.put("/ui/api/routing", json={"enabled": False}).json()["routing"] is False
        assert where(send(net))[0] == "heavy"


def test_helper_settings_can_be_changed(monkeypatch):
    monkeypatch.setattr("modelgear.helpers.Helper.find", lambda self: "agy")
    groups = {"heavy": ["a/big"], "light": ["a/small"]}
    with network(groups, classify=Judge(), a=MockProvider()) as net:
        api = net.client
        helper = api.get("/ui/api/state").json()["helpers"][0]
        assert (helper["name"], helper["installed"], helper["edits"]) == (
            "antigravity",
            True,
            False,
        )
        assert helper["connected"] is False and helper["last"] is None
        changed = api.put("/ui/api/helpers/antigravity", json={"edits": True}).json()
        assert changed["helpers"][0]["edits"] is True
        api.put("/ui/api/helpers/antigravity", json={"minutes": 40})
        api.put("/ui/api/helpers/antigravity", json={"commands": True})
        assert load_config().helpers["antigravity"].model_dump() == {
            "edits": True,
            "commands": True,
            "minutes": 40,
            "effort": "own",
        }
        assert api.put("/ui/api/helpers/antigravity", json={"minutes": 0}).status_code == 422
        assert api.put("/ui/api/helpers/nobody", json={"edits": True}).status_code == 404


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [
        ("PUT", "groups/light", {"models": ["nobody/x"]}),
        ("PUT", "groups/light", {"models": ["no-slash"]}),
        ("PUT", "groups/light", {"models": ["a/x", "a/x"]}),
        ("PUT", "tasks/t", {"examples": ["x y"], "group": "nope"}),
        ("PUT", "tasks/t", {"examples": [" "], "group": "light"}),
        ("POST", "providers", {"name": "x", "base_url": "http://example.com/v1", "key": "k" * 9}),
        ("POST", "providers", {"name": "x"}),
        ("PUT", "providers/a/key", {"key": "has space in it"}),
        ("PUT", "providers/nope/key", {"key": "k" * 9}),
    ],
)
def test_bad_changes_are_explained_and_change_nothing(method, path, body):
    with network({"heavy": ["a/big"], "light": ["a/small"]}, a=MockProvider()) as net:
        before = net.client.get("/ui/api/state").json()
        reply = net.client.request(method, f"/ui/api/{path}", json=body)
        assert reply.status_code == 400 and reply.json()["error"]["message"]
        assert net.client.get("/ui/api/state").json() == before
        assert not (home() / "config.yaml").exists()


def test_the_page_needs_a_sign_in_for_everything():
    with network({"heavy": ["a/big"], "light": ["a/small"]}, a=MockProvider()) as net:
        with httpx.Client(base_url=net.url, verify=False) as stranger:
            for path in ("state", "token", "test", "try", "providers", "groups/light"):
                assert stranger.post(f"/ui/api/{path}", json={}).status_code == 401
        elsewhere = {"origin": "http://localhost:3000"}
        assert net.client.post("/ui/api/token", headers=elsewhere).status_code == 403
        assert net.client.post("/ui/api/token").json() == {"token": TOKEN}


def test_a_failed_test_says_why():
    with network({"heavy": ["a/big"], "light": ["a/small"]}, a=broken(404)) as net:
        result = net.client.post("/ui/api/test", json={"target": "a/typo"}).json()
        assert result == {"ok": False, "message": "Error 404: no"}


def test_a_key_the_provider_refuses_is_reported():
    with network({"heavy": ["a/big"], "light": ["a/small"]}, a=broken(401)) as net:
        reply = net.client.get("/ui/api/providers/a/models")
        assert reply.status_code == 400 and "did not accept" in reply.json()["error"]["message"]


def test_unsure_guesses_still_go_heavy_next_to_task_groups():
    groups = {"heavy": ["a/big"], "light": ["a/small"]}
    unsure = lambda text: Guess("general, but not clearly small", False, None)  # noqa: E731
    with network(groups, classify=unsure, a=MockProvider()) as net:
        assert where(send(net))[0] == "heavy"
