"""Compares ways of choosing a model, on the stored answers of bench.live.

    uv run python -m bench.compare

Both models answered every task, so each way of choosing is scored on the very same answers. What
differs is only which of the two it would have used.
"""

from __future__ import annotations

import json
import random
import tempfile
from collections import defaultdict
from pathlib import Path

from modelgear.classifier import Classifier, by_words
from modelgear.config import Config
from modelgear.router import Router
from modelgear.store import Store

from bench.grade import SYSTEM, TASKS, message
from bench.live import rows

RESULT = Path(__file__).with_name("results") / "compare.json"
# US dollars per million tokens (input, output) on OpenRouter, 2026-12-23.
PRICE = {"heavy": (0.09, 0.36), "light": (0.03, 0.13)}
ROUNDS = 10_000


def choices(classify) -> dict[str, tuple[str, str]]:
    """Where the real router sends each task, as the first message of a new conversation."""
    config = Config.model_validate(
        {
            "providers": {"p": {"base_url": "https://example.com", "format": "openai"}},
            "groups": {"heavy": {"models": ["p/big"]}, "light": {"models": ["p/little"]}},
        }
    )
    store = Store(Path(tempfile.mkdtemp(prefix="mg-compare-")) / "x.db")
    router = Router(config, store, classify=classify)
    out = {}
    for task in TASKS:
        messages = [{"role": "user", "content": message(task)}]
        body = {"model": "claude-opus-5-5", "system": SYSTEM, "messages": messages}
        headers = {
            "x-modelgear-kind": "main",
            "x-modelgear-session": task["id"],
            "x-modelgear-task": "1",
        }
        decision = router.decide(headers, json.dumps(body).encode())
        out[task["id"]] = decision.tier, decision.reason
    store.close()
    return out


def main() -> None:
    answers: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for row in rows():
        if row["status"] == 200:
            answers[row["task"], row["role"]].append(row)
    tasks = [t for t in TASKS if all(answers[t["id"], role] for role in PRICE)]
    names = [t["id"] for t in tasks]
    size = {t["id"]: t["size"] for t in tasks}

    def mean(task: str, role: str, value, all_of_them: bool = False) -> float:
        # Five replies were lost and only their marks are known, so those count for marks alone.
        got = [a for a in answers[task, role] if all_of_them or "reply" in a]
        return sum(map(value, got)) / len(got)

    right = {
        (t, r): mean(t, r, lambda a: a["right"], all_of_them=True) for t in names for r in PRICE
    }
    cost = {
        (t, r): mean(t, r, lambda a, p=PRICE[r]: a["input"] * p[0] + a["output"] * p[1]) / 1e6
        for t in names
        for r in PRICE
    }
    time = {(t, r): mean(t, r, lambda a: a["seconds"]) for t in names for r in PRICE}

    trained = Classifier()
    trained.load()
    assert trained.status == "trained"
    routed, words = choices(trained), choices(by_words)
    ways = {
        "always heavy": {t: "heavy" for t in names},
        "always light": {t: "light" for t in names},
        "modelgear": {t: routed[t][0] for t in names},
        "word rules": {t: words[t][0] for t in names},
        "perfect labels": {t: "light" if size[t] == "small" else "heavy" for t in names},
        "perfect hindsight": {
            t: "light" if right[t, "light"] >= right[t, "heavy"] else "heavy" for t in names
        },
    }

    def score(way: dict[str, str], some: list[str]) -> tuple[float, float]:
        n = len(some)
        return (
            sum(right[t, way[t]] for t in some) / n,
            sum(cost[t, way[t]] for t in some) / n,
        )

    rnd = random.Random(1)
    samples = [rnd.choices(names, k=len(names)) for _ in range(ROUNDS)]

    def spread(values: list[float]) -> list[float]:
        values = sorted(values)
        return [values[int(ROUNDS * 0.025)], values[int(ROUNDS * 0.975)]]

    out: dict = {"tasks": [], "ways": {}}
    for t in names:
        out["tasks"].append(
            {
                "task": t,
                "size": size[t],
                "sent_to": routed[t][0],
                "why": routed[t][1],
                **{f"{r}_right": right[t, r] for r in PRICE},
                **{f"{r}_output": round(mean(t, r, lambda a: a["output"])) for r in PRICE},
                "tries": [len(answers[t, r]) for r in PRICE],
            }
        )
    base = ways["always heavy"]
    for name, way in ways.items():
        good, spent = score(way, names)
        gap = spread([score(way, s)[0] - score(base, s)[0] for s in samples])
        less = spread([1 - score(way, s)[1] / score(base, s)[1] for s in samples])
        out["ways"][name] = {
            "right": good,
            "right_small": score(way, [t for t in names if size[t] == "small"])[0],
            "right_hard": score(way, [t for t in names if size[t] == "hard"])[0],
            "cost_per_1000": spent * 1000,
            "cost_per_1000_right": spent * 1000 / good,
            "saves": 1 - spent / score(base, names)[1],
            "saves_range": less,
            "right_vs_heavy": good - score(base, names)[0],
            "right_vs_heavy_range": gap,
            "light_share": sum(v == "light" for v in way.values()) / len(names),
            "seconds": sum(time[t, way[t]] for t in names) / len(names),
        }
    # Light tries everything, and heavy repeats what the tests reject. Heavy pays for its own answer
    # on top of light's, so this counts the waste that perfect hindsight leaves out.
    spent = sum(cost[t, "light"] + (1 - right[t, "light"]) * cost[t, "heavy"] for t in names)
    good = sum(right[t, "light"] + (1 - right[t, "light"]) * right[t, "heavy"] for t in names)
    small = [t for t in names if size[t] == "small"]
    out["ways"]["light first, heavy if the tests fail"] = {
        "right": good / len(names),
        "right_small": sum(
            right[t, "light"] + (1 - right[t, "light"]) * right[t, "heavy"] for t in small
        )
        / len(small),
        "saves": 1 - spent / len(names) / score(base, names)[1],
        "heavy_share": sum(1 - right[t, "light"] for t in names) / len(names),
    }
    share = out["ways"]["modelgear"]["light_share"]
    guess = [
        score({t: "light" if rnd.random() < share else "heavy" for t in names}, names)
        for _ in range(ROUNDS)
    ]
    out["ways"]["coin toss, same share"] = {
        "right": sum(g[0] for g in guess) / ROUNDS,
        "saves": 1 - sum(g[1] for g in guess) / ROUNDS / score(base, names)[1],
        "light_share": share,
    }
    RESULT.write_text(json.dumps(out, indent=1), encoding="utf-8")

    for t in out["tasks"]:
        print(
            f"{t['size']:6}{t['task']:22}heavy {t['heavy_right']:.0%} light {t['light_right']:.0%}"
            f"  -> {t['sent_to']:6}{t['why'][:60]}"
        )
    for name, w in out["ways"].items():
        print(f"{name:24}", {k: v if isinstance(v, list) else round(v, 3) for k, v in w.items()})


if __name__ == "__main__":
    main()
