"""The web application: which paths exist and where they lead."""

from __future__ import annotations

import json
import logging
import time
from collections import OrderedDict, deque
from contextlib import asynccontextmanager
from functools import cache, partial

import httpx
from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from modelgear import __version__, translate
from modelgear.build import fingerprint
from modelgear.chat.routes import chat_routes
from modelgear.classifier import by_words
from modelgear.config import AS_ASKED, Config, Provider, Target, home
from modelgear.control import Control, control_routes
from modelgear.health import Health
from modelgear.message import Body
from modelgear.relay import REQUEST_DROP, Attempt, Failure, Record, Relay, clean_headers
from modelgear.router import Decision, Router
from modelgear.security import LocalGuard, error_response
from modelgear.store import Store
from modelgear.tasks import TaskMatcher

log = logging.getLogger("modelgear")

MAX_BODY = 64 * 1024 * 1024
# Long reads are normal: a model can think for minutes between events.
TIMEOUT = httpx.Timeout(connect=10, read=600, write=60, pool=10)


@cache
def tls():
    """Loading the system's certificates takes about a second on Windows, so do it once."""
    return httpx.create_ssl_context()


class Origins:
    """Which provider signed each thinking block. In memory only, and only a hash of it."""

    def __init__(self, size: int = 20_000) -> None:
        self.size = size
        self.known: OrderedDict[int, str] = OrderedDict()

    def note(self, provider: str, signatures: list[str]) -> None:
        for signature in signatures:
            self.known[hash(signature)] = provider
        while len(self.known) > self.size:
            self.known.popitem(last=False)

    def foreign(self, provider: str, host: str, signature: str) -> bool:
        if not signature:
            return host == "api.anthropic.com"  # it refuses thinking without a signature
        return self.known.get(hash(signature), provider) != provider


class Untranslatable(Exception):
    """No configured model can take this request."""


