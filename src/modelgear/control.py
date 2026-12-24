"""What the control page can see and change. Changes are saved and used at once."""

from __future__ import annotations

import re
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Path, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, ValidationError

from modelgear import __version__
from modelgear.catalog import CATALOG, KINDS, Known, models_url
from modelgear.config import (
    NAME,
    Config,
    ConfigError,
    Group,
    HelperSettings,
    Images,
    Provider,
    Target,
    TaskGroup,
    home,
    save_config,
)
from modelgear.health import Health
from modelgear.helpers import HELPERS, allowed
from modelgear.integrations import claude_code
from modelgear.keys import delete_key, find_key, save_key
from modelgear.memory import Memory
from modelgear.memory import Refused as MemoryRefused
from modelgear.router import Router
from modelgear.security import error_response
from modelgear.store import helper_runs, recent, totals
from modelgear.tasks import TaskMatcher

# Model lists also hold models that cannot chat.
NOT_CHAT = re.compile(
    r"embed|whisper|tts|speech|transcri|moderation|dall-e|image|imagen|veo|sora|lyria|rerank"
    r"|realtime|audio|guard|bulbul|saaras|saarika",
    re.IGNORECASE,
)
LIST_LASTS = 600

Named = Annotated[str, Path(pattern=NAME)]
NoteId = Annotated[str, Path(pattern=r"^[0-9a-f]{12}$")]


class Refused(Exception):
    """A change that cannot be made. The page shows the message."""


def reason(error: ValidationError) -> str:
    return error.errors()[0]["msg"].removeprefix("Value error, ")


@dataclass
class Control:
    router: Router
    health: Health
    keys: dict[str, str]
    classify: object
    match: TaskMatcher
    apply: Callable[[Config], None]

    @property
    def config(self) -> Config:
        return self.router.config

    def change(self, **parts: dict) -> None:
        """Check the new settings as a whole, save them, then use them."""
        try:
            new = Config.model_validate({**self.config.model_dump(), **parts})
        except ValidationError as error:
            text = reason(error)
            raise Refused(text[0].upper() + text[1:]) from None
        save_config(new)
        self.apply(new)

    def ready(self, provider: str) -> bool:
        return provider in self.keys or self.config.providers[provider].auth == "none"

    def refresh_key(self, name: str) -> None:
        """Look the key up again, as one can also come from the environment."""
        self.keys.pop(name, None)
        self.health.forget(name)
        try:
            found = find_key(name, self.config)
        except ConfigError:
            return
        if found:
            self.keys[name] = found[0]


class NewProvider(BaseModel):
    name: str = Field(pattern=NAME)
    base_url: str | None = Field(None, max_length=300)
    format: Literal["anthropic", "openai"] = "openai"
    key: str | None = Field(None, max_length=500)
    # For a provider in the catalogue: the parts of its address that differ for each person, and
    # the region when it is not the usual one.
    blanks: dict[str, str] = Field({}, max_length=5)
    place: str | None = Field(None, max_length=60)


class Key(BaseModel):
    key: str = Field(max_length=500)


class NewGroup(BaseModel):
    models: list[str] = Field(min_length=1, max_length=20)
    use: Literal["order", "turns"] = "order"


class NewTask(BaseModel):
    examples: list[str] = Field(min_length=1, max_length=40)
    group: str


class Correction(BaseModel):
    tier: Literal["light", "heavy"]


class HelperChange(BaseModel):
    edits: bool | None = None
    commands: bool | None = None
    minutes: int | None = Field(None, ge=1, le=240)
    effort: Literal["own", "low", "medium", "high"] | None = None


class ImageChange(BaseModel):
    describe_with: str | None = None


class LogChange(BaseModel):
    text: bool


class RoutingChange(BaseModel):
    enabled: bool | None = None
    keep_warm: int | None = Field(None, ge=0, le=120)


class Text(BaseModel):
    text: str = Field(min_length=1, max_length=20_000)


