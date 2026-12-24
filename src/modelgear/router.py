"""Chooses a group of models for each request and remembers the choice for the rest of the task.

Groups come from the config. "heavy" is the safe one: anything unclear goes there, and it backs up
every other group. When it holds "provider/*", it means whatever model the agent asked for, so
routing can only lower the price of a request, never raise it.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field

from modelgear import translate
from modelgear.classifier import FOLLOW_UP, Guess, by_words
from modelgear.config import AS_ASKED, Config, Target
from modelgear.health import Health
from modelgear.images import Sight
from modelgear.learn import Corrections
from modelgear.message import Body
from modelgear.models import MODELS, Model, lookup
from modelgear.relay import Record
from modelgear.store import Store
from modelgear.tasks import Match

# Starting guesses for the switch guard, until there is history to learn them from.
CALLS_PER_TASK = 8
OUTPUT_PER_CALL = 500
CHANCE_OF_RETURN = 0.5
log = logging.getLogger("modelgear")

# A conversation stays on the model that last answered it for this long after its last turn, so
# the provider can reuse its prompt cache. Moving costs the whole conversation at full price.
STAY = 3600
# Prompts shorter than this are not cached by most providers, so a miss means nothing.
CACHEABLE = 1024
# Where a conversation last differed is worked out from hashes, kept in memory only.
REMEMBER_PREFIXES = 300
# Agents move their cache markers to the newest message every turn. That changes nothing cached.
MARKER = re.compile(r',?\s*"cache_control":\s*\{[^{}]*\}')
# Requests that belong to a conversation. Side requests, such as titles, have their own prompts.
ROUTED = ("main", "subagent", "workflow", "compaction")
# Stand in for models whose price we do not know.
HEAVY_PRICE, LIGHT_PRICE = MODELS["claude-opus-5-5"], MODELS["claude-haiku-5-5"]


@dataclass
class Conversation:
    """One agent's thread. Each subagent has its own."""

    tier: str = "heavy"
    task: str | None = None
    override: str | None = None  # set by /heavy and /light, on the main conversation only
    context: int = 0  # tokens, as of the last reply
    caches: dict[str, dict] = field(default_factory=dict)  # model -> tokens, at, hour
    turns: dict[str, str] = field(default_factory=dict)  # group -> the model whose turn it was
    last: dict[str, dict] = field(default_factory=dict)  # group -> model that answered, and when

    def warm(self, model: str, now: float) -> int:
        cache = self.caches.get(model)
        if not cache or now - cache["at"] > (3600 if cache["hour"] else 300):
            return 0
        return min(cache["tokens"], self.context)


@dataclass
class Decision:
    tier: str
    reason: str
    requested: str
    sent: str
    kind: str | None = None
    session: str | None = None
    agent: str | None = None
    category: str | None = None
    confidence: float | None = None
    hour: bool = False
    id: int = 0
    provider: str = ""
    # The first part of the request that differs from this conversation's last one: 0 for the
    # system prompt and tools, n for message n. None if it only grew.
    changed: int | None = None
    cache: str = ""  # why the provider's cache was not used, when it should have been
    vector: object = field(default=None, repr=False, compare=False)  # the new task's meaning
    # Every model that may answer, best first, each with the group it is there for.
    plan: list[tuple[str, Target]] = field(default_factory=list)


