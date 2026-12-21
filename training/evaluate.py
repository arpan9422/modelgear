"""Measures the shipped classifier on prompts it never saw. See README.md."""

from __future__ import annotations

import math
import time

import numpy as np
from train import read

from modelgear.classifier import Classifier, by_words


def interval(hits: int, total: int) -> str:
    """The 95% range the true rate probably lies in, given how few prompts there are."""
    z, p = 1.96, hits / total
    middle = (p + z * z / (2 * total)) / (1 + z * z / total)
    spread = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / (1 + z * z / total)
    return f"{middle - spread:.0%} to {middle + spread:.0%}"


def shortest_first(train, light_share: float):
    """A baseline that only looks at length: short prompts are light."""
    cut = np.quantile([len(text) for text, _, _ in train], light_share)
    return lambda text: len(text) <= cut


def main() -> None:
    model = Classifier()
    model.load()
    assert model.embed, "the trained classifier did not load"
    train, rows = read("train.txt"), read("heldout.txt")
    methods = {
        "trained": lambda text: model(text).light,
        "word rules": lambda text: by_words(text).light,
        "length only": shortest_first(train, np.mean([light for _, _, light in train])),
        "always heavy": lambda text: False,
    }
    heavy = [text for text, _, light in rows if not light]
    light = [text for text, _, light in rows if light]
    print(f"{'':14}{'heavy sent to light':>22}{'light sent to light':>22}{'right overall':>16}")
    scores = {}
    for name, is_light in methods.items():
        missed = sum(map(is_light, heavy))
        caught = sum(map(is_light, light))
        right = (len(heavy) - missed + caught) / len(rows)
        scores[name] = right
        print(f"{name:14}{missed / len(heavy):>22.1%}{caught / len(light):>22.1%}{right:>16.1%}")
    missed = [text for text in heavy if model(text).light]
    print(f"\nLikely true rate of heavy sent to light: {interval(len(missed), len(heavy))}")
    for text in missed:
        print(f"  {model(text).confidence:.0%} sure: {text[:90]!r}")

    times = []
    for text, _, _ in rows:
        start = time.perf_counter()
        model(text)
        times.append((time.perf_counter() - start) * 1000)
    print(
        f"\nTime per prompt: {np.median(times):.1f} ms, 95% under {np.quantile(times, 0.95):.1f} ms"
    )

    passed = len(missed) <= 0.05 * len(heavy) and scores["trained"] == max(scores.values())
    print("\nPasses the release gate" if passed else "\nFAILS the release gate")
    raise SystemExit(not passed)


if __name__ == "__main__":
    main()