class Pick(BaseModel):
    target: str = Field(min_length=3, max_length=300, pattern=r"^[\x21-\x7e]+$")


def clean_key(key: str) -> str:
    key = key.strip()
    if len(key) < 8 or not key.isascii() or any(c.isspace() for c in key):
        raise Refused("That is not a valid API key.")
    return key


def listing(name: str, item: Known) -> dict:
    """A provider the person could connect, as the page shows it."""
    return {
        "name": name,
        "label": item.label,
        "note": item.note,
        "kind": item.kind,
        "free": item.free,
        "keyPage": item.key_page,
        "needsKey": item.auth != "none",
        "places": [{"label": p.label, "keyPage": p.key_page} for p in item.places],
        "blanks": [
            {"name": b.name, "label": b.label, "hint": b.hint, "default": b.default}
            for b in item.blanks
        ],
    }


def rows_of(body: object) -> list[dict]:
    """The models in a list. Most providers use OpenAI's shape, and a few their own."""
    if isinstance(body, dict):
        body = next(
            (body[k] for k in ("data", "models", "result") if body.get(k) is not None), None
        )
    if not isinstance(body, list):
        raise ValueError("no list")
    rows = []
    for row in body:
        if not isinstance(row, dict):
            continue
        kind = row.get("task")  # Cloudflare says what each model does, and its id is internal
        if isinstance(kind, dict):
            if kind.get("name") != "Text Generation":
                continue
            row = {**row, "id": row.get("name")}
        id = row.get("id") or row.get("name")
        if isinstance(id, str) and not any(c.isspace() for c in id):
            rows.append({**row, "id": id.removeprefix("models/")})
    return rows


# Enough to find one that chats: lists also hold models that answer elsewhere.
KEY_TRIES = 4


async def key_works(client: httpx.AsyncClient, provider: Provider, key: str, ids: list[str]):
    """Whether a provider that shows its list to anyone takes this key. None: cannot tell.

    Sends a chat request without any message, which no model can answer, so it costs nothing.
    Providers look at the key first and refuse a missing one, which shows that the check works.
    """
    path = "/v1/messages" if provider.format == "anthropic" else "/chat/completions"

    async def ask(id: str, headers: dict[str, str]) -> int:
        body = {"model": id, "messages": [], "max_tokens": 1}
        url = provider.base_url + path
        return (await client.post(url, headers=headers, json=body, timeout=10)).status_code

    try:
        for id in ids[:KEY_TRIES]:
            if await ask(id, {}) not in (401, 402, 403):
                continue
            status = await ask(id, provider.key_header(key))
            if status in (401, 403):
                return False
            if status in (200, 400, 402, 422, 429):  # it knows who is asking
                return True
    except httpx.HTTPError:
        pass
    return None


