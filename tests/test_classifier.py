"""The trained classifier's plumbing. How well it judges is measured by training/evaluate.py."""

from __future__ import annotations

import hashlib
import json
import logging
import time

import numpy as np
import pytest
from fastapi import FastAPI, Request, Response
from fastapi.responses import StreamingResponse

from modelgear import embedder
from modelgear.classifier import FOLLOW_UP, UNSURE, WEIGHTS, Classifier, by_words
from modelgear.config import Config, home
from modelgear.router import Router
from modelgear.store import Store
from tests.conftest import serve

CONTENT = bytes(range(256)) * 400


def ready(light: float, threshold: float = 0.8) -> Classifier:
    """A loaded classifier that gives every prompt the same chance of being light."""
    c = Classifier()
    c.embed = lambda text: np.array([1.0, 0.0])
    c.threshold = threshold
    c.tier = np.array([0.0, 0.0, np.log(light / (1 - light))])
    c.categories = {"debugging": ["heavy"], "reading": ["light"], "tests": ["heavy", "light"]}
    c.category = np.array([[2.0, 0, 0], [3.0, 0, 0], [1.0, 0, 0]])
    return c


def test_only_a_confident_answer_goes_light():
    assert ready(0.9)("what is this?").light
    guess = ready(0.7)("what is this?")
    assert not guess.light and guess.category == "reading, but not clearly small"
    assert not ready(0.1)("what is this?").light


def test_the_category_shown_agrees_with_the_decision():
    assert ready(0.9)("x").category == "reading"
    assert ready(0.1)("x").category == "debugging"
    assert ready(0.1)("x").confidence == pytest.approx(0.9)


@pytest.mark.parametrize(
    "text", ["", "word " * 100, "a\n" * 8, "यह कोड क्या करता है?", "这个函数做什么"]
)
def test_what_the_model_cannot_judge_is_heavy(text):
    assert not ready(0.99)(text).light


@pytest.mark.parametrize(
    "text",
    ["rm -rf the logs folder", "drop table customers", "delete old users from the database"]
    + ["rename the user_id column in the database", "git push --force", "run this in production"],
)
def test_what_cannot_be_undone_is_never_light(text):
    assert not ready(0.99)(text).light and not by_words(text).light


@pytest.mark.parametrize("text", ["remove the unused import", "change the column width to 20px"])
def test_harmless_edits_still_can_be(text):
    assert ready(0.99)(text).light


def test_agreement_is_still_a_follow_up():
    assert ready(0.99)("yes, go ahead") is FOLLOW_UP
    assert ready(0.99)("नमस्ते") is UNSURE


def test_word_rules_stand_in_until_it_loads():
    text = "what is the best name for my cat"
    assert Classifier()(text) == by_words(text)


def test_the_router_asks_the_classifier(tmp_path):
    asked = []
    store = Store(tmp_path / "x.db")
    router = Router(Config(), store, classify=lambda text: asked.append(text) or ready(0.9)(text))
    headers = {"x-modelgear-kind": "main", "x-modelgear-session": "s", "x-modelgear-task": "t"}
    message = {"role": "user", "content": "why is the sky blue?"}
    body = json.dumps({"model": "claude-opus-5-5", "max_tokens": 9, "messages": [message]}).encode()
    decision = router.decide(headers, body)
    assert (decision.tier, decision.category) == ("light", "reading")
    router.decide(headers, body)
    assert asked == ["why is the sky blue?"]  # once per task, not once per request
    store.close()


def test_the_shipped_weights_fit_the_embedding_model():
    data = json.loads(WEIGHTS.read_text(encoding="utf-8"))
    assert data["embedding"] == embedder.REVISION
    assert len(data["tier"]) == embedder.SIZE + 1
    assert np.array(data["category"]).shape == (len(data["categories"]), embedder.SIZE + 1)
    assert 0.5 <= data["threshold"] < 1


# --- downloading ---


@pytest.fixture
def source(monkeypatch):
    """A stand-in for Hugging Face that records the ranges asked for."""
    app = FastAPI()
    app.state.ranges, app.state.content, app.state.pause = [], CONTENT, 0

    @app.get("/{path:path}")
    def file(request: Request) -> Response:
        app.state.ranges.append(request.headers["range"])
        start = int(request.headers["range"][6:-1])
        if start >= len(app.state.content):
            return Response(status_code=416)
        rest = app.state.content[start:]

        def pieces():
            yield rest[:30_000]
            time.sleep(app.state.pause)
            yield rest[30_000:]

        return StreamingResponse(pieces(), status_code=206)

    checksum = hashlib.sha256(CONTENT).hexdigest()
    monkeypatch.setattr(embedder, "FILES", {"model.onnx": ("model.onnx", checksum)})
    with serve(app) as url:
        monkeypatch.setattr(embedder, "SOURCE", url)
        yield app.state


def test_a_download_continues_where_it_stopped(source):
    embedder.folder().mkdir(parents=True)
    part = embedder.folder() / "model.onnx.part"
    part.write_bytes(CONTENT[:1000])
    embedder.download()
    assert source.ranges == ["bytes=1000-"]
    assert (embedder.folder() / "model.onnx").read_bytes() == CONTENT
    assert not part.exists() and not embedder.missing()
    embedder.download()
    assert len(source.ranges) == 1  # nothing more to fetch


def test_a_complete_part_only_needs_checking(source):
    embedder.folder().mkdir(parents=True)
    (embedder.folder() / "model.onnx.part").write_bytes(CONTENT)
    embedder.download()
    assert not embedder.missing()


def test_a_crawling_connection_is_replaced(source, monkeypatch):
    monkeypatch.setattr(embedder, "SLOW", 10**12)
    monkeypatch.setattr(embedder, "SLOW_AFTER", 0.05)
    source.pause = 0.2
    embedder.download()
    assert len(source.ranges) > 1 and source.ranges[1] != "bytes=0-"
    assert not embedder.missing()


def test_a_changed_file_is_refused_and_not_kept(source):
    source.content = b"something else"
    with pytest.raises(ValueError, match="checksum"):
        embedder.download()
    assert list(embedder.folder().iterdir()) == []


def test_without_internet_the_word_rules_stay(source, monkeypatch, caplog):
    monkeypatch.setattr(embedder, "SOURCE", "http://127.0.0.1:1")
    monkeypatch.setattr(embedder, "ATTEMPTS", 1)
    c = Classifier()
    with caplog.at_level(logging.WARNING):
        c.load()
    assert c.status == "words" and "simple word rules" in caplog.text
    assert c("what does this do?").light
    assert not (home() / "models" / "bge-small-en-v1.5" / "model.onnx").exists()
