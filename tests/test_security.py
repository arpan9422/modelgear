from __future__ import annotations

import logging

import httpx
import pytest

from modelgear.app import create_app
from modelgear.build import fingerprint
from modelgear.config import Config
from tests.conftest import KEY, TOKEN, serve

BODY = {"model": "m", "messages": [{"role": "user", "content": "private prompt"}]}


@pytest.mark.parametrize(
    "headers",
    [{}, {"authorization": "Bearer nope"}, {"x-api-key": "nope"}, {"authorization": TOKEN}],
)
def test_wrong_or_missing_token_is_refused(stack, headers):
    r = httpx.post(f"{stack.url}/v1/messages", json=BODY, headers=headers)
    assert r.status_code == 401
    assert r.json()["type"] == "error"
    assert not stack.provider.requests


def test_subscription_login_is_refused_without_echoing_it(stack):
    secret = "sk-ant-oat01-subscription-secret"
    r = httpx.post(
        f"{stack.url}/v1/messages", json=BODY, headers={"authorization": f"Bearer {secret}"}
    )
    assert r.status_code == 401
    assert "subscription" in r.text
    assert secret not in r.text
    assert not stack.provider.requests


def test_x_api_key_is_accepted_as_the_local_token(stack):
    r = httpx.post(f"{stack.url}/v1/messages", json=BODY, headers={"x-api-key": TOKEN})
    assert r.status_code == 200


@pytest.mark.parametrize("host", ["evil.example", "127.0.0.1.evil.example", "localhost@evil", ""])
def test_foreign_host_is_refused(stack, host):
    """Stops DNS rebinding, where a web page points its own domain at 127.0.0.1."""
    r = stack.client.post("/v1/messages", json=BODY, headers={"host": host})
    assert r.status_code in (400, 403)
    assert not stack.provider.requests


@pytest.mark.parametrize(
    "origin", ["https://evil.example", "null", "http://localhost.evil.example"]
)
def test_foreign_origin_is_refused(stack, origin):
    r = stack.client.post("/v1/messages", json=BODY, headers={"origin": origin})
    assert r.status_code == 403


def test_open_endpoints_reveal_nothing_sensitive(stack):
    r = httpx.get(f"{stack.url}/healthz")
    assert r.json()["name"] == "modelgear"
    assert r.json()["build"] == fingerprint()
    assert TOKEN not in r.text and KEY not in r.text
    assert httpx.head(f"{stack.url}/api/hello").status_code == 200
    assert httpx.get(f"{stack.url}/docs").status_code in (401, 404)


def test_logs_contain_no_secrets_or_prompts(stack, caplog):
    caplog.set_level(logging.DEBUG)
    stack.client.post("/v1/messages?beta=true", json=BODY)
    httpx.post(f"{stack.url}/v1/messages", json=BODY, headers={"x-api-key": "bad-secret"})
    own = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("modelgear"))
    assert "status=200" in own
    for secret in (KEY, TOKEN, "bad-secret", "private prompt"):
        assert secret not in own


def test_unreachable_provider_gives_a_clean_retryable_error():
    config = Config.model_validate({"providers": {"anthropic": {"base_url": "http://127.0.0.1:9"}}})
    with serve(create_app(config, token=TOKEN, keys={"anthropic": KEY})) as url:
        r = httpx.post(f"{url}/v1/messages", json=BODY, headers={"x-api-key": TOKEN}, timeout=30)
    assert r.status_code == 502
    assert r.json()["error"]["type"] == "api_error"
    assert KEY not in r.text


def test_missing_key_explains_the_fix():
    with serve(create_app(Config(), token=TOKEN, keys={})) as url:
        r = httpx.post(f"{url}/v1/messages", json=BODY, headers={"x-api-key": TOKEN})
    assert r.status_code == 401
    assert "modelgear keys set anthropic" in r.json()["error"]["message"]
