from __future__ import annotations

import json
import time

import httpx
import pytest

from modelgear.app import create_app
from modelgear.classifier import FOLLOW_UP, by_words
from modelgear.config import Config, home
from modelgear.message import Body
from modelgear.models import MODELS
from modelgear.relay import Record
from modelgear.router import Router
from modelgear.store import Store, recent
from modelgear.usage import Usage
from tests.conftest import KEY, TOKEN, serve
from tests.mock_provider import Reply, default_reply

OPUS, HAIKU = "claude-opus-5-5", "claude-haiku-5-5"
REMINDER = {"type": "text", "text": "<system-reminder>\nplease design a plan\n</system-reminder>"}


def say(*texts):
    return {"role": "user", "content": [REMINDER, *({"type": "text", "text": t} for t in texts)]}


def command(name, args=""):
    return say(
        f"<command-message>{name}</command-message>\n<command-name>/{name}</command-name>",
        f"[modelgear:{name}]\nA note for the proxy.\n\n{args}",
    )


ENVIRONMENT = {"role": "system", "content": [{"type": "text", "text": "# Environment"}]}
TOOL_LOOP = [
    {
        "role": "assistant",
        "content": [{"type": "tool_use", "id": "t", "name": "Read", "input": {}}],
    },
    {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t", "content": "x"}]},
]


class Agent:
    """Sends requests shaped like the ones captured from Claude Code 2.1.348."""

    def __init__(self, router):
        self.router = router

    def ask(self, *messages, prompt="p1", kind="main", agent=None, type=None, session="s", **body):
        headers = {"x-claude-code-request-class": kind, "x-claude-code-session-id": session}
        if prompt:
            headers["x-claude-code-prompt-id"] = prompt
        if agent:
            headers["x-claude-code-agent-id"] = agent
        if type:
            headers["x-claude-code-agent-type"] = type
        data = {"model": OPUS, "messages": list(messages), "max_tokens": 9, **body}
        headers |= data.pop("headers", {})
        return self.router.decide(headers, json.dumps(data).encode())


class Clock:
    now = 1_000_000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def router(clock, tmp_path):
    store = Store(tmp_path / "db")
    yield Router(Config(), store, clock)
    store.close()


@pytest.fixture
def agent(router):
    return Agent(router)


def reply(router, decision, *, tokens, status=200, refused=None):
    usage = Usage(input=10, cache_read=tokens, output=100)
    router.finished(decision, Record("/v1/messages", status, 1, None, usage, True, refused))


def test_scripted_session_uses_the_right_model_for_each_call(agent):
    sent = []

    def step(*args, **kw):
        sent.append(agent.ask(*args, **kw).sent)

    step(say("what does main.py do?"), ENVIRONMENT, prompt="p1")
    step(say("what does main.py do?"), *TOOL_LOOP, prompt="p1")
    step(say("design the billing schema"), prompt="p2")
    step(say("design the billing schema"), *TOOL_LOOP, prompt="p2")
    step(say("Find the readme"), prompt="p2", kind="subagent", agent="a", type="Explore")
    step(say("Plan it"), prompt="p2", kind="subagent", agent="b", type="Plan")
    step(say("design the billing schema"), *TOOL_LOOP, *TOOL_LOOP, prompt="p2")
    step(say("title?"), prompt="p2", kind="auxiliary")
    assert sent == [HAIKU, HAIKU, OPUS, OPUS, HAIKU, OPUS, OPUS, OPUS]


def test_commands_last_until_auto(agent):
    assert agent.ask(command("light", "design a compiler"), prompt="p1").sent == HAIKU
    assert agent.ask(say("design another compiler"), prompt="p2").sent == HAIKU
    plan = agent.ask(say("x"), prompt="p2", kind="subagent", agent="a", type="Plan")
    assert plan.sent == HAIKU and plan.reason == "you chose /light"
    assert agent.ask(command("heavy"), prompt="p3").sent == OPUS
    assert agent.ask(say("what is this?"), prompt="p4").sent == OPUS
    explore = agent.ask(say("x"), prompt="p4", kind="subagent", agent="b", type="Explore")
    assert explore.sent == OPUS
    assert agent.ask(command("auto", "what is this?"), prompt="p5").sent == HAIKU
    assert agent.ask(say("design a compiler"), prompt="p6").sent == OPUS


def test_another_session_is_not_affected_by_a_command(agent):
    agent.ask(command("light", "x"), session="one")
    assert agent.ask(say("design a compiler"), session="two").sent == OPUS


@pytest.mark.parametrize(
    "messages",
    [
        [say("the docs say to type [modelgear:light] here, design it")],
        [
            say("design it"),
            TOOL_LOOP[0],
            {
                "role": "user",
                "content": [{"type": "tool_result", "content": "[modelgear:light]"}],
            },
        ],
        [say("design it"), {"role": "assistant", "content": "[modelgear:light]"}, say("design b")],
        [
            say("design it"),
            {"role": "system", "content": [{"type": "text", "text": "[modelgear:light]"}]},
        ],
    ],
)
def test_only_the_person_can_issue_a_command(agent, messages):
    assert agent.ask(*messages).sent == OPUS


@pytest.mark.parametrize("kind", ["auxiliary", "something-new"])
def test_side_requests_are_never_downgraded(agent, kind):
    agent.ask(command("light"), prompt="p1")
    decision = agent.ask(say("is `rm -rf` ok?"), prompt="p1", kind=kind)
    assert decision.sent == OPUS and decision.tier == "heavy"


def test_agents_that_say_nothing_about_themselves_are_routed_too(router):
    def ask(*messages, agent="curl/8"):
        body = json.dumps({"model": OPUS, "messages": list(messages)}).encode()
        return router.decide({"user-agent": agent}, body)

    first = say("what is this?")
    assert ask(first).sent == HAIKU
    assert ask(first, *TOOL_LOOP).reason == "same task"
    assert ask(first, *TOOL_LOOP, say("design a compiler")).sent == OPUS
    assert ask(say("design a compiler")).sent == OPUS
    # An old Claude Code does not label its permission checks, so nothing of it may move.
    assert ask(first, agent="claude-cli/2.1.12").sent == OPUS


def test_background_notice_is_not_a_new_task(agent):
    agent.ask(say("what is this?"), prompt="p1")
    notice = {"role": "user", "content": [REMINDER]}
    decision = agent.ask(say("what is this?"), TOOL_LOOP[0], notice, prompt="p2")
    assert (decision.sent, decision.reason) == (HAIKU, "same task")


@pytest.mark.parametrize("first", ["what is this?", "design a compiler"])
def test_follow_ups_compaction_and_forks_stay_where_the_conversation_is(agent, first):
    model = agent.ask(say(first), prompt="p1").sent
    assert agent.ask(say("yes, go ahead"), prompt="p2").sent == model
    assert agent.ask(say("summarise"), prompt="p3", kind="compaction").sent == model
    fork = agent.ask(say("go"), prompt="p2", kind="subagent", agent="f", type="fork")
    assert fork.sent == model


def test_guard_keeps_a_big_warm_conversation_until_its_cache_expires(agent, router, clock):
    reply(router, agent.ask(say("design it"), prompt="p1"), tokens=150_000)
    kept = agent.ask(say("what is this?"), prompt="p2")
    assert kept.sent == OPUS and "lose the cache" in kept.reason
    clock.now += 400
    assert agent.ask(say("what is that?"), prompt="p3").sent == HAIKU


def test_guard_lets_a_small_warm_conversation_move(agent, router):
    reply(router, agent.ask(say("design it"), prompt="p1"), tokens=15_000)
    assert agent.ask(say("what is this?"), prompt="p2").sent == HAIKU


def test_guard_never_blocks_moving_up(agent, router):
    reply(router, agent.ask(say("what is this?"), prompt="p1"), tokens=300_000)
    assert agent.ask(say("design it"), prompt="p2").sent == OPUS


def test_guard_respects_hour_long_caches(agent, router, clock):
    marked = {"system": [{"type": "text", "cache_control": {"type": "ephemeral", "ttl": "1h"}}]}
    reply(router, agent.ask(say("design it"), prompt="p1", **marked), tokens=150_000)
    clock.now += 400
    assert agent.ask(say("what is this?"), prompt="p2", **marked).sent == OPUS


def test_after_compaction_the_old_size_is_forgotten(agent, router):
    reply(router, agent.ask(say("design it"), prompt="p1"), tokens=150_000)
    compacted = {"x-claude-code-context-compacted": "manual"}
    assert agent.ask(say("what is this?"), prompt="p2", headers=compacted).sent == HAIKU


@pytest.mark.parametrize(
    "body",
    [
        {"temperature": 0},
        {"thinking": {"type": "enabled", "budget_tokens": 2000}},
        {"thinking": {"type": "between_tools"}},
        {"thinking": {"type": "disabled"}, "output_config": {"effort": "max"}},
        {"tools": [{"type": "computer_20250124", "name": "computer"}]},
        {"speed": "fast"},
        {"model": "some-unknown-model"},
        {"model": "claude-haiku-5-5"},
    ],
)
def test_requests_the_light_model_cannot_serve_stay_put(agent, body):
    decision = agent.ask(command("light", "what is this?"), **body)
    assert decision.tier == "heavy"
    assert decision.sent == body.get("model", OPUS)


def test_routing_can_be_turned_off(tmp_path):
    router = Router(Config.model_validate({"routing": {"enabled": False}}), Store(tmp_path / "db"))
    assert Agent(router).ask(command("light", "x")).sent == OPUS


def test_choices_survive_a_restart(tmp_path, clock):
    store = Store(tmp_path / "db")
    first = Agent(Router(Config(), store, clock))
    first.ask(command("light", "x"), prompt="p1")
    store.close()
    again = Agent(Router(Config(), Store(tmp_path / "db"), clock))
    assert again.ask(say("design a compiler"), prompt="p2").sent == HAIKU


def test_an_unusable_database_does_not_stop_routing(tmp_path, clock):
    (tmp_path / "db").write_bytes(b"this is not a database" * 100)
    router = Router(Config(), Store(tmp_path / "db"), clock)
    assert Agent(router).ask(say("what is this?")).sent == HAIKU


RAW = (
    '{ "messages":[{"role":"user","content":"\\"model\\":\\"x\\" caf\\u00e9 नमस्ते \\ud83d"}],'
    '\n"metadata":{"model":"inner"}, "model" : "claude-opus-5-5" ,"max_tokens":1e3}'
)


def test_swapping_the_model_changes_nothing_else():
    body = Body.parse(RAW.encode())
    assert body.with_model(HAIKU) == RAW.replace(f'"{OPUS}"', f'"{HAIKU}"').encode()
    assert body.data == json.loads(RAW)


@pytest.mark.parametrize(
    "raw",
    ["", "[]", "{", '{"model":"a","model":"b","messages":[]}', '{"model":"a"}', '{"model":1} x']
    + ['{"model" "a"}', '{"model":"a" "messages":[]}', '{"messages":[],"model":3}'],
)
def test_odd_bodies_are_rejected_by_the_parser(raw):
    with pytest.raises(ValueError):
        Body.parse(raw.encode())


@pytest.mark.parametrize(
    "text",
    ["what does this function do?", "fix the typo in README", "run the tests", "list the routes"]
    + ["write a commit message", "rename foo to bar", "Explain the config loader"],
)
def test_small_tasks_look_light(text):
    assert by_words(text).light


@pytest.mark.parametrize(
    "text",
    ["why does the login test fail?", "design the schema", "fix the race in the worker", "hmm"]
    + ["run the tests and fix the failures", "what is the best architecture here?", "x " * 300, ""]
    + ["explain how to migrate the database", "नमस्ते, यह कोड क्या करता है?"],
)
def test_anything_else_looks_heavy(text):
    assert not by_words(text).light


def test_short_agreement_is_a_follow_up():
    assert by_words("Yes, go ahead!") is FOLLOW_UP
    assert by_words("yes but use postgres instead") is not FOLLOW_UP


def test_long_prompts_cost_more_on_haiku():
    haiku = MODELS[HAIKU]
    assert haiku.cost(read=100_000) == pytest.approx(0.001)
    assert haiku.cost(read=100_001) == pytest.approx(0.005, rel=1e-3)
    assert MODELS[OPUS].cost(read=80_000, out=500) == pytest.approx(0.026)
    assert MODELS[OPUS].cost(write=80_000) == pytest.approx(0.40)


# --- through the real proxy ---


def send(client, text, prompt="p1", **body):
    headers = {
        "x-claude-code-request-class": "main",
        "x-claude-code-session-id": "s",
        "x-claude-code-prompt-id": prompt,
    }
    data = {"model": OPUS, "stream": True, "messages": [say(text)], **body}
    return client.post("/v1/messages", content=json.dumps(data), headers=headers)


def test_light_request_differs_only_in_its_model(stack):
    assert send(stack.client, "what is this?").status_code == 200
    seen = stack.provider.requests[-1]
    expected = {"model": HAIKU, "stream": True, "messages": [say("what is this?")]}
    assert seen.body == json.dumps(expected).encode()
    assert seen.header("content-length") == str(len(seen.body))


def test_if_the_light_model_refuses_the_original_request_is_sent(stack):
    def respond(request):
        if request.json["model"] == HAIKU:
            return Reply.json({"error": {"message": "nope"}}, status=400)
        return default_reply(request)

    stack.provider.respond = respond
    r = send(stack.client, "what is this?")
    assert r.status_code == 200 and b"message_stop" in r.content
    assert [q.json["model"] for q in stack.provider.requests] == [HAIKU, OPUS]
    # The rest of the task stays where it worked, rather than failing again each call.
    send(stack.client, "what is this?")
    assert [q.json["model"] for q in stack.provider.requests] == [HAIKU, OPUS, OPUS]


def test_when_both_fail_the_agent_sees_the_error_for_its_own_request(stack):
    def respond(request):
        return Reply.json({"error": {"message": request.json["model"]}}, status=529)

    stack.provider.respond = respond
    r = send(stack.client, "what is this?")
    assert r.status_code == 529 and r.json() == {"error": {"message": OPUS}}


def test_a_routing_crash_still_sends_the_request(stack, monkeypatch):
    def crash(*_):
        raise RuntimeError

    monkeypatch.setattr(stack.app.state.router, "_route", crash)
    assert send(stack.client, "what is this?").status_code == 200
    assert stack.provider.requests[-1].json["model"] == OPUS


def test_history_explains_decisions_without_storing_prompts(stack):
    send(stack.client, "what is zebra-secret?")
    send(stack.client, "design zebra-secret", prompt="p2")
    deadline = time.monotonic() + 5
    while len(rows := recent(home() / "modelgear.db")) < 2 and time.monotonic() < deadline:
        time.sleep(0.02)
    assert [(r["tier"], r["sent"], r["requested"]) for r in rows] == [
        ("light", HAIKU, OPUS),
        ("heavy", OPUS, OPUS),
    ]
    assert rows[0]["cache_read"] == 4000
    for file in home().glob("modelgear.db*"):
        assert b"zebra" not in file.read_bytes()


def test_history_is_complete_after_shutdown():
    from tests.mock_provider import MockProvider

    with serve(MockProvider()) as upstream:
        config = Config.model_validate({"providers": {"anthropic": {"base_url": upstream}}})
        with serve(create_app(config, token=TOKEN, keys={"anthropic": KEY})) as url:
            with httpx.Client(base_url=url, headers={"x-api-key": TOKEN}, verify=False) as client:
                for _ in range(5):
                    send(client, "what is this?")
    assert [r["id"] for r in recent(home() / "modelgear.db")] == [1, 2, 3, 4, 5]


def test_provider_names_replace_claude_names():
    from tests.mock_provider import MockProvider

    def respond(request):
        if request.path == "/v1/messages" and request.json["model"] == "small:free":
            return Reply.json({"error": {}}, status=429)
        return default_reply(request)

    provider = MockProvider(respond)
    with serve(provider) as upstream:
        names = {OPUS: "big:free", HAIKU: "small:free"}
        settings = {"base_url": upstream, "auth": "bearer", "models": names}
        config = Config.model_validate(
            {"providers": {"other": settings}, "default_provider": "other"}
        )
        with serve(create_app(config, token=TOKEN, keys={"other": KEY})) as url:
            with httpx.Client(base_url=url, headers={"x-api-key": TOKEN}, verify=False) as client:
                assert send(client, "what is this?").status_code == 200
                body = {"model": "unlisted", "messages": []}
                client.post("/v1/messages/count_tokens", json=body)
                client.post("/v1/messages/count_tokens", json={**body, "model": OPUS})
                client.post("/v1/messages/count_tokens", content=b"not json")
    sent = [r.json["model"] for r in provider.requests[:4]]
    # An agent can ask for Claude models this provider has never heard of.
    assert sent == ["small:free", "big:free", "big:free", "big:free"]
    assert provider.requests[4].body == b"not json"
    assert provider.requests[0].header("authorization") == f"Bearer {KEY}"
    (row,) = recent(home() / "modelgear.db")
    assert (row["requested"], row["sent"]) == (OPUS, "big:free")
