"""Remembers which models just failed, so the next request tries a working one first."""

from __future__ import annotations

import time
from collections.abc import Iterable
from dataclasses import dataclass

from modelgear.config import Target
from modelgear.quota import Quotas

UNREACHABLE = 0
# Seconds to leave a model alone after each kind of failure.
REST = {UNREACHABLE: 30, 401: 300, 402: 300, 403: 300, 404: 300, 408: 30, 429: 60}
LONGEST = 3600
# These say something about the account or the service, not only the one model.
WHOLE_PROVIDER = {UNREACHABLE, 401, 402}


@dataclass
class Rest:
    until: float
    status: int
    why: str = ""  # set when an allowance is used up, rather than after a failure


class Health:
    def __init__(self, clock=time.time) -> None:
        self.clock = clock
        self.resting: dict[str, Rest] = {}
        self.quotas = Quotas(clock)

    def failed(self, target: Target, status: int, retry_after: str | None = None) -> None:
        seconds = REST.get(status, 30 if status >= 500 else 0)
        if not seconds:
            return  # the request was at fault, not the model
        if retry_after:
            try:
                seconds = max(float(retry_after), 1)
            except ValueError:
                pass  # a date; the usual rest will do
        key = target.provider if status in WHOLE_PROVIDER else str(target)
        self.resting[key] = Rest(self.clock() + min(seconds, LONGEST), status)

    def worked(self, target: Target) -> None:
        self.resting.pop(target.provider, None)
        self.resting.pop(str(target), None)

    def forget(self, provider: str) -> None:
        """Something about this provider changed, such as its key."""
        for key in [k for k in self.resting if k == provider or k.startswith(f"{provider}/")]:
            del self.resting[key]

    def rest(self, target: Target, tokens: int = 0) -> Rest | None:
        """Why to pass this model over for now: it just failed, or its allowance is used up."""
        for key in (target.provider, str(target)):
            rest = self.resting.get(key)
            if rest and rest.until > self.clock():
                return rest
        if short := self.quotas.short(target, tokens):
            return Rest(short.until, 429, short.why)
        return None

    def order(self, targets: Iterable[Target], tokens: int = 0) -> list[Target]:
        """Working models first. Resting ones stay in the list, in case nothing else answers."""
        return sorted(targets, key=lambda target: self.rest(target, tokens) is not None)
