"""Connects Hermes Agent by adding modelgear as a provider in its settings, and undoes it.

Hermes speaks the Anthropic Messages format to a named provider whose `transport` is
`anthropic_messages`, and sends its key there as `x-api-key`, which modelgear accepts.
It says nothing about which request is a new task, so the router tells its conversations
apart by how they begin, as it does for any agent that does not describe itself.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml

from modelgear.config import ConfigError, home, write_private

NAME = "modelgear"
SLUG = f"custom:{NAME}"
KEY_ENV = "MODELGEAR_API_KEY"
TRANSPORT = "anthropic_messages"


def hermes_home() -> Path:
    """Where Hermes keeps its settings: HERMES_HOME, else its default for this system."""
    folder = os.environ.get("HERMES_HOME", "").strip()
    if folder:
        return Path(os.path.expanduser(os.path.expandvars(folder)))
    if sys.platform == "win32":
        local = os.environ.get("LOCALAPPDATA", "").strip()
        return (Path(local) if local else Path.home() / "AppData" / "Local") / "hermes"
    return Path.home() / ".hermes"


def config_path() -> Path:
    return hermes_home() / "config.yaml"


def env_path() -> Path:
    return hermes_home() / ".env"


def state_path() -> Path:
    return home() / "attached" / "hermes.json"


def installed() -> bool:
    return hermes_home().is_dir()


def provider_entry(base_url: str, model: str) -> dict:
    return {
        "name": NAME,
        "base_url": base_url,
        "transport": TRANSPORT,
        "key_env": KEY_ENV,
        "model": model,
        "discover_models": False,
    }


def model_block(model: str) -> dict:
    return {"default": model, "provider": SLUG, "api_mode": TRANSPORT}


def server_spec() -> dict:
    """How Hermes starts modelgear's tool server: this same Python, these same settings."""
    return {
        "command": sys.executable,
        "args": ["-m", "modelgear", "mcp"],
        "env": {"MODELGEAR_HOME": str(home())},
    }


class Dumper(yaml.SafeDumper):
    """Indents lists under their key, as Hermes writes them, to keep the user's diffs small."""

    def increase_indent(self, flow: bool = False, indentless: bool = False) -> None:
        super().increase_indent(flow, False)


@dataclass
class Settings:
    raw: bytes | None
    data: dict

    @classmethod
    def read(cls, path: Path) -> Settings:
        try:
            raw = path.read_bytes()
        except FileNotFoundError:
            return cls(None, {})
        try:
            data = yaml.safe_load(raw.decode("utf-8-sig")) if raw.strip() else {}
        except (yaml.YAMLError, UnicodeDecodeError) as error:
            raise ConfigError(f"{path} is not valid YAML, so it was left alone: {error}") from None
        if data is None:
            data = {}
        if not isinstance(data, dict):
            raise ConfigError(f"{path} does not look like Hermes settings. It was left alone.")
        for key in ("providers", "model", "mcp_servers"):
            if not isinstance(data.get(key, {}), dict):
                raise ConfigError(f"`{key}` in {path} is not a mapping, so it was left alone.")
        return cls(raw, data)

    def render(self) -> bytes:
        text = yaml.dump(
            self.data, Dumper=Dumper, sort_keys=False, allow_unicode=True, default_flow_style=False
        )
        crlf = self.raw is not None and b"\r\n" in self.raw
        return (text.replace("\n", "\r\n") if crlf else text).encode()


LINE = re.compile(rf"^\s*(?:export\s+)?{KEY_ENV}\s*=(.*)$")


