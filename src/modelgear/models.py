"""What we know about each model: prices, and which requests it rejects.

Prices are US dollars per million tokens, from the Anthropic pricing page on 2026-12-23.
"""

from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Model:
    input: float
    cache_read: float
    output: float
    # Prompts above this many tokens, cached ones included, cost `long_factor` times as much.
    long_from: int | None = None
    long_factor: float = 1
    # Only models checked against real agent traffic may be a light model.
    can_be_light: bool = False
    thinking_off: bool = True
    forced_tools: bool = True

    def cost(self, *, read: int = 0, write: int = 0, fresh: int = 0, out: int = 0, hour=False):
        """Dollars for one call. `hour` means cache writes that last an hour, not five minutes."""
        long = self.long_from is not None and read + write + fresh > self.long_from
        total = (
            read * self.cache_read
            + write * self.input * (2 if hour else 1.25)
            + fresh * self.input
            + out * self.output
        )
        return total * (self.long_factor if long else 1) / 1_000_000


MODELS = {
    "claude-fable-5-2": Model(8, 0.20, 40),
    "claude-fable-5-1": Model(10, 0.25, 50, thinking_off=False, forced_tools=False),
    "claude-opus-5-6": Model(4, 0.20, 20, thinking_off=False, forced_tools=False),
    "claude-opus-5-5": Model(4, 0.20, 20),
    "claude-opus-5": Model(5, 0.50, 25),
    "claude-sonnet-5-6": Model(2, 0.10, 10, thinking_off=False, forced_tools=False),
    "claude-sonnet-5-5": Model(
        2, 0.10, 10, can_be_light=True, thinking_off=False, forced_tools=False
    ),
    "claude-sonnet-5": Model(2, 0.20, 10),
    "claude-haiku-5-5": Model(
        0.10, 0.01, 0.50, long_from=100_000, long_factor=5, can_be_light=True
    ),
    "claude-haiku-4-5": Model(1, 0.10, 5),
}


def lookup(name: str) -> Model | None:
    """Find a model by ID, with or without a date on the end."""
    return MODELS.get(re.sub(r"-\d{8}$", "", name))
