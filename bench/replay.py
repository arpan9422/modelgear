"""Replays real Claude Code sessions through the real router, to see what it would have saved.

    uv run python -m bench.replay PATH_TO_SESSIONS [--until 2026-12-23T10:00:00+00:00]

Everything stays on this computer. Prompts are read only to route them; the result holds totals
and no text. Each call's size and time are the real ones. What is simulated is who answers, and
what the prompt cache then charges. It assumes the light model needs the same calls as the heavy
one did, which flatters it, so the result also shows what happens when it needs more.
"""

from __future__ import annotations

import json
import statistics
import sys
import tempfile
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from modelgear import models
from modelgear.classifier import Classifier, by_words
from modelgear.config import Config, TaskGroup
from modelgear.relay import Record
from modelgear.router import Router
from modelgear.store import Store
from modelgear.tasks import TaskMatcher
from modelgear.usage import Usage
from modelgear.warm import AFTER, LEAST, LIFE

RESULT = Path(__file__).with_name("results") / "replay.json"
LIGHT = "claude-haiku-5-5"
HOUR = 3600


@dataclass(frozen=True)
class Timing:
    """How long caches last, and how many minutes modelgear keeps them alive in pauses."""

    hour: bool = False
    keep: int = 0

    @property
    def life(self) -> int:
        return HOUR if self.hour else LIFE


DEFAULT = Timing()  # what Claude Code asks for with an API key
KEPT = Timing(keep=Config().routing.keep_warm)
LONG = Timing(hour=True)  # what it asks for on a subscription, or when told to
# The task group from examples/free.yaml.
GIT = [
    "Write a commit message for these changes",
    "Summarise this diff in one line",
    "Suggest a branch name",
    "Undo my last commit but keep the files",
]


@dataclass
class Call:
    at: float
    model: str
    context: int  # every prompt token, cached or not
    read: int  # what the provider really took from its cache
    write_5m: int
    write_1h: int
    fresh: int
    output: int

    def billed(self) -> float:
        price = models.lookup(self.model)
        # `write` at two lifetimes, so two parts of one bill.
        return price.cost(
            read=self.read, write=self.write_1h, fresh=self.fresh, out=self.output, hour=True
        ) + price.cost(write=self.write_5m)


@dataclass
class Task:
    id: str
    text: str
    calls: list[Call] = field(default_factory=list)


@dataclass
class Thread:
    session: str
    agent: str | None
    agent_type: str | None
    tasks: list[Task] = field(default_factory=list)


def typed(message: dict) -> str:
    content = message.get("content")
    if isinstance(content, str):
        return content
    if any(b.get("type") == "tool_result" for b in content):
        return ""
    return "\n\n".join(b["text"] for b in content if b.get("type") == "text")


def read_thread(path: Path) -> Thread:
    agent = path.stem if path.parent.name == "subagents" else None
    kind = None
    if agent and (meta := path.with_suffix(".meta.json")).exists():
        kind = json.loads(meta.read_text(encoding="utf-8")).get("agentType")
    session = path.parent.parent.name if agent else path.stem
    thread = Thread(session, agent, kind)
    calls: dict[str, tuple[Task, Call]] = {}
    for line in path.open(encoding="utf-8"):
        row = json.loads(line)
        if row.get("type") == "user" and not row.get("isMeta") and not row.get("isCompactSummary"):
            text = typed(row["message"])
            if text and (agent is None or not thread.tasks):
                thread.tasks.append(Task(str(len(thread.tasks)), text))
        if row.get("type") != "assistant" or not thread.tasks:
            continue
        message = row["message"]
        if not models_known(message["model"]):
            continue
        u = message["usage"]
        made = u.get("cache_creation") or {}
        hour = made.get("ephemeral_1h_input_tokens", 0)
        read, write = u.get("cache_read_input_tokens") or 0, u["cache_creation_input_tokens"] or 0
        # One reply is saved as several rows. The last one has the final count.
        owner = calls[message["id"]][0] if message["id"] in calls else thread.tasks[-1]
        at = datetime.fromisoformat(row["timestamp"]).timestamp()
        calls[message["id"]] = (
            owner,
            Call(
                calls[message["id"]][1].at if message["id"] in calls else at,
                message["model"],
                u["input_tokens"] + read + write,
                read,
                write - hour,
                hour,
                u["input_tokens"],
                u["output_tokens"],
            ),
        )
    for task, call in calls.values():
        task.calls.append(call)
    thread.tasks = [t for t in thread.tasks if t.calls]
    return thread


