"""The web application: which paths exist and where they lead."""

from __future__ import annotations

import logging
import time
from collections import deque
from contextlib import asynccontextmanager
from functools import cache, partial

import httpx
from fastapi import FastAPI, Request, Response

from modelgear import __version__
from modelgear.chat.routes import chat_routes
from modelgear.classifier import by_words
from modelgear.config import Config, home
from modelgear.message import Body
from modelgear.relay import REQUEST_DROP, Record, Relay, clean_headers
from modelgear.router import Decision, Router
from modelgear.security import LocalGuard, error_response
from modelgear.store import Store

log = logging.getLogger("modelgear")

MAX_BODY = 64 * 1024 * 1024
# Long reads are normal: a model can think for minutes between events.
TIMEOUT = httpx.Timeout(connect=10, read=600, write=60, pool=10)


@cache
def tls():
    """Loading the system's certificates takes about a second on Windows, so do it once."""
    return httpx.create_ssl_context()


def create_app(config: Config, *, token: str, keys: dict[str, str], classify=by_words) -> FastAPI:
    provider_names = config.providers[config.default_provider].models
    store = Store(home() / "modelgear.db")
    router = Router(config, store, classify=classify)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        limits = httpx.Limits(max_connections=None, max_keepalive_connections=20)
        async with httpx.AsyncClient(timeout=TIMEOUT, limits=limits, verify=tls()) as client:
            app.state.client = client
            yield
        store.close()

    app = FastAPI(
        title="modelgear", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.records = deque(maxlen=500)
    app.state.max_body = MAX_BODY
    app.state.router = router

    @app.get("/healthz")
    async def health() -> dict:
        return {"name": "modelgear", "version": __version__}

    @app.head("/api/hello")
    async def hello() -> Response:
        return Response()

    async def forward(request: Request) -> Response:
        name = config.default_provider
        provider = config.providers[name]
        key = keys.get(name)
        if not key:
            return error_response(
                401,
                "authentication_error",
                f"No API key for {name}. Run `modelgear keys set {name}`, then restart modelgear.",
            )
        body = bytearray()
        async for chunk in request.stream():
            body += chunk
            if len(body) > app.state.max_body:
                return error_response(413, "request_too_large", "Request is too large")

        headers = clean_headers(request.headers.raw, REQUEST_DROP)
        headers.append((b"accept-encoding", b"identity"))
        if provider.auth == "bearer":
            headers.append((b"authorization", f"Bearer {key}".encode()))
        else:
            headers.append((b"x-api-key", key.encode()))

        url = provider.base_url + request.url.path
        if request.url.query:
            url += f"?{request.url.query}"
        client: httpx.AsyncClient = app.state.client

        def build(content: bytes) -> httpx.Request:
            return client.build_request(
                request.method, url, headers=headers, content=content or None
            )

        def renamed(content: bytes) -> bytes:
            """Use the provider's own name for the model, if the config gives one."""
            if not provider.models:
                return content
            try:
                parsed = Body.parse(content)
            except (ValueError, RecursionError):
                return content
            name = provider.models.get(parsed.model)
            return parsed.with_model(name) if name else content

        original = build(renamed(bytes(body)))
        if request.url.path != "/v1/messages":
            return Relay(client, original, app.state.records.append)
        decision = decide(request, bytes(body))
        done = partial(finished, decision)
        describe = None
        if decision and "x-modelgear-kind" in request.headers:
            describe = partial(about, decision)
        if decision is None or decision.body is None:
            return Relay(client, original, done, describe=describe)
        return Relay(client, build(renamed(decision.body)), done, original, describe)

    def decide(request: Request, body: bytes) -> Decision | None:
        try:
            decision = router.decide(request.headers, body)
            decision.id = store.new_id()
            return decision
        except Exception as error:
            # Includes bodies we cannot read. The provider gives a better error than we could.
            log.warning("not routed, sent as it arrived: %s", type(error).__name__)
            return None

    def shown(model: str) -> str:
        return provider_names.get(model, model)

    def fell_back(decision: Decision, status: int | None) -> None:
        if status:
            decision.sent, decision.tier = decision.requested, "heavy"
            decision.reason = f"{shown(config.tiers.light)} answered with error {status}"

    def about(decision: Decision, status: int | None) -> dict[str, str]:
        fell_back(decision, status)
        return {
            "x-modelgear-request": str(decision.id),
            "x-modelgear-tier": decision.tier,
            "x-modelgear-model": shown(decision.sent),
            "x-modelgear-reason": decision.reason,
        }

    def finished(decision: Decision | None, record: Record) -> None:
        app.state.records.append(record)
        if decision is None:
            return
        fell_back(decision, record.refused)
        router.finished(decision, record)
        store.save_request(
            {
                "id": decision.id,
                "at": time.time() - record.seconds,
                "session": decision.session,
                "agent": decision.agent,
                "kind": decision.kind,
                "requested": decision.requested,
                "sent": shown(decision.sent),
                "tier": decision.tier,
                "reason": decision.reason,
                "category": decision.category,
                "confidence": decision.confidence,
                "status": record.status,
                "refused": record.refused,
                "complete": record.complete,
                "seconds": record.seconds,
                "input": record.usage.input,
                "cache_write": record.usage.cache_write,
                "cache_read": record.usage.cache_read,
                "output": record.usage.output,
            }
        )
        log.info("#%d %s: %s", decision.id, decision.tier, decision.reason)

    app.add_api_route("/v1/messages", forward, methods=["POST"], response_model=None)
    app.add_api_route("/v1/messages/count_tokens", forward, methods=["POST"], response_model=None)
    app.add_api_route("/v1/models", forward, methods=["GET"], response_model=None)
    app.include_router(chat_routes(config, token, keys, classify))
    app.add_middleware(LocalGuard, token=token)
    return app
