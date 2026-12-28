"""The `modelgear` command."""

from __future__ import annotations

import functools
import logging
import socket
import threading
import time
import webbrowser
from enum import StrEnum
from typing import Annotated

import httpx
import typer
import uvicorn

from modelgear import __version__
from modelgear.app import create_app
from modelgear.build import fingerprint
from modelgear.classifier import Classifier, by_words
from modelgear.config import Config, ConfigError, home, init_config, load_config, local_token
from modelgear.door import SHORTEST, Door, Refused
from modelgear.integrations import claude_code, hermes
from modelgear.keys import delete_key, find_key, load_keys, save_key
from modelgear.security import login_codes
from modelgear.store import recent

app = typer.Typer(
    help="Route coding agents to the right model, using your own API keys.",
    no_args_is_help=True,
    pretty_exceptions_enable=False,
)
keys_app = typer.Typer(help="Manage provider API keys.", no_args_is_help=True)
app.add_typer(keys_app, name="keys")


class Agent(StrEnum):
    claude_code = "claude-code"
    hermes = "hermes"


def friendly(command):
    """Show problems the user can fix as one message instead of a traceback."""

    @functools.wraps(command)
    def wrapper(*args, **kwargs):
        try:
            return command(*args, **kwargs)
        except ConfigError as error:
            typer.echo(f"Error: {error}", err=True)
            raise typer.Exit(1) from None

    return wrapper


def address(config: Config) -> str:
    host = f"[{config.server.host}]" if ":" in config.server.host else config.server.host
    return f"http://{host}:{config.server.port}"


def listening(config: Config) -> bool:
    """Whether any program is there. Windows needs 2 seconds to refuse, so don't wait for that."""
    try:
        socket.create_connection((config.server.host, config.server.port), timeout=0.3).close()
    except OSError:
        return False
    return True


def running(config: Config) -> dict | None:
    """What modelgear says about itself at the configured address, if it is there."""
    if not listening(config):
        return None
    try:
        data = httpx.get(f"{address(config)}/healthz", timeout=2, trust_env=False).json()
        return data if data.get("name") == "modelgear" else None
    except (httpx.HTTPError, ValueError, AttributeError):
        return None


def require_provider(config: Config, name: str) -> None:
    if name not in config.providers:
        known = ", ".join(config.providers)
        raise ConfigError(f"Unknown provider '{name}'. Configured providers: {known}")


def sign_in_link(config: Config) -> str:
    return f"{address(config)}/login?code={login_codes(local_token())[0]}"


def show(page: str) -> None:
    config = load_config()
    if found := running(config):
        if found.get("build") != fingerprint():
            raise ConfigError(
                "modelgear was updated, but the old version is still running. Press Ctrl+C in the "
                "terminal where it runs, then run this command again."
            )
        webbrowser.open(f"{sign_in_link(config)}&page={page}")
        typer.echo("Opened modelgear in your browser.")
    else:
        serve(open_page=page)


@app.command()
@friendly
def ui() -> None:
    """Open the control page, starting the router first if it is not running."""
    show("overview")


@app.command()
@friendly
def chat() -> None:
    """Open the Playground, to try the router by chatting."""
    show("playground")


@app.command()
@friendly
def password() -> None:
    """Set the control page's password, also when you forgot it. Signs every browser out."""
    text = f"New password, at least {SHORTEST} characters"
    new = typer.prompt(text, hide_input=True, confirmation_prompt="Type it again")
    try:
        Door(local_token()).set_password(new, force=True)
    except Refused as error:
        raise ConfigError(str(error)) from None
    typer.echo("Saved. Sign in with it on the control page.")


@app.command()
@friendly
def start() -> None:
    """Run the router until you press Ctrl+C."""
    serve()


def open_when_ready(config: Config, page: str) -> None:
    for _ in range(100):
        if listening(config):
            webbrowser.open(f"{sign_in_link(config)}&page={page}")
            return
        time.sleep(0.1)


