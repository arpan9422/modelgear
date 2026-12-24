"""The web application: which paths exist and where they lead."""

from __future__ import annotations

import asyncio
import hashlib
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
from modelgear.door import Door
from modelgear.health import Health
from modelgear.images import MAX_TOKENS, PROMPT, Describer, Sight, Unseen
from modelgear.live import Flight, Live, asked, log_lines
from modelgear.message import Body
from modelgear.models import lookup
from modelgear.relay import REQUEST_DROP, Attempt, Failure, Record, Relay, clean_headers
from modelgear.router import Decision, Router
from modelgear.security import LocalGuard, error_response
from modelgear.store import Store
from modelgear.tasks import TaskMatcher
from modelgear.warm import KIND, Kept, Warm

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


# Providers that accept OpenAI's prompt_cache_key. Groq and Gemini refuse the request with it.
CACHE_KEY_HOSTS = ("api.openai.com", "openrouter.ai")


def session_header(provider: Provider, hint: str | None) -> list[tuple[bytes, bytes]]:
    """OpenRouter sends a conversation back to the server that holds its cache when it knows
    which conversation a request belongs to."""
    if hint and provider.host == "openrouter.ai":
        return [(b"x-session-id", hint.encode())]
    return []


class Untranslatable(Exception):
    """No configured model can take this request."""


