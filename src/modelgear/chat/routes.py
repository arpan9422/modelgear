"""The chat page and the endpoints only it may call."""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Literal

import anyio
import httpx
from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, Field

from modelgear import __version__
from modelgear.chat.agent import Agent, Chat, ChatError
from modelgear.chat.tools import Workspace
from modelgear.config import Config, ConfigError, home
from modelgear.integrations import claude_code
from modelgear.keys import delete_key, find_key, save_key
from modelgear.security import COOKIE, cookie_value, error_response, login_codes, same
from modelgear.store import recent

log = logging.getLogger("modelgear")

PAGE = Path(__file__).parent / "page"
MAX_CHATS = 50
# Replies can contain images and links. This stops one from quietly sending chat text elsewhere.
POLICY = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
KEY_PAGES = {
    "openrouter.ai": "https://openrouter.ai/settings/keys",
    "api.deepseek.com": "https://platform.deepseek.com/api_keys",
    "api.anthropic.com": "https://platform.claude.com/settings/keys",
}
TYPES = {".js": "text/javascript", ".css": "text/css", ".woff2": "font/woff2"}


class Part(BaseModel):
    type: str
    text: str = Field("", max_length=200_000)


class Message(BaseModel):
    role: str
    parts: list[Part]

    @property
    def text(self) -> str:
        return "\n\n".join(p.text for p in self.parts if p.type == "text").strip()


class ChatRequest(BaseModel):
    id: str = Field(pattern=r"^[\w-]{1,64}$")
    messages: list[Message] = Field(min_length=1, max_length=1000)
    mode: Literal["auto", "heavy", "light"] = "auto"


class KeyRequest(BaseModel):
    key: str = Field(min_length=8, max_length=500)


class Events(Response):
    """Sends events as they happen, and stops the work the moment the page goes away."""

    def __init__(self, chat: Chat, events: AsyncIterator[dict]) -> None:
        self.chat = chat
        self.events = events
        self.background = None

    async def __call__(self, scope, receive, send) -> None:
        async def watch() -> None:
            while (await receive())["type"] != "http.disconnect":
                pass
            group.cancel_scope.cancel()

        async def write(data: str, more: bool = True) -> None:
            body = f"data: {data}\n\n".encode()
            await send({"type": "http.response.body", "body": body, "more_body": more})

        headers = [
            (b"content-type", b"text/event-stream"),
            (b"cache-control", b"no-cache"),
            (b"x-vercel-ai-ui-message-stream", b"v1"),
        ]
        try:
            async with anyio.create_task_group() as group:
                group.start_soon(watch)
                await send({"type": "http.response.start", "status": 200, "headers": headers})
                try:
                    async for event in self.events:
                        await write(json.dumps(event))
                except ChatError as error:
                    await write(json.dumps({"type": "error", "errorText": str(error)}))
                except Exception as error:
                    log.warning("chat failed: %s", type(error).__name__)
                    text = "Something went wrong inside modelgear. Try again."
                    await write(json.dumps({"type": "error", "errorText": text}))
                await write("[DONE]", more=False)
                group.cancel_scope.cancel()
        finally:
            with anyio.CancelScope(shield=True):
                await self.events.aclose()
            self.chat.busy = False


