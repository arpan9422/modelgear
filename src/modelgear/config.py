"""Configuration and the files modelgear keeps in its home folder."""

from __future__ import annotations

import os
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from modelgear.models import MODELS, lookup

LOOPBACK = {"127.0.0.1", "localhost", "::1"}

DEFAULT_CONFIG = """\
# modelgear configuration. The control page can change all of this: run `modelgear ui`.
# API keys do not belong here: add them on the page, or use `modelgear keys set <provider>`.
server:
  host: 127.0.0.1
  port: 8787

providers:
  anthropic:
    base_url: https://api.anthropic.com
    key_env: ANTHROPIC_API_KEY   # used if this variable is set, otherwise the saved key

# Each group is a list of provider/model. If one fails, the next one answers.
# "anthropic/*" means whichever model your agent asked for.
groups:
  heavy: {models: [anthropic/*]}
  light: {models: [anthropic/claude-haiku-5-5]}

routing:
  enabled: true
  switch_margin: 0.2    # move to the light group only if the task gets at least 20% cheaper
  subagents: light      # or heavy. Planning subagents always stay heavy.
  classifier: trained   # judges tasks by meaning, on this computer. Or words, for simple rules.
  keep_warm: 30         # minutes to keep Claude's prompt cache alive while you pause. 0: never.
"""


class ConfigError(Exception):
    """A problem the user can fix. The message is shown without a traceback."""


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Server(Strict):
    host: str = "127.0.0.1"
    port: int = Field(8787, ge=1, le=65535)

    @field_validator("host")
    @classmethod
    def loopback_only(cls, value: str) -> str:
        if value not in LOOPBACK:
            raise ValueError("must be 127.0.0.1, localhost or ::1; modelgear is local only")
        return value


NAME = r"^[a-z0-9][a-z0-9-]{0,31}$"
AS_ASKED = "*"


class Provider(Strict):
    base_url: str
    # anthropic: requests pass through unchanged. openai: they are translated.
    format: Literal["anthropic", "openai"] = "anthropic"
    # api-key: the header Azure uses.
    auth: Literal["x-api-key", "bearer", "api-key", "none"] = "x-api-key"
    key_env: str | None = None
    # What this provider calls each Claude model, when an agent's own choice is sent to it.
    models: dict[str, str] = {}

    @model_validator(mode="before")
    @classmethod
    def usual_auth(cls, data: object) -> object:
        if isinstance(data, dict) and data.get("format") == "openai":
            return {"auth": "bearer", **data}
        return data

    @model_validator(mode="after")
    def no_version(self) -> Provider:
        if self.format == "anthropic" and self.base_url.endswith("/v1"):
            raise ValueError("base_url must stop before /v1, which modelgear adds itself")
        return self

    @field_validator("base_url")
    @classmethod
    def safe_url(cls, value: str) -> str:
        try:
            parts = urlsplit(value)
            _ = parts.port
        except ValueError:
            raise ValueError("must be a full http(s) URL") from None
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be a full http(s) URL")
        if parts.scheme == "http" and parts.hostname not in LOOPBACK:
            raise ValueError("must use https, or your API key would travel unencrypted")
        if parts.username or parts.query or parts.fragment:
            raise ValueError("must not contain a login, query or fragment")
        return value.rstrip("/")

    @property
    def host(self) -> str:
        return urlsplit(self.base_url).hostname or ""

    def key_header(self, key: str) -> dict[str, str]:
        """How this provider wants to be shown the key."""
        if self.auth == "none":
            return {}
        if self.auth == "bearer":
            return {"authorization": f"Bearer {key}"}
        return {self.auth: key}


@dataclass(frozen=True)
class Target:
    """One model at one provider. The model can be *, for whatever the agent asked for."""

    provider: str
    model: str

    @classmethod
    def parse(cls, text: str) -> Target:
        provider, _, model = text.partition("/")
        if not provider or not model or any(c.isspace() for c in text):
            raise ValueError(f"'{text}' must look like provider/model")
        return cls(provider, model)

    def __str__(self) -> str:
        return f"{self.provider}/{self.model}"