def create_app(config: Config, *, token: str, keys: dict[str, str], classify=by_words) -> FastAPI:
    store = Store(home() / "modelgear.db")
    health = Health()
    match = TaskMatcher(classify)
    match.configure(config.tasks)
    router = Router(config, store, classify=classify, match=match, health=health)
    notes, origins = translate.Notes(), Origins()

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
    app.state.health = health

    def apply(new: Config) -> None:
        """Use changed settings from the next request on. Replies under way are not touched."""
        router.configure(new)
        match.configure(new.tasks)

    build = fingerprint()  # of the code now in use, which may be replaced on disk later

    @app.get("/healthz")
    async def health_check() -> dict:
        return {"name": "modelgear", "version": __version__, "build": build}

    @app.head("/api/hello")
    async def hello() -> Response:
        return Response()

    def ready(provider: str) -> bool:
        return provider in keys or router.config.providers[provider].auth == "none"

    def key_headers(name: str, provider: Provider) -> list[tuple[bytes, bytes]]:
        if provider.auth == "none":
            return []
        if provider.auth == "bearer":
            return [(b"authorization", f"Bearer {keys[name]}".encode())]
        return [(b"x-api-key", keys[name].encode())]

    def write(group: str, target: Target, request: Request, raw: bytes, body: Body | None):
        """Write the request for one model. Changes nothing the model's provider can accept."""
        provider = router.config.providers[target.provider]
        client: httpx.AsyncClient = app.state.client
        if provider.format == "openai":
            if body is None:
                raise Untranslatable("The request is not valid")
            if problem := translate.blocker(body.data):
                raise Untranslatable(f"{target} cannot take this request: {problem}")
            data = translate.request(body.data, target.model, provider, notes)
            headers = [(b"content-type", b"application/json"), (b"accept-encoding", b"identity")]
            sent = client.build_request(
                "POST",
                f"{provider.base_url}/chat/completions",
                headers=headers + key_headers(target.provider, provider),
                content=json.dumps(data, ensure_ascii=False).encode(),
            )
            return Attempt(
                group,
                target,
                sent,
                stream=partial(translate.Stream, provider.host, notes),
                reply=lambda reply: translate.reply(reply, provider.host, notes),
            )
        content = raw
        if body:
            foreign = partial(origins.foreign, target.provider, provider.host)
            if edited := body.without_thinking(foreign):
                content = json.dumps({**edited, "model": target.model}, ensure_ascii=False).encode()
            elif body.model != target.model:
                content = body.with_model(target.model)
        headers = clean_headers(request.headers.raw, REQUEST_DROP)
        headers += [(b"accept-encoding", b"identity"), *key_headers(target.provider, provider)]
        url = provider.base_url + request.url.path
        if request.url.query:
            url += f"?{request.url.query}"
        sent = client.build_request(request.method, url, headers=headers, content=content or None)
        return Attempt(group, target, sent)

    async def forward(request: Request) -> Response:
        raw = bytearray()
        async for chunk in request.stream():
            raw += chunk
            if len(raw) > app.state.max_body:
                return error_response(413, "request_too_large", "Request is too large")
        raw = bytes(raw)
        try:
            body = Body.parse(raw) if raw else None
        except (ValueError, RecursionError):
            body = None  # the provider gives a better error than we could

        routed = request.url.path == "/v1/messages"
        decision = decide(request, raw) if routed else None
        plan = decision.plan if decision else router.heavy_plan(body.model if body else AS_ASKED)
        usable = [(group, target) for group, target in plan if ready(target.provider)]
        if not usable:
            name = plan[0][1].provider
            return error_response(
                401,
                "authentication_error",
                f"No API key for {name}. Add it on the Providers page (run `modelgear ui`), "
                f"or run `modelgear keys set {name}` and restart modelgear.",
            )
        if not routed:
            return other_path(request, raw, body, usable[0][1])

        attempts, problem = [], ""
        for group, target in usable:
            try:
                attempts.append(write(group, target, request, raw, body))
            except Untranslatable as error:
                problem = problem or str(error)
        if not attempts:
            return error_response(400, "invalid_request_error", problem)
        describe = None
        if decision and "x-modelgear-kind" in request.headers:
            describe = partial(about, decision)
        return Relay(app.state.client, attempts, partial(finished, decision), health, describe)

    def other_path(request: Request, raw: bytes, body: Body | None, target: Target) -> Response:
        """Counting tokens and listing models, which belong to the main heavy model."""
        if router.config.providers[target.provider].format == "anthropic":
            attempt = write("heavy", target, request, raw, body)
            return Relay(app.state.client, [attempt], app.state.records.append, health)
        if request.url.path == "/v1/models":
            names = [name for group in router.groups.values() for name in group.models]
            data = [{"type": "model", "id": n, "display_name": n} for n in dict.fromkeys(names)]
            return JSONResponse({"data": data, "has_more": False})
        # OpenAI-format providers cannot count for us. Four characters a token is the usual guess.
        return JSONResponse({"input_tokens": max(len(raw) // 4, 1)})

    def decide(request: Request, body: bytes) -> Decision | None:
        try:
            decision = router.decide(request.headers, body)
            decision.id = store.new_id()
            return decision
        except Exception as error:
            # Includes bodies we cannot read.
            log.warning("not routed, sent as it arrived: %s", type(error).__name__)
            return None

    def settle(decision: Decision, group: str, target: Target, failures: list[Failure]) -> None:
        """Note who really answered, if the first choice did not."""
        if failures:
            first = failures[0]
            what = f"answered with error {first.status}" if first.status else "could not be reached"
            decision.reason = f"{first.attempt.target.model} {what}"
        decision.tier = group
        decision.provider, decision.sent = target.provider, target.model

    def about(decision: Decision, attempt: Attempt, failures: list[Failure]) -> dict[str, str]:
        before = decision.tier
        settle(decision, attempt.group, attempt.target, failures)
        shown = {
            "x-modelgear-request": str(decision.id),
            "x-modelgear-tier": decision.tier,
            "x-modelgear-provider": decision.provider,
            "x-modelgear-model": decision.sent,
            "x-modelgear-reason": decision.reason,
        }
        decision.tier = before  # the router compares it with where the answer came from
        return shown

    def finished(decision: Decision | None, record: Record) -> None:
        app.state.records.append(record)
        if record.target:
            origins.note(record.target.provider, record.signatures)
        if decision is None:
            return
        router.finished(decision, record)
        settle(decision, record.group, record.target, record.failures)
        store.save_request(
            {
                "id": decision.id,
                "at": time.time() - record.seconds,
                "session": decision.session,
                "agent": decision.agent,
                "kind": decision.kind,
                "requested": decision.requested,
                "sent": decision.sent,
                "provider": decision.provider,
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
    control = Control(router, health, keys, classify, match, apply)
    app.include_router(control_routes(control, token))
    app.include_router(chat_routes(control, token))
    app.add_middleware(LocalGuard, token=token)
    return app
