"""Requests while they run, and the last few after: for the Overview page and the terminal log.

Kept in memory only. The text of prompts and replies is kept only when the user turns it on, and
even then never written to disk: it is shown on the page and printed in the terminal.
"""

from __future__ import annotations

import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field

from modelgear.config import Target
from modelgear.models import lookup
from modelgear.relay import Record
from modelgear.usage import Usage, UsageTap

KEEP_FINISHED = 30
PROMPT_CHARS = 2_000
LOG_TEXT = 300  # characters of the prompt and reply printed in the terminal


@dataclass
class Flight:
    id: int
    kind: str | None
    tier: str
    reason: str
    requested: str
    prompt: str = ""
    at: float = field(default_factory=time.time)
    started: float = field(default_factory=time.monotonic)
    group: str = ""
    provider: str = ""
    model: str = ""
    tried: list[dict] = field(default_factory=list)  # models that failed first, and why
    status: int | None = None
    seconds: float | None = None
    first: float | None = None  # seconds until the model wrote anything
    complete: bool = False
    usage: Usage = field(default_factory=Usage)
    reply: str = ""
    note: str = ""
    tap: UsageTap | None = None

    def trying(self, group: str, target: Target) -> None:
        self.group, self.provider, self.model = group, target.provider, target.model

    def failed(self, target: Target, status: int) -> None:
        self.tried.append({"model": str(target), "status": status})

    @property
    def done(self) -> bool:
        return self.status is not None

    def finish(self, record: Record) -> None:
        tap, self.tap = self.tap, None
        if record.target:
            self.trying(record.group or self.group, record.target)
        self.status, self.seconds, self.complete = record.status, record.seconds, record.complete
        self.usage, self.note = record.usage, record.note
        if tap is not None:
            if tap.first is not None:
                self.first = max(tap.first - self.started, 0.0)
            self.reply = "".join(tap.text)
        self.tried = [
            {"model": str(f.attempt.target), "status": f.status} for f in record.failures
        ] or self.tried

    def phase(self) -> str:
        if self.done:
            return "done" if self.status == 200 else "failed"
        if self.tap is None:
            return "waiting"
        return self.tap.phase or "waiting"

    def view(self, now: float, text: bool) -> dict:
        tap = self.tap
        usage = self.usage
        estimate = (tap.chars // 4) if tap else 0
        first = self.first
        if first is None and tap and tap.first is not None:
            first = tap.first - self.started
        return {
            "id": self.id,
            "at": self.at,
            "kind": self.kind,
            "tier": self.group or self.tier,
            "chosen": self.tier,
            "reason": self.reason + (f"; {self.note}" if self.note else ""),
            "requested": self.requested,
            "provider": self.provider,
            "model": self.model,
            "tried": self.tried,
            "phase": self.phase(),
            "tool": tap.tool if tap and tap.phase == "tool" else "",
            "status": self.status,
            "seconds": self.seconds if self.done else now - self.started,
            "first": first,
            "complete": self.complete,
            "input": usage.input,
            "cacheRead": usage.cache_read,
            "cacheWrite": usage.cache_write,
            "output": usage.output if self.done else estimate,
            "thinking": usage.thinking,
            "estimated": not self.done,
            "cost": cost(self) if self.done else None,
            "prompt": self.prompt if text else "",
            "reply": (self.reply if self.done else "".join(tap.text) if tap else "")
            if text
            else "",
        }


def asked(data: dict) -> str:
    """The latest thing the agent sent: what the person typed, or else what its tools returned."""
    messages = data.get("messages") or []
    for message in reversed(messages):
        if not isinstance(message, dict) or message.get("role") != "user":
            continue
        content = message.get("content")
        if isinstance(content, str):
            return content[:PROMPT_CHARS]
        parts = []
        for block in content if isinstance(content, list) else []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "text":
                parts.append(str(block.get("text") or ""))
            elif block.get("type") == "tool_result":
                inner = block.get("content")
                if isinstance(inner, list):
                    inner = " ".join(str(b.get("text") or "") for b in inner if isinstance(b, dict))
                parts.append(f"[tool result] {inner or ''}")
            elif block.get("type") == "image":
                parts.append("[image]")
        return "\n".join(p for p in parts if p.strip())[:PROMPT_CHARS]
    return ""


def cost(flight: Flight) -> float | None:
    """In US dollars, where the price is known. Free models cost nothing."""
    if flight.model.endswith(":free"):
        return 0.0
    model = lookup(flight.model)
    if model is None:
        return None
    u = flight.usage
    return model.cost(read=u.cache_read, write=u.cache_write, fresh=u.input, out=u.output)


class Live:
    def __init__(self) -> None:
        self.running: OrderedDict[int, Flight] = OrderedDict()
        self.finished: deque[Flight] = deque(maxlen=KEEP_FINISHED)

    def start(self, flight: Flight) -> Flight:
        self.running[flight.id] = flight
        return flight

    def end(self, flight: Flight, record: Record) -> None:
        flight.finish(record)
        self.running.pop(flight.id, None)
        self.finished.appendleft(flight)

    def view(self, text: bool) -> dict:
        now = time.monotonic()
        return {
            "running": [flight.view(now, text) for flight in self.running.values()],
            "finished": [flight.view(now, text) for flight in self.finished],
        }


def log_lines(flight: Flight, text: bool) -> list[str]:
    """What the terminal shows for a finished request."""
    u = flight.usage
    head = f"#{flight.id} {flight.kind or 'request'} -> {flight.group or flight.tier}"
    head += f": {flight.provider}/{flight.model}" if flight.model else ""
    if flight.status == 200:
        head += f"  ok in {flight.seconds:.1f} s"
        if flight.first is not None:
            head += f", first words after {flight.first:.1f} s"
        if not flight.complete:
            head += ", cut short"
    else:
        head += f"  error {flight.status} after {flight.seconds or 0:.1f} s"
    lines = [head]
    if flight.status == 200:
        tokens = f"tokens: {u.input + u.cache_read + u.cache_write:,} in"
        prompt = u.input + u.cache_read + u.cache_write
        if u.cache_read or u.cache_write:
            share = round(100 * u.cache_read / prompt) if prompt else 0
            tokens += f" ({share}% from cache"
            tokens += f", {u.cache_write:,} cached now)" if u.cache_write else ")"
        tokens += f", {u.output:,} out"
        if u.thinking:
            tokens += f" ({u.thinking:,} thinking)"
        writing = (flight.seconds or 0) - (flight.first or 0)
        if u.output and writing > 0.2:
            tokens += f", {u.output / writing:,.0f} tokens/s"
        price = cost(flight)
        if price is not None:
            tokens += ", free" if price == 0 else f", about ${price:.4f}"
        lines.append(tokens)
    why = flight.reason + (f"; {flight.note}" if flight.note else "")
    if why:
        lines.append(f"why: {why}")
    for tried in flight.tried:
        status = tried["status"]
        lines.append(
            f"tried first: {tried['model']} ({f'error {status}' if status else 'unreachable'})"
        )
    if text and flight.prompt:
        lines.append(f"asked: {short(flight.prompt)}")
    if text and flight.reply:
        lines.append(f"reply: {short(flight.reply)}")
    return lines


def short(value: str) -> str:
    flat = " ".join(value.split())
    return flat if len(flat) <= LOG_TEXT else flat[: LOG_TEXT - 1] + "…"
