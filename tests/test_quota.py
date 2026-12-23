"""Free allowances: a model whose allowance is used up is passed over before it refuses."""

from __future__ import annotations

import json

from modelgear.config import Target
from modelgear.health import Health
from modelgear.quota import Quotas, body_tokens, seconds
from tests.mock_provider import MockProvider, Reply
from tests.test_caching import say
from tests.test_groups import network, openai_reply, where


class Clock:
    def __init__(self) -> None:
        self.now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


GROQ = Target("groq", "openai/gpt-oss-120b")
FREE = Target("openrouter", "nvidia/nemotron-3.5-lightning:free")
OTHER_FREE = Target("openrouter", "google/gemma-4:free")


def test_durations_are_read_as_providers_write_them():
    assert seconds("1h55m12s") == 6912
    assert seconds("577ms") == 0.577
    assert seconds("6m0s") == 360
    assert seconds("30") == 30
    assert seconds("soon") is None and seconds(None) is None


def test_reply_headers_say_what_is_left():
    clock = Clock()
    quotas = Quotas(clock)
    headers = {
        "x-ratelimit-limit-requests": "100",
        "x-ratelimit-remaining-requests": "1",
        "x-ratelimit-reset-requests": "1h55m12s",
        "x-ratelimit-limit-tokens": "8000",
        "x-ratelimit-remaining-tokens": "7923",
        "x-ratelimit-reset-tokens": "577ms",
    }
    quotas.heard(GROQ, headers)
    assert quotas.short(GROQ, 500) is None
    assert quotas.view(GROQ) == "1 of 100 requests left, full again in 1.9 h; 8,000 tokens a minute"
    quotas.sent(GROQ)  # the last request of the day
    short = quotas.short(GROQ)
    assert short.why == "its 100 requests are used up" and short.until == clock.now + 6912
    clock.now += 7000
    assert quotas.short(GROQ) is None  # full again


def test_a_request_bigger_than_the_token_limit_goes_elsewhere():
    quotas = Quotas(Clock())
    quotas.heard(GROQ, {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "8000"})
    short = quotas.short(GROQ, 20_000)
    assert short.why == "this request, about 20,000 tokens, is more than its 8,000-token limit"
    assert quotas.short(GROQ, 7_000) is None


def test_openrouter_free_requests_are_counted_across_free_models():
    clock = Clock()
    quotas = Quotas(clock)
    quotas.hosts = {"openrouter": "openrouter.ai"}
    quotas.account(
        "openrouter", {"free_model_daily_requests": {"used": 48, "limit": 50, "remaining": 2}}
    )
    assert quotas.view(FREE) == "2 of 50 free requests left today"
    quotas.sent(FREE)
    quotas.sent(OTHER_FREE)
    assert quotas.short(OTHER_FREE).why == "its 50 requests today are used up"
    assert quotas.short(Target("openrouter", "paid/model")) is None


def test_openrouter_free_models_take_twenty_a_minute():
    clock = Clock()
    quotas = Quotas(clock)
    quotas.hosts = {"openrouter": "openrouter.ai"}
    for _ in range(20):
        quotas.sent(FREE)
        clock.now += 1
    assert "20 free requests a minute" in quotas.short(OTHER_FREE).why
    clock.now += 45
    assert quotas.short(OTHER_FREE) is None


