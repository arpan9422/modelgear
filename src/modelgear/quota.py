"""How much of each provider's free allowance is left, so a request goes where it still fits.

Learned three ways, all kept in memory only:
- headers that providers send with every reply, such as Groq's `x-ratelimit-remaining-tokens`;
- OpenRouter's key page, which counts the free requests used today across all `:free` models;
- the reason in a refusal, such as Gemini saying its daily free requests are used up.
Between those, requests are counted here, so a model is passed over before it refuses.
"""

from __future__ import annotations

import re
import time
from collections import deque
from collections.abc import Iterable
from dataclasses import dataclass

from modelgear.config import Target

DAY = 86400
# OpenRouter's limit for its free models, on top of the daily count its key page gives.
FREE_PER_MINUTE = 20
# Gemini's daily free allowance starts again at midnight Pacific time, about 08:00 UTC.
PACIFIC_MIDNIGHT = 8 * 3600
PART = re.compile(r"(\d+(?:\.\d+)?)(ms|h|m|s)")
UNIT = {"h": 3600, "m": 60, "s": 1, "ms": 0.001}


@dataclass
class Window:
    what: str  # "requests" or "tokens"
    limit: int | None
    left: int
    resets: float  # when it is full again
    per: str = ""  # " today" when it is a daily allowance


@dataclass
class Short:
    until: float
    why: str


def seconds(text: str | None) -> float | None:
    """'1h55m12s', '577ms', '6m0s' or '30' as seconds."""
    if not text:
        return None
    text = text.strip()
    try:
        return max(float(text), 0)
    except ValueError:
        pass
    parts = PART.findall(text)
    if not parts or "".join(n + u for n, u in parts) != text:
        return None
    return sum(float(n) * UNIT[u] for n, u in parts)


def is_free(target: Target, host: str) -> bool:
    return host == "openrouter.ai" and target.model.endswith(":free")


def next_midnight(now: float, offset: int = 0) -> float:
    return (now - offset) // DAY * DAY + DAY + offset


def wait(until: float, now: float) -> str:
    left = max(until - now, 0)
    if left < 90:
        return f"{left:.0f} s"
    if left < 5400:
        return f"{left / 60:.0f} min"
    return f"{left / 3600:.1f} h".replace(".0 h", " h")


