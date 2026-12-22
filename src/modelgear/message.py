"""Reads what routing needs from a request body, and swaps its model without touching the rest."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import cached_property

from modelgear.models import Model

DECODER = json.JSONDecoder()
SPACE = re.compile(r"[ \t\r\n]*")
# Text Claude Code adds around what the person typed.
ADDED = re.compile(
    r"<(system-reminder|task-notification|command-message|command-name|command-args"
    r"|local-command-[a-z]+)>.*?</\1>",
    re.DOTALL,
)
MARKER = re.compile(r"\s*\[modelgear:(heavy|light|auto)\][^\n]*(?:\n(?!\n)[^\n]*)*")
MAX_TEXT = 200_000


@dataclass
class Body:
    text: str
    data: dict
    model_span: tuple[int, int]

    @classmethod
    def parse(cls, raw: bytes) -> Body:
        """Parse the top level by hand, to learn exactly where the model's name sits."""
        text = raw.decode("utf-8")
        data: dict = {}
        span = None

        def skip(at: int) -> int:
            return SPACE.match(text, at).end()

        at = skip(0)
        if text[at : at + 1] != "{":
            raise ValueError("body is not a JSON object")
        at = skip(at + 1)
        while text[at : at + 1] != "}":
            key, at = DECODER.raw_decode(text, at)
            at = skip(at)
            if not isinstance(key, str) or key in data or text[at : at + 1] != ":":
                raise ValueError("body has a malformed or repeated field")
            start = skip(at + 1)
            data[key], at = DECODER.raw_decode(text, start)
            if key == "model":
                span = (start, at)
            at = skip(at)
            if text[at : at + 1] == ",":
                at = skip(at + 1)
            elif text[at : at + 1] != "}":
                raise ValueError("body has a malformed field")
        if skip(at + 1) != len(text):
            raise ValueError("body has trailing data")
        if span is None or not isinstance(data["model"], str):
            raise ValueError("body has no model")
        if not isinstance(data.get("messages"), list):
            raise ValueError("body has no messages")
        return cls(text, data, span)

    @property
    def model(self) -> str:
        return self.data["model"]

    @cached_property
    def tokens(self) -> int:
        """About how many tokens it holds."""
        from modelgear.quota import body_tokens

        return body_tokens(self.text)

    @cached_property
    def has_images(self) -> bool:
        from modelgear.images import has_images

        return has_images(self.data)

    def with_model(self, name: str) -> bytes:
        start, end = self.model_span
        return (self.text[:start] + json.dumps(name) + self.text[end:]).encode()

    def prompt(self) -> tuple[str, str | None]:
        """What the person typed since the last reply, and any /heavy, /light or /auto in it."""
        newest: list[str] = []
        command = None
        for message in reversed(self.data["messages"]):
            if message.get("role") == "assistant":
                break
            if message.get("role") != "user":
                continue
            content = message.get("content")
            blocks = [{"type": "text", "text": content}] if isinstance(content, str) else content
            typed = []
            for block in blocks or []:
                if block.get("type") != "text":
                    continue
                text = ADDED.sub("", block["text"][:MAX_TEXT])
                # Only at the start of a block, so quoting a marker does not trigger it.
                if marker := MARKER.match(text):
                    command = command or marker.group(1)
                    text = text[marker.end() :]
                if text.strip():
                    typed.append(text.strip())
            newest = newest or typed
        return "\n\n".join(newest), command

    def opening(self) -> str:
        """The start of the conversation, which stays the same for as long as it lasts."""
        first = next((m for m in self.data["messages"] if m.get("role") == "user"), None)
        return json.dumps([self.data.get("system"), first and first.get("content")])

    def without_thinking(self, foreign: Callable[[str], bool]) -> dict | None:
        """The request minus thinking another provider signed, or None if there is none.

        Each provider accepts only its own, so this is the one edit we make to earlier messages.
        """
        if '"thinking"' not in self.text:
            return None
        messages, changed = [], False
        for message in self.data["messages"]:
            content = message.get("content")
            if message.get("role") == "assistant" and isinstance(content, list):
                kept = [
                    block
                    for block in content
                    if block.get("type") != "thinking" or not foreign(block.get("signature") or "")
                ]
                if len(kept) != len(content):
                    changed = True
                    if not kept:
                        continue
                    message = {**message, "content": kept}
            messages.append(message)
        return {**self.data, "messages": messages} if changed else None

    def hour_cache(self) -> bool:
        return re.search(r'"ttl"\s*:\s*"1h"', self.text) is not None

    def blocker(self, target: Model) -> str | None:
        """Why this request would fail on the target model, if we know it would.

        We stay on the chosen model instead of rewriting the request to fit.
        """
        data = self.data
        thinking = (data.get("thinking") or {}).get("type", "adaptive")
        effort = (data.get("output_config") or {}).get("effort")
        if thinking == "disabled":
            if not target.thinking_off or effort in ("xhigh", "max"):
                return "thinking is turned off"
        elif thinking != "adaptive":
            return f"it uses '{thinking}' thinking"
        for field in ("temperature", "top_p", "top_k", "fallbacks", "speed"):
            if field in data:
                return f"it sets {field}"
        choice = (data.get("tool_choice") or {}).get("type")
        if choice in ("any", "tool") and not target.forced_tools:
            return "it forces a tool call"
        if data["messages"] and data["messages"][-1].get("role") == "assistant":
            return "it starts the reply itself"
        for tool in data.get("tools") or []:
            if re.match(r"computer_\d", tool.get("type") or ""):
                return "it uses an older computer-use tool"
        return None
