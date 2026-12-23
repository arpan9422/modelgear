"""Turns Anthropic-format requests into OpenAI-format ones, and the replies back again."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import OrderedDict
from dataclasses import dataclass, field

from modelgear.config import Provider

# Agents ask for far more than most open models can write, and get an error for it.
# Above this, the provider's own limit applies instead.
MAX_TOKENS = 8192
STOP = {
    "stop": "end_turn",
    "length": "max_tokens",
    "tool_calls": "tool_use",
    "function_call": "tool_use",
    "content_filter": "refusal",
}
ERRORS = {
    400: "invalid_request_error",
    401: "authentication_error",
    402: "billing_error",
    403: "permission_error",
    404: "not_found_error",
    413: "request_too_large",
    429: "rate_limit_error",
    529: "overloaded_error",
}
TOO_LONG = re.compile(
    r"context.{0,12}(length|window|size)|maximum context|too many tokens|prompt is too long", re.I
)


# These refuse max_tokens, or refuse it for their newer models.
NEW_LIMIT = ("api.openai.com", ".openai.azure.com", ".snowflakecomputing.com")
# These refuse parallel_tool_calls.
NO_PARALLEL = ("api.cohere.ai",)


class Notes:
    """What a provider needs to see again, but the Anthropic format has no place for.

    Gemini signs its tool calls and refuses the next turn without the signature. DeepSeek wants
    its reasoning back. Kept in memory only, by the ID we gave the tool call.
    """

    def __init__(self, size: int = 5000) -> None:
        self.size = size
        self.kept: OrderedDict[str, dict] = OrderedDict()

    def save(self, id: str, note: dict) -> None:
        self.kept[id] = note
        while len(self.kept) > self.size:
            self.kept.popitem(last=False)

    def get(self, id: str) -> dict:
        return self.kept.get(id, {})


def blocker(data: dict) -> str | None:
    """Why this request cannot be expressed in the OpenAI format."""
    for tool in data.get("tools") or []:
        if "input_schema" not in tool:
            return f"it uses Anthropic's own {tool.get('name') or tool.get('type')} tool"
    for message in data["messages"]:
        for block in _blocks(message.get("content")):
            kind = block.get("type")
            if kind == "document" and (block.get("source") or {}).get("type") != "text":
                return "it contains a document"
            if kind in ("server_tool_use", "container_upload"):
                return "it uses one of Anthropic's own tools"
    return None


def request(data: dict, model: str, provider: Provider, notes: Notes) -> dict:
    host = provider.host
    messages = []
    if system := _text(data.get("system")):
        messages.append({"role": "system", "content": system})
    for message in data["messages"]:
        blocks = _blocks(message.get("content"))
        if message.get("role") == "assistant":
            messages += _assistant(blocks, host, notes)
        elif message.get("role") == "system":
            # Most providers accept a system message only at the start.
            messages.append({"role": "user", "content": f"<system>\n{_text(blocks)}\n</system>"})
        else:
            messages += _user(blocks, host)

    out: dict = {"model": model, "messages": messages}
    limit = data.get("max_tokens")
    if isinstance(limit, int) and limit <= MAX_TOKENS:
        out["max_completion_tokens" if host.endswith(NEW_LIMIT) else "max_tokens"] = limit
    for name in ("temperature", "top_p"):
        if name in data:
            out[name] = data[name]
    if stops := data.get("stop_sequences"):
        out["stop"] = stops[:4]
    if tools := data.get("tools"):
        out["tools"] = [
            {
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool["input_schema"],
                },
            }
            for tool in tools
        ]
        choice = data.get("tool_choice") or {}
        match choice.get("type"):
            case "any":
                out["tool_choice"] = "required"
            case "none":
                out["tool_choice"] = "none"
            case "tool":
                out["tool_choice"] = {"type": "function", "function": {"name": choice["name"]}}
        if choice.get("disable_parallel_tool_use") and host not in NO_PARALLEL:
            out["parallel_tool_calls"] = False
    wanted = (data.get("output_config") or {}).get("format") or {}
    if wanted.get("type") == "json_schema":
        out["response_format"] = {
            "type": "json_schema",
            "json_schema": {"name": "reply", "schema": wanted["schema"], "strict": True},
        }
    if data.get("stream"):
        out["stream"] = True
        if host != "api.mistral.ai":  # sends the counts unasked
            out["stream_options"] = {"include_usage": True}
    return out


def _blocks(content: object) -> list[dict]:
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return [block for block in content or [] if isinstance(block, dict)]


def _text(content: object) -> str:
    return "\n\n".join(b["text"] for b in _blocks(content) if b.get("type") == "text" and b["text"])


def _call_id(id: str, host: str) -> str:
    if host == "api.mistral.ai" and not re.fullmatch(r"[a-zA-Z0-9]{9}", id):
        return hashlib.sha256(id.encode()).hexdigest()[:9]  # the only shape it accepts
    return id


def _assistant(blocks: list[dict], host: str, notes: Notes) -> list[dict]:
    message: dict = {"role": "assistant", "content": _text(blocks) or None}
    calls = []
    for block in blocks:
        if block.get("type") != "tool_use":
            continue
        note = notes.get(block["id"])
        call = {
            "id": _call_id(block["id"], host),
            "type": "function",
            "function": {
                "name": block["name"],
                "arguments": json.dumps(block.get("input") or {}, ensure_ascii=False),
            },
        }
        if host == "generativelanguage.googleapis.com":
            if note.get("host") == host and note.get("extra"):
                call["extra_content"] = note["extra"]
            elif not calls and note.get("host") != host:
                # Google's own stand-in for calls that another model made.
                skip = {"thought_signature": "skip_thought_signature_validator"}
                call["extra_content"] = {"google": skip}
        if note.get("host") == host and "deepseek" in host and note.get("reasoning"):
            message["reasoning_content"] = note["reasoning"]
        calls.append(call)
    if calls:
        message["tool_calls"] = calls
    return [message] if calls or message["content"] else []


def _user(blocks: list[dict], host: str) -> list[dict]:
    results, parts = [], []
    for block in blocks:
        kind = block.get("type")
        if kind == "tool_result":
            inner = _blocks(block.get("content"))
            text = _text(inner)
            if block.get("is_error"):
                text = f"Error: {text}"
            images = [_image(b) for b in inner if b.get("type") == "image"]
            if images:
                text += "\n(The image is in the next message.)"
                parts += images
            id = _call_id(block["tool_use_id"], host)
            results.append({"role": "tool", "tool_call_id": id, "content": text or "(empty)"})
        elif kind == "image":
            parts.append(_image(block))
        elif kind == "text" and block["text"]:
            parts.append({"type": "text", "text": block["text"]})
        elif kind == "document":
            parts.append({"type": "text", "text": block["source"]["data"]})
    if not parts:
        return results
    if all(part["type"] == "text" for part in parts):
        content: object = "\n\n".join(part["text"] for part in parts)
    else:
        content = parts
    return [*results, {"role": "user", "content": content}]


def image_part(block: dict) -> dict:
    """An Anthropic image block, in the OpenAI format."""
    return _image(block)


def _image(block: dict) -> dict:
    source = block["source"]
    url = source.get("url") or f"data:{source.get('media_type')};base64,{source.get('data')}"
    return {"type": "image_url", "image_url": {"url": url}}


# --- replies ---


def error(status: int, body: bytes) -> bytes:
    """Say what went wrong in the words and shape Anthropic clients understand."""
    try:
        data = json.loads(body)
        data = data[0] if isinstance(data, list) else data
        problem = data.get("error") or data.get("message") or data.get("detail")
        message = problem.get("message") if isinstance(problem, dict) else problem
    except (ValueError, AttributeError, IndexError):
        message = body[:300].decode("utf-8", "replace")
    message = str(message or f"The provider answered with error {status}")
    if status in (400, 413) and TOO_LONG.search(message):
        message = f"prompt is too long: {message}"  # what tells an agent to shorten the chat
    return json.dumps(_error(ERRORS.get(status, "api_error"), message)).encode()


def _error(kind: str, message: str) -> dict:
    return {"type": "error", "error": {"type": kind, "message": message}}


def _usage(raw: object) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    details = raw.get("prompt_tokens_details") or {}
    cached = details.get("cached_tokens") or raw.get("prompt_cache_hit_tokens") or 0
    usage = {
        "input_tokens": max((raw.get("prompt_tokens") or 0) - cached, 0),
        "cache_creation_input_tokens": 0,
        "cache_read_input_tokens": cached,
        "output_tokens": raw.get("completion_tokens") or 0,
    }
    reasoning = (raw.get("completion_tokens_details") or {}).get("reasoning_tokens")
    if isinstance(reasoning, int) and reasoning:
        usage["output_tokens_details"] = {"thinking_tokens": reasoning}
    return usage


def _said(content: object) -> str:
    if isinstance(content, list):  # Mistral sends pieces, some of them reasoning
        return "".join(p.get("text") or "" for p in content if p.get("type") == "text")
    return content or ""


def _new_id(kind: str) -> str:
    # Our own, because some providers repeat theirs or use characters Anthropic clients refuse.
    return f"{kind}_mg{uuid.uuid4().hex[:22]}"


def reply(body: bytes, host: str, notes: Notes) -> bytes:
    """Translate a complete, non-streaming reply. Raises ValueError if it is not one."""
    try:
        data = json.loads(body)
        choice = data["choices"][0]
        message = choice["message"]
        content = []
        if text := _said(message.get("content")) or message.get("refusal"):
            content.append({"type": "text", "text": text})
        for call in message.get("tool_calls") or []:
            id = _new_id("toolu")
            reasoning = message.get("reasoning_content")
            notes.save(
                id, {"host": host, "extra": call.get("extra_content"), "reasoning": reasoning}
            )
            content.append(
                {
                    "type": "tool_use",
                    "id": id,
                    "name": call["function"]["name"],
                    "input": json.loads(call["function"].get("arguments") or "{}"),
                }
            )
    except (KeyError, IndexError, TypeError, AttributeError) as error:
        raise ValueError("not a chat completion") from error
    called = content and content[-1]["type"] == "tool_use"
    return json.dumps(
        {
            "id": _new_id("msg"),
            "type": "message",
            "role": "assistant",
            "model": data.get("model") or "",
            "content": content,
            "stop_reason": "tool_use"
            if called
            else STOP.get(choice.get("finish_reason"), "end_turn"),
            "stop_sequence": None,
            "usage": _usage(data.get("usage")),
        }
    ).encode()


@dataclass
class Call:
    id: str
    theirs: str
    name: str = ""
    arguments: str = ""
    extra: dict | None = None


@dataclass
class Stream:
    """Feed it the provider's bytes as they come. It returns Anthropic events to send on."""

    host: str
    notes: Notes
    done: bool = False
    _buffer: bytes = b""
    _started: bool = False
    _open: str | None = None  # the kind of block being written
    _index: int = -1
    _calls: list[Call] = field(default_factory=list)
    _late: str = ""  # text that arrived after the first tool call
    _reasoning: str = ""
    _finish: str | None = None
    _usage: dict | None = None

    def feed(self, chunk: bytes) -> bytes:
        *lines, self._buffer = (self._buffer + chunk).split(b"\n")
        return b"".join(self._line(line.strip()) for line in lines)

    def end(self) -> bytes:
        """Call when the provider closes the connection. Reports a reply that was cut short."""
        out = self._line(self._buffer.strip())
        self._buffer = b""
        if self.done:
            return out
        if self._finish:
            return out + self._close()
        return out + self._fail("The provider dropped the connection before the reply finished")

    def _line(self, line: bytes) -> bytes:
        if self.done or not line.startswith(b"data:"):
            return b""
        line = line[5:].strip()
        if line == b"[DONE]":
            return self._close()
        try:
            data = json.loads(line)
        except ValueError:
            return b""
        if not isinstance(data, dict):
            return b""
        if problem := data.get("error"):
            text = problem.get("message") if isinstance(problem, dict) else problem
            return self._fail(str(text))

        out = b""
        if not self._started:
            self._started = True
            message = {
                "id": _new_id("msg"),
                "type": "message",
                "role": "assistant",
                "model": data.get("model") or "",
                "content": [],
                "stop_reason": None,
                "stop_sequence": None,
                "usage": _usage(None),
            }
            out += _event("message_start", message=message)
        if usage := data.get("usage") or (data.get("x_groq") or {}).get("usage"):
            self._usage = _usage(usage)
        for choice in (data.get("choices") or [])[:1]:
            delta = choice.get("delta") or {}
            if thinking := delta.get("reasoning_content") or delta.get("reasoning"):
                self._reasoning += thinking if isinstance(thinking, str) else ""
                out += _event("ping")  # nothing to show, but the connection must stay alive
            if text := _said(delta.get("content")) or delta.get("refusal"):
                out += self._say(text)
            for part in delta.get("tool_calls") or []:
                out += self._call(part)
            self._finish = choice.get("finish_reason") or self._finish
        return out

    def _say(self, text: str) -> bytes:
        if self._calls:
            self._late += text
            return b""
        out = b"" if self._open == "text" else self._start({"type": "text", "text": ""})
        return out + self._delta({"type": "text_delta", "text": text})

    def _call(self, part: dict) -> bytes:
        """The first tool call is passed on as it is written, the others once they are whole.

        Fragments of several calls can arrive mixed, and Anthropic events cannot express that.
        """
        function = part.get("function") or {}
        theirs = part.get("id") or ""
        at = part.get("index")
        call = self._calls[-1] if self._calls else None
        if isinstance(at, int) and at < len(self._calls):
            call = self._calls[at]
        elif isinstance(at, int):
            call = None
        # Some providers number every call 0, or not at all. A new ID with a name is a new call.
        if call and theirs and call.theirs and theirs != call.theirs and function.get("name"):
            call = None
        out = b""
        if call is None:
            call = Call(_new_id("toolu"), theirs)
            self._calls.append(call)
        first = call is self._calls[0]
        named = bool(call.name)
        call.name = call.name or function.get("name") or ""
        call.extra = part.get("extra_content") or call.extra
        fresh = function.get("arguments") or ""
        call.arguments += fresh
        if first and call.name and not named:
            out += self._start({"type": "tool_use", "id": call.id, "name": call.name, "input": {}})
            fresh = call.arguments
        if first and call.name and fresh:
            out += self._delta({"type": "input_json_delta", "partial_json": fresh})
        return out

    def _start(self, block: dict) -> bytes:
        out = self._stop()
        self._index += 1
        self._open = block["type"]
        return out + _event("content_block_start", index=self._index, content_block=block)

    def _delta(self, delta: dict) -> bytes:
        return _event("content_block_delta", index=self._index, delta=delta)

    def _stop(self) -> bytes:
        if not self._open:
            return b""
        self._open = None
        return _event("content_block_stop", index=self._index)

    def _close(self) -> bytes:
        if not self._started:
            return self._fail("The provider sent an empty reply")
        self.done = True
        out = b""
        for call in self._calls[1:]:
            out += self._start({"type": "tool_use", "id": call.id, "name": call.name, "input": {}})
            out += self._delta({"type": "input_json_delta", "partial_json": call.arguments or "{}"})
        if self._late:
            out += self._start({"type": "text", "text": ""})
            out += self._delta({"type": "text_delta", "text": self._late})
        out += self._stop()
        for call in self._calls:
            note = {"host": self.host, "extra": call.extra, "reasoning": self._reasoning}
            self.notes.save(call.id, note)
        reason = "tool_use" if self._calls else STOP.get(self._finish or "", "end_turn")
        if self._finish == "length":
            reason = "max_tokens"
        delta = {"stop_reason": reason, "stop_sequence": None}
        out += _event("message_delta", delta=delta, usage=self._usage or _usage(None))
        return out + _event("message_stop")

    def _fail(self, message: str) -> bytes:
        self.done = True
        return _event("error", error=_error("api_error", message)["error"])


def _event(kind: str, **data) -> bytes:
    return f"event: {kind}\ndata: {json.dumps({'type': kind, **data})}\n\n".encode()
