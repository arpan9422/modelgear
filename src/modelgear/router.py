"""Chooses a model for each request and remembers the choice for the rest of the task.

"Heavy" is whatever model the agent asked for, sent exactly as it arrived. "Light" is the cheaper
model from the config. So routing can only lower the price of a request, never raise it.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass, field
from urllib.parse import urlsplit

from modelgear.classifier import FOLLOW_UP, Guess, by_words
from modelgear.config import Config
from modelgear.message import Body
from modelgear.models import Model, lookup
from modelgear.relay import Record
from modelgear.store import Store

# Starting guesses for the switch guard, until there is history to learn them from.
CALLS_PER_TASK = 8
OUTPUT_PER_CALL = 500
CHANCE_OF_RETURN = 0.5


@dataclass
class Conversation:
    """One agent's thread. Each subagent has its own."""

    tier: str = "heavy"
    task: str | None = None
    override: str | None = None  # set by /heavy and /light, on the main conversation only
    context: int = 0  # tokens, as of the last reply
    caches: dict[str, dict] = field(default_factory=dict)  # model -> tokens, at, hour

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
    body: bytes | None = None  # set only when it differs from what the agent sent


class Router:
    def __init__(
        self,
        config: Config,
        store: Store,
        clock=time.time,
        classify: Callable[[str], Guess] = by_words,
    ) -> None:
        self.classify = classify
        self.light = config.tiers.light
        self.light_model: Model = lookup(self.light)
        self.settings = config.routing
        host = urlsplit(config.providers[config.default_provider].base_url).hostname
        # Other providers charge differently, so say whose prices an estimate used.
        self.price_note = "" if host == "api.anthropic.com" else " at Claude prices"
        self.store = store
        self.clock = clock
        self.conversations = {
            key: Conversation(**state)
            for key, state in store.conversations.items()
            if state.keys() == Conversation.__dataclass_fields__.keys()
        }

    def decide(self, headers: Mapping[str, str], raw: bytes) -> Decision:
        body = Body.parse(raw)
        # Our own names come first, for agents other than Claude Code. They are never forwarded.
        kind = headers.get("x-modelgear-kind") or headers.get("x-claude-code-request-class")
        session = headers.get("x-modelgear-session") or headers.get("x-claude-code-session-id")
        agent = headers.get("x-claude-code-agent-id")
        decision = Decision(
            "heavy", "", body.model, body.model, kind, session, agent, hour=body.hour_cache()
        )
        if not self.settings.enabled:
            decision.reason = "routing is turned off in the config"
        elif not kind or not session:
            decision.reason = "the agent did not say what kind of request this is"
        elif kind not in ("main", "subagent", "workflow", "compaction"):
            # Includes auto mode's permission checks, which must never move to a weaker model.
            decision.reason = "side request, kept on the model the agent chose"
        else:
            self._route(decision, headers, body)
        return decision

    def _route(self, decision: Decision, headers: Mapping[str, str], body: Body) -> None:
        key = self.key(decision)
        main = self.conversations.setdefault(f"{decision.session}/", Conversation())
        talk = self.conversations.setdefault(key, Conversation())
        agent_type = headers.get("x-claude-code-agent-type")

        if "x-claude-code-context-compacted" in headers:
            talk.context, talk.caches = 0, {}
        task = headers.get("x-modelgear-task") or headers.get("x-claude-code-prompt-id")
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

        previous = talk.tier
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

        if tier == "light" and (problem := self._not_light(body)):
            tier, reason = "heavy", problem
        talk.tier = tier
        decision.tier, decision.reason = tier, reason
        if tier == "light":
            decision.sent = self.light
            decision.body = body.with_model(self.light)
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
        if not guess.light:
            hard = "" if guess.confidence is None else ", looks hard"
            return "heavy", f"new task: {guess.category}{hard}"
        if talk.tier == "light":
            return "light", f"new task: {guess.category}, looks small"
        worth, saving = self._worth_switching(decision, talk, len(body.text) // 4)
        if not worth:
            return "heavy", f"{guess.category}, but {saving}"
        return "light", f"new task: {guess.category}, looks small, {saving}"

    def _not_light(self, body: Body) -> str | None:
        current = lookup(body.model)
        if body.model == self.light:
            return "already on the light model"
        if current is None:
            return f"no price known for {body.model}"
        if current.input <= self.light_model.input:
            return f"{body.model} is already as cheap as the light model"
        if problem := body.blocker(self.light_model):
            return f"the light model cannot take this request: {problem}"
        return None

    def _worth_switching(
        self, decision: Decision, talk: Conversation, estimate: int
    ) -> tuple[bool, str]:
        """Compare finishing the task here with moving it, including the cost of moving back."""
        current = lookup(decision.requested)
        if current is None:
            return False, f"no price known for {decision.requested}"
        now = self.clock()
        context = talk.context or estimate

        def task_cost(model: Model, warm: int) -> float:
            first = model.cost(
                read=warm, write=context - warm, out=OUTPUT_PER_CALL, hour=decision.hour
            )
            return first + (CALLS_PER_TASK - 1) * model.cost(read=context, out=OUTPUT_PER_CALL)

        stay = task_cost(current, talk.warm(decision.requested, now))
        coming_back = current.cost(write=context, hour=decision.hour) - current.cost(read=context)
        move = task_cost(self.light_model, talk.warm(self.light, now))
        saving = 1 - (move + CHANCE_OF_RETURN * coming_back) / stay
        size = f"{context / 1000:.0f}K tokens" if context >= 1000 else "under 1K tokens"
        if saving < self.settings.switch_margin:
            return False, f"moving {size} would lose the cache and cost about as much"
        return True, f"about {saving:.0%} cheaper{self.price_note}, {size}"

    def finished(self, decision: Decision, record: Record) -> None:
        """Learn from the reply: how big the conversation is and which caches are warm."""
        usage = record.usage
        talk = self.conversations.get(self.key(decision))
        if not talk or not decision.kind:
            return
        if record.refused:
            # The provider turned the light request down, so finish this task where it worked.
            talk.tier = "heavy"
        cached = usage.cache_read + usage.cache_write
        if record.status == 200 and decision.kind not in ("compaction", "auxiliary"):
            talk.context = usage.input + cached + usage.output
            talk.caches[decision.sent] = {
                "tokens": cached,
                "at": self.clock() - record.seconds,
                "hour": decision.hour,
            }
        self.store.save_conversation(self.key(decision), asdict(talk))

    @staticmethod
    def key(decision: Decision) -> str:
        return f"{decision.session}/{decision.agent or ''}"
