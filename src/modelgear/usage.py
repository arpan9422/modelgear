"""Reads token usage from replies as they pass by. It never changes or delays them."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field

MAX_BUFFER = 4 * 1024 * 1024
KEEP_TEXT = 4_000  # characters of a reply kept for the live view, when the user asks for text


@dataclass
class Usage:
    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0
    thinking: int = 0  # part of output, where the provider says so

    def update(self, raw: object) -> None:
        if not isinstance(raw, dict):
            return
        details = raw.get("output_tokens_details")
        if isinstance(details, dict) and isinstance(details.get("thinking_tokens"), int):
            self.thinking = details["thinking_tokens"]
        for name, key in (
            ("input", "input_tokens"),
            ("cache_write", "cache_creation_input_tokens"),
            ("cache_read", "cache_read_input_tokens"),
            ("output", "output_tokens"),
        ):
            if isinstance(value := raw.get(key), int):
                setattr(self, name, value)


@dataclass
class UsageTap:
    """Feed it every chunk. A problem in here must never affect the reply, so it only skips."""

    streaming: bool
    model: str | None = None
    usage: Usage = field(default_factory=Usage)
    complete: bool = False
    signatures: list[str] = field(default_factory=list)  # of the reply's thinking blocks
    # For the live view: what the model is doing, and how much it has written so far.
    keep_text: bool = False
    phase: str = ""  # thinking, writing or tool
    tool: str = ""
    chars: int = 0
    first: float | None = None  # time.monotonic() of the first thing it wrote
    text: list[str] = field(default_factory=list)
    _kept: int = 0
    _buffer: bytearray = field(default_factory=bytearray)
    _skipping: bool = False

    def feed(self, chunk: bytes) -> None:
        if not self.streaming:
            if not self._skipping:
                self._buffer += chunk
                if len(self._buffer) > MAX_BUFFER:
                    self._skipping = True
                    self._buffer.clear()
            return
        *lines, rest = chunk.split(b"\n")
        for line in lines:
            if self._skipping:
                self._skipping = False
            else:
                self._line(bytes(self._buffer) + line)
            self._buffer.clear()
        if not self._skipping:
            self._buffer += rest
            if len(self._buffer) > MAX_BUFFER:
                self._skipping = True
                self._buffer.clear()

    def finish(self) -> None:
        if not self.streaming and self._buffer:
            self._message(self._parse(bytes(self._buffer)))
            self.complete = True
        self._buffer.clear()

    def _line(self, line: bytes) -> None:
        if not line.startswith(b"data:"):
            return
        # Cheap check first: pings and other events need no parsing.
        if b"message_" not in line and b"content_block_" not in line:
            return
        event = self._parse(line[5:])
        kind = event.get("type")
        if kind == "content_block_start":
            self._block(event.get("content_block"))
        if kind == "content_block_delta":
            delta = event.get("delta") or {}
            self._signed(delta.get("signature"))
            self._delta(delta)
        if kind == "message_start":
            self._message(event.get("message"))
        elif kind == "message_delta":
            self.usage.update(event.get("usage"))
        elif kind == "message_stop":
            self.complete = True

    def _message(self, message: object) -> None:
        if isinstance(message, dict):
            if isinstance(model := message.get("model"), str):
                self.model = model
            self.usage.update(message.get("usage"))
            for block in message.get("content") or []:
                if isinstance(block, dict) and block.get("type") == "thinking":
                    self._signed(block.get("signature"))
                if isinstance(block, dict):
                    self._block(block)
                    for name in ("text", "thinking"):
                        if isinstance(block.get(name), str):
                            self._delta({"type": f"{name}_delta", name: block[name]})

    def _block(self, block: object) -> None:
        if not isinstance(block, dict):
            return
        kind = block.get("type")
        if kind in ("tool_use", "server_tool_use"):
            self.phase, self.tool = "tool", str(block.get("name") or "a tool")
        elif kind in ("thinking", "redacted_thinking"):
            self.phase = "thinking"
        elif kind == "text":
            self.phase = "writing"

    def _delta(self, delta: dict) -> None:
        kind = delta.get("type")
        piece = delta.get("text") or delta.get("thinking") or delta.get("partial_json") or ""
        if not isinstance(piece, str) or not piece:
            return
        if self.first is None:
            self.first = time.monotonic()
        self.chars += len(piece)
        if kind == "thinking_delta":
            self.phase = "thinking"
        elif kind == "text_delta":
            self.phase = "writing"
            if self.keep_text and self._kept < KEEP_TEXT:
                self.text.append(piece[: KEEP_TEXT - self._kept])
                self._kept += len(self.text[-1])

    def _signed(self, signature: object) -> None:
        if isinstance(signature, str) and signature:
            self.signatures.append(signature)

    @staticmethod
    def _parse(raw: bytes) -> dict:
        try:
            value = json.loads(raw)
        except ValueError:
            return {}
        return value if isinstance(value, dict) else {}