class Group(Strict):
    """Models that can stand in for each other."""

    models: list[str] = Field(min_length=1, max_length=20)
    # order: the first one, with the rest as backups. turns: each new conversation gets the next.
    use: Literal["order", "turns"] = "order"

    @field_validator("models")
    @classmethod
    def readable(cls, value: list[str]) -> list[str]:
        for text in value:
            Target.parse(text)
        if len(set(value)) != len(value):
            raise ValueError("lists the same model twice")
        return value

    @property
    def targets(self) -> list[Target]:
        return [Target.parse(text) for text in self.models]


class TaskGroup(Strict):
    """Messages that mean something similar to the examples go to this group of models."""

    examples: list[Annotated[str, Field(min_length=2, max_length=300)]] = Field(
        min_length=1, max_length=40
    )
    group: str


class Routing(Strict):
    enabled: bool = True
    switch_margin: float = Field(0.2, ge=0, lt=1)
    subagents: Literal["light", "heavy"] = "light"
    classifier: Literal["trained", "words"] = "trained"
    # Minutes to keep Claude's prompt cache alive after an agent's last request. 0: never.
    keep_warm: int = Field(30, ge=0, le=120)


class Chat(Strict):
    # The model the Playground asks for, when the heavy group follows the agent's choice.
    model: str = "claude-opus-5-5"


class HelperSettings(Strict):
    """A helper is another company's own agent that Claude Code can hand a whole task to."""

    edits: bool = False  # may it change files in the project
    commands: bool = False  # and run commands, in its own sandbox; needs edits
    minutes: int = Field(20, ge=1, le=240)  # stopped after this long
    # How long Codex thinks. "own": as set in Codex itself. Other helpers have no such option.
    effort: Literal["own", "low", "medium", "high"] = "own"


class Images(Strict):
    """Screenshots and other pictures, for models that cannot see them."""

    # A small model that can see, which writes a description in place of each image for models
    # that cannot. Without it, requests with images go to a model that can see them.
    describe_with: str | None = None
    # For models modelgear cannot tell about by itself.
    can_see: list[str] = []
    cannot_see: list[str] = []

    @field_validator("describe_with")
    @classmethod
    def a_model(cls, value: str | None) -> str | None:
        if value is not None:
            target = Target.parse(value)
            if target.model == AS_ASKED:
                raise ValueError("needs a model name, not *")
        return value

    @field_validator("can_see", "cannot_see")
    @classmethod
    def models(cls, value: list[str]) -> list[str]:
        for text in value:
            Target.parse(text)
        return value


class Logs(Strict):
    # Show what was asked and answered on the Overview page and in the terminal. Kept in memory
    # only, never written to disk.
    text: bool = False


Name = Annotated[str, Field(pattern=NAME)]


