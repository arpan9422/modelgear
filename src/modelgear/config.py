"""Configuration and the files modelgear keeps in its home folder."""

from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from modelgear.models import MODELS, lookup

LOOPBACK = {"127.0.0.1", "localhost", "::1"}

DEFAULT_CONFIG = """\
# modelgear configuration. API keys do not belong here: use `modelgear keys set <provider>`.
server:
  host: 127.0.0.1
  port: 8787

# Any service that speaks the Anthropic Messages format works here.
providers:
  anthropic:
    base_url: https://api.anthropic.com
    key_env: ANTHROPIC_API_KEY   # used if this variable is set, otherwise the saved key

default_provider: anthropic

# Heavy tasks use whatever model you picked in your agent. Light tasks use this one.
tiers:
  light: claude-haiku-5-5

routing:
  enabled: true
  switch_margin: 0.2    # move to the light model only if the task gets at least 20% cheaper
  subagents: light      # or heavy. Planning subagents always stay on your model.
  classifier: trained   # judges tasks by meaning, on this computer. Or words, for simple rules.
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


class Provider(Strict):
    base_url: str
    auth: Literal["x-api-key", "bearer"] = "x-api-key"
    key_env: str | None = None
    # What this provider calls each Claude model, when it uses other names.
    models: dict[str, str] = {}

    @field_validator("base_url")
    @classmethod
    def safe_url(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("must be a full http(s) URL")
        if parts.scheme == "http" and parts.hostname not in LOOPBACK:
            raise ValueError("must use https, or your API key would travel unencrypted")
        if parts.username or parts.query or parts.fragment:
            raise ValueError("must not contain a login, query or fragment")
        value = value.rstrip("/")
        if value.endswith("/v1"):
            raise ValueError("must stop before /v1, which modelgear adds itself")
        return value


class Tiers(Strict):
    light: str = "claude-haiku-5-5"

    @field_validator("light")
    @classmethod
    def supported(cls, value: str) -> str:
        model = lookup(value)
        if not model or not model.can_be_light:
            names = ", ".join(name for name, m in MODELS.items() if m.can_be_light)
            raise ValueError(f"must be one of: {names}")
        return value


class Routing(Strict):
    enabled: bool = True
    switch_margin: float = Field(0.2, ge=0, lt=1)
    subagents: Literal["light", "heavy"] = "light"
    classifier: Literal["trained", "words"] = "trained"


class Chat(Strict):
    # The model the built-in chat asks for. Light tasks still go to the light model.
    model: str = "claude-opus-5-5"


class Config(Strict):
    server: Server = Server()
    providers: dict[str, Provider] = {
        "anthropic": Provider(base_url="https://api.anthropic.com", key_env="ANTHROPIC_API_KEY")
    }
    default_provider: str = "anthropic"
    tiers: Tiers = Tiers()
    routing: Routing = Routing()
    chat: Chat = Chat()

    @model_validator(mode="after")
    def default_exists(self) -> Config:
        if self.default_provider not in self.providers:
            raise ValueError(f"default_provider '{self.default_provider}' is not under providers")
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
