"""Connects Claude Code by editing the `env` block of its settings file, and undoes it."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from modelgear import helpers
from modelgear.config import ConfigError, home, write_private

# Older versions work, but do not send the headers routing needs to tell requests apart.
RECOMMENDED = (2, 1, 283)
COMMAND = """\
---
description: {description}
argument-hint: "[task]"
disable-model-invocation: true
---
[modelgear:{name}]
This paragraph is for modelgear, the local proxy that picks the model. It needs nothing from you.
If no task follows, reply only with: "{reply}"

$ARGUMENTS
"""
COMMANDS = {
    "heavy": COMMAND.format(
        name="heavy",
        description="Use your chosen model for everything, until /auto (modelgear)",
        reply="Heavy model on. Use /auto to go back.",
    ),
    "light": COMMAND.format(
        name="light",
        description="Use the cheaper light model for everything, until /auto (modelgear)",
        reply="Light model on. Use /auto to go back.",
    ),
    "auto": COMMAND.format(
        name="auto",
        description="Let modelgear pick the model for each task",
        reply="Automatic model choice on.",
    ),
}
# Typed by the user, so Claude Code may use the helper's tool without asking again.
HELPER_COMMAND = """\
---
description: Hand a task to {label}, on your own {label} plan (modelgear)
argument-hint: "[task]"
allowed-tools: mcp__modelgear__{name}
---
Give the task below to {label} with modelgear's `{name}` tool. {label} cannot see this \
conversation, so pass the task as written, adding only the file paths and facts from this \
conversation that it needs. Set can_edit only if the task asks for changes. Then tell me what \
{label} found or changed.
If no task follows, reply only with: "Write a task after /{name}, for example: \
/{name} explain how sign-in works"

Task: $ARGUMENTS
"""
SERVER = "modelgear"
SECRET = re.compile(r"TOKEN|KEY|SECRET|PASSWORD|CUSTOM_HEADERS", re.IGNORECASE)


def settings_path() -> Path:
    folder = os.environ.get("CLAUDE_CONFIG_DIR")
    path = (Path(folder) if folder else Path.home() / ".claude") / "settings.json"
    return path.resolve()  # follow a symlink, so replacing the file keeps the link


def state_path() -> Path:
    return home() / "attached" / "claude-code.json"


def wanted(base_url: str, token: str) -> dict[str, str]:
    return {
        "ANTHROPIC_BASE_URL": base_url,
        "ANTHROPIC_AUTH_TOKEN": token,
        "CLAUDE_CODE_GATEWAY_HINT_HEADERS": "1",
    }


def command_path(name: str) -> Path:
    return settings_path().parent / "commands" / f"{name}.md"


def found_helpers() -> list[helpers.Helper]:
    return helpers.found()


def wanted_commands() -> dict[str, str]:
    """The routing commands, and one for each helper installed on this computer."""
    found = {h.name: HELPER_COMMAND.format(label=h.label, name=h.name) for h in found_helpers()}
    return {**COMMANDS, **found}


def missing_commands() -> list[str]:
    """Commands we can add. One the user already has under the same name is never replaced."""
    return [name for name in wanted_commands() if not command_path(name).exists()]


def server_spec() -> dict:
    """How Claude Code starts modelgear's tool server: this same Python, these same settings."""
    return {
        "type": "stdio",
        "command": sys.executable,
        "args": ["-m", "modelgear", "mcp"],
        "env": {"MODELGEAR_HOME": str(home())},
    }


def has_claude() -> bool:
    return shutil.which("claude") is not None


def claude(*args: str) -> subprocess.CompletedProcess | None:
    """Run the user's own `claude` command. Claude Code keeps its tool servers in a file it
    rewrites often, so modelgear changes them only through `claude mcp`."""
    program = shutil.which("claude")
    if not program:
        return None
    try:
        return subprocess.run(  # noqa: S603 - the user's own claude, fixed arguments
            [program, *args], capture_output=True, text=True, timeout=60
        )
    except (OSError, subprocess.TimeoutExpired):
        return None


