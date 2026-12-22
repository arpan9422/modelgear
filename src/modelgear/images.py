"""Images in requests, for models that cannot see them.

Coding agents send screenshots: of a page they are building, or of an error. Many open models
take text only, and reject a request with an image in it. modelgear does two things about that:

1. It sends such requests to a model in the chosen group that can see images, if there is one.
2. If there is none, and the user has chosen a small model that can see, that model describes
   each image in words, and the description goes in the image's place. Nothing else in the
   request changes.

Each image is described once: descriptions are kept in memory, by a hash of the image. Agents
send the whole conversation on every turn, so an old screenshot arrives again and again, and
its description must stay the same or the provider's prompt cache would be lost. Descriptions
are never written to disk, like everything else from a conversation.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterator

from modelgear.config import AS_ASKED, Config, Target

# What models are called, when nothing better is known.
SEES = re.compile(
    r"claude|gemini|gemma-?[34]|gpt-4o|gpt-4\.1|gpt-5|chatgpt|\bo[34](-pro)?$|vision|omni"
    r"|[-_.]vl\d*\b|\bvl[-_]|llava|pixtral|llama-4|grok-4|grok-2-vision|qwen[\d.]*-?vl|qvq"
    r"|kimi-k2\.5|kimi-vl|glm-[\d.]+v|internvl|molmo|minicpm-v|multimodal|mistral-(small|medium)-3"
    r"|nova-(lite|pro)",
    re.IGNORECASE,
)
BLIND = re.compile(
    r"gpt-oss|deepseek|coder|codestral|devstral|mixtral|llama-?3(?!\.2-\d+b-vision)|lightning"
    r"|kimi-k2(?!\.5)|minimax|sarvam|glm-4\.[5-7]\b|glm-5|qwq|o[13]-mini|command-r",
    re.IGNORECASE,
)

PROMPT = """\
You describe images for a coding assistant that cannot see them. It will act on your words \
alone, so be complete and exact, and never guess at what you cannot see.

- Say what the image is: a screenshot of a web page, an app, a terminal, an editor, a design, a \
diagram, a photo.
- Copy every piece of readable text exactly, including error messages, labels, numbers and code.
- For screens: go from top to bottom. Give each part's position, size relative to the screen, \
colours (as hex where you can), fonts, spacing and alignment.
- Point out anything that looks wrong: overlapping or cut-off elements, text running out of its \
box, misalignment, broken images, empty areas, unreadable contrast, stray scroll bars.
- For a photo or illustration, describe its subject, composition and colours.

Write plain text, without a greeting or a summary of what you are about to do."""

MAX_TOKENS = 2_000
REMEMBER = 2_000  # descriptions, about 2 KB each
AT_ONCE = 4  # images described at the same time


class Unseen(Exception):
    """The describing model did not answer with a description."""


def images(data: dict) -> Iterator[dict]:
    """Every image block in the conversation, also inside tool results."""
    for message in data.get("messages") or []:
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, list):
            continue
        for block in content:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "image":
                yield block
            elif block.get("type") == "tool_result" and isinstance(block.get("content"), list):
                yield from (
                    b for b in block["content"] if isinstance(b, dict) and b.get("type") == "image"
                )


def has_images(data: dict) -> bool:
    return next(images(data), None) is not None


def key(block: dict) -> str:
    source = block.get("source") or {}
    seen = source.get("data") or source.get("url") or source.get("file_id") or json.dumps(source)
    return hashlib.sha256(str(seen).encode()).hexdigest()


# -- which models can see --------------------------------------------------------------------


def listed_sight(row: dict) -> bool | None:
    """What a provider's own model list says, in the forms providers use."""
    architecture = row.get("architecture")
    if isinstance(architecture, dict) and isinstance(architecture.get("input_modalities"), list):
        return "image" in architecture["input_modalities"]  # OpenRouter
    capabilities = row.get("capabilities")
    if isinstance(capabilities, dict) and isinstance(capabilities.get("vision"), bool):
        return capabilities["vision"]  # Mistral
    if isinstance(row.get("supports_image_input"), bool):
        return row["supports_image_input"]  # Fireworks
    return None


