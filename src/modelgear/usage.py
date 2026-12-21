"""Reads token usage from replies as they pass by. It never changes or delays them."""

from __future__ import annotations

import json
from dataclasses import dataclass, field

MAX_BUFFER = 4 * 1024 * 1024


@dataclass
class Usage:
    input: int = 0
    cache_write: int = 0
    cache_read: int = 0
    output: int = 0

    def update(self, raw: object) -> None:
        if not isinstance(raw, dict):
            return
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
        # Cheap check first: most events are text fragments that need no parsing.
        if b"message_" not in line and b"signature_delta" not in line:
            return
        event = self._parse(line[5:])
        kind = event.get("type")
        if kind == "content_block_delta":
            self._signed((event.get("delta") or {}).get("signature"))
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