def models_known(name: str) -> bool:
    return name.startswith("claude-")


class Caches:
    """What each model's prompt cache holds of one conversation, and what a call then costs."""

    def __init__(
        self,
        base: int = 0,
        shared: dict[str, float] | None = None,
        timing: Timing = DEFAULT,
        agent: str | None = None,
    ) -> None:
        self.held: dict[str, tuple[int, float]] = {}
        self.last = 0
        self.timing = timing
        self.keep = 0 if agent else timing.keep * 60  # subagents are not kept alive
        self.latest: str | None = None  # the model that answered last, whose cache is kept
        self.renewals = 0
        self.kept_for = 0.0  # what keeping it alive cost
        # The instructions and tools, which every chat begins with, and when each model saw them.
        self.base, self.shared = base, {} if shared is None else shared

    def ask(self, model: str, call: Call) -> Usage:
        if self.latest:
            self.pause(self.held[self.latest][1], call.at)
        held, at = self.held.get(model, (0, -1e18))
        if call.at - at > self.timing.life:
            held = 0
        if call.context < self.last:  # compacted: only the unchanged start can be reused
            held = min(held, call.read)
        read = min(held, call.context)
        if call.at - self.shared.get(model, -1e18) <= self.timing.life:
            read = max(read, min(self.base, call.context))
        self.shared[model] = call.at
        self.held[model] = (call.context, call.at)
        self.last, self.latest = call.context, model
        return Usage(cache_read=read, cache_write=call.context - read, output=call.output)

    def pause(self, start: float, end: float) -> None:
        """What modelgear does between two requests: renew the cache until time is up."""
        held, _ = self.held[self.latest]
        if held < LEAST:
            return
        times = int(min(end - start, self.keep) // AFTER)
        self.renewals += times
        self.kept_for += times * price(self.latest, Usage(cache_read=held))
        self.held[self.latest] = (held, start + times * AFTER)

    def close(self) -> float:
        """The conversation is over, which modelgear cannot know, so it goes on for a while."""
        if self.latest:
            self.pause(self.held[self.latest][1], float("inf"))
        return self.kept_for


def price(model: str, usage: Usage, timing: Timing = DEFAULT) -> float:
    return models.lookup(model).cost(
        read=usage.cache_read, write=usage.cache_write, out=usage.output, hour=timing.hour
    )


def route(
    threads: list[Thread],
    classify,
    guard: bool = True,
    more: float = 1.0,
    base: int = 0,
    tasks=None,
    timing: Timing = DEFAULT,
) -> dict:
    """Send every call through the real router. `more`: how many times the calls light needs."""
    now = [0.0]
    config = Config()
    if not guard:
        config.routing.switch_margin = float("-inf")
    store = Store(Path(tempfile.mkdtemp(prefix="mg-replay-")) / "x.db")
    match = TaskMatcher(classify)
    match.configure(tasks or {})
    router = Router(config, store, clock=lambda: now[0], classify=classify, match=match)
    out = {"cost": 0.0, "light_calls": 0, "calls": 0, "light_cost": 0.0, "tasks": []}
    out |= {"keeping": 0.0, "renewals": 0}
    out["reasons"] = Counter()
    shared: dict[str, float] = {}
    for thread in threads:
        caches = Caches(base, shared, timing, thread.agent)
        for task in thread.tasks:
            seen, spent, first = Counter(), 0.0, None
            for n, call in enumerate(task.calls):
                now[0] = call.at
                headers = {
                    "user-agent": "claude-cli",
                    "x-claude-code-request-class": "subagent" if thread.agent else "main",
                    "x-claude-code-session-id": thread.session,
                    "x-claude-code-prompt-id": f"{thread.agent}-{task.id}",
                }
                if thread.agent:
                    headers["x-claude-code-agent-id"] = thread.agent
                    headers["x-claude-code-agent-type"] = thread.agent_type or "general-purpose"
                messages = [{"role": "user", "content": task.text}]
                if n:
                    use = {"type": "tool_use", "id": "t", "name": "x", "input": {}}
                    result = {"type": "tool_result", "tool_use_id": "t", "content": "x"}
                    messages += [
                        {"role": "assistant", "content": [use]},
                        {"role": "user", "content": [result]},
                    ]
                ttl = {"ttl": "1h"} if timing.hour else {}
                hold = {"cache_control": {"type": "ephemeral", **ttl}}
                system = [{"type": "text", "text": "s", **hold}]
                body = {"model": call.model, "system": system, "messages": messages}
                decision = router.decide(headers, json.dumps(body).encode())
                first = first or decision
                group, target = decision.plan[0]
                usage = caches.ask(target.model, call)
                record = Record("/v1/messages", 200, 0, None, usage, True, None, group, target)
                router.finished(decision, record)
                times = more if group == "light" else 1
                cost = price(target.model, usage, timing)
                if times > 1:  # the extra calls read the same conversation from cache
                    again = Usage(cache_read=call.context, output=call.output)
                    cost += (times - 1) * price(target.model, again, timing)
                spent += cost
                seen[group] += 1
            out["cost"] += spent
            out["calls"] += len(task.calls)
            out["light_calls"] += seen["light"]
            light = seen["light"] > 0
            out["light_cost"] += spent if light else 0
            if not thread.agent:
                out["reasons"][simple(first.reason)] += 1
            out["tasks"].append(
                {
                    "light": light,
                    "agent": bool(thread.agent),
                    "calls": len(task.calls),
                    "output": sum(c.output for c in task.calls),
                    "cost": spent,
                    "context": task.calls[0].context,
                    "category": first.category,
                    "confidence": first.confidence,
                }
            )
        out["cost"] += caches.close()
        out["keeping"] += caches.kept_for
        out["renewals"] += caches.renewals
    store.close()
    return out


def simple(reason: str) -> str:
    """A reason without its numbers, so that equal ones add up."""
    for start in ("new task", "follow-up", "no price", "same task"):
        if reason.startswith(start):
            return reason.split(", about")[0].split(", under")[0]
    return "the switch guard kept it" if "would lose the cache" in reason else reason


def fixed(threads: list[Thread], pick, base: int = 0, timing: Timing = DEFAULT) -> float:
    total = 0.0
    shared: dict[str, float] = {}
    for thread in threads:
        caches = Caches(base, shared, timing, thread.agent)
        for task in thread.tasks:
            for call in task.calls:
                model = pick(call)
                total += price(model, caches.ask(model, call), timing)
        total += caches.close()
    return total


def fresh(threads: list[Thread], base: int) -> list[Thread]:
    """The same tasks, each begun in a new chat: `base` tokens of instructions and tools, plus what
    the task itself added. It leaves out files a new chat would have to read again."""
    out = []
    for thread in threads:
        if thread.agent:
            out.append(thread)
            continue
        for task in thread.tasks:
            low = task.calls[0].context
            calls = []
            for call in task.calls:
                low = min(low, call.context)
                context = base + call.context - low
                read = min(call.read, base)
                calls.append(Call(call.at, call.model, context, read, 0, 0, 0, call.output))
            new = Thread(f"{thread.session}-{task.id}", None, None, [Task("0", task.text, calls)])
            out.append(new)
    return out


def where_it_goes(threads: list[Thread]) -> dict:
    """The heavy-only bill, by what was charged and by how long tasks were."""
    kinds, sizes, counts = Counter(), Counter(), Counter()
    breaks = {"times": 0, "cost": 0.0, "under half an hour": 0}
    for thread in threads:
        caches = Caches()
        for task in thread.tasks:
            n = len(task.calls)
            size = "1 to 5 calls" if n <= 5 else "6 to 20 calls" if n <= 20 else "over 20 calls"
            size = "subagents" if thread.agent else size
            counts[size] += 1
            for call in task.calls:
                held, at = caches.held.get(call.model, (0, 0))
                u = caches.ask(call.model, call)
                if held and call.at - at > LIFE:
                    breaks["under half an hour"] += call.at - at <= 1800
                    again = min(held, call.context)
                    breaks["times"] += 1
                    breaks["cost"] += price(call.model, Usage(cache_write=again))
                kinds["reading the conversation from cache"] += price(
                    call.model, Usage(cache_read=u.cache_read)
                )
                kinds["adding to the cache"] += price(call.model, Usage(cache_write=u.cache_write))
                kinds["writing answers"] += price(call.model, Usage(output=u.output))
                sizes[size] += price(call.model, u)
    return {
        "kinds": kinds,
        "sizes": sizes,
        "tasks": counts,
        "after a break of over five minutes": breaks,
    }


def hindsight(threads: list[Thread], most: int, base: int = 0, timing: Timing = DEFAULT) -> float:
    """Tasks that turned out to need at most this many calls go light. No router can know that
    beforehand; it shows how much perfect judgement could save."""
    total = 0.0
    shared: dict[str, float] = {}
    for thread in threads:
        caches = Caches(base, shared, timing, thread.agent)
        for task in thread.tasks:
            for call in task.calls:
                small = not thread.agent and len(task.calls) <= most
                model = LIGHT if small else call.model
                total += price(model, caches.ask(model, call), timing)
        total += caches.close()
    return total


def pays_from() -> list[dict]:
    """One task moved to light in the middle of a heavy conversation, and then back: how much
    cheaper that is, by conversation size and number of calls. 500 tokens written per call."""
    rows = []
    for context in (10_000, 25_000, 50_000, 100_000, 200_000, 300_000):
        for calls in (1, 3, 5, 10, 20, 40):
            step = 1_500  # tokens each call adds
            heavy = light = back = 0.0
            for n in range(calls):
                size = context + n * step
                new = step if n else 500
                heavy += price("claude-opus-5-5", Usage(0, new, size - new, 500))
                made, had = (size, 0) if n == 0 else (step, size - step)
                light += price(LIGHT, Usage(0, made, had, 500))
            # Heavy's cache is still warm, but it has not seen what light did.
            added = calls * step
            back = price("claude-opus-5-5", Usage(cache_write=added, cache_read=0))
            back -= price("claude-opus-5-5", Usage(cache_read=added))
            rows.append({"context": context, "calls": calls, "saves": 1 - (light + back) / heavy})
    return rows


def main() -> None:
    folder = Path(sys.argv[1]).expanduser()
    threads = [read_thread(p) for p in sorted(folder.rglob("*.jsonl"))]
    if "--until" in sys.argv:  # leaves out the work on this benchmark itself
        end = datetime.fromisoformat(sys.argv[sys.argv.index("--until") + 1]).timestamp()
        for thread in threads:
            thread.tasks = [t for t in thread.tasks if t.calls[0].at < end]
    threads = [t for t in threads if t.tasks]
    trained = Classifier()
    trained.load()
    if trained.status != "trained":
        raise SystemExit("the trained classifier did not load")
    calls = [c for t in threads for k in t.tasks for c in k.calls]
    unknown = {c.model for c in calls} - models.MODELS.keys()

    result: dict = {
        "sessions": sum(t.agent is None for t in threads),
        "subagents": sum(t.agent is not None for t in threads),
        "tasks": sum(len(t.tasks) for t in threads if not t.agent),
        "calls": len(calls),
        "models": Counter(c.model for c in calls),
        "days": round((max(c.at for c in calls) - min(c.at for c in calls)) / 86400, 1),
        "median_context": statistics.median(c.context for c in calls),
        "largest_context": max(c.context for c in calls),
        "unknown_to_modelgear": sorted(unknown),
    }
    for name in unknown:  # stands in for models modelgear has no price for
        models.MODELS[name] = models.MODELS["claude-opus-5-6"]
    result["billed"] = sum(c.billed() for c in calls)
    policies: dict = {}
    heavy = lambda c: c.model  # noqa: E731
    policies["without modelgear"] = {"cost": fixed(threads, heavy)}
    policies["modelgear"] = route(threads, trained, timing=KEPT)
    policies["only keeping the cache alive"] = {"cost": fixed(threads, heavy, timing=KEPT)}
    policies["only routing"] = route(threads, trained)
    for minutes in (10, 20, 60, 120):
        timing = Timing(keep=minutes)
        policies[f"kept alive for {minutes} min"] = {"cost": fixed(threads, heavy, timing=timing)}
    policies["hour-long cache"] = {"cost": fixed(threads, heavy, timing=LONG)}
    policies["hour-long cache, modelgear"] = route(threads, trained, timing=LONG)
    policies["modelgear, no switch guard"] = route(threads, trained, guard=False, timing=KEPT)
    policies["modelgear, word rules"] = route(threads, by_words, timing=KEPT)
    for more in (2, 5):
        name = f"modelgear, light needs {more}x the calls"
        policies[name] = route(threads, trained, more=more, timing=KEPT)
    git = {"git": TaskGroup(group="light", examples=GIT)}
    policies["modelgear, with a git task group"] = route(threads, trained, tasks=git, timing=KEPT)
    for most in (5, 20):
        name = f"perfect hindsight, up to {most} calls go light"
        policies[name] = {"cost": hindsight(threads, most, timing=KEPT)}
    sonnet = lambda c: "claude-sonnet-5-6"  # noqa: E731
    policies["everything on Sonnet"] = {"cost": fixed(threads, sonnet)}
    policies["everything on Sonnet, kept alive"] = {"cost": fixed(threads, sonnet, timing=KEPT)}
    result["sessions apart"] = {}
    for n, id in enumerate(sorted({t.session for t in threads}), 1):
        own = [t for t in threads if t.session == id]
        result["sessions apart"][f"session {n}"] = {
            "calls": sum(len(k.calls) for t in own for k in t.tasks),
            "without modelgear": fixed(own, heavy),
            "modelgear": route(own, trained, timing=KEPT)["cost"],
        }
    result["where"] = where_it_goes(threads)
    result["pays_from"] = pays_from()

    base = min(t.tasks[0].calls[0].context for t in threads if not t.agent)
    new = fresh(threads, base)
    result["fresh"] = {
        "base": base,
        "without modelgear": fixed(new, heavy, base),
        "modelgear": route(new, trained, base=base, timing=KEPT)["cost"],
    }
    # Totals only: nothing about a single task is kept.
    said_small = [
        t for t in policies["modelgear, no switch guard"]["tasks"] if t["light"] and not t["agent"]
    ]
    mine = [t for t in policies["modelgear"]["tasks"] if not t["agent"]]
    quick = [t for t in mine if t["calls"] <= 5]
    result["judging"] = {
        "tasks": len(mine),
        "done in 5 calls or fewer": len(quick),
        "of those judged small": sum(t["calls"] <= 5 for t in said_small),
        "judged small in all": len(said_small),
        "not sure, so heavy": sum(t["confidence"] is None for t in mine),
    }
    result["policies"] = {
        name: {k: v for k, v in p.items() if k != "tasks"} for name, p in policies.items()
    }
    RESULT.parent.mkdir(exist_ok=True)
    RESULT.write_text(json.dumps(result, indent=1), encoding="utf-8")
    show(result)


def show(result: dict) -> None:
    base = result["policies"]["without modelgear"]["cost"]
    print({k: v for k, v in result.items() if k not in ("policies", "pays_from")})
    for name, p in result["policies"].items():
        line = f"{name:45}${p['cost']:>9.2f} {p['cost'] / base - 1:>+7.1%}"
        if "calls" in p:
            line += f"   light: {p['light_calls']} of {p['calls']} calls"
            line += f", kept alive {p['renewals']} times for ${p['keeping']:.2f}"
        print(line)
    print(dict(result["policies"]["modelgear"]["reasons"]))
    for name, part in result["where"].items():
        print(name, {k: round(v, 2) for k, v in part.items()})
    print("each task in a new chat:", result["fresh"])
    for r in result["pays_from"]:
        print(
            f"{r['context']:>8,} tokens {r['calls']:>3} calls {r['saves']:+.0%}",
            end="\n" if r["calls"] == 40 else " | ",
        )
    print(result["judging"])


if __name__ == "__main__":
    main()