def read_env(path: Path) -> tuple[bytes | None, str | None]:
    """The .env file and the value it gives our key, if any."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return None, None
    value = None
    for line in raw.decode("utf-8-sig", errors="replace").splitlines():
        if found := LINE.match(line):
            value = found.group(1).strip().strip("'\"")
    return raw, value


def set_env(raw: bytes | None, value: str | None) -> bytes | None:
    """The .env file with our key set to value, or removed when value is None."""
    text = (raw or b"").decode("utf-8-sig", errors="replace")
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = [line for line in text.splitlines() if not LINE.match(line)]
    if value is not None:
        lines.append(f"{KEY_ENV}={value}")
    if not lines:
        return None if raw is None else b""
    return (newline.join(lines) + newline).encode()


def read_state() -> dict | None:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        raise ConfigError(f"{state_path()} is damaged. Check it before continuing.") from None


def changes(base_url: str, token: str, model: str) -> list[str]:
    """Describe what attach would do. Empty when there is nothing to change."""
    data = Settings.read(config_path()).data
    lines = []
    old = (data.get("providers") or {}).get(NAME)
    if old != provider_entry(base_url, model):
        verb = "Replace" if old else "Add"
        lines.append(f"{verb} the provider '{NAME}': {base_url}, Anthropic Messages format")
    current = data.get("model") or {}
    if current.get("provider") != SLUG:
        was = current.get("default") or current.get("model")
        before = f"   (replaces {was} on {current.get('provider', 'its provider')})" if was else ""
        lines.append(f"Main model: {model} through modelgear{before}")
    if NAME not in (data.get("mcp_servers") or {}):
        lines.append(
            f"New tool server '{NAME}', so Hermes can keep project notes with other agents"
        )
    if read_env(env_path())[1] != token:
        lines.append(f"{KEY_ENV} = (hidden) in {env_path()}")
    return lines


def attach(base_url: str, token: str, model: str) -> list[str]:
    """Connect Hermes. Returns notes for the user."""
    folder = hermes_home()
    state = read_state()
    if state and state["home"] != str(folder):
        raise ConfigError(
            f"modelgear is already attached to Hermes in {state['home']}. Detach that first."
        )

    current = Settings.read(config_path())
    data = current.data
    providers = data.get("providers") or {}
    servers = data.get("mcp_servers") or {}
    ours = provider_entry(base_url, model)

    # On a repeat attach, keep remembering what the user had before the first one.
    if state:
        previous = state["previous"]
    else:
        previous = {
            "provider": providers.get(NAME),
            "model": data.get("model"),
            "had_providers": "providers" in data,
            "had_servers": "mcp_servers" in data,
            "key": read_env(env_path())[1],
        }
    untouched = state and current.raw and digest(current.raw) == state["config"]["written"]
    original = state["config"]["original"] if untouched else encode(current.raw)
    exact = not state or bool(untouched and state["config"]["exact"])

    data["providers"] = {**providers, NAME: ours}
    data["model"] = model_block(model)
    added_server = bool(state and state.get("server"))
    if NAME not in servers:
        data["mcp_servers"] = {**servers, NAME: server_spec()}
        added_server = True
    written = current.render()

    env_raw, _ = read_env(env_path())
    env_untouched = state and env_raw is not None and digest(env_raw) == state["env"]["written"]
    env_original = state["env"]["original"] if env_untouched else encode(env_raw)
    env_exact = not state or bool(env_untouched and state["env"]["exact"])
    env_written = set_env(env_raw, token) or b""

    record = {
        "home": str(folder),
        "config": {
            "original": original if exact else None,
            "exact": exact,
            "existed": (state["config"]["existed"] if state else current.raw is not None),
            "written": digest(written),
        },
        "env": {
            "original": env_original if env_exact else None,
            "exact": env_exact,
            "existed": (state["env"]["existed"] if state else env_raw is not None),
            "written": digest(env_written),
        },
        "ours": {"provider": ours, "model": model_block(model), "server": server_spec()},
        "previous": previous,
        "server": added_server,
    }
    # Saved first: if a write below fails, detach still knows what to expect.
    write_private(state_path(), json.dumps(record, indent=2).encode())
    write_private(config_path(), written)
    write_private(env_path(), env_written)
    notes = []
    if not added_server:
        notes.append(f"Hermes already has a tool server called {NAME}, so it was left alone.")
    return notes


def detach() -> tuple[Path, list[str]]:
    """Undo attach. Returns the settings path and anything left because the user changed it."""
    state = read_state()
    if not state:
        raise ConfigError("modelgear is not attached to Hermes.")
    folder = Path(state["home"])
    kept: list[str] = []
    previous, ours = state["previous"], state["ours"]

    path = folder / "config.yaml"
    current = Settings.read(path)
    if current.raw is not None:
        if state["config"]["exact"] and digest(current.raw) == state["config"]["written"]:
            restore(path, state["config"])
        else:
            data = current.data
            providers = data.get("providers") or {}
            if NAME in providers:
                if same_endpoint(providers[NAME], ours["provider"]):
                    put(data, "providers", NAME, previous["provider"], previous["had_providers"])
                else:
                    kept.append(f"the provider '{NAME}'")
            model = data.get("model") or {}
            if model.get("provider") == SLUG:
                if previous["model"] is None:
                    data.pop("model", None)
                else:
                    data["model"] = previous["model"]
            elif previous["model"] is not None:
                kept.append("the main model you chose after attaching")
            servers = data.get("mcp_servers") or {}
            if state["server"] and NAME in servers:
                if servers[NAME] == ours["server"]:
                    put(data, "mcp_servers", NAME, None, previous["had_servers"])
                else:
                    kept.append(f"the tool server '{NAME}'")
            write_private(path, current.render())

    env = folder / ".env"
    raw, value = read_env(env)
    if raw is not None:
        if state["env"]["exact"] and digest(raw) == state["env"]["written"]:
            restore(env, state["env"])
        elif value is not None:
            restored = set_env(raw, previous["key"])
            if restored is None or (not restored and not state["env"]["existed"]):
                env.unlink()
            else:
                write_private(env, restored)
    state_path().unlink()
    return path, kept


def same_endpoint(found: object, ours: dict) -> bool:
    """Ours, even if Hermes has since added fields such as the last model chosen."""
    return isinstance(found, dict) and all(
        found.get(key) == ours[key] for key in ("base_url", "transport", "key_env")
    )


def put(data: dict, section: str, name: str, value: object, had_section: bool) -> None:
    entries = dict(data.get(section) or {})
    if value is None:
        entries.pop(name, None)
    else:
        entries[name] = value
    if entries or had_section:
        data[section] = entries
    else:
        data.pop(section, None)


def restore(path: Path, record: dict) -> None:
    if record["original"] is not None:
        write_private(path, base64.b64decode(record["original"]))
    elif not record["existed"]:
        path.unlink()


def encode(raw: bytes | None) -> str | None:
    return None if raw is None else base64.b64encode(raw).decode()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def warnings() -> list[str]:
    """Things the user should know before attaching."""
    found = []
    if not installed():
        found.append(
            f"Hermes was not found in {hermes_home()}. Set HERMES_HOME if it is elsewhere."
        )
    if (hermes_home() / "gateway.pid").exists():
        found.append("Hermes may be running. Close it first, or it may write over these changes.")
    return found
