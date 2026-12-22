"""Decides whether a task looks heavy or light.

A small model, trained as described in training/README.md, judges what the task means. A few
cautious word rules stand in for it while it loads. Anything not clearly small counts as heavy.
"""

from __future__ import annotations

import functools
import json
import logging
import math
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

WEIGHTS = Path(__file__).with_name("classifier.json")
MAX_LIGHT = 400


@dataclass(frozen=True)
class Guess:
    category: str
    light: bool
    confidence: float | None  # None when it could go either way


FOLLOW_UP = Guess("follow-up", False, 1.0)
UNSURE = Guess("unclear", False, None)

CONTINUES = re.compile(
    r"(yes|yep|yeah|no|ok|okay|sure|continue|go on|go ahead|do it|proceed|thanks|thank you"
    r"|looks good|lgtm|perfect|great|try again|keep going|please|\W)+",
    re.IGNORECASE,
)
HARD = re.compile(
    r"\b(design|architect\w*|plan|refactor\w*|debug\w*|investigat\w*|root cause|race|deadlock"
    r"|concurren\w*|migrat\w*|securit\w*|vulnerab\w*|optimi[sz]\w*|performance|slow\w*|rewrite"
    r"|implement\w*|integrat\w*|build an?|create|why|fail\w*|crash\w*|errors?|bugs?|broken|auth\w*"
    r"|best|should|compare|review|audit|test coverage"
    r"|fix(?!\s+(the\s+|a\s+|this\s+)?(typo|spelling|lint|format|whitespace)))\b",
    re.IGNORECASE,
)
# However simple they sound, mistakes here cannot be undone.
RISKY = re.compile(
    r"\b(rm -\w*[rf]|drop (the |all )?(table|database|column|index|schema)|truncate"
    r"|force[- ]push|push (-f|--force)|reset --hard|in(to)? prod(uction)?|prod(uction)? (db|data)"
    r"|(delete|wipe|erase|purge|clear|remove) .*\b(database|table|users|customers|backups?|bucket)"
    r"|(rename|alter|change) .*\b(column|table)\b.*\b(database|db)|alter table)\b",
    re.IGNORECASE,
)
EASY = [
    ("git text", r"\b(commit message|changelog|pr (title|description)|release notes?)\b"),
    (
        "small edit",
        r"\b(typos?|spelling|whitespace|rename|lint|reformat|format|bump|docstrings?"
        r"|add a comment)\b",
    ),
    ("shell task", r"^(please )?(run|install|start|stop|restart|commit|push|pull|checkout)\b"),
    (
        "reading",
        r"^(please |can you |could you )?(what|where|which|who|when|how many|is|are|does|do"
        r"|explain|summari[sz]e|describe|show|list|find|read|look up|print|count)\b",
    ),
]


def by_words(text: str) -> Guess:
    """The simple rules, used until the trained classifier has loaded, or if it cannot."""
    text = text.strip()
    if guess := _obvious(text):
        return guess
    if HARD.search(text):
        return Guess("complex work", False, 0.8)
    for category, pattern in EASY:
        if re.search(pattern, text, re.IGNORECASE):
            return Guess(category, True, 0.75)
    return UNSURE


def _obvious(text: str) -> Guess | None:
    if not text:
        return UNSURE
    if len(text) <= 80 and CONTINUES.fullmatch(text):
        return FOLLOW_UP
    if len(text) > MAX_LIGHT or text.count("\n") > 6:
        return Guess("long request", False, 0.6)
    if RISKY.search(text):
        return Guess("hard to undo", False, 1.0)
    return None


class Classifier:
    """Judges a task by its meaning, on this computer. Works at once, and better once loaded."""

    def __init__(self) -> None:
        self.embed = None
        self.status = "loading"  # then "trained", or "words" if it could not load

    def load(self) -> None:
        """Slow the first time, when it downloads the embedding model. Never raises."""
        try:
            from modelgear import embedder

            if embedder.missing():
                log.info("downloading the task classifier (35 MB, first time only)")
                embedder.download()
            data = json.loads(WEIGHTS.read_text(encoding="utf-8"))
            if data["embedding"] != embedder.REVISION:
                raise ValueError("classifier.json was trained for another embedding model")
            self.threshold = data["threshold"]
            self.categories = data["categories"]
            self.center = embedder.np.array(data["center"])  # for matching task groups
            self.near = data["near"]
            self.tier = embedder.np.array(data["tier"])
            self.category = embedder.np.array(data["category"])
            embed = functools.lru_cache(maxsize=64)(embedder.Embedder())
            embed("warm up")
            self.embed = embed  # one task is read for several purposes, so each is read once
            self.status = "trained"
            log.info("task classifier ready")
        except Exception as error:
            self.status = "words"
            log.warning(
                "task classifier not available (%s), using simple word rules. "
                "It will try again at the next start.",
                type(error).__name__,
            )

    def __call__(self, text: str) -> Guess:
        text = text.strip()
        if self.embed is None:
            return by_words(text)
        if guess := _obvious(text):
            return guess
        letters = [c for c in text if c.isalpha()]
        if sum(c.isascii() for c in letters) < 0.8 * len(letters):
            return UNSURE  # the model only knows English
        x = self.embed(text)
        light = 1 / (1 + math.exp(-(self.tier[:-1] @ x + self.tier[-1])))
        scores = self.category[:, :-1] @ x + self.category[:, -1]
        ranked = [name for _, name in sorted(zip(scores, self.categories, strict=True))][::-1]
        if light > self.threshold:
            side = "light"
        elif light < 0.5:
            side = "heavy"
        else:
            return Guess(f"{ranked[0]}, but not clearly small", False, None)
        category = next(name for name in ranked if side in self.categories[name])
        return Guess(category, side == "light", light if side == "light" else 1 - light)