def control_routes(control: Control, token: str) -> APIRouter:
    routes = APIRouter(prefix="/ui/api")
    lists: dict[str, tuple[float, dict]] = {}
    sight = control.router.sight

    def change(work: Callable[[], None]) -> Response:
        try:
            work()
        except (Refused, ConfigError) as error:
            return error_response(400, "invalid_request_error", str(error))
        return JSONResponse(state())

    def known(name: str) -> Provider:
        if name not in control.config.providers:
            raise Refused(f"There is no provider called {name}.")
        return control.config.providers[name]

    def key_source(name: str) -> str | None:
        try:
            found = find_key(name, control.config)
        except ConfigError:
            return None
        return found[1] if found else None

    @routes.get("/state")
    def state() -> dict:
        config = control.config
        now = control.health.clock()

        def resting(target: Target) -> dict | None:
            rest = control.health.rest(target)
            return rest and {
                "status": rest.status,
                "seconds": round(rest.until - now),
                "why": rest.why,
            }

        def free(target: Target) -> bool:
            seen = CATALOG.get(target.provider)
            return bool(
                seen
                and seen.free
                and target.model.endswith(seen.free_names)
                and target.provider in config.providers
                and control.ready(target.provider)
            )

        used = [target for group in config.groups.values() for target in group.targets]
        if config.images.describe_with:
            used.append(Target.parse(config.images.describe_with))

        providers = []
        for name, provider in config.providers.items():
            seen = CATALOG.get(name)
            providers.append(
                {
                    "name": name,
                    "label": seen.label if seen else name,
                    "address": provider.base_url,
                    "format": provider.format,
                    "needsKey": provider.auth != "none",
                    "keySource": None if provider.auth == "none" else key_source(name),
                    "keyPage": key_page(seen, provider) if seen else None,
                    "ready": control.ready(name),
                    "groups": [
                        group
                        for group, value in config.groups.items()
                        if any(target.provider == name for target in value.targets)
                    ],
                }
            )
        return {
            "version": __version__,
            "providers": providers,
            "catalog": [
                listing(name, item)
                for name, item in CATALOG.items()
                if name not in config.providers
            ],
            "kinds": KINDS,
            "groups": [
                {
                    "name": name,
                    "use": group.use,
                    "models": [
                        {
                            "id": str(target),
                            "provider": target.provider,
                            "model": target.model,
                            "ready": control.ready(target.provider),
                            "resting": resting(target),
                            "allowance": control.health.quotas.view(target),
                            "images": sight.sees(config, target, config.chat.model),
                        }
                        for target in group.targets
                    ],
                }
                for name, group in config.groups.items()
            ],
            "free": control.health.quotas.pools(filter(free, used)),
            "tasks": [{"name": name, **task.model_dump()} for name, task in config.tasks.items()],
            "routing": config.routing.enabled,
            "keepWarm": config.routing.keep_warm,
            "classifier": getattr(control.classify, "status", "words"),
            "claudeCode": claude_code.state_path().exists(),
            "helpers": helpers(config),
            "logs": {"text": config.logs.text},
            "corrections": control.router.corrections.view(),
            "images": {
                "describeWith": config.images.describe_with,
                "ready": bool(config.images.describe_with)
                and control.ready(Target.parse(config.images.describe_with).provider),
            },
            "folder": str(home() / "workspace"),
            "config": str(home() / "config.yaml"),
        }

    def key_page(seen: Known, provider: Provider) -> str | None:
        there = [p.key_page for p in seen.places if p.base_url == provider.base_url]
        return there[0] if there else seen.key_page

    def helpers(config: Config) -> list[dict]:
        try:
            attached = claude_code.read_state() or {}
        except ConfigError:
            attached = {}
        runs = helper_runs(home() / "modelgear.db", limit=200)
        found = []
        for name, helper in HELPERS.items():
            settings = config.helpers.get(name) or HelperSettings()
            mine = [run for run in runs if run["helper"] == name]
            found.append(
                {
                    "name": name,
                    "label": helper.label,
                    "company": helper.company,
                    "program": helper.program,
                    "installed": helper.find() is not None,
                    "connected": bool(attached.get("server")),
                    "install": helper.install,
                    "rules": helper.rules,
                    "edits": settings.edits,
                    "commands": settings.commands,
                    "minutes": settings.minutes,
                    "effort": settings.effort if helper.has_effort else None,
                    "allowed": allowed(helper, settings.edits, settings.commands),
                    "sandboxed": helper.always_sandboxed,
                    "signIn": helper.sign_in,
                    "runs": len(mine),
                    "last": mine[0] if mine else None,
                }
            )
        return found

    @routes.get("/live")
    async def live(request: Request) -> dict:
        """Requests running now, and the last few. Async, so it reads them between events."""
        return request.app.state.live.view(control.config.logs.text)

    @routes.put("/logs", response_model=None)
    async def set_logs(data: LogChange) -> Response:
        return change(lambda: control.change(logs={"text": data.text}))

    @routes.put("/images", response_model=None)
    async def set_images(data: ImageChange) -> Response:
        def work() -> None:
            try:
                images = Images(
                    **{**control.config.images.model_dump(), "describe_with": data.describe_with}
                )
            except ValidationError as error:
                raise Refused(reason(error)) from None
            if images.describe_with:
                target = Target.parse(images.describe_with)
                if target.provider not in control.config.providers:
                    raise Refused(f"Connect {target.provider} first.")
                if sight.sees(control.config, target) is False:
                    raise Refused(f"{target.model} cannot see images, so it cannot describe them.")
            control.change(images=images.model_dump())

        return change(work)

    @routes.put("/helpers/{name}", response_model=None)
    async def set_helper(name: Named, data: HelperChange) -> Response:
        if name not in HELPERS:
            return error_response(404, "not_found_error", f"There is no helper called {name}.")
        current = (control.config.helpers.get(name) or HelperSettings()).model_dump()
        new = {**current, **data.model_dump(exclude_none=True)}
        everything = {k: v.model_dump() for k, v in control.config.helpers.items()}
        return change(lambda: control.change(helpers={**everything, name: new}))

    @routes.post("/providers", response_model=None)
    async def add_provider(data: NewProvider) -> Response:
        def work() -> None:
            if data.name in control.config.providers:
                raise Refused(f"{data.name} is already connected.")
            if data.base_url:
                auth = "bearer" if data.key else "none"
                try:
                    new = Provider(base_url=data.base_url.strip(), format=data.format, auth=auth)
                except ValidationError as error:
                    raise Refused(f"The address {reason(error)}.") from None
            elif data.name in CATALOG:
                try:
                    new = CATALOG[data.name].provider(data.blanks, data.place)
                except ValueError as error:
                    raise Refused(str(error)) from None
            else:
                raise Refused("Enter the provider's address.")
            key = clean_key(data.key) if data.key and new.auth != "none" else None
            providers = control.config.model_dump()["providers"]
            control.change(providers={**providers, data.name: new.model_dump()})
            try:
                if key:
                    save_key(data.name, key)
            finally:
                control.refresh_key(data.name)

        return change(work)

    @routes.delete("/providers/{name}", response_model=None)
    async def remove_provider(name: Named) -> Response:
        def work() -> None:
            known(name)
            groups = {}
            for title, group in control.config.groups.items():
                left = [str(t) for t in group.targets if t.provider != name]
                if not left:
                    raise Refused(
                        f"The {title} group uses only {name}. Add another model there first."
                    )
                groups[title] = {"models": left, "use": group.use}
            providers = control.config.model_dump()["providers"]
            del providers[name]
            images = control.config.images.model_dump()
            if (images["describe_with"] or "").startswith(f"{name}/"):
                images["describe_with"] = None
            for listed in ("can_see", "cannot_see"):
                images[listed] = [t for t in images[listed] if not t.startswith(f"{name}/")]
            control.change(providers=providers, groups=groups, images=images)
            delete_key(name)
            control.keys.pop(name, None)
            control.health.forget(name)
            lists.pop(name, None)

        return change(work)

    @routes.put("/providers/{name}/key", response_model=None)
    async def set_key(name: Named, data: Key) -> Response:
        def work() -> None:
            known(name)
            save_key(name, clean_key(data.key))
            control.refresh_key(name)
            lists.pop(name, None)

        return change(work)

    @routes.delete("/providers/{name}/key", response_model=None)
    async def remove_key(name: Named) -> Response:
        def work() -> None:
            known(name)
            delete_key(name)
            control.refresh_key(name)

        return change(work)

    @routes.get("/providers/{name}/models", response_model=None)
    async def models(name: Named, request: Request) -> Response:
        """The provider's own list. Also shows whether the key works."""
        try:
            provider = known(name)
            if not control.ready(name):
                raise Refused("Add an API key first.")
            at, found = lists.get(name, (0.0, {}))
            if time.monotonic() - at > LIST_LASTS or not found.get("models"):
                found = await fetch(request.app.state.client, name, provider)
                lists[name] = time.monotonic(), found
            return JSONResponse(found)
        except Refused as error:
            return error_response(400, "invalid_request_error", str(error))

    async def fetch(client: httpx.AsyncClient, name: str, provider: Provider) -> dict:
        """What can be chosen here, and whether the key was seen to work (None: cannot tell)."""
        # OpenRouter answers this header with its Claude models only, so send it just where needed.
        headers = (
            {"anthropic-version": "2023-06-01"} if provider.host == "api.anthropic.com" else {}
        )
        key = control.keys.get(name, "")
        seen = CATALOG.get(name)
        names = seen.names if seen else ""
        plain = dict(headers)
        headers |= provider.key_header(key)
        if provider.host == "api.deepseek.com":
            headers["authorization"] = f"Bearer {key}"  # it lists in the OpenAI format only
        urls = [models_url(name, provider)]
        if provider.host == "openrouter.ai":  # its list is public, so check the key as well
            urls.insert(0, f"{provider.base_url}/v1/key")
        try:
            for url in urls:
                reply = await client.get(url, headers=headers, timeout=15)
                if reply.status_code in (400, 401, 403):
                    raise Refused("The provider did not accept this key.")
                if reply.status_code >= 400:
                    if names:
                        return {"models": [], "keyWorks": None, "hint": names}
                    raise Refused(
                        f"No model list from this provider (error {reply.status_code}). "
                        "You can still type a model's name."
                    )
            if names:
                return {"models": [], "keyWorks": True, "hint": names}
            found = []
            rows = rows_of(reply.json())
            sight.learn(provider.host, rows)
            for row in rows:
                id = row["id"]
                if NOT_CHAT.search(id):
                    continue
                price = row.get("pricing") or {}
                free = price.get("prompt") == "0" and price.get("completion") == "0"
                images = sight.sees(control.config, Target(name, id))
                found.append({"id": id, "free": free, "images": images})
            found.sort(key=lambda row: row["id"])
            works = True
            # Many providers show their list to anyone, so a wrong key would look fine.
            if provider.auth != "none" and len(urls) == 1:
                stranger = await client.get(urls[0], headers=plain, timeout=15)
                if stranger.status_code < 400:
                    works = await key_works(client, provider, key, [row["id"] for row in found])
                    if works is False:
                        raise Refused("The provider did not accept this key.")
            return {"models": found, "keyWorks": works, "hint": ""}
        except httpx.HTTPError:
            if provider.auth == "none":
                raise Refused(
                    f"Nothing answers at {provider.base_url}. Is the program running?"
                ) from None
            raise Refused("The provider could not be reached. Check your connection.") from None
        except (ValueError, KeyError, TypeError, AttributeError):
            raise Refused("The provider sent a list that could not be read.") from None

    @routes.put("/groups/{name}", response_model=None)
    async def set_group(name: Named, data: NewGroup) -> Response:
        def work() -> None:
            try:
                group = Group(models=[m.strip() for m in data.models], use=data.use)
            except ValidationError as error:
                raise Refused(f"The {name} group: {reason(error)}.") from None
            groups = control.config.model_dump()["groups"]
            control.change(groups={**groups, name: group.model_dump()})

        return change(work)

    @routes.delete("/groups/{name}", response_model=None)
    async def remove_group(name: Named) -> Response:
        def work() -> None:
            if name in ("heavy", "light"):
                raise Refused(f"The {name} group is always needed.")
            for title, task in control.config.tasks.items():
                if task.group == name:
                    raise Refused(f"Your '{title}' tasks go to this group. Change them first.")
            groups = control.config.model_dump()["groups"]
            groups.pop(name, None)
            control.change(groups=groups)

        return change(work)

    @routes.put("/tasks/{name}", response_model=None)
    async def set_task(name: Named, data: NewTask) -> Response:
        def work() -> None:
            examples = list(dict.fromkeys(t.strip() for t in data.examples if t.strip()))
            try:
                task = TaskGroup(examples=examples, group=data.group)
            except ValidationError:
                raise Refused("Add at least one example, each under 300 characters.") from None
            tasks = control.config.model_dump()["tasks"]
            control.change(tasks={**tasks, name: task.model_dump()})

        return change(work)

    @routes.delete("/tasks/{name}", response_model=None)
    async def remove_task(name: Named) -> Response:
        def work() -> None:
            tasks = control.config.model_dump()["tasks"]
            tasks.pop(name, None)
            control.change(tasks=tasks)

        return change(work)

    @routes.put("/routing", response_model=None)
    async def set_routing(data: RoutingChange) -> Response:
        routing = {**control.config.routing.model_dump(), **data.model_dump(exclude_none=True)}
        return change(lambda: control.change(routing=routing))

    @routes.post("/try")
    async def dry_run(data: Text) -> dict:
        """Where a message would go. Nothing is sent to any model."""
        tier, why = control.router.preview(data.text)
        targets = control.health.order(control.config.groups[tier].targets)
        return {"tier": tier, "reason": why, "model": str(targets[0])}

    @routes.post("/test", response_model=None)
    async def test(data: Pick, request: Request) -> Response:
        """Ask one model for one word, the same way an agent's request would reach it."""
        host, port = request.scope["server"]
        base = f"http://[{host}]:{port}" if ":" in host else f"http://{host}:{port}"
        started = time.monotonic()
        try:
            reply = await request.app.state.client.post(
                f"{base}/v1/messages",
                headers={
                    "x-api-key": token,
                    "anthropic-version": "2023-06-01",
                    "x-modelgear-target": data.target,
                },
                json={
                    "model": control.config.chat.model,
                    "max_tokens": 300,
                    "messages": [{"role": "user", "content": "Reply with one word: ready"}],
                },
                timeout=90,
            )
            body = reply.json()
        except httpx.TimeoutException:
            return JSONResponse({"ok": False, "message": "No answer within 90 seconds."})
        except (httpx.HTTPError, ValueError):
            return JSONResponse({"ok": False, "message": "The reply could not be read."})
        if reply.status_code != 200:
            problem = body.get("error") if isinstance(body, dict) else None
            text = problem.get("message") if isinstance(problem, dict) else problem
            message = f"Error {reply.status_code}: {str(text or 'no explanation')[:300]}"
            return JSONResponse({"ok": False, "message": message})
        return JSONResponse({"ok": True, "seconds": round(time.monotonic() - started, 1)})

    @routes.post("/token")
    async def local_access() -> dict:
        """For connecting an agent by hand. A POST, so that no other page can ask for it."""
        return {"token": token}

    @routes.get("/requests")
    def requests() -> list[dict]:
        learned = control.router.corrections
        return [
            {**dict(row), "correctTo": learned.can_correct(row["id"])}
            for row in recent(home() / "modelgear.db", limit=100)
        ][::-1]

    notes = Memory()

    @routes.get("/memory")
    def memory() -> list[dict]:
        return [note.view() for note in notes.everything()]

    @routes.put("/memory/{id}", response_model=None)
    async def change_note(id: NoteId, data: Text) -> Response:
        try:
            return JSONResponse(notes.change(id, data.text).view())
        except MemoryRefused as error:
            return error_response(400, "invalid_request_error", str(error))

    @routes.delete("/memory/{id}", response_model=None)
    async def forget_note(id: NoteId) -> dict:
        notes.forget(id)
        return {"ok": True}

    @routes.put("/corrections/{id}", response_model=None)
    async def correct(id: int, data: Correction) -> Response:
        def work() -> None:
            if not control.router.corrections.correct(id, data.tier):
                raise Refused("This request can no longer be corrected.")

        return change(work)

    @routes.delete("/corrections/{id}", response_model=None)
    async def forget_correction(id: Annotated[str, Path(pattern=r"^[0-9a-f]{12}$")]) -> Response:
        return change(lambda: control.router.corrections.forget(id))

    @routes.get("/totals")
    def usage(hours: Annotated[int, Query(ge=1, le=720)] = 24) -> list[dict]:
        return totals(home() / "modelgear.db", time.time() - hours * 3600)

    return routes
