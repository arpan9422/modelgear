"""Keeps Claude's prompt cache alive while you read, think or run a long command.

With an API key, Claude forgets a conversation five minutes after its last request. The next
message then pays to store all of it again, at 25 times the price of reading it from the cache on
current Opus models. Repeating the last request with `max_tokens: 0` restarts the five minutes: it
writes nothing, changes nothing, and is billed only for reading the cache. Anthropic documents it:
https://platform.claude.com/docs/en/build-with-claude/prompt-caching

The last request of each conversation is held in memory for this, and never saved.
"""

from __future__ import annotations

import json
import logging
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

import httpx

from modelgear.config import Target
from modelgear.models import lookup
from modelgear.relay import Attempt, Record
from modelgear.usage import Usage

log = logging.getLogger("modelgear")

LIFE = 300  # seconds a cache lasts after the start of the last request that used it
AFTER = 270  # when to renew it
MARGIN = 5  # too close to the end to be sure it is still there
LEAST = 20_000  # tokens; storing a smaller conversation again costs next to nothing
MOST = 8  # conversations held at once
KIND = "keep-warm"


@dataclass
class Kept:
    target: Target
    group: str
    session: str | None
    request: httpx.Request
    tokens: int
    at: float  # when the cache was last used
    asked: float  # when the agent last sent something itself


class Warm:
    def __init__(self, minutes: Callable[[], int], clock: Callable[[], float] = time.time) -> None:
        """`minutes`: how long to go on after the agent's last request. 0 turns it off."""
        self.minutes = minutes
        # The computer's own clock, so that after sleep an expired cache is seen as expired.
        self.clock = clock
        self.hosts = {"api.anthropic.com"}
        self.kept: OrderedDict[str, Kept] = OrderedDict()
        self.refused: set[str] = set()  # models that do not accept such a request

    def keep(self, key: str, session: str | None, attempt: Attempt, record: Record) -> None:
        """Remember an answered request, so that it can be repeated."""
        target, now = attempt.target, self.clock()
        tokens = record.usage.cache_read + record.usage.cache_write
        if (
            not self.minutes()
            or attempt.request is None
            or attempt.request.url.host not in self.hosts
            or lookup(target.model) is None
            or target.model in self.refused
            or tokens < LEAST
        ):
            self.kept.pop(key, None)
            return
        if record.seconds >= LIFE - MARGIN:
            # It took so long that its own part of the cache has gone. What was kept alive
            # meanwhile, if anything, is still worth keeping.
            if key in self.kept:
                self.kept[key].asked = now
            return
        self.kept.pop(key, None)
        self.kept[key] = Kept(
            target,
            record.group or attempt.group,
            session,
            attempt.request,
            tokens,
            now - record.seconds,
            now,
        )
        while len(self.kept) > MOST:
            self.kept.popitem(last=False)

    def due(self) -> list[tuple[str, Kept]]:
        """The conversations to renew now. Forgets those whose cache has gone or time is up."""
        now, found = self.clock(), []
        for key, kept in list(self.kept.items()):
            age = now - kept.at
            if age >= LIFE - MARGIN or now - kept.asked > self.minutes() * 60:
                del self.kept[key]
            elif age >= AFTER:
                found.append((key, kept))
        return found

    async def renew(self, client: httpx.AsyncClient, key: str, kept: Kept) -> Usage | None:
        """Read the conversation from the cache once. Gives what it cost, if it was billed."""
        body = quiet(kept.request.content)
        if body is None:
            self.forget(key, kept)
            return None
        headers = [
            (name, value)
            for name, value in kept.request.headers.raw
            if name.lower() not in (b"content-length", b"transfer-encoding", b"host")
        ]
        started = self.clock()
        try:
            reply = await client.post(kept.request.url, headers=headers, content=body, timeout=60)
        except httpx.HTTPError:
            return None  # tried again shortly, for as long as the cache lasts
        usage = Usage()
        if reply.status_code == 200:
            try:
                usage.update(reply.json().get("usage"))
            except (ValueError, AttributeError):
                pass
        if usage.cache_read < kept.tokens / 2:
            # Refused, or the cache was gone after all. Going on could cost more than it saves.
            if reply.status_code == 400:
                self.refused.add(kept.target.model)
            log.info("stopped keeping a cache alive: answer %d", reply.status_code)
            self.forget(key, kept)
            return usage if reply.status_code == 200 else None
        kept.at = started
        return usage

    def forget(self, key: str, kept: Kept) -> None:
        if self.kept.get(key) is kept:
            del self.kept[key]


def quiet(raw: bytes) -> bytes | None:
    """The same request, asking for no answer. None if the API would refuse it that way."""
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if (
        (data.get("thinking") or {}).get("type") == "enabled"
        or (data.get("output_config") or {}).get("format")
        or (data.get("tool_choice") or {}).get("type") in ("any", "tool")
        or "thread" in data
        or "compaction" in data
    ):
        return None
    data.pop("stream", None)
    data["max_tokens"] = 0
    return json.dumps(data, ensure_ascii=False).encode()
