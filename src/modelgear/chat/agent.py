"""A small agent: ask the model, run the tools it asks for, repeat until it answers.

It talks to modelgear over HTTP exactly as an outside agent would, so chatting tests the router.
It yields events in the AI SDK's UI message stream format, which the chat page understands.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from urllib.parse import unquote

import anyio.to_thread
import httpx

from modelgear.chat.tools import TOOLS, ToolError, Workspace, run_tool
from modelgear.usage import Usage

MAX_STEPS = 10
MAX_TOKENS = 8192
SYSTEM = (
    "You are the chat assistant built into modelgear, a tool that sends each request to a suitable "
    "AI model. Answer plainly and briefly. Use your tools when they give a better answer than "
    "memory: calculate for arithmetic, current_time for dates, and the file tools for notes and "
    "documents. The file tools only see this chat's own folder. If a tool fails, say what went "
    "wrong. If asked which model you are, say that the page shows it beside each reply."
)
HELP = {
    401: "The provider did not accept the API key. Check it on the Providers page.",
    402: "The provider says this account is out of credit.",
    403: "The provider refused this request for your account.",
    404: "The provider does not know this model. Check its name on the Models page.",
    413: "This chat has grown too large. Start a new one.",
    429: "The provider is refusing requests for now: the model is busy, or you reached a limit.",
}


class ChatError(Exception):
    """Shown to the person chatting."""


@dataclass
class Chat:
    id: str
    messages: list[dict] = field(default_factory=list)
    busy: bool = False


@dataclass
class Agent:
    client: httpx.AsyncClient
    url: str
    token: str
    model: str
    workspace: Workspace

    async def reply(self, chat: Chat, text: str, mode: str) -> AsyncIterator[dict]:
        """Answer one message. The chat's history only ever gains complete, valid turns."""
        task = uuid.uuid4().hex
        history = chat.messages
        content = [{"type": "text", "text": text}]
        if history and history[-1]["role"] == "user":
            # The last turn stopped after a tool ran. Speak in that same turn, so roles alternate.
            content = [*history[-1]["content"], *content]
            history = history[:-1]
        pending = [{"role": "user", "content": content}]

        yield {"type": "start", "messageId": f"msg_{task}"}
        for _ in range(MAX_STEPS):
            blocks: list[dict] = []
            yield {"type": "start-step"}
            async for event in self.ask([*history, *pending], chat.id, task, mode, blocks):
                yield event
            if not blocks:
                raise ChatError("The model sent an empty reply. Try again, or switch to Heavy.")
            pending.append({"role": "assistant", "content": blocks})
            calls = [block for block in blocks if block["type"] == "tool_use"]
            results = [await self.use(call) for call in calls]
            for result in results:
                failed = result.get("is_error")
                yield {
                    "type": "tool-output-error" if failed else "tool-output-available",
                    "toolCallId": result["tool_use_id"],
                    "errorText" if failed else "output": result["content"],
                }
            if results:
                pending.append({"role": "user", "content": results})
            history = chat.messages = [*history, *pending]
            pending = []
            yield {"type": "finish-step"}
            if not calls:
                yield {"type": "finish"}
                return
        raise ChatError(f"Stopped after {MAX_STEPS} steps without a final answer.")

    async def use(self, call: dict) -> dict:
        result = {"type": "tool_result", "tool_use_id": call["id"]}
        try:
            output = await anyio.to_thread.run_sync(
                run_tool, call["name"], call["input"], self.workspace
            )
            return {**result, "content": output}
        except ToolError as error:
            return {**result, "content": str(error), "is_error": True}

    async def ask(
        self, messages: list[dict], session: str, task: str, mode: str, blocks: list[dict]
    ) -> AsyncIterator[dict]:
        """Make one model call, yielding UI events and filling `blocks` with the reply."""
        cache = {"cache_control": {"type": "ephemeral"}}
        *earlier, last = messages
        content = [*last["content"][:-1], {**last["content"][-1], **cache}]
        body = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "stream": True,
            "system": [{"type": "text", "text": SYSTEM, **cache}],
            "tools": TOOLS,
            "messages": [*earlier, {**last, "content": content}],
        }
        headers = {
            "x-api-key": self.token,
            "anthropic-version": "2023-06-01",
            "x-modelgear-kind": "main",
            "x-modelgear-session": f"chat-{session}",
            "x-modelgear-task": task,
            "x-modelgear-mode": mode,
        }
        async with self.client.stream(
            "POST", f"{self.url}/v1/messages", json=body, headers=headers
        ) as response:
            route = {
                name: unquote(response.headers.get(f"x-modelgear-{name}", ""))
                for name in ("request", "tier", "provider", "model", "reason")
            }
            part = {"type": "data-route", "id": f"route-{uuid.uuid4().hex}"}
            if route["tier"]:
                yield {**part, "data": route}
            if response.status_code != 200:
                raise ChatError(explain(response.status_code, await response.aread()))

            usage = Usage()
            done = False
            async for line in response.aiter_lines():
                if not line.startswith("data:"):
                    continue
                try:
                    event = json.loads(line[5:])
                except ValueError:
                    continue
                kind = event.get("type")
                if kind == "message_start":
                    usage.update(event["message"].get("usage"))
                elif kind == "message_delta":
                    usage.update(event.get("usage"))
                elif kind == "message_stop":
                    done = True
                elif kind == "error":
                    raise ChatError(f"The reply was cut off: {event['error'].get('message')}")
                else:
                    for output in read_block(event, blocks):
                        yield output
            if not done:
                raise ChatError("The provider dropped the connection before the reply finished.")

        for block in blocks:
            block.pop("partial", None)
        # Providers reject empty text when it is sent back to them.
        blocks[:] = [b for b in blocks if b["type"] != "text" or b["text"].strip()]
        if route["tier"]:
            numbers = {
                "input": usage.input + usage.cache_write + usage.cache_read,
                "cached": usage.cache_read,
                "output": usage.output,
            }
            yield {**part, "data": {**route, **numbers}}