def test_google_says_which_allowance_ran_out():
    clock = Clock()
    quotas = Quotas(clock)
    gemini = Target("gemini", "gemini-flash-lite-latest")
    failure = {"@type": "type.googleapis.com/google.rpc.QuotaFailure"}
    per_day = "GenerateRequestsPerDayPerProjectPerModel-FreeTier"
    daily = [
        {"error": {"code": 429, "details": [{**failure, "violations": [{"quotaId": per_day}]}]}}
    ]
    daily = json.dumps(daily).encode()
    quotas.refused(gemini, daily)
    assert quotas.short(gemini).why == "its free requests for today are used up"
    assert quotas.short(gemini).until > clock.now + 3600
    per_minute = "GenerateRequestsPerMinutePerProjectPerModel-FreeTier"
    retry = {"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "42s"}
    minute = {"error": {"details": [{"violations": [{"quotaId": per_minute}]}, retry]}}
    minute = json.dumps(minute).encode()
    other = Target("gemini", "gemini-flash-latest")
    quotas.refused(other, minute)
    assert quotas.short(other).until == clock.now + 42
    quotas.refused(Target("gemini", "x"), b'{"error": "busy"}')
    assert quotas.short(Target("gemini", "x")) is None


def test_each_allowance_is_shown_once_with_its_models():
    clock = Clock()
    quotas = Quotas(clock)
    quotas.hosts = {"openrouter": "openrouter.ai"}
    gemini = Target("gemini", "flash")
    quotas.account("openrouter", {"free_model_daily_requests": {"limit": 50, "remaining": 12}})
    quotas.heard(
        GROQ,
        {
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": "3h",
        },
    )
    shared, groq, silent = quotas.pools([FREE, GROQ, OTHER_FREE, gemini, FREE])
    assert shared["models"] == [str(FREE), str(OTHER_FREE)] and shared["short"] is None
    (window,) = shared["windows"]
    assert (window["left"], window["limit"], window["daily"]) == (12, 50, True)
    assert groq["short"] == {"why": "its 1,000 requests are used up", "seconds": 10800}
    assert (silent["windows"], silent["replied"]) == ([], False)
    clock.now += 10800
    groq = quotas.pools([GROQ])[0]
    assert groq["short"] is None and groq["replied"]
    assert (groq["windows"][0]["left"], groq["windows"][0]["seconds"]) == (1000, None)


def test_the_page_lists_free_models_only():
    groups = {
        "heavy": ["oa/big", "openrouter/a:free", "openrouter/paid"],
        "light": ["groq/fast", "openrouter/b:free", "openrouter/a:free"],
    }
    mocks = {"oa": MockProvider(), "openrouter": MockProvider(), "groq": MockProvider()}
    with network(groups, **mocks) as net:
        free = net.client.get("/ui/api/state").json()["free"]
        models = [model for pool in free for model in pool["models"]]
        assert sorted(models) == ["groq/fast", "openrouter/a:free", "openrouter/b:free"]


def test_the_last_models_refusal_is_remembered_too():
    def refuse(request):
        body = {"error": {"details": [{"violations": [{"quotaId": "RequestsPerDayPerProject"}]}]}}
        return Reply.json(body, 429)

    with network({"heavy": ["oa/big"], "light": ["oa/big"]}, oa=MockProvider(refuse)) as net:
        reply = say(net, [{"role": "user", "content": "hi"}])
        assert reply.status_code == 429  # nothing else could answer
        short = net.app.state.health.quotas.short(Target("oa", "big"))
        assert short.why == "its free requests for today are used up"


def test_health_passes_over_a_model_without_allowance():
    clock = Clock()
    health = Health(clock)
    health.quotas.heard(
        GROQ, {"x-ratelimit-limit-tokens": "8000", "x-ratelimit-remaining-tokens": "8000"}
    )
    other = Target("gemini", "flash")
    assert health.order([GROQ, other], tokens=20_000) == [other, GROQ]
    assert health.order([GROQ, other], tokens=100) == [GROQ, other]


def test_pictures_are_not_counted_as_text():
    picture = "A" * 400_000
    assert body_tokens(f'{{"data": "{picture}"}}') < 2000


def used_up(request):
    reply = openai_reply(request)
    reply.headers.update(
        {
            "x-ratelimit-limit-requests": "1000",
            "x-ratelimit-remaining-requests": "0",
            "x-ratelimit-reset-requests": "3h",
        }
    )
    return reply


def test_the_next_request_goes_where_there_is_allowance():
    groups = {"heavy": ["oa/big", "b/two"], "light": ["oa/big", "b/two"]}
    with network(groups, oa=MockProvider(used_up), b=MockProvider()) as net:
        hi = [{"role": "user", "content": "hi"}]
        first = say(net, hi, session=str(len(net.b.requests)))
        assert where(first)[1:] == ("oa", "big")
        second = say(net, hi, session=str(len(net.b.requests)))
        assert where(second)[1:] == ("b", "two")
        assert len(net.oa.requests) == 1  # never asked again
        reason = second.headers["x-modelgear-reason"]
        assert "passed%20over%20big%3A%20its%201%2C000%20requests%20are%20used%20up" in reason
        state = net.client.get("/ui/api/state").json()
        big = state["groups"][0]["models"][0]
        assert big["resting"]["why"] == "its 1,000 requests are used up"
        assert big["allowance"].startswith("0 of 1,000 requests left")


def test_a_refusal_that_names_the_allowance_is_remembered():
    calls = []

    def refuse(request):
        calls.append(1)
        body = {"error": {"details": [{"violations": [{"quotaId": "RequestsPerDayPerProject"}]}]}}
        return Reply.json(body, 429)

    groups = {"heavy": ["oa/big", "b/two"], "light": ["oa/big", "b/two"]}
    with network(groups, oa=MockProvider(refuse), b=MockProvider()) as net:
        hi = [{"role": "user", "content": "hi"}]
        assert where(say(net, hi, session=str(len(net.b.requests))))[1:] == ("b", "two")
        net.app.state.health.resting.clear()  # the usual one-minute rest is over
        assert where(say(net, hi, session=str(len(net.b.requests))))[1:] == ("b", "two")
        assert len(calls) == 1


def test_too_large_for_one_model_is_tried_on_the_next():
    def too_large(request):
        body = {"error": {"message": "Request too large on tokens per minute (TPM): Limit 8000"}}
        return Reply.json(body, 413, {"x-ratelimit-limit-tokens": "8000"})

    groups = {"heavy": ["oa/big", "b/two"], "light": ["oa/big", "b/two"]}
    with network(groups, oa=MockProvider(too_large), b=MockProvider()) as net:
        reply = say(net, [{"role": "user", "content": "hi"}])
        assert reply.status_code == 200 and where(reply)[1:] == ("b", "two")
