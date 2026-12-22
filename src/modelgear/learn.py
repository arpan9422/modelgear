"""Learns from the user's corrections, on this computer.

When the user says a task went to the wrong group, with /heavy, /light or a button on the
Requests page, modelgear keeps that task's fingerprint: the classifier's numbers for its meaning,
never its text. New tasks that mean nearly the same then follow the correction.
"""

from __future__ import annotations

import secrets
import time
from collections import OrderedDict
from dataclasses import dataclass

from modelgear.store import Store

# Tasks the user may still correct from the Requests page, in memory only.
REMEMBER = 500
# /heavy or /light corrects the task before it only if typed soon after.
COMMAND_WINDOW = 1800
TIERS = ("light", "heavy")


@dataclass
class Correction:
    id: str
    at: float
    tier: str  # where the user said it belongs
    was: str  # where modelgear had sent it
    category: str
    vector: object  # centred, for comparing

    def view(self) -> dict:
        return {
            "id": self.id,
            "at": self.at,
            "tier": self.tier,
            "was": self.was,
            "category": self.category,
        }


@dataclass
class Judged:
    vector: object
    tier: str
    category: str
    key: str
    at: float


class Corrections:
    def __init__(self, store: Store, classifier: object, clock=time.time) -> None:
        self.store, self.classifier, self.clock = store, classifier, clock
        self.recent: OrderedDict[int, Judged] = OrderedDict()
        self.last: dict[str, int] = {}  # conversation -> its last judged task
        self._saved: list[Correction] | None = None

    @property
    def ready(self) -> bool:
        return getattr(self.classifier, "embed", None) is not None

    def vector(self, text: str) -> object | None:
        embed = getattr(self.classifier, "embed", None)
        return embed(text) if embed is not None and text.strip() else None

    @property
    def saved(self) -> list[Correction]:
        """Loaded once the classifier is ready, as the fingerprints are its own."""
        if self._saved is None:
            if not self.ready:
                return []
            from modelgear import embedder

            np, revision = embedder.np, embedder.REVISION
            self._saved = [
                Correction(
                    row["id"],
                    row["at"],
                    row["tier"],
                    row["was"],
                    row["category"],
                    self._centred(np.frombuffer(row["vector"], dtype=np.float32)),
                )
                for row in self.store.corrections
                if row["embedding"] == revision
            ]
        return self._saved

    def noted(self, id: int, key: str, vector: object, tier: str, category: str) -> None:
        """A task the classifier judged, which the user may still correct."""
        if tier not in TIERS:
            return
        self.recent[id] = Judged(vector, tier, category or "", key, self.clock())
        self.recent.move_to_end(id)
        while len(self.recent) > REMEMBER:
            self.recent.popitem(last=False)
        self.last[key] = id

    def can_correct(self, id: int) -> str | None:
        """The group a task could be moved to, if it can be."""
        judged = self.recent.get(id)
        if not judged or not self.ready:
            return None
        if any(c.at == judged.at for c in self.saved):
            return None
        return "light" if judged.tier == "heavy" else "heavy"

    def correct(self, id: int, tier: str) -> Correction | None:
        judged = self.recent.get(id)
        if tier not in TIERS or not judged or judged.tier == tier or not self.ready:
            return None
        from modelgear import embedder

        raw = embedder.np.asarray(judged.vector, dtype=embedder.np.float32)
        correction = Correction(
            secrets.token_hex(6),
            judged.at,
            tier,
            judged.tier,
            judged.category,
            self._centred(raw),
        )
        self.saved.append(correction)
        self.store.save_correction(
            {
                "id": correction.id,
                "at": correction.at,
                "tier": tier,
                "was": judged.tier,
                "category": judged.category,
                "embedding": embedder.REVISION,
                "vector": raw.tobytes(),
            }
        )
        judged.tier = tier
        return correction

    def after_command(self, key: str, command: str) -> Correction | None:
        """/heavy or /light, typed soon after a task that went the other way, corrects it."""
        id = self.last.get(key)
        judged = self.recent.get(id) if id is not None else None
        if not judged or self.clock() - judged.at > COMMAND_WINDOW:
            return None
        return self.correct(id, command)

    def near(self, vector: object) -> Correction | None:
        """The correction this task means nearly the same as, if any."""
        if vector is None or not self.saved:
            return None
        x = self._centred(vector)
        best = max(self.saved, key=lambda c: float(x @ c.vector))
        return best if float(x @ best.vector) >= self.classifier.near else None

    def forget(self, id: str) -> bool:
        before = len(self.saved)
        self._saved = [c for c in self.saved if c.id != id]
        self.store.delete_correction(id)
        return len(self._saved) < before

    def view(self) -> list[dict]:
        return [c.view() for c in sorted(self.saved, key=lambda c: c.at, reverse=True)]

    def _centred(self, vector):
        # As for task groups: what all sentences share is removed, leaving the topic.
        vector = vector - self.classifier.center
        return vector / ((vector @ vector) ** 0.5 or 1)