def read_block(event: dict, blocks: list[dict]) -> list[dict]:
    """Rebuild the reply's content blocks, and translate each piece for the page.

    While a block is open, `partial` holds its ID on the page, or a tool's unfinished JSON.
    """
    kind = event.get("type")
    if kind == "content_block_start":
        block = dict(event["content_block"])
        blocks.append(block)
        if block["type"] == "tool_use":
            block["partial"] = ""
            return [
                {"type": "tool-input-start", "toolCallId": block["id"], "toolName": block["name"]}
            ]
        if block["type"] not in ("text", "thinking"):
            return []
        block["partial"] = uuid.uuid4().hex
        events = [{"type": f"{page_name(block)}-start", "id": block["partial"]}]
        if first := block.get("text") or block.get("thinking"):
            events.append(
                {"type": f"{page_name(block)}-delta", "id": block["partial"], "delta": first}
            )
        return events

    if not blocks:
        return []
    block = blocks[-1]
    if kind == "content_block_delta":
        delta = event["delta"]
        match delta.get("type"):
            case "text_delta" | "thinking_delta":
                name = delta["type"].removesuffix("_delta")
                block[name] += delta[name]
                return [
                    {
                        "type": f"{page_name(block)}-delta",
                        "id": block["partial"],
                        "delta": delta[name],
                    }
                ]
            case "signature_delta":
                block["signature"] = block.get("signature", "") + delta["signature"]
            case "input_json_delta":
                block["partial"] += delta["partial_json"]
        return []
    if kind == "content_block_stop":
        if block["type"] in ("text", "thinking"):
            return [{"type": f"{page_name(block)}-end", "id": block["partial"]}]
        if block["type"] == "tool_use":
            if block["partial"]:
                try:
                    block["input"] = json.loads(block["partial"])
                except ValueError:
                    message = "The model asked for a tool in a broken way. Try again."
                    raise ChatError(message) from None
            return [
                {
                    "type": "tool-input-available",
                    "toolCallId": block["id"],
                    "toolName": block["name"],
                    "input": block["input"],
                }
            ]
    return []


def page_name(block: dict) -> str:
    return "text" if block["type"] == "text" else "reasoning"


def explain(status: int, body: bytes) -> str:
    try:
        reply = json.loads(body)
        # OpenRouter keeps the real reason here and says only "Provider returned error" above it.
        detail = (reply.get("metadata") or {}).get("raw") or reply["error"]["message"]
    except (ValueError, KeyError, TypeError, AttributeError):
        detail = ""
    advice = HELP.get(status, f"The provider answered with error {status}.")
    return f"{advice} ({str(detail)[:300]})" if detail else advice