class Sight:
    """Which models can see images: the user's word first, then the provider's list, then names."""

    def __init__(self) -> None:
        self.listed: dict[tuple[str, str], bool] = {}  # (host, model) -> sees

    def learn(self, host: str, rows: list) -> None:
        for row in rows:
            if isinstance(row, dict) and isinstance(row.get("id"), str):
                found = listed_sight(row)
                if found is not None:
                    self.listed[(host, row["id"].removeprefix("models/"))] = found

    def sees(self, config: Config, target: Target, asked: str = "") -> bool | None:
        """True, False, or None when modelgear cannot tell."""
        provider = config.providers.get(target.provider)
        if provider is None:
            return None
        model = target.model
        if model == AS_ASKED:
            model = provider.models.get(asked, asked)
        name = f"{target.provider}/{model}"
        if name in config.images.can_see or str(target) in config.images.can_see:
            return True
        if name in config.images.cannot_see or str(target) in config.images.cannot_see:
            return False
        if (found := self.listed.get((provider.host, model))) is not None:
            return found
        if BLIND.search(model) and not re.search(r"[-_.]vl\d*\b|vision|omni", model, re.I):
            return False
        if SEES.search(model):
            return True
        return None

    def rank(self, config: Config, targets: list[Target], asked: str) -> list[Target]:
        """Models that can see first. Those that cannot are left out unless descriptions are on,
        or nothing else is left."""
        order = {True: 0, None: 1, False: 2}
        ranked = sorted(targets, key=lambda t: order[self.sees(config, t, asked)])
        if config.images.describe_with:
            return ranked
        kept = [t for t in ranked if self.sees(config, t, asked) is not False]
        return kept or ranked


# -- describing ------------------------------------------------------------------------------


Look = Callable[[dict], Awaitable[str]]


class Describer:
    """Writes descriptions, and remembers them for as long as modelgear runs."""

    def __init__(self, size: int = REMEMBER) -> None:
        self.size = size
        self.known: OrderedDict[tuple[str, str], str] = OrderedDict()
        self.pending: dict[tuple[str, str], asyncio.Future[str]] = {}
        self.gate = asyncio.Semaphore(AT_ONCE)

    async def one(self, model: str, block: dict, look: Look) -> tuple[str, bool]:
        """The description, and whether it was already known."""
        name = (model, key(block))
        while name in self.pending:  # another request is describing it now
            try:
                return await asyncio.shield(self.pending[name]), True
            except asyncio.CancelledError:
                task = asyncio.current_task()
                if task is None or task.cancelling():
                    raise
                # That request went away before it finished. Describe the image here.
        if name in self.known:
            self.known.move_to_end(name)
            return self.known[name], True
        future: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self.pending[name] = future
        try:
            async with self.gate:
                text = (await look({"type": "image", "source": block.get("source")})).strip()
            if not text:
                raise Unseen("it answered with nothing")
            self.known[name] = text
            while len(self.known) > self.size:
                self.known.popitem(last=False)
            future.set_result(text)
            return text, False
        except asyncio.CancelledError:
            future.cancel()
            raise
        except Exception as error:
            future.set_exception(error)
            future.exception()  # read, so asyncio does not warn when nobody else waited
            raise
        finally:
            del self.pending[name]

    async def replace(self, data: dict, model: str, look: Look) -> tuple[dict, str]:
        """A copy of the request with each image described. Also a short note of what was done."""
        found = list(images(data))
        unique = {key(block): block for block in found}
        results = await asyncio.gather(
            *(self.one(model, block, look) for block in unique.values()), return_exceptions=True
        )
        words: dict[str, str] = {}
        fresh = failed = 0
        problem = ""
        for name, result in zip(unique, results, strict=True):
            if isinstance(result, BaseException):
                if not isinstance(result, Exception):
                    raise result
                failed += 1
                why = problem = str(result) or type(result).__name__
                words[name] = (
                    f"[An image was here, but modelgear could not have it described ({why[:200]}). "
                    "If it matters, ask the user what it shows.]"
                )
            else:
                text, known = result
                fresh += not known
                words[name] = (
                    f"[An image was here. This model cannot see images, so {model} described it:]"
                    f"\n{text}"
                )
        copied = copy.copy(data)
        copied["messages"] = [described(message, words) for message in data["messages"]]
        done = len(unique) - failed
        notes = []
        if done:
            notes.append(f"{done} image{'s' if done != 1 else ''} described by {model}")
            if fresh < done:
                notes[-1] += f" ({done - fresh} remembered)"
        if failed:
            notes.append(f"{failed} image{'s' if failed != 1 else ''} not described: {problem}")
        return copied, ", ".join(notes)


def described(message: dict, words: dict[str, str]) -> dict:
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, list) or not any(
        isinstance(b, dict) and b.get("type") in ("image", "tool_result") for b in content
    ):
        return message

    def swap(block: dict) -> dict:
        if not isinstance(block, dict):
            return block
        if block.get("type") == "image":
            text = {"type": "text", "text": words[key(block)]}
            if "cache_control" in block:
                text["cache_control"] = block["cache_control"]
            return text
        if block.get("type") == "tool_result" and isinstance(block.get("content"), list):
            return {**block, "content": [swap(inner) for inner in block["content"]]}
        return block

    return {**message, "content": [swap(block) for block in content]}