class Router:
    def __init__(
        self,
        config: Config,
        store: Store,
        clock=time.time,
        classify: Callable[[str], Guess] = by_words,
        match: Callable[[str], Match | None] = lambda text: None,
        health: Health | None = None,
        sight: Sight | None = None,
    ) -> None:
        self.classify = classify
        self.sight = sight or Sight()
        self.match = match
        self.health = health or Health()
        self.store = store
        self.clock = clock
        self.salt = secrets.token_bytes(16)
        self.dealt: dict[str, int] = {}  # group -> how many conversations it was given
        self.prefixes: OrderedDict[str, list[str]] = OrderedDict()
        self.prompts: dict[str, dict] = {}  # conversation -> its last prompt's size, model, time
        self.caching: set[str] = set()  # models seen reusing a cache
        self.corrections = Corrections(store, classify, clock)
        self.configure(config)
        self.conversations = {
            key: Conversation(**state)
            for key, state in store.conversations.items()
            if state.keys() <= Conversation.__dataclass_fields__.keys()
        }

    def configure(self, config: Config) -> None:
        self.config = config
        self.settings = config.routing
        self.groups = config.groups
        self.targets = {name: group.targets for name, group in config.groups.items()}
        # Whether heavy requests keep the model the agent chose.
        self.follows = self.targets["heavy"][0].model == AS_ASKED

        def claude_prices(target: Target) -> bool:
            known = target.model == AS_ASKED or lookup(target.model)
            return bool(known) and config.providers[target.provider].host == "api.anthropic.com"

        exact = all(claude_prices(self.targets[name][0]) for name in ("heavy", "light"))
        # Other providers charge differently, so say whose prices an estimate used.
        self.price_note = "" if exact else " at Claude prices"
        self.light_price = lookup(self.targets["light"][0].model) or LIGHT_PRICE

    def decide(self, headers: Mapping[str, str], raw: bytes) -> Decision:
        body = Body.parse(raw)
        # Our own names come first, for agents other than Claude Code. They are never forwarded.
        kind = headers.get("x-modelgear-kind") or headers.get("x-claude-code-request-class")
        session = headers.get("x-modelgear-session") or headers.get("x-claude-code-session-id")
        task = headers.get("x-modelgear-task") or headers.get("x-claude-code-prompt-id")
        if not kind and not session and "claude" not in headers.get("user-agent", "").lower():
            # An agent that says nothing about itself. Tell its conversations apart by how they
            # start. An old Claude Code is left out: its permission checks look the same.
            kind = "main"
            session = hmac.new(self.salt, body.opening().encode(), "sha256").hexdigest()[:16]
            task = str(len(body.data["messages"]))
        agent = headers.get("x-claude-code-agent-id")
        decision = Decision(
            "heavy", "", body.model, body.model, kind, session, agent, hour=body.hour_cache()
        )
        if pinned := headers.get("x-modelgear-target"):
            target = Target.parse(pinned)
            if target.provider in self.config.providers and target.model != AS_ASKED:
                decision.kind = decision.session = None
                decision.tier, decision.reason = "pinned", "asked for by name"
                decision.plan = [("pinned", target)]
                decision.provider, decision.sent = target.provider, target.model
                return decision
        if not self.follows and body.model.startswith("claude-haiku"):
            decision.tier = "light" if self.usable("light", body) else "heavy"
            decision.reason = "the agent asked for a small model"
        elif not self.settings.enabled:
            decision.reason = "routing is turned off"
        elif not kind or not session:
            decision.reason = "the agent did not say what kind of request this is"
        elif kind not in ROUTED:
            # Includes auto mode's permission checks, which must never move to a weaker model.
            decision.reason = "side request, kept on the model the agent chose"
            if not self.follows:
                decision.reason = "side request, never moved to a lighter model"
        else:
            self._route(decision, headers, body, task)
        if decision.kind in ROUTED and decision.session:
            self._compare(decision, body)
        self._plan(decision, body)
        return decision

    def _compare(self, decision: Decision, body: Body) -> None:
        """Note where this request stops matching the conversation's last one."""
        data = body.data

        def digest(value: object) -> str:
            text = json.dumps(value, ensure_ascii=False, default=str)
            if '"cache_control"' in text:  # the search is slow, and most messages have none
                text = MARKER.sub("", text)
            return hashlib.sha256(text.encode()).hexdigest()[:16]

        parts = [digest([data.get("system"), data.get("tools")])]
        parts += [digest(message) for message in data["messages"]]
        key = self.key(decision)
        before = self.prefixes.pop(key, None)
        self.prefixes[key] = parts
        while len(self.prefixes) > REMEMBER_PREFIXES:
            self.prefixes.popitem(last=False)
        if before:
            for at, old in enumerate(before):
                if at >= len(parts) or parts[at] != old:
                    decision.changed = at
                    break

    def _route(
        self, decision: Decision, headers: Mapping[str, str], body: Body, task: str | None
    ) -> None:
        key = self.key(decision)
        main = self.conversations.setdefault(f"{decision.session}/", Conversation())
        talk = self.conversations.setdefault(key, Conversation())
        agent_type = headers.get("x-claude-code-agent-type")

        if "x-claude-code-context-compacted" in headers:
            talk.context, talk.caches = 0, {}
        text, command, new_task = "", None, False
        if decision.kind == "main" and task and task != talk.task:
            text, command = body.prompt()
            # A background notice also gets a new ID, but nobody typed anything.
            new_task = bool(text or command)
            talk.task = task
        if (mode := headers.get("x-modelgear-mode")) in ("heavy", "light", "auto"):
            command = mode
        if command:
            main.override = None if command == "auto" else command
            if command in ("heavy", "light") and (
                fixed := self.corrections.after_command(key, command)
            ):
                log.info("noted: tasks like the last one go %s from now on", fixed.tier)

        previous = talk.tier if talk.tier in self.groups else "heavy"
        if decision.kind == "compaction":
            tier, reason = previous, "compaction, kept on the same model to reuse its cache"
        elif main.override:
            tier, reason = main.override, f"you chose /{main.override}"
        elif agent_type == "fork":
            tier, reason = main.tier, "fork, kept on its parent's model to reuse its cache"
        elif decision.kind in ("subagent", "workflow"):
            tier = "heavy" if agent_type == "Plan" else self.settings.subagents
            reason = f"{agent_type or decision.kind} agent"
        elif not new_task:
            tier, reason = previous, "same task"
        else:
            tier, reason = self._classify(decision, talk, body, text)

        if tier != "heavy" and (problem := self._not_in(tier, body)):
            tier, reason = "heavy", problem
        talk.tier = tier
        decision.tier, decision.reason = tier, reason
        self.store.save_conversation(key, asdict(talk))
        if main is not talk and command:
            self.store.save_conversation(f"{decision.session}/", asdict(main))

    def _classify(
        self, decision: Decision, talk: Conversation, body: Body, text: str
    ) -> tuple[str, str]:
        guess = self.classify(text)
        decision.category, decision.confidence = guess.category, guess.confidence
        if guess is FOLLOW_UP:
            return talk.tier, "follow-up, kept on the same model"
        if guess.category != "hard to undo" and (found := self.match(text)):
            decision.category, decision.confidence = found.task, None
            return found.group, f"new task: matches your '{found.task}' tasks"
        decision.vector = self.corrections.vector(text)
        fix = self.corrections.near(decision.vector)
        if fix and (fix.tier == "heavy" or guess.category != "hard to undo"):
            day = time.strftime("%d %b", time.localtime(fix.at)).lstrip("0")
            return fix.tier, f"new task: like one you moved to {fix.tier} on {day}"
        if not guess.light:
            hard = "" if guess.confidence is None else ", looks hard"
            return "heavy", f"new task: {guess.category}{hard}"
        if talk.tier == "light":
            return "light", f"new task: {guess.category}, looks small"
        worth, saving = self._worth_switching(decision, talk, len(body.text) // 4)
        if not worth:
            return "heavy", f"{guess.category}, but {saving}"
        return "light", f"new task: {guess.category}, looks small, {saving}"

    def preview(self, text: str) -> tuple[str, str]:
        """Where a new conversation starting with this message would go."""
        message = {"role": "user", "content": text}
        raw = json.dumps({"model": self.config.chat.model, "messages": [message]})
        body = Body.parse(raw.encode())
        if not self.settings.enabled:
            return "heavy", "routing is turned off"
        decision = Decision("heavy", "", body.model, body.model)
        tier, reason = self._classify(decision, Conversation(), body, text)
        if tier != "heavy" and (problem := self._not_in(tier, body)):
            return "heavy", problem
        return tier, reason

    def _not_in(self, group: str, body: Body) -> str | None:
        """Why this request must stay heavy, whatever the task."""
        first = self.targets[group][0]
        if self.follows and body.model == first.model:
            return f"already on the {group} model"
        if self.follows and group == "light":
            asked = lookup(body.model)
            if asked is None:
                return f"no price known for {body.model}"
            if asked.input <= self.light_price.input:
                return f"{body.model} is already as cheap as the light model"
        if self.usable(group, body):
            return None
        return f"the {group} model cannot take this request: {self._blocker(first, body)}"

    def usable(self, group: str, body: Body) -> list[Target]:
        return [target for target in self.targets[group] if not self._blocker(target, body)]

    def _blocker(self, target: Target, body: Body) -> str | None:
        if body.has_images and not self.config.images.describe_with:
            if not self.sight.sees(self.config, target, body.model):
                return "it has an image, and this model is not known to see images"
        if self.config.providers[target.provider].format == "openai":
            return translate.blocker(body.data)
        if target.model == AS_ASKED:
            return None
        return body.blocker(lookup(target.model) or LIGHT_PRICE)

    def _plan(self, decision: Decision, body: Body) -> None:
        """List the models to try: the chosen group first, then heavy behind it."""
        talk = self.conversations.get(self.key(decision)) if decision.kind else None
        tokens = body.tokens
        seen = set()
        for group in dict.fromkeys((decision.tier, "heavy")):
            targets = self.targets[group] if group == "heavy" else self.usable(group, body)
            if self.groups[group].use == "turns" and len(targets) > 1:
                targets = self._turn(group, targets, talk)
            if talk and (stay := self._stay(talk, group, targets, tokens)) and targets[0] != stay:
                targets = [stay, *(t for t in targets if t != stay)]
                if group == decision.tier:
                    decision.reason += f"; kept on {stay.model} to reuse its cache"
            if body.has_images:
                ranked = self.sight.rank(self.config, targets, body.model)
                if group == decision.tier and ranked[:1] != targets[:1]:
                    decision.reason += "; it has an image, so a model that can see goes first"
                targets = ranked
            ordered = self.health.order(targets, tokens)
            if group == decision.tier and ordered[:1] != targets[:1]:
                rest = self.health.rest(targets[0], tokens)
                if rest and rest.why:
                    decision.reason += f"; passed over {targets[0].model}: {rest.why}"
            for target in ordered:
                if target.model == AS_ASKED:
                    names = self.config.providers[target.provider].models
                    target = Target(target.provider, names.get(body.model, body.model))
                if target not in seen:
                    seen.add(target)
                    decision.plan.append((group, target))
        first = decision.plan[0][1]
        decision.provider, decision.sent = first.provider, first.model

    def _stay(
        self, talk: Conversation, group: str, targets: list[Target], tokens: int = 0
    ) -> Target | None:
        """The model that last answered this conversation in this group, if it is still worth
        going back to: recent enough, and not resting after a failure."""
        last = talk.last.get(group)
        if not last or self.clock() - last["at"] > STAY:
            return None
        for target in targets:
            if str(target) == last["model"] and not self.health.rest(target, tokens):
                return target
        return None

    def _turn(self, group: str, targets: list[Target], talk: Conversation | None) -> list[Target]:
        """Give each conversation the next model, then leave it there to reuse its cache."""
        names = [str(target) for target in targets]
        given = talk.turns.get(group) if talk else None
        if given in names:
            at = names.index(given)
        else:
            count = self.dealt[group] = self.dealt.get(group, -1) + 1
            # Skip models that are resting, or this conversation would be stuck with one.
            awake = [i for i, t in enumerate(targets) if not self.health.rest(t)]
            at = (awake or range(len(targets)))[count % len(awake or targets)]
            if talk:
                talk.turns[group] = names[at]
        return targets[at:] + targets[:at]

    def heavy_plan(self, model: str) -> list[tuple[str, Target]]:
        """For requests we could not read well enough to route."""
        decision = Decision("heavy", "", model, model)
        for target in self.health.order(self.targets["heavy"]):
            if target.model == AS_ASKED:
                names = self.config.providers[target.provider].models
                target = Target(target.provider, names.get(model, model))
            decision.plan.append(("heavy", target))
        return decision.plan

    def _worth_switching(
        self, decision: Decision, talk: Conversation, estimate: int
    ) -> tuple[bool, str]:
        """Compare finishing the task here with moving it, including the cost of moving back."""
        here, there = self.targets["heavy"][0], self.targets["light"][0]
        if self.follows:
            names = self.config.providers[here.provider].models
            here = Target(here.provider, names.get(decision.requested, decision.requested))
            current = lookup(decision.requested)
            if current is None:
                return False, f"no price known for {decision.requested}"
        else:
            current = lookup(here.model) or HEAVY_PRICE
        now = self.clock()
        context = talk.context or estimate

        def task_cost(model: Model, warm: int) -> float:
            first = model.cost(
                read=warm, write=context - warm, out=OUTPUT_PER_CALL, hour=decision.hour
            )
            return first + (CALLS_PER_TASK - 1) * model.cost(read=context, out=OUTPUT_PER_CALL)

        stay = task_cost(current, talk.warm(str(here), now))
        coming_back = current.cost(write=context, hour=decision.hour) - current.cost(read=context)
        move = task_cost(self.light_price, talk.warm(str(there), now))
        saving = 1 - (move + CHANCE_OF_RETURN * coming_back) / stay
        size = f"{context / 1000:.0f}K tokens" if context >= 1000 else "under 1K tokens"
        if saving < self.settings.switch_margin:
            return False, f"moving {size} would lose the cache and cost about as much"
        return True, f"about {saving:.0%} cheaper{self.price_note}, {size}"

    def finished(self, decision: Decision, record: Record) -> None:
        """Learn from the reply: how big the conversation is and which caches are warm."""
        usage = record.usage
        if decision.vector is not None:
            self.corrections.noted(
                decision.id,
                self.key(decision),
                decision.vector,
                decision.tier,
                decision.category or "",
            )
        talk = self.conversations.get(self.key(decision))
        if not talk or not decision.kind:
            return
        if record.group and record.group != decision.tier:
            # Every model in the chosen group failed, so finish this task where it worked.
            talk.tier = record.group
        cached = usage.cache_read + usage.cache_write
        if record.status == 200 and record.target and decision.kind in ROUTED:
            self._cache_check(decision, record)
            if record.group:
                talk.last[record.group] = {"model": str(record.target), "at": self.clock()}
        if record.status == 200 and decision.kind not in ("compaction", "auxiliary"):
            talk.context = usage.input + cached + usage.output
            talk.caches[str(record.target or decision.plan[0][1])] = {
                "tokens": cached,
                "at": self.clock() - record.seconds,
                "hour": decision.hour,
            }
        self.store.save_conversation(self.key(decision), asdict(talk))

    def renewed(self, key: str, target: Target) -> None:
        """The cache of this conversation was kept alive while the agent was quiet."""
        talk = self.conversations.get(key)
        if talk and (cache := talk.caches.get(str(target))):
            cache["at"] = self.clock()

    def _cache_check(self, decision: Decision, record: Record) -> None:
        """Say why the provider's cache was not used, when it should have been."""
        usage, model = record.usage, str(record.target)
        prompt = usage.input + usage.cache_read + usage.cache_write
        now = self.clock()
        key = self.key(decision)
        before = self.prompts.get(key)
        self.prompts[key] = {"tokens": prompt, "model": model, "at": now}
        if usage.cache_read:
            self.caching.add(model)
        if not before or before["tokens"] < CACHEABLE or usage.cache_read >= before["tokens"] / 2:
            return
        if decision.kind == "compaction":
            return  # a summary replaces the conversation; nothing to reuse
        idle = now - record.seconds - before["at"]
        if before["model"] != model:
            why = f"moved from {before['model']} to {model}"
        elif decision.changed == 0:
            why = "the system prompt or tools changed"
        elif decision.changed is not None:
            why = f"message {decision.changed} of the conversation changed"
        elif model not in self.caching:
            return  # this model has never reported a cache; its row shows 0% cached
        elif idle > 300:
            why = f"{idle / 60:.0f} min since the last turn, so its cache had likely expired"
        else:
            why = "the provider did not reuse it"
        decision.cache = f"cache missed: {why}"

    @staticmethod
    def key(decision: Decision) -> str:
        return f"{decision.session}/{decision.agent or ''}"
