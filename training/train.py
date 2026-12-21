"""Trains the task classifier and writes src/modelgear/classifier.json. See README.md."""

from __future__ import annotations

import json
import os
from pathlib import Path

# These matrices are small: with a thread per core, training is ten times slower.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "4")

import numpy as np

from modelgear.embedder import REVISION, Embedder, download

HERE = Path(__file__).parent
OUTPUT = HERE.parent / "src" / "modelgear" / "classifier.json"
FOLDS, REPEATS = 5, 4
# How alike a message and a task group's examples must be. Chosen with training/tasks.py.
NEAR = 0.35
MAX_MISSED = 0.03  # the gate is 5% on unseen prompts, so aim lower here


def read(name: str) -> list[tuple[str, str, bool]]:
    """Rows of (prompt, category, is it light)."""
    rows, category, light = [], "", False
    for line in (HERE / name).read_text(encoding="utf-8").splitlines():
        if line.startswith("["):
            category, tier = line.strip("[]").split()
            light = tier == "light"
        elif line and not line.startswith("#"):
            rows.append((line.replace("\\n", "\n"), category.replace("-", " "), light))
    return rows


def embed(rows) -> np.ndarray:
    model = Embedder()
    return np.stack([model(text) for text, _, _ in rows])


def softmax(z: np.ndarray) -> np.ndarray:
    z = np.exp(z - z.max(axis=1, keepdims=True))
    return z / z.sum(axis=1, keepdims=True)


def fit_category(x: np.ndarray, y: np.ndarray, penalty: float, steps: int = 400) -> np.ndarray:
    """Softmax regression by accelerated gradient descent. The last column is the bias."""
    x = np.hstack([x, np.ones((len(x), 1))])
    target = np.eye(y.max() + 1)[y]
    decay = np.full(x.shape[1], penalty / len(x))
    decay[-1] = 0
    rate = 1 / (0.5 * np.linalg.norm(x, 2) ** 2 / len(x) + decay.max())
    w = ahead = np.zeros((x.shape[1], target.shape[1]))
    for step in range(1, steps + 1):
        gradient = x.T @ (softmax(x @ ahead) - target) / len(x) + decay[:, None] * ahead
        new = ahead - rate * gradient
        ahead = new + (step - 1) / (step + 2) * (new - w)
        w = new
    return w


def fit_tier(x: np.ndarray, light: np.ndarray, penalty: float) -> np.ndarray:
    """Logistic regression by Newton's method: exact, and fast with only two outcomes."""
    x = np.hstack([x, np.ones((len(x), 1))])
    decay = np.diag([penalty] * (x.shape[1] - 1) + [1e-9])
    w = np.zeros(x.shape[1])
    for _ in range(25):
        p = 1 / (1 + np.exp(-x @ w))
        gradient = x.T @ (p - light) + decay @ w
        step = np.linalg.solve(x.T @ (x * (p * (1 - p))[:, None]) + decay, gradient)
        w -= step
        if np.abs(step).max() < 1e-8:
            break
    return w


def chance(w: np.ndarray, x: np.ndarray) -> np.ndarray:
    return 1 / (1 + np.exp(-(x @ w[:-1] + w[-1])))


def unseen(x: np.ndarray, light: np.ndarray, penalty: float, seed: int) -> np.ndarray:
    """For each prompt, the chance that it is light according to a model that never saw it."""
    order = np.random.default_rng(seed).permutation(len(x))
    result = np.zeros(len(x))
    for fold in range(FOLDS):
        test = order[fold::FOLDS]
        rest = np.setdiff1d(order, test)
        result[test] = chance(fit_tier(x[rest], light[rest], penalty), x[test])
    return result


def main() -> None:
    download()
    rows = read("train.txt")
    x = embed(rows)
    light = np.array([row[2] for row in rows])

    best = None
    for penalty in (0.01, 0.03, 0.1, 0.3, 1):
        p = np.stack([unseen(x, light, penalty, seed) for seed in range(REPEATS)])
        loss = -np.mean(np.where(light, np.log(p), np.log(1 - p)))
        print(f"penalty {penalty:<5} loss {loss:.4f}  right {np.mean((p > 0.5) == light):.1%}")
        if best is None or loss < best[0]:
            best = loss, penalty, p
    _, penalty, p = best
    # The lowest bar for "light" that lets through no more than MAX_MISSED of the heavy prompts.
    threshold = max(0.5, float(np.quantile(p[:, ~light], 1 - MAX_MISSED)))
    print(
        f"\npenalty {penalty}, light needs {threshold:.1%}. On prompts left out of training:\n"
        f"  heavy sent to light  {np.mean(p[:, ~light] > threshold):.1%}\n"
        f"  light sent to light  {np.mean(p[:, light] > threshold):.1%}"
    )

    names = sorted({row[1] for row in rows})
    kinds = np.array([names.index(row[1]) for row in rows])
    tier = fit_tier(x, light, penalty)
    kind = fit_category(x, kinds, 0.1)
    data = {
        "embedding": REVISION,
        "threshold": round(threshold, 4),
        "center": np.round(x.mean(axis=0), 4).tolist(),
        "near": NEAR,
        # Which categories exist on each side, so that the name shown agrees with the decision.
        "categories": {
            name: sorted({"light" if r[2] else "heavy" for r in rows if r[1] == name})
            for name in names
        },
        "tier": np.round(tier, 4).tolist(),
        "category": np.round(kind.T, 3).tolist(),
    }
    OUTPUT.write_text(json.dumps(data, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"\nWrote {OUTPUT.name}, {OUTPUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