def serve(open_page: str | None = None) -> None:
    init_config()
    config = load_config()
    keys = load_keys(config)
    if running(config):
        raise ConfigError(f"modelgear is already running at {address(config)}")
    if listening(config):
        raise ConfigError(
            f"Port {config.server.port} is in use by another program. "
            "Change server.port in the config file, then attach again."
        )

    logging.basicConfig(format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("modelgear").setLevel(logging.INFO)
    typer.echo(f"modelgear {__version__} at {address(config)}")
    for name in ("heavy", "light"):
        typer.echo(f"{name.capitalize():<6} {', '.join(config.groups[name].models)}")
    if not config.routing.enabled:
        typer.echo("Routing is off, so everything goes to heavy.")
    missing = [n for n, p in config.providers.items() if p.auth != "none" and n not in keys]
    if missing:
        typer.echo(f"No API key yet for {', '.join(missing)}. Add it on the Providers page.")
    if not open_page:
        typer.echo("For the control page, run in another terminal: modelgear ui")
    typer.echo("Press Ctrl+C to stop.")
    classify = by_words
    if config.routing.enabled and config.routing.classifier == "trained":
        classify = Classifier()
        threading.Thread(target=classify.load, daemon=True).start()
    server = create_app(config, token=local_token(), keys=keys, classify=classify)
    if open_page:
        threading.Thread(target=open_when_ready, args=[config, open_page], daemon=True).start()
    uvicorn.run(
        server,
        host=config.server.host,
        port=config.server.port,
        log_level="warning",
        access_log=False,
        server_header=False,
        date_header=False,
        timeout_graceful_shutdown=5,
    )


@app.command()
@friendly
def status() -> None:
    """Show what is running, connected and configured."""
    config = load_config()
    found = running(config)
    typer.echo(f"Proxy        {f'running at {address(config)}' if found else 'not running'}")
    state = claude_code.read_state()
    typer.echo(f"Claude Code  {'attached' if state else 'not attached'}")
    typer.echo(f"Hermes       {'attached' if hermes.read_state() else 'not attached'}")
    for name, provider in config.providers.items():
        if provider.auth == "none":
            typer.echo(f"Key          {name}: not needed")
            continue
        found = find_key(name, config)
        typer.echo(f"Key          {name}: {f'from {found[1]}' if found else 'missing'}")


@app.command()
@friendly
def attach(
    agent: Agent,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Do not ask first.")] = False,
) -> None:
    """Connect an agent to modelgear, after showing what will change."""
    config = load_config()
    url, token = address(config), local_token()
    if agent == Agent.hermes:
        attach_hermes(config, url, token, yes)
        return
    planned = claude_code.changes(url, token)
    if not planned:
        typer.echo("Claude Code is already connected to modelgear.")
        return
    typer.echo(f"This will change {claude_code.settings_path()}:")
    for line in planned:
        typer.echo(f"  {line}")
    typer.echo("Claude Code will then need modelgear running, and will be billed to your API key.")
    for line in claude_code.warnings():
        typer.echo(f"Note: {line}")
    if not yes:
        typer.confirm("Continue?", abort=True)
    notes = claude_code.attach(url, token)
    typer.echo("Connected. Restart Claude Code to use it. To undo: modelgear detach claude-code")
    for note in notes:
        typer.echo(f"Note: {note}")
    for helper in claude_code.found_helpers():
        typer.echo(
            f"{helper.label} is installed: type /{helper.name} <task> in Claude Code to hand it "
            f"a task. It uses your own {helper.label} plan."
        )
    if not running(config):
        typer.echo("modelgear is not running yet. Start it with: modelgear start")


def attach_hermes(config: Config, url: str, token: str, yes: bool) -> None:
    model = config.chat.model
    planned = hermes.changes(url, token, model)
    if not planned:
        typer.echo("Hermes is already connected to modelgear.")
        return
    typer.echo(f"This will change {hermes.config_path()} and {hermes.env_path().name}:")
    for line in planned:
        typer.echo(f"  {line}")
    typer.echo(
        "Hermes will then need modelgear running, and modelgear picks the model for each task."
    )
    for line in hermes.warnings():
        typer.echo(f"Note: {line}")
    if not yes:
        typer.confirm("Continue?", abort=True)
    notes = hermes.attach(url, token, model)
    typer.echo("Connected. Restart Hermes to use it. To undo: modelgear detach hermes")
    for note in notes:
        typer.echo(f"Note: {note}")
    if not running(config):
        typer.echo("modelgear is not running yet. Start it with: modelgear start")


@app.command()
@friendly
def detach(agent: Agent) -> None:
    """Undo attach."""
    module, label = (hermes, "Hermes") if agent == Agent.hermes else (claude_code, "Claude Code")
    path, kept = module.detach()
    typer.echo(f"Disconnected. Restart {label} to finish. Restored {path}")
    for name in kept:
        if name.startswith("the "):
            typer.echo(f"Note: could not remove {name}.")
        else:
            typer.echo(f"Note: you changed {name} after attaching, so it was left as it is.")


@app.command()
@friendly
def explain(
    id: Annotated[int | None, typer.Argument(help="Request number, as shown in the list.")] = None,
) -> None:
    """Show which model recent requests went to, and why."""
    rows = recent(home() / "modelgear.db", id=id)
    if not rows:
        raise ConfigError(f"No request {id}." if id else "No requests recorded yet.")
    if id is None:
        for row in rows:
            at = time.strftime("%H:%M:%S", time.localtime(row["at"]))
            typer.echo(f"#{row['id']:<5} {at}  {row['tier']:<5}  {row['sent']:<18} {row['reason']}")
        return
    row = rows[0]
    guess = row["category"] or "not needed"
    if row["category"] and row["confidence"] is not None:
        guess += f" ({row['confidence']:.0%} sure)"
    tokens = (
        f"{row['input']} new, {row['cache_write']} cache write, "
        f"{row['cache_read']} cache read, {row['output']} output"
    )
    for label, value in (
        ("Asked for", row["requested"]),
        ("Sent to", f"{row['sent']} at {row['provider'] or 'your provider'} ({row['tier']})"),
        ("Why", row["reason"]),
        ("Request", row["kind"] or "unknown kind"),
        ("Task type", guess),
        ("Result", f"status {row['status']} in {row['seconds']:.1f}s"),
        ("Tokens", tokens),
    ):
        typer.echo(f"{label:<10} {value}")


@keys_app.command("set")
@friendly
def keys_set(provider: str) -> None:
    """Save an API key in the system keychain. It is not shown as you type."""
    config = load_config()
    require_provider(config, provider)
    key = typer.prompt(f"API key for {provider}", hide_input=True).strip()
    if not key or any(c.isspace() for c in key) or not key.isascii():
        raise ConfigError("That does not look like an API key.")
    save_key(provider, key)
    typer.echo(f"Saved. If modelgear is running, restart it to use the {provider} key.")
    found = find_key(provider, config)
    if found and found[0] != key:
        typer.echo(f"Note: the {found[1]} takes priority over the key you just saved.")


@keys_app.command("remove")
@friendly
def keys_remove(provider: str) -> None:
    """Delete a key from the system keychain."""
    removed = delete_key(provider)
    typer.echo("Removed." if removed else f"No saved key for {provider}.")


@app.command(hidden=True)
def mcp() -> None:
    """The tool server Claude Code starts by itself, for helpers. Not for running by hand."""
    from modelgear.mcp import main

    main()


@app.command()
def version() -> None:
    """Show the installed version."""
    typer.echo(__version__)
