"""Matches a message to the user's own task groups, by meaning, on this computer."""

from __future__ import annotations

import logging
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass

from modelgear.config import TaskGroup

log = logging.getLogger("modelgear")


@dataclass(frozen=True)
class Match:
    task: str
    group: str
    score: float | None = None


def script(text: str) -> str | None:
    """The writing system most of the text uses, such as DEVANAGARI. None for Latin letters."""
    found = Counter(unicodedata.name(c, "?").split()[0] for c in text if c.isalpha())
    if not found:
        return None
    name, count = found.most_common(1)[0]
    return name if name != "LATIN" and count >= 0.3 * found.total() else None


class TaskMatcher:
    def __init__(self, classifier: object) -> None:
        """`classifier` supplies the language model, once it has loaded."""
        self.classifier = classifier
        self.tasks: dict[str, TaskGroup] = {}
        self._vectors: dict[str, object] = {}

    def configure(self, tasks: dict[str, TaskGroup]) -> None:
        self.tasks = tasks
        wanted = {text for task in tasks.values() for text in task.examples}
        self._vectors = {text: v for text, v in self._vectors.items() if text in wanted}

    def __call__(self, text: str) -> Match | None:
        text = text.strip()
        if not text or not self.tasks:
            return None
        if letters := script(text):
            # The language model reads only English, but the letters already tell a lot.
            for name, task in self.tasks.items():
                if any(script(example) == letters for example in task.examples):
                    return Match(name, task.group)
            return None
        embed: Callable | None = getattr(self.classifier, "embed", None)
        if embed is None:
            return None
        try:
            scores = self.scores(text, embed)
        except Exception as error:  # a broken group must not stop routing
            log.warning("task groups skipped: %s", type(error).__name__)
            return None
        if not scores:
            return None
        name = max(scores, key=scores.get)
        if scores[name] < self.classifier.near:
            return None
        return Match(name, self.tasks[name].group, scores[name])

    def scores(self, text: str, embed: Callable) -> dict[str, float]:
        """How close the message is to each group: its nearest examples count most."""
        x = self._centred(embed(text))
        out = {}
        for name, task in self.tasks.items():
            near = []
            for example in task.examples:
                if script(example):
                    continue
                if example not in self._vectors:
                    self._vectors[example] = self._centred(embed(example))
                near.append(float(x @ self._vectors[example]))
            if near:
                best = sorted(near)[-2:]
                out[name] = sum(best) / len(best)
        return out

    def _centred(self, vector):
        # All sentences look somewhat alike to the model. Removing what they share leaves the topic.
        vector = vector - self.classifier.center
        return vector / ((vector @ vector) ** 0.5 or 1)