def wants_server(state: dict | None) -> bool:
    """Project notes need the tool server even when no helper is installed."""
    return not (state or {}).get("server")


def add_server() -> str | None:
    """Add the tool server for notes and helpers. Returns why it was not added, if it was not."""
    found = claude("mcp", "get", SERVER)
    if found is None:
        return (
            "Claude Code's `claude` command was not found, so project notes and helpers were "
            "not added."
        )
    if found.returncode == 0:
        return f"Claude Code already has a tool server called {SERVER}, so it was left alone."
    # As an argument: Claude Code refuses JSON on standard input when run inside a session.
    added = claude("mcp", "add-json", "--scope", "user", SERVER, json.dumps(server_spec()))
    if added is None or added.returncode != 0:
        said = (added.stderr or added.stdout).strip()[:300] if added else "no answer"
        return f"Adding the tool server for notes and helpers failed: {said}"
    return None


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
            data = json.loads(raw.decode("utf-8-sig")) if raw.strip() else {}
        except ValueError as error:
            raise ConfigError(f"{path} is not valid JSON, so it was left alone: {error}") from None
        if not isinstance(data, dict) or not isinstance(data.get("env", {}), dict):
            raise ConfigError(f"{path} does not look like Claude Code settings. It was left alone.")
        return cls(raw, data)

    def render(self) -> bytes:
        """Write JSON in the style the file already uses, to keep the user's diffs small."""
        text = (self.raw or b"").decode("utf-8-sig")
        found = re.search(r"\n([ \t]+)\S", text)
        out = json.dumps(self.data, indent=found.group(1) if found else 2, ensure_ascii=False)
        if not text or text.endswith("\n"):
            out += "\n"
        return (out.replace("\n", "\r\n") if "\r\n" in text else out).encode()


