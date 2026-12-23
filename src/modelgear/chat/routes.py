"""The page's files, signing in to it, and the Playground's chat."""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from collections.abc import AsyncIterator, Callable
from pathlib import Path
from typing import Literal

import anyio
from fastapi import APIRouter, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from pydantic import BaseModel, Field

from modelgear.chat.agent import Agent, Chat, ChatError
from modelgear.chat.tools import Workspace
from modelgear.config import ConfigError, home
from modelgear.control import Control
from modelgear.door import STAY, Door, Refused, Wait
from modelgear.security import (
    COOKIE,
    SESSION,
    cookie_of,
    cookie_value,
    error_response,
    login_codes,
    same,
)

log = logging.getLogger("modelgear")

PAGE = Path(__file__).parent / "page"
MAX_CHATS = 50
# Replies can contain images and links. This stops one from quietly sending chat text elsewhere.
POLICY = (
    "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; "
    "img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
)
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


class SignIn(BaseModel):
    password: str = Field(max_length=1000)


class NewPassword(SignIn):
    current: str | None = Field(None, max_length=1000)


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


def chat_routes(control: Control, token: str, door: Door) -> APIRouter:
    routes = APIRouter()
    chats: OrderedDict[str, Chat] = OrderedDict()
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

    def give(response: Response, cookie: str) -> Response:
        response.set_cookie(COOKIE, cookie, httponly=True, samesite="strict", max_age=STAY)
        return response

    def with_cookie(work: Callable[[], str]) -> Response:
        try:
            return give(JSONResponse({"password": True, "signedIn": True}), work())
        except Wait as error:
            return error_response(429, "rate_limit_error", str(error))
        except (Refused, ConfigError) as error:
            return error_response(403, "permission_error", str(error))

    @routes.get("/login")
    def login(code: str = "", page: str = "") -> Response:
        """The link from `modelgear ui`. It lets the person in to choose a password, and once
        there is one, the page asks for it instead."""
        response = RedirectResponse(f"/#{page}" if page.isalpha() else "/", 303)
        if not door.has_password and any(same(code, valid) for valid in login_codes(token)):
            give(response, cookie_value(token))
        return response

    @routes.get(SESSION)
    def session(request: Request) -> dict:
        signed_in = door.admits(cookie_of(request.headers))
        return {"password": door.has_password, "signedIn": signed_in}

    # Checking a password takes a moment, so these run beside the router's own work.
    @routes.post(SESSION, response_model=None)
    def sign_in(data: SignIn) -> Response:
        return with_cookie(lambda: door.sign_in(data.password))

    @routes.delete(SESSION, response_model=None)
    def sign_out(request: Request) -> Response:
        door.sign_out(cookie_of(request.headers))
        response = JSONResponse({"password": door.has_password, "signedIn": False})
        response.delete_cookie(COOKIE, httponly=True, samesite="strict")
        return response

    @routes.put("/ui/password", response_model=None)
    def set_password(data: NewPassword) -> Response:
        return with_cookie(lambda: door.set_password(data.password, data.current))

    @routes.post("/ui/api/chat", response_model=None)
    async def chat(data: ChatRequest, request: Request) -> Response:
        text = data.messages[-1].text
        if data.messages[-1].role != "user" or not text:
            return error_response(400, "invalid_request_error", "There is no message to answer.")
        config = control.config
        if not any(control.ready(target.provider) for target in config.groups["heavy"].targets):
            text = "Add an API key for a heavy model first, on the Providers page."
            return error_response(401, "authentication_error", text)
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