class Quotas:
    def __init__(self, clock=time.time) -> None:
        self.clock = clock
        self.windows: dict[str, dict[str, Window]] = {}  # model or "provider:free" -> windows
        self.blocked: dict[str, Short] = {}
        self.free_minute: dict[str, deque[float]] = {}  # provider -> times of free requests
        self.replied: set[str] = set()  # models that have answered, with or without numbers
        self.hosts: dict[str, str] = {}  # provider -> host, for telling free models apart

    def _free_key(self, target: Target) -> str | None:
        return (
            f"{target.provider}:free"
            if is_free(target, self.hosts.get(target.provider, ""))
            else None
        )

    def heard(self, target: Target, headers) -> None:
        """Read the allowance a provider reports with a reply."""
        now = self.clock()
        self.replied.add(str(target))
        for what in ("requests", "tokens"):
            left = headers.get(f"x-ratelimit-remaining-{what}")
            if left is None or not str(left).strip().lstrip("-").isdigit():
                continue
            limit = headers.get(f"x-ratelimit-limit-{what}")
            reset = seconds(headers.get(f"x-ratelimit-reset-{what}"))
            self.windows.setdefault(str(target), {})[what] = Window(
                what,
                int(limit) if limit and str(limit).isdigit() else None,
                max(int(left), 0),
                now + (reset if reset is not None else 60),
            )

    def sent(self, target: Target) -> None:
        """Count a request as it goes, before any reply says how much is left."""
        now = self.clock()
        for window in self.windows.get(str(target), {}).values():
            if window.what == "requests" and window.resets > now:
                window.left = max(window.left - 1, 0)
        if key := self._free_key(target):
            times = self.free_minute.setdefault(target.provider, deque())
            times.append(now)
            while times and times[0] <= now - 60:
                times.popleft()
            if (daily := self.windows.get(key, {}).get("requests")) and daily.resets > now:
                daily.left = max(daily.left - 1, 0)  # OpenRouter counts failed tries too

    def account(self, provider: str, data: dict) -> None:
        """OpenRouter's key page: how many free requests are left today."""
        daily = data.get("free_model_daily_requests")
        if not isinstance(daily, dict) or not isinstance(daily.get("remaining"), int):
            return
        now = self.clock()
        limit = daily.get("limit") if isinstance(daily.get("limit"), int) else None
        self.windows.setdefault(f"{provider}:free", {})["requests"] = Window(
            "requests", limit, max(daily["remaining"], 0), next_midnight(now), " today"
        )

    def refused(self, target: Target, body: bytes) -> None:
        """Learn from a 429 that says which allowance ran out, as Google's do."""
        text = body.decode("utf-8", "replace")
        quota = re.findall(r'"quotaId"\s*:\s*"([^"]+)"', text)
        if not quota:
            return
        now = self.clock()
        if any("PerDay" in name for name in quota):
            until = next_midnight(now, PACIFIC_MIDNIGHT)
            self.blocked[str(target)] = Short(until, "its free requests for today are used up")
            return
        delay = re.search(r'"retryDelay"\s*:\s*"([^"]+)"', text)
        pause = seconds(delay.group(1)) if delay else None
        self.blocked[str(target)] = Short(
            now + (pause or 60), "its limit for this minute is used up"
        )

    def short(self, target: Target, tokens: int = 0) -> Short | None:
        """Why this model cannot take a request of about this many tokens right now."""
        now = self.clock()
        if (block := self.blocked.get(str(target))) and block.until > now:
            return block
        windows = list(self.windows.get(str(target), {}).values())
        if key := self._free_key(target):
            windows += self.windows.get(key, {}).values()
            times = [t for t in self.free_minute.get(target.provider, ()) if t > now - 60]
            if len(times) >= FREE_PER_MINUTE:
                return Short(
                    times[0] + 60, f"its {FREE_PER_MINUTE} free requests a minute are used"
                )
        for w in windows:
            if w.what == "tokens" and w.limit and tokens > w.limit:
                return Short(
                    now + 60,
                    f"this request, about {tokens:,} tokens, is more than its "
                    f"{w.limit:,}-token limit",
                )
            if w.resets <= now:
                continue  # full again
            if w.what == "requests" and w.left <= 0:
                limit = f"{w.limit:,} " if w.limit else ""
                return Short(w.resets, f"its {limit}requests{w.per} are used up")
            if w.what == "tokens" and tokens > w.left:
                return Short(w.resets, f"only {w.left:,} of its tokens for this minute are left")
        return None

    def view(self, target: Target) -> str | None:
        """What is left, for the page: '26 of 50 free requests left today'."""
        now = self.clock()
        said = []
        free = self.windows.get(self._free_key(target) or "", {}).get("requests")
        if free and free.resets > now:
            said.append(f"{free.left:,} of {free.limit or '?'} free requests left today")
        requests = self.windows.get(str(target), {}).get("requests")
        if requests and requests.limit:
            left = requests.left if requests.resets > now else requests.limit
            said.append(f"{left:,} of {requests.limit:,} requests left")
            if requests.resets > now and left < requests.limit:
                said[-1] += f", full again in {wait(requests.resets, now)}"
        tokens = self.windows.get(str(target), {}).get("tokens")
        if tokens and tokens.limit:
            said.append(f"{tokens.limit:,} tokens a minute")
        return "; ".join(said) or None

    def pools(self, targets: Iterable[Target]) -> list[dict]:
        """Each free allowance once, with the models that draw on it, for the Overview page."""
        now = self.clock()
        sharing: dict[str, list[Target]] = {}
        for target in dict.fromkeys(targets):
            sharing.setdefault(self._free_key(target) or str(target), []).append(target)
        found = []
        for key, members in sharing.items():
            short = self.short(members[0])
            found.append(
                {
                    "provider": members[0].provider,
                    "models": [str(target) for target in members],
                    "windows": [
                        {
                            "what": w.what,
                            "left": w.left if w.resets > now else w.limit,
                            "limit": w.limit,
                            "daily": bool(w.per),
                            "seconds": round(w.resets - now) if w.resets > now else None,
                        }
                        for w in self.windows.get(key, {}).values()
                        if w.limit
                    ],
                    "short": short and {"why": short.why, "seconds": round(short.until - now)},
                    "replied": any(str(target) in self.replied for target in members),
                }
            )
        return found


def body_tokens(raw: str) -> int:
    """About how many tokens a request holds, without counting picture data as text."""
    pictures = re.findall(r'"data"\s*:\s*"([A-Za-z0-9+/=]{200,})"', raw)
    size = len(raw) - sum(len(p) for p in pictures)
    return size // 5 + 1500 * len(pictures)  # JSON names and spaces make text look longer