def read_state() -> dict | None:
    try:
        return json.loads(state_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None
    except ValueError:
        raise ConfigError(f"{state_path()} is damaged. Check it before continuing.") from None


def mask(name: str, value: str) -> str:
    return "(hidden)" if SECRET.search(name) else value


def changes(base_url: str, token: str) -> list[str]:
    """Describe what attach would do. Empty when there is nothing to change."""
    env = Settings.read(settings_path()).data.get("env", {})
    lines = []
    for name, new in wanted(base_url, token).items():
        if (old := env.get(name)) == new:
            continue
        replaced = f"   (replaces {mask(name, str(old))})" if old is not None else ""
        lines.append(f"{name} = {mask(name, new)}{replaced}")
    if missing := missing_commands():
        names = ", ".join(f"/{name}" for name in missing)
        lines.append(f"New commands {names} in {command_path('x').parent}")
    # Without the `claude` command it cannot be added, and attach says so.
    if wants_server(read_state()) and has_claude():
        names = " and ".join(h.label for h in found_helpers())
        helped = f" and hand tasks to {names}" if names else ""
        lines.append(
            f"New tool server '{SERVER}' in Claude Code, so it can keep project notes{helped} "
            "(runs: claude mcp add-json --scope user)"
        )
    return lines


def attach(base_url: str, token: str) -> list[str]:
    """Connect Claude Code. Returns notes about anything that could not be done."""
    path = settings_path()
    state = read_state()
    if state and state["settings"] != str(path):
        raise ConfigError(
            f"modelgear is already attached through {state['settings']}. Detach that first."
        )
    current = Settings.read(path)
    env = current.data.get("env", {})
    ours = wanted(base_url, token)

    # On a repeat attach, keep remembering the user's own values rather than ours.
    before = state["ours"] if state else {}
    previous = {
        name: state["previous"][name]
        if name in before and env.get(name) == before[name]
        else env.get(name)
        for name in ours
    }
    untouched = state and current.raw and digest(current.raw) == state["written"]
    original = state["original"] if untouched else encode(current.raw)
    exact = not state or bool(untouched and state["exact"])

    had_env = state["had_env"] if state else "env" in current.data
    current.data["env"] = {**env, **ours}
    written = current.render()
    record = {
        "settings": str(path),
        "original": original if exact else None,
        "exact": exact,
        "written": digest(written),
        "ours": ours,
        "previous": previous,
        "had_env": had_env,
        "commands": {
            **(state or {}).get("commands", {}),
            **{name: digest(wanted_commands()[name].encode()) for name in missing_commands()},
        },
        "server": bool((state or {}).get("server")),
    }
    # Saved first: if the next write fails, detach still knows what to expect.
    write_private(state_path(), json.dumps(record, indent=2).encode())
    write_private(path, written)
    commands = wanted_commands()
    for name in missing_commands():
        write_private(command_path(name), commands[name].encode())
    notes = []
    if wants_server(state):
        if problem := add_server():
            notes.append(problem)
        else:
            record["server"] = True
            write_private(state_path(), json.dumps(record, indent=2).encode())
    return notes


def detach() -> tuple[Path, list[str]]:
    """Undo attach. Returns the settings path and any values left because the user changed them."""
    state = read_state()
    if not state:
        raise ConfigError("modelgear is not attached to Claude Code.")
    path = Path(state["settings"])
    current = Settings.read(path)
    kept: list[str] = []

    if current.raw is not None:
        if state["exact"] and digest(current.raw) == state["written"]:
            if state["original"] is None:
                path.unlink()
            else:
                write_private(path, base64.b64decode(state["original"]))
        else:
            env = current.data.get("env", {})
            for name, ours in state["ours"].items():
                if env.get(name) != ours:
                    if name in env:
                        kept.append(name)
                elif state["previous"][name] is None:
                    del env[name]
                else:
                    env[name] = state["previous"][name]
            if not env and not state["had_env"]:
                current.data.pop("env", None)
            write_private(path, current.render())
    folder = path.parent / "commands"
    for name, ours in state.get("commands", {}).items():
        file = folder / f"{name}.md"
        if file.exists():
            if digest(file.read_bytes()) == ours:
                file.unlink()
            else:
                kept.append(f"/{name}")
    if state.get("commands") and folder.exists() and not any(folder.iterdir()):
        folder.rmdir()
    if state.get("server"):
        removed = claude("mcp", "remove", "--scope", "user", SERVER)
        if removed is None or removed.returncode != 0:
            kept.append(
                f"the {SERVER} tool server (remove it with: claude mcp remove --scope user "
                f"{SERVER})"
            )
    state_path().unlink()
    return path, kept


def encode(raw: bytes | None) -> str | None:
    return None if raw is None else base64.b64encode(raw).decode()


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def warnings() -> list[str]:
    """Things that would stop Claude Code from reaching modelgear, or limit it."""
    found = []
    for name, text in wanted_commands().items():
        file = command_path(name)
        if file.exists() and file.read_bytes() != text.encode():
            found.append(f"You already have a /{name} command, so modelgear's will not be added.")
    data = Settings.read(settings_path()).data
    for name, value in {**os.environ, **data.get("env", {})}.items():
        if name.startswith("CLAUDE_CODE_USE_") and str(value).lower() in ("1", "true"):
            found.append(f"{name} is set, so Claude Code may bypass modelgear.")
    version = claude_version()
    if version and version < RECOMMENDED:
        now, need = (".".join(map(str, v)) for v in (version, RECOMMENDED))
        found.append(
            f"Claude Code {now} is installed. Routing will need {need} or later. "
            "Run `claude update`."
        )
    return found


def claude_version() -> tuple[int, ...] | None:
    program = shutil.which("claude")
    if not program:
        return None
    try:
        result = subprocess.run(  # noqa: S603 - the user's own claude, found on PATH
            [program, "--version"], capture_output=True, text=True, timeout=15
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", result.stdout)
    return tuple(map(int, match.groups())) if match else None
