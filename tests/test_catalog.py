"""The providers modelgear knows, and how it connects to each."""

from __future__ import annotations

import re

import pytest

from modelgear.catalog import CATALOG, KINDS, models_url
from modelgear.config import NAME, Provider
from modelgear.control import rows_of
from modelgear.translate import Notes, request
from tests.mock_provider import MockProvider, Reply
from tests.test_groups import network

ACCOUNT = "0123456789abcdef0123456789abcdef"
FILLED = {
    "azure": {"resource": "my-res"},
    "cloudflare": {"account": ACCOUNT},
    "snowflake": {"account": "org-acc1"},
    "infomaniak": {"product": "42"},
}


@pytest.mark.parametrize("name", CATALOG)
def test_every_known_provider_can_be_connected(name):
    item = CATALOG[name]
    assert re.fullmatch(NAME, name) and item.kind in KINDS
    for place in (None, *(p.label for p in item.places)):
        provider = item.provider(FILLED.get(name), place)
        assert "{" not in provider.base_url and "{" not in models_url(name, provider)
        assert (item.kind == "local") == (provider.auth == "none")
    if item.kind != "local":
        assert item.key_page.startswith("https://")
        assert all(p.key_page.startswith("https://") for p in item.places)


@pytest.mark.parametrize(
    ("name", "values"),
    [
        ("azure", {}),
        ("azure", {"resource": "evil.example/x?"}),
        ("cloudflare", {"account": "../../user"}),
        ("bedrock", {"region": "us-east-1.evil.example"}),
        ("vllm", {"port": "80@evil"}),
    ],
)
def test_a_blank_cannot_change_where_the_key_goes(name, values):
    with pytest.raises(ValueError, match="Check the"):
        CATALOG[name].fill(values)


def test_a_model_list_follows_the_address():
    cloudflare = CATALOG["cloudflare"].provider({"account": ACCOUNT})
    assert f"/accounts/{ACCOUNT}/ai/models/search" in models_url("cloudflare", cloudflare)
    china = CATALOG["moonshot"].provider(place="China")
    assert models_url("moonshot", china) == "https://api.moonshot.cn/v1/models"
    moved = Provider(base_url="https://my.example/anthropic", auth="bearer")
    assert models_url("moonshot", moved) == "https://my.example/anthropic/v1/models"


def test_lists_in_other_shapes_are_read():
    assert [r["id"] for r in rows_of([{"id": "a"}, "junk", {"id": "b c"}])] == ["a"]
    assert [r["id"] for r in rows_of({"models": [{"name": "command-a"}]})] == ["command-a"]
    rows = [
        {"id": "uuid", "name": "@cf/x/chat", "task": {"name": "Text Generation"}},
        {"id": "uuid", "name": "@cf/x/embed", "task": {"name": "Text Embeddings"}},
    ]
    assert [r["id"] for r in rows_of({"result": rows})] == ["@cf/x/chat"]
    with pytest.raises(ValueError):
        rows_of({"data": None})


def test_fields_a_provider_refuses_are_left_out():
    tool = {"name": "Read", "input_schema": {"type": "object"}}
    ask = {
        "max_tokens": 9,
        "messages": [{"role": "user", "content": "x"}],
        "tools": [tool],
        "tool_choice": {"type": "auto", "disable_parallel_tool_use": True},
    }
    cohere = request(ask, "m", CATALOG["cohere"].provider(), Notes())
    assert "parallel_tool_calls" not in cohere and cohere["max_tokens"] == 9
    azure = request(ask, "m", CATALOG["azure"].provider(FILLED["azure"]), Notes())
    assert azure["max_completion_tokens"] == 9 and "max_tokens" not in azure
    assert azure["parallel_tool_calls"] is False


# --- checking a key ---


def public_list(good: str | None):
    """Shows its models to anyone. Its first model is not for chatting. Chats need `good`."""

    def answer(request):
        if request.path.endswith("/models"):
            return Reply.json({"data": [{"id": "a-odd"}, {"id": "chat"}]})
        if request.json["model"] == "a-odd":
            return Reply.json({"error": "page not found"}, 404)
        if good and request.header("authorization") != f"Bearer {good}":
            return Reply.json({"error": {"message": "bad key"}}, 401)
        return Reply.json({"error": {"message": "no messages"}}, 400)

    return MockProvider(answer)


@pytest.mark.parametrize(
    ("good", "status", "works"),
    [("key-for-tests", 200, True), ("another-key", 400, None), (None, 200, None)],
)
def test_a_list_open_to_anyone_does_not_prove_the_key(good, status, works):
    groups = {"heavy": ["a/big"], "light": ["o/chat"]}
    with network(groups, a=MockProvider(), o=public_list(good)) as net:
        reply = net.client.get("/ui/api/providers/o/models")
        assert reply.status_code == status
        if status == 200:
            assert reply.json()["keyWorks"] is works
            assert [m["id"] for m in reply.json()["models"]] == ["a-odd", "chat"]
        else:
            assert "did not accept this key" in reply.json()["error"]["message"]
        chats = [r.json for r in net.o.requests if not r.path.endswith("/models")]
        assert chats and all(c["messages"] == [] for c in chats), "nothing may be generated"


def test_an_unclear_answer_does_not_prove_the_key():
    """Tinfoil refuses a request without a key, but says "no such model" to a wrong one."""

    def answer(request):
        if request.path.endswith("/models"):
            return Reply.json({"data": [{"id": "chat"}]})
        return Reply.json({"error": "no"}, 404 if request.header("authorization") else 401)

    groups = {"heavy": ["a/big"], "light": ["o/chat"]}
    with network(groups, a=MockProvider(), o=MockProvider(answer)) as net:
        assert net.client.get("/ui/api/providers/o/models").json()["keyWorks"] is None


def test_connecting_a_provider_with_blanks():
    with network({"heavy": ["a/big"], "light": ["a/small"]}, a=MockProvider()) as net:
        catalog = {c["name"]: c for c in net.client.get("/ui/api/state").json()["catalog"]}
        assert [b["name"] for b in catalog["cloudflare"]["blanks"]] == ["account"]
        assert [p["label"] for p in catalog["zai"]["places"]] == ["China (Zhipu)"]
        bad = net.client.post("/ui/api/providers", json={"name": "cloudflare"})
        assert bad.status_code == 400 and "account ID" in bad.json()["error"]["message"]
        new = {"name": "cloudflare", "blanks": {"account": ACCOUNT}}
        assert net.client.post("/ui/api/providers", json=new).status_code == 200
        new = {"name": "zai", "place": "China (Zhipu)"}
        rows = net.client.post("/ui/api/providers", json=new).json()["providers"]
        rows = {r["name"]: r for r in rows}
        assert ACCOUNT in rows["cloudflare"]["address"]
        assert "bigmodel.cn" in rows["zai"]["address"] and "bigmodel.cn" in rows["zai"]["keyPage"]


def test_azure_is_shown_its_key_in_its_own_header():
    assert CATALOG["azure"].provider(FILLED["azure"]).key_header("k") == {"api-key": "k"}