def create_app(config: Config, *, token: str, keys: dict[str, str], classify=by_words) -> FastAPI:
    store = Store(home() / "modelgear.db")
    health = Health()
    health.quotas.hosts = {name: p.host for name, p in config.providers.items()}
    match = TaskMatcher(classify)
    match.configure(config.tasks)
    sight, describer, live = Sight(), Describer(), Live()
    router = Router(config, store, classify=classify, match=match, health=health, sight=sight)
    notes, origins = translate.Notes(), Origins()
    warm = Warm(lambda: router.settings.keep_warm)

    async def learn_sight(client: httpx.AsyncClient) -> None:
        """OpenRouter's public list says which of its models can see images. No key is sent."""
        for provider in router.config.providers.values():
            if provider.host == "openrouter.ai":
                try:
                    reply = await client.get(f"{provider.base_url}/v1/models", timeout=30)
                    sight.learn(provider.host, reply.json()["data"])
                except (httpx.HTTPError, ValueError, KeyError, TypeError):
                    log.info("could not read OpenRouter's model list; judging models by name")
                return

    async def learn_allowance(client: httpx.AsyncClient) -> None:
        """OpenRouter's key page says how many free requests are left today. Read every 10 min,
        and soon after a key is added."""
        read: dict[str, float] = {}
        while True:
            for name, provider in list(router.config.providers.items()):
                if provider.host != "openrouter.ai" or not ready(name):
                    read.pop(name, None)
                elif time.monotonic() - read.get(name, -600) >= 600:
                    read[name] = time.monotonic()
                    try:
                        reply = await client.get(
                            f"{provider.base_url.rstrip('/')}/v1/key",
                            headers=dict(key_headers(name, provider)),
                            timeout=30,
                        )
                        health.quotas.account(name, reply.json()["data"])
                    except (httpx.HTTPError, ValueError, KeyError, TypeError):
                        log.info("could not read OpenRouter's free allowance")
            await asyncio.sleep(10)

    async def renew(client: httpx.AsyncClient, key: str, kept: Kept) -> None:
        began = time.time()
        usage = await warm.renew(client, key, kept)
        if usage is None:
            return
        if key in warm.kept:
            router.renewed(key, kept.target)
        price = lookup(kept.target.model)
        spent = price.cost(read=usage.cache_read, write=usage.cache_write, fresh=usage.input)
        minutes = (time.time() - kept.asked) / 60
        reason = f"kept the cache alive, {minutes:.0f} min after the agent's last request"
        log.info("%s: %s tokens, $%.3f", reason, f"{usage.cache_read:,}", spent)
        store.save_request(
            {
                "id": store.new_id(),
                "at": began,
                "session": kept.session,
                "kind": KIND,
                "requested": kept.target.model,
                "sent": kept.target.model,
                "provider": kept.target.provider,
                "tier": kept.group,
                "reason": reason,
                "status": 200,
                "complete": True,
                "seconds": time.time() - began,
                "input": usage.input,
                "cache_write": usage.cache_write,
                "cache_read": usage.cache_read,
                "output": usage.output,
            }
        )

    async def keep_warm(client: httpx.AsyncClient) -> None:
        while True:
            await asyncio.sleep(5)
            try:
                due = warm.due()
                await asyncio.gather(*(renew(client, key, kept) for key, kept in due))
            except Exception as error:  # it only saves money, so it must never stop anything
                log.warning("could not keep a cache alive: %s", type(error).__name__)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        limits = httpx.Limits(max_connections=None, max_keepalive_connections=20)
        async with httpx.AsyncClient(timeout=TIMEOUT, limits=limits, verify=tls()) as client:
            app.state.client = client
            learning = asyncio.create_task(learn_sight(client))
            allowance = asyncio.create_task(learn_allowance(client))
            warming = asyncio.create_task(keep_warm(client))
            yield
            warming.cancel()
            learning.cancel()
            allowance.cancel()
        store.close()

    app = FastAPI(
        title="modelgear", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.records = deque(maxlen=500)
    app.state.max_body = MAX_BODY
    app.state.router = router
    app.state.health = health
    app.state.live = live
    app.state.warm = warm
    app.state.renew = renew

    def apply(new: Config) -> None:
        """Use changed settings from the next request on. Replies under way are not touched."""
        router.configure(new)
        match.configure(new.tasks)
        health.quotas.hosts = {name: p.host for name, p in new.providers.items()}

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
        shown = provider.key_header(keys.get(name, ""))
        return [(header.encode(), value.encode()) for header, value in shown.items()]

    async def look(block: dict) -> str:
        """Ask the model chosen for describing images what one image shows."""
        target = Target.parse(router.config.images.describe_with or "")
        provider = router.config.providers[target.provider]
        if not ready(target.provider):
            raise Unseen(f"no API key for {target.provider}")
        client: httpx.AsyncClient = app.state.client
        headers = [(b"content-type", b"application/json"), *key_headers(target.provider, provider)]
        ask = {"type": "text", "text": "Describe this image."}
        if provider.format == "anthropic":
            url = f"{provider.base_url}/v1/messages"
            headers.append((b"anthropic-version", b"2023-06-01"))
            data = {
                "model": target.model,
                "max_tokens": MAX_TOKENS,
                "system": PROMPT,
                "messages": [{"role": "user", "content": [block, ask]}],
            }
        else:
            url = f"{provider.base_url}/chat/completions"
            data = {
                "model": target.model,
                "max_tokens": MAX_TOKENS,
                "messages": [
                    {"role": "system", "content": PROMPT},
                    {"role": "user", "content": [translate.image_part(block), ask]},
                ],
            }
        try:
            reply = await client.post(url, headers=headers, json=data, timeout=120)
        except httpx.HTTPError as error:
            raise Unseen(f"{target.provider} could not be reached") from error
        if reply.status_code >= 400:
            raise Unseen(f"{target} answered with error {reply.status_code}")
        try:
            answer = reply.json()
            if provider.format == "anthropic":
                parts = answer["content"]
                return "".join(p.get("text", "") for p in parts if p.get("type") == "text")
            return answer["choices"][0]["message"].get("content") or ""
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise Unseen(f"{target} sent an answer that could not be read") from None

    def write(
        group: str,
        target: Target,
        request: Request,
        raw: bytes,
        body: Body | None,
        *,
        as_is: bool = False,
        hint: str | None = None,
    ) -> Attempt:
        """Write the request for one model. Changes nothing the model's provider can accept.

        Images are the exception: for a model that cannot see them, and only once its turn
        comes, each image is replaced by a description, if the user chose a model to write them.
        """
        provider = router.config.providers[target.provider]
        client: httpx.AsyncClient = app.state.client
        describe_with = router.config.images.describe_with
        if (
            not as_is
            and body is not None
            and describe_with
            and body.has_images
            and router.sight.sees(router.config, target, body.model) is not True
        ):
            if provider.format == "openai" and (problem := translate.blocker(body.data)):
                raise Untranslatable(f"{target} cannot take this request: {problem}")

            async def prepare() -> Attempt:
                data, note = await describer.replace(body.data, describe_with, look)
                new = json.dumps(data, ensure_ascii=False).encode()
                attempt = write(group, target, request, new, Body.parse(new), as_is=True, hint=hint)
                attempt.note = note
                return attempt

            return Attempt(group, target, None, prepare=prepare)
        if provider.format == "openai":
            if body is None:
                raise Untranslatable("The request is not valid")
            if problem := translate.blocker(body.data):
                raise Untranslatable(f"{target} cannot take this request: {problem}")
            data = translate.request(body.data, target.model, provider, notes)
            if hint and provider.host in CACHE_KEY_HOSTS:
                data["prompt_cache_key"] = hint  # others refuse the field
            headers = [(b"content-type", b"application/json"), (b"accept-encoding", b"identity")]
            headers += session_header(provider, hint)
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
        if extra := session_header(provider, hint):
            headers = [h for h in headers if h[0].lower() != b"x-session-id"] + extra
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
        hint = None
        if decision and decision.session:
            # The same for every turn of one conversation, and says nothing about it.
            hint = hashlib.sha256(f"modelgear {router.key(decision)}".encode()).hexdigest()[:32]
        for group, target in usable:
            try:
                attempts.append(write(group, target, request, raw, body, hint=hint))
            except Untranslatable as error:
                problem = problem or str(error)
        if not attempts:
            return error_response(400, "invalid_request_error", problem)
        describe = None
        if decision and "x-modelgear-kind" in request.headers:
            describe = partial(about, decision)
        text = router.config.logs.text
        flight = live.start(
            Flight(
                decision.id if decision else store.new_id(),
                decision.kind if decision else None,
                decision.tier if decision else "heavy",
                decision.reason if decision else "not routed",
                body.model if body else "",
                prompt=asked(body.data) if text and body else "",
            )
        )
        return Relay(
            app.state.client,
            attempts,
            partial(finished, decision, flight, attempts),
            health,
            describe,
            flight=flight,
            keep_text=text,
        )

    def other_path(request: Request, raw: bytes, body: Body | None, target: Target) -> Response:
        """Counting tokens and listing models, which belong to the main heavy model."""
        if router.config.providers[target.provider].format == "anthropic":
            attempt = write("heavy", target, request, raw, body, as_is=True)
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

    def settle(
        decision: Decision, group: str, target: Target, failures: list[Failure], note: str = ""
    ) -> None:
        """Note who really answered, if the first choice did not."""
        if failures:
            first = failures[0]
            what = f"answered with error {first.status}" if first.status else "could not be reached"
            decision.reason = f"{first.attempt.target.model} {what}"
        if note and note not in decision.reason:
            decision.reason += f"; {note}"
        decision.tier = group
        decision.provider, decision.sent = target.provider, target.model

    def about(decision: Decision, attempt: Attempt, failures: list[Failure]) -> dict[str, str]:
        before, why = decision.tier, decision.reason
        settle(decision, attempt.group, attempt.target, failures, attempt.note)
        shown = {
            "x-modelgear-request": str(decision.id),
            "x-modelgear-tier": decision.tier,
            "x-modelgear-provider": decision.provider,
            "x-modelgear-model": decision.sent,
            "x-modelgear-reason": decision.reason,
        }
        decision.tier = before  # the router compares it with where the answer came from
        decision.reason = why
        return shown

    def stay_warm(decision: Decision, attempts: list[Attempt], record: Record) -> None:
        """Only for the main conversation, where a person may take a while to answer. Caches that
        last an hour need no help."""
        if decision.kind != "main" or not decision.session or record.status != 200:
            return
        if decision.hour:
            return
        for attempt in attempts:
            if attempt.target == record.target:
                warm.keep(router.key(decision), decision.session, attempt, record)
                return

    def finished(
        decision: Decision | None, flight: Flight, attempts: list[Attempt], record: Record
    ) -> None:
        app.state.records.append(record)
        if record.target:
            origins.note(record.target.provider, record.signatures)
        if decision is not None:
            router.finished(decision, record)  # before settle: it compares the two groups
            stay_warm(decision, attempts, record)
            settle(decision, record.group, record.target, record.failures, record.note)
            if decision.cache:
                decision.reason += f"; {decision.cache}"
        live.end(flight, record)
        if decision is not None:
            flight.reason, flight.note = decision.reason, ""  # the note is in the reason now
        log.info("%s", "\n         ".join(log_lines(flight, router.config.logs.text)))
        if decision is None:
            return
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
                "thinking": record.usage.thinking,
                "first": flight.first,
            }
        )

    app.add_api_route("/v1/messages", forward, methods=["POST"], response_model=None)
    app.add_api_route("/v1/messages/count_tokens", forward, methods=["POST"], response_model=None)
    app.add_api_route("/v1/models", forward, methods=["GET"], response_model=None)
    control = Control(router, health, keys, classify, match, apply)
    app.include_router(control_routes(control, token))
    door = Door(token)
    app.include_router(chat_routes(control, token, door))
    app.add_middleware(LocalGuard, token=token, door=door)
    return app
