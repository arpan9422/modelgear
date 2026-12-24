"""Draws the README's graphs from the stored results, as SVG for light and dark pages.

uv run python -m bench.charts

The graphs of real sessions need bench/results/replay.json, which stays on the computer that made
it. Without that file they are left as they are.
"""

from __future__ import annotations

import json
from html import escape
from pathlib import Path

RESULTS = Path(__file__).parent / "results"
OUT = Path(__file__).parent.parent / "docs" / "images"
FONT = "-apple-system, BlinkMacSystemFont, 'Segoe UI', Helvetica, Arial, sans-serif"
WIDTH = 760

# modelgear is always the pink one; grey is what it is compared with.
THEMES = {
    "light": {"text": "#1b2430", "soft": "#4c5866", "ours": "#c2406c", "other": "#8592a0"},
    "dark": {"text": "#e9eef3", "soft": "#abb7c4", "ours": "#e0709a", "other": "#8593a2"},
}
LINES = {"light": "#cdd5dd", "dark": "#3a4857"}


def text(x: float, y: float, words: str, fill: str, size: int = 15, **more: str) -> str:
    extra = "".join(f' {name.replace("_", "-")}="{value}"' for name, value in more.items())
    return (
        f'<text x="{x:g}" y="{y:g}" fill="{fill}" font-size="{size}"{extra}>{escape(words)}</text>'
    )


def bar(y: float, width: float, height: float, fill: str) -> str:
    """Square at the baseline, rounded at the end that shows the value."""
    if width < 4:
        return f'<rect x="0" y="{y:g}" width="2" height="{height:g}" fill="{fill}"/>'
    flat = width - 4
    return (
        f'<path d="M0 {y:g}h{flat:.1f}a4 4 0 0 1 4 4v{height - 8:g}a4 4 0 0 1-4 4H0z"'
        f' fill="{fill}"/>'
    )


def save(name: str, theme: str, height: float, label: str, marks: list[str]) -> None:
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {height:g}" width="{WIDTH}"'
        f' role="img" aria-label="{escape(label)}" font-family="{escape(FONT)}">\n'
        + "\n".join(marks)
        + "\n</svg>\n"
    )
    (OUT / f"{name}-{theme}.svg").write_text(svg, "utf-8", newline="\n")


def cost(policies: dict) -> None:
    rows = [
        ("Without modelgear", "without modelgear"),
        ("Only choosing models", "only routing"),
        ("Hour-long cache instead", "hour-long cache"),
        ("modelgear", "modelgear"),
    ]
    values = [(label, policies[key]["cost"]) for label, key in rows]
    top = max(value for _, value in values)
    for theme, ink in THEMES.items():
        marks = []
        for i, (label, value) in enumerate(values):
            ours = label == "modelgear"
            weight = "600" if ours else "400"
            y = i * 54
            width = value / top * (WIDTH - 90)
            marks.append(text(0, y + 16, label, ink["text"], font_weight=weight))
            marks.append(bar(y + 25, width, 18, ink["ours" if ours else "other"]))
            shown = f"${value:.2f}"
            marks.append(text(width + 10, y + 39, shown, ink["text"], font_weight=weight))
        label = "; ".join(f"{label}: ${value:.2f}" for label, value in values)
        save("cost", theme, len(values) * 54, label, marks)


def kept(policies: dict) -> None:
    base = policies["without modelgear"]["cost"]
    costs = {0: base, 30: policies["only keeping the cache alive"]["cost"]}
    costs |= {n: policies[f"kept alive for {n} min"]["cost"] for n in (10, 20, 60, 120)}
    points = [(n, (1 - costs[n] / base) * 100) for n in sorted(costs)]
    left, right, top, bottom = 48, WIDTH - 24, 14, 224
    x = lambda n: left + n / 120 * (right - left)  # noqa: E731
    y = lambda value: bottom - value / 25 * (bottom - top)  # noqa: E731
    for theme, ink in THEMES.items():
        marks = []
        for tick in range(0, 26, 5):
            at = y(tick)
            marks.append(f'<path d="M{left} {at:g}H{right}" stroke="{LINES[theme]}"/>')
            marks.append(text(left - 10, at + 5, f"{tick}%", ink["soft"], 13, text_anchor="end"))
        for n in (0, 10, 20, 30, 60, 120):
            marks.append(text(x(n), bottom + 22, str(n), ink["soft"], 13, text_anchor="middle"))
        marks.append(text(left, bottom + 44, "Minutes kept alive", ink["soft"], 13))
        path = " ".join(f"{x(n):.1f},{y(value):.1f}" for n, value in points)
        marks.append(
            f'<polyline points="{path}" fill="none" stroke="{ink["ours"]}" stroke-width="2"'
            ' stroke-linejoin="round"/>'
        )
        for n, value in points:
            marks.append(
                f'<circle cx="{x(n):.1f}" cy="{y(value):.1f}" r="4.5" fill="{ink["ours"]}"/>'
            )
            if n == 30:  # what modelgear does
                marks.append(
                    text(x(n) + 4, y(value) - 12, f"{value:.0f}%", ink["text"], font_weight="600")
                )
        label = "Saved by minutes kept alive: "
        label += ", ".join(f"{n} minutes {value:.1f}%" for n, value in points)
        save("kept-alive", theme, bottom + 50, label, marks)


NAMES = {
    "nothing wrong": "Nothing goes wrong",
    "busy": "3 in 10 requests refused",
    "fails for a while": "Provider fails for a while",
    "free allowance": "Free allowance ends after 100",
    "down": "Provider down the whole time",
    "key": "Key stops working",
    "cut off": "1 in 10 replies cut off halfway",
}


def failures(found: dict) -> None:
    rows = [
        (row["name"], row["direct"]["answered"], row["modelgear"]["answered"])
        for row in found["rows"]
    ]
    for theme, ink in THEMES.items():
        marks = []
        for x, who, name in ((0, "other", "Without modelgear"), (170, "ours", "With modelgear")):
            marks.append(f'<rect x="{x}" y="3" width="12" height="12" rx="3" fill="{ink[who]}"/>')
            marks.append(text(x + 19, 14, name, ink["text"]))
        for i, (name, direct, ours) in enumerate(rows):
            y = 38 + i * 58
            known = next((words for part, words in NAMES.items() if part in name.lower()), name)
            marks.append(text(0, y + 14, known, ink["text"]))
            for value, who, at in ((direct, "other", y + 22), (ours, "ours", y + 35)):
                width = value / found["requests"] * (WIDTH - 50)
                marks.append(bar(at, width, 11, ink[who]))
                marks.append(text(max(width, 2) + 8, at + 10, str(value), ink["text"], 12))
        label = f"Requests answered out of {found['requests']}: "
        label += "; ".join(f"{n}: {a} without, {b} with modelgear" for n, a, b in rows)
        save("failures", theme, 38 + len(rows) * 58, label, marks)


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    failures(json.loads((RESULTS / "failures.json").read_text("utf-8")))
    replay = RESULTS / "replay.json"
    if replay.exists():
        policies = json.loads(replay.read_text("utf-8"))["policies"]
        cost(policies)
        kept(policies)


if __name__ == "__main__":
    main()