class Config(Strict):
    server: Server = Server()
    providers: dict[Name, Provider] = {
        "anthropic": Provider(base_url="https://api.anthropic.com", key_env="ANTHROPIC_API_KEY")
    }
    groups: dict[Name, Group] = {
        "heavy": Group(models=["anthropic/*"]),
        "light": Group(models=["anthropic/claude-haiku-5-5"]),
    }
    tasks: dict[Name, TaskGroup] = {}
    routing: Routing = Routing()
    chat: Chat = Chat()
    helpers: dict[Name, HelperSettings] = {}
    images: Images = Images()
    logs: Logs = Logs()

    @model_validator(mode="before")
    @classmethod
    def from_one_provider(cls, data: object) -> object:
        """Read the first config format, which had one provider at a time and no groups."""
        if not isinstance(data, dict) or "groups" in data:
            return data
        data = dict(data)
        providers = data.get("providers") or {"anthropic": {}}
        first = data.pop("default_provider", None) or next(iter(providers))
        if first not in providers:
            raise ValueError(f"default_provider '{first}' is not under providers")
        light = (data.pop("tiers", None) or {}).get("light", "claude-haiku-5-5")
        provider = providers[first]
        names = (provider.get("models") if isinstance(provider, dict) else provider.models) or {}
        chat = (data.get("chat") or {}).get("model", "claude-opus-5-5")
        heavy = names.get(chat, AS_ASKED)
        data["groups"] = {
            "heavy": {"models": [f"{first}/{heavy}"]},
            "light": {"models": [f"{first}/{names.get(light, light)}"]},
        }
        return data

    @model_validator(mode="after")
    def joined_up(self) -> Config:
        for needed in ("heavy", "light"):
            if needed not in self.groups:
                raise ValueError(f"groups needs one called '{needed}'")
        for name, group in self.groups.items():
            for target in group.targets:
                if target.provider not in self.providers:
                    raise ValueError(f"group '{name}' uses unknown provider '{target.provider}'")
                provider = self.providers[target.provider]
                if target.model == AS_ASKED and provider.format == "openai":
                    raise ValueError(f"{target} needs a model name: agents ask for Claude models")
                if name == "light" and target.model == AS_ASKED:
                    raise ValueError("the light group needs real model names, not *")
                known = lookup(target.model)
                if name == "light" and known and not known.can_be_light:
                    names = ", ".join(n for n, m in MODELS.items() if m.can_be_light)
                    raise ValueError(f"{target.model} cannot be light. Claude models: {names}")
        if self.images.describe_with:
            provider = Target.parse(self.images.describe_with).provider
            if provider not in self.providers:
                raise ValueError(f"images.describe_with uses unknown provider '{provider}'")
        for name, task in self.tasks.items():
            if task.group not in self.groups:
                raise ValueError(f"task '{name}' uses unknown group '{task.group}'")
        return self


def home() -> Path:
    return Path(os.environ.get("MODELGEAR_HOME") or Path.home() / ".modelgear")


def write_private(path: Path, data: bytes) -> None:
    """Replace a file in one step, readable only by this user where the system supports it."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    try:
        fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(data)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load_config() -> Config:
    path = home() / "config.yaml"
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return Config()
    except (yaml.YAMLError, UnicodeDecodeError) as error:
        raise ConfigError(f"{path} is not valid YAML: {error}") from None
    try:
        return Config.model_validate(data or {})
    except ValidationError as error:
        lines = []
        for e in error.errors():
            where = ".".join(map(str, e["loc"])) or "config"
            lines.append(f"  {where}: {e['msg'].removeprefix('Value error, ')}")
        raise ConfigError(f"{path} has problems:\n" + "\n".join(lines)) from None


def save_config(config: Config) -> None:
    """Write the control page's changes. The file as the person last wrote it is kept as .bak."""
    path = home() / "config.yaml"
    top = "# Written by the modelgear control page. You can still edit it by hand.\n"
    old = path.read_bytes() if path.exists() else b""
    if old and not old.startswith(top.encode()):
        write_private(path.with_name("config.yaml.bak"), old)
    data = config.model_dump(exclude_defaults=True)
    data["providers"] = {
        name: p.model_dump(exclude_defaults=True) | {"auth": p.auth}
        for name, p in config.providers.items()
    }
    data["groups"] = {n: g.model_dump(exclude_defaults=True) for n, g in config.groups.items()}
    text = yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    write_private(path, (top + text).encode())


def init_config() -> Path:
    path = home() / "config.yaml"
    if not path.exists():
        write_private(path, DEFAULT_CONFIG.encode())
    return path


def local_token() -> str:
    """The secret agents use to talk to modelgear. Created once, never a provider key."""
    path = home() / "token"
    try:
        token = path.read_text(encoding="ascii").strip()
    except FileNotFoundError:
        token = ""
    if not token:
        token = f"mg-{secrets.token_urlsafe(32)}"
        write_private(path, token.encode())
    return token