def chat_routes(config: Config, token: str, keys: dict[str, str], classify) -> APIRouter:
    routes = APIRouter()
    chats: OrderedDict[str, Chat] = OrderedDict()
    name = config.default_provider
    provider = config.providers[name]
    workspace = Workspace(home() / "workspace")

    @routes.get("/")
    def page() -> Response:
        file = PAGE / "index.html"
        if not file.exists():
            return Response("The chat page is not built. Run `npm run build` in ui/.", 503)
        headers = {
            "content-security-policy": POLICY,
            "referrer-policy": "no-referrer",
            "cache-control": "no-cache",
        }
        return FileResponse(file, headers=headers)

    @routes.get("/assets/{file}")
    def asset(file: str) -> Response:
        # Looked up in a listing, so a crafted name cannot climb out of the folder.
        path = next((p for p in (PAGE / "assets").glob("*") if p.name == file), None)
        if path is None:
            return error_response(404, "not_found_error", "No such file")
        headers = {
            "cache-control": "public, max-age=31536000, immutable",
            "x-content-type-options": "nosniff",
        }
        # Named here because Windows can map .js to the wrong type.
        return FileResponse(path, media_type=TYPES.get(path.suffix), headers=headers)

    @routes.get("/login")
    def login(code: str = "") -> Response:
        response = RedirectResponse("/", 303)
        if any(same(code, valid) for valid in login_codes(token)):
            response.set_cookie(
                COOKIE, cookie_value(token), httponly=True, samesite="strict", max_age=30 * 86400
            )
        return response

    def current_key() -> tuple[str, str] | None:
        try:
            return find_key(name, config)
        except ConfigError:
            return None

    def shown(model: str) -> str:
        return provider.models.get(model, model)

    @routes.get("/ui/api/state")
    def state() -> dict:
        found = current_key()
        return {
            "version": __version__,
            "provider": name,
            "keyPage": KEY_PAGES.get(httpx.URL(provider.base_url).host),
            "keySource": found[1] if found else None,
            "heavy": shown(config.chat.model),
            "light": shown(config.tiers.light),
            "routing": config.routing.enabled,
            "classifier": getattr(classify, "status", "words"),
            "claudeCode": claude_code.state_path().exists(),
            "folder": str(workspace.folder),
            "config": str(home() / "config.yaml"),
        }

    @routes.post("/ui/api/key")
    def set_key(data: KeyRequest) -> Response:
        key = data.key.strip()
        if not key.isascii() or any(c.isspace() for c in key):
            return error_response(400, "invalid_request_error", "That is not a valid API key.")
        try:
            save_key(name, key)
        except ConfigError as error:
            return error_response(400, "invalid_request_error", str(error))
        if found := current_key():
            keys[name] = found[0]
        return Response(status_code=204)

    @routes.delete("/ui/api/key")
    def remove_key() -> Response:
        delete_key(name)
        keys.pop(name, None)
        if found := current_key():  # still set somewhere else, such as the environment
            keys[name] = found[0]
        return Response(status_code=204)

    @routes.get("/ui/api/requests")
    def requests() -> list[dict]:
        return [dict(row) for row in recent(home() / "modelgear.db", limit=60)][::-1]

    @routes.post("/ui/api/chat", response_model=None)
    async def chat(data: ChatRequest, request: Request) -> Response:
        text = data.messages[-1].text
        if data.messages[-1].role != "user" or not text:
            return error_response(400, "invalid_request_error", "There is no message to answer.")
        if name not in keys:
            return error_response(401, "authentication_error", "Add an API key in Setup first.")
        talk = chats.get(data.id)
        if talk is None:
            # modelgear was restarted since: carry on from the words the page still has.
            talk = chats[data.id] = Chat(data.id, rebuild(data.messages[:-1]))
            for old in [key for key, value in chats.items() if not value.busy][:-MAX_CHATS]:
                del chats[old]
        if talk.busy:
            return error_response(409, "invalid_request_error", "Still answering. Stop it first.")
        talk.busy = True
        chats.move_to_end(data.id)

        host, port = request.scope["server"]
        url = f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"
        agent = Agent(request.app.state.client, url, token, config.chat.model, workspace)
        return Events(talk, agent.reply(talk, text, data.mode))

    return routes


def rebuild(messages: list[Message]) -> list[dict]:
    """Turn what the page shows back into a valid history: user and assistant, alternating."""
    history: list[dict] = []
    for message in messages:
        if not message.text or message.role not in ("user", "assistant"):
            continue
        block = {"type": "text", "text": message.text}
        if history and history[-1]["role"] == message.role:
            history[-1]["content"].append(block)
        elif history or message.role == "user":
            history.append({"role": message.role, "content": [block]})
    if history and history[-1]["role"] == "user":
        history.pop()  # it never got an answer
    return history
