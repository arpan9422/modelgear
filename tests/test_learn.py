"""Learning from corrections: tasks like one the user moved follow it, and only numbers are kept."""

from __future__ import annotations

import hashlib
import sqlite3

import numpy as np
import pytest

from modelgear.classifier import Guess, by_words
from modelgear.config import Config
from modelgear.embedder import REVISION
from modelgear.relay import Record
from modelgear.router import Router
from modelgear.store import Store
from modelgear.usage import Usage
from tests.mock_provider import MockProvider
from tests.test_routing import HAIKU, OPUS, Agent, Clock, command, say


class Meaning:
    """Stands in for the trained classifier: words become directions, so shared words mean alike."""

    near = 0.6
    center = np.zeros(32)

    def embed(self, text: str):
        vector = np.zeros(32)
        for word in text.lower().split():
            vector[int(hashlib.sha256(word.encode()).hexdigest(), 16) % 32] += 1
        return vector

    def __call__(self, text: str) -> Guess:
        if "invoice" in text or "rename" in text:
            return Guess("small edit", True, 0.9)
        return by_words(text)


@pytest.fixture
def made(tmp_path):
    clock, store = Clock(), Store(tmp_path / "db")
    router = Router(Config(), store, clock, classify=Meaning())
    yield router, Agent(router), clock, store, tmp_path
    store.close()


def answered(router, decision, id):
    decision.id = id
    router.finished(decision, Record("/v1/messages", 200, 1, None, Usage(input=10), True, None))


def test_a_corrected_task_sends_similar_ones_to_where_the_user_said(made):
    router, agent, _, _, _ = made
    first = agent.ask(say("rename the invoice total field"), prompt="p1")
    assert first.sent == HAIKU
    answered(router, first, 1)
    assert router.corrections.can_correct(1) == "heavy"
    assert router.corrections.correct(1, "heavy")
    again = agent.ask(say("rename the invoice total field please"), prompt="p2")
    assert again.sent == OPUS and "like one you moved to heavy" in again.reason
    assert agent.ask(say("fix the typo in readme"), prompt="p3").sent == HAIKU
    assert router.corrections.can_correct(1) is None  # already corrected


def test_typing_heavy_after_a_light_task_corrects_it(made):
    router, agent, clock, _, _ = made
    answered(router, agent.ask(say("rename the invoice total field"), prompt="p1"), 1)
    clock.now += 60
    agent.ask(command("heavy"), prompt="p2")
    agent.ask(command("auto"), prompt="p3")
    assert agent.ask(say("rename the invoice total field now"), prompt="p4").sent == OPUS
    assert [c["tier"] for c in router.corrections.view()] == ["heavy"]


def test_a_command_long_after_the_task_corrects_nothing(made):
    router, agent, clock, _, _ = made
    answered(router, agent.ask(say("rename the invoice total field"), prompt="p1"), 1)
    clock.now += 7200
    agent.ask(command("heavy"), prompt="p2")
    assert router.corrections.view() == []


def test_corrections_survive_a_restart_as_numbers_only(made):
    router, agent, clock, store, tmp_path = made
    answered(router, agent.ask(say("rename the invoice total field"), prompt="p1"), 1)
    router.corrections.correct(1, "heavy")
    store.close()
    db = sqlite3.connect(tmp_path / "db")
    rows = db.execute("SELECT * FROM corrections").fetchall()
    db.close()
    assert len(rows) == 1 and not any("invoice" in str(value) for value in rows[0])
    again = Router(Config(), Store(tmp_path / "db"), clock, classify=Meaning())
    decision = Agent(again).ask(say("rename the invoice total field"), prompt="p9")
    assert decision.sent == OPUS
    again.store.close()


def test_a_forgotten_correction_stops_applying(made):
    router, agent, _, _, _ = made
    answered(router, agent.ask(say("rename the invoice total field"), prompt="p1"), 1)
    fix = router.corrections.correct(1, "heavy")
    assert router.corrections.forget(fix.id)
    assert agent.ask(say("rename the invoice total field"), prompt="p2").sent == HAIKU


def test_nothing_is_learned_from_tasks_the_classifier_did_not_judge(made):
    router, agent, _, _, _ = made
    sub = agent.ask(say("rename x"), prompt="p1", kind="subagent", agent="a", type="Explore")
    answered(router, sub, 1)
    assert router.corrections.can_correct(1) is None
    assert router.corrections.correct(1, "heavy") is None


def test_a_saved_fingerprint_from_another_model_is_ignored(tmp_path):
    store = Store(tmp_path / "db")
    store.save_correction(
        {
            "id": "abcdef123456",
            "at": 1.0,
            "tier": "heavy",
            "was": "light",
            "category": "small edit",
            "embedding": "some-other-model",
            "vector": np.ones(32, dtype=np.float32).tobytes(),
        }
    )
    store.close()
    router = Router(Config(), Store(tmp_path / "db"), Clock(), classify=Meaning())
    assert router.corrections.view() == []
    assert REVISION != "some-other-model"
    router.store.close()


def test_the_requests_page_can_correct_a_request():
    from tests.test_caching import say as send
    from tests.test_groups import network, wait_for

    groups = {"heavy": ["a/big"], "light": ["b/small"]}
    with network(groups, classify=Meaning(), a=MockProvider(), b=MockProvider()) as net:
        send(net, [{"role": "user", "content": "rename the invoice total field"}])
        row = wait_for(net, 1)[0]
        assert row["tier"] == "light" and row["correctTo"] == "heavy"
        state = net.client.put(f"/ui/api/corrections/{row['id']}", json={"tier": "heavy"}).json()
        assert [(c["was"], c["tier"]) for c in state["corrections"]] == [("light", "heavy")]
        assert net.client.get("/ui/api/requests").json()[0]["correctTo"] is None
        later = send(net, [{"role": "user", "content": "rename the invoice total field"}], task="u")
        assert later.headers["x-modelgear-tier"] == "heavy"
        gone = net.client.delete(f"/ui/api/corrections/{state['corrections'][0]['id']}").json()
        assert gone["corrections"] == []
        refused = net.client.put("/ui/api/corrections/999", json={"tier": "heavy"})
        assert refused.status_code == 400
