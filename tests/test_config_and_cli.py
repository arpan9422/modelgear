from __future__ import annotations

from pathlib import Path

import keyring
import pytest
from keyring.backend import KeyringBackend
from typer.testing import CliRunner

from modelgear import cli
from modelgear.build import fingerprint
from modelgear.catalog import CATALOG
from modelgear.config import (
    Config,
    ConfigError,
    Group,
    home,
    init_config,
    load_config,
    local_token,
    save_config,
)
from modelgear.integrations import claude_code
from modelgear.keys import find_key, save_key
from modelgear.store import Store


class MemoryKeyring(KeyringBackend):
    priority = 1

    def __init__(self):
        self.saved = {}

    def get_password(self, service, username):
        return self.saved.get((service, username))

    def set_password(self, service, username, password):
        self.saved[service, username] = password

    def delete_password(self, service, username):
        if self.saved.pop((service, username), None) is None:
            raise keyring.errors.PasswordDeleteError


@pytest.fixture
def chain():
    before = keyring.get_keyring()
    keyring.set_keyring(MemoryKeyring())
    yield keyring.get_keyring()
    keyring.set_keyring(before)


@pytest.fixture
def run(monkeypatch):
    monkeypatch.setattr(cli, "running", lambda _: None)
    monkeypatch.setattr(claude_code, "claude_version", lambda: (2, 1, 12))
    return lambda *args, **kw: CliRunner().invoke(cli.app, list(args), **kw)


def write(text: str) -> None:
    home().mkdir(parents=True, exist_ok=True)
    (home() / "config.yaml").write_text(text, "utf-8")


def test_default_file_matches_built_in_defaults():
    init_config()
    assert load_config() == Config()


@pytest.mark.parametrize(
    ("text", "hint"),
    [
        ("server: {host: 0.0.0.0}", "local only"),
        ("server: {prot: 1}", "server.prot"),
        ("providers: {x: {base_url: 'http://api.example.com'}}", "https"),
        ("providers: {anthropic: {base_url: 'https://a.example/v1'}}", "/v1"),
        ("default_provider: nope", "nope"),
        ("a: [", "YAML"),
    ],
)
def test_bad_config_names_the_problem(text, hint):
    write(text)
    with pytest.raises(ConfigError, match=hint):
        load_config()


def test_token_is_stable_and_long():
    assert local_token() == local_token()
    assert len(local_token()) > 40


def test_key_priority(chain, monkeypatch):
    config = Config()
    assert find_key("anthropic", config) is None
    home().mkdir(parents=True, exist_ok=True)
    (home() / ".env").write_text("ANTHROPIC_API_KEY=from-file\n")
    assert find_key("anthropic", config)[0] == "from-file"
    save_key("anthropic", "from-chain")
    assert find_key("anthropic", config)[0] == "from-chain"
    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-env")
    assert find_key("anthropic", config)[0] == "from-env"


def test_subscription_tokens_are_refused_everywhere(chain, monkeypatch):
    with pytest.raises(ConfigError, match="subscription"):
        save_key("anthropic", "sk-ant-oat01-x")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-oat01-secret")
    with pytest.raises(ConfigError, match="subscription") as error:
        find_key("anthropic", Config())
    assert "secret" not in str(error.value)


def test_without_a_keychain_the_user_is_told_about_the_env_file():
    with pytest.raises(ConfigError, match=r"\.env"):
        save_key("anthropic", "k")


def test_keys_set_never_prints_the_key(chain, run):
    result = run("keys", "set", "anthropic", input="sk-ant-api03-hush\n")
    assert result.exit_code == 0, result.output
    assert "hush" not in result.output
    assert find_key("anthropic", Config())[0] == "sk-ant-api03-hush"


def test_attach_asks_first(run):
    result = run("attach", "claude-code", input="n\n")
    assert result.exit_code == 1
    assert "ANTHROPIC_BASE_URL = http://127.0.0.1:8787" in result.output
    assert "claude update" in result.output
    assert local_token() not in result.output
    assert not claude_code.settings_path().exists()


def test_attach_status_detach(run):
    assert run("attach", "claude-code", "--yes").exit_code == 0
    assert "Claude Code  attached" in run("status").output
    assert "already connected" in run("attach", "claude-code").output
    assert run("detach", "claude-code").exit_code == 0
    assert "not attached" in run("status").output
    result = run("detach", "claude-code")
    assert result.exit_code == 1 and "not attached" in result.output


def test_unknown_provider_lists_the_known_ones(run):
    result = run("keys", "set", "nope")
    assert result.exit_code == 1 and "anthropic" in result.output


def test_light_model_must_be_a_supported_one():
    write("tiers: {light: claude-opus-5-5}")
    with pytest.raises(ConfigError, match="claude-haiku-5-5"):
        load_config()


def test_explain(run):
    assert "No requests recorded yet" in run("explain").output
    store = Store(home() / "modelgear.db")
    row = dict.fromkeys(
        ("input", "cache_write", "cache_read", "output", "seconds", "status", "at", "complete"), 1
    )
    row |= {"id": 1, "kind": "main", "requested": "claude-opus-5-5", "sent": "claude-haiku-5-5"}
    row |= {"tier": "light", "reason": "new task: reading", "category": "reading"}
    store.save_request({**row, "confidence": 0.75})
    store.close()
    assert "new task: reading" in run("explain").output
    detail = run("explain", "1").output
    assert "claude-haiku-5-5 at your provider (light)" in detail and "75% sure" in detail
    assert "No request 9" in run("explain", "9").output


@pytest.mark.parametrize("name", ["free", "deepseek"])
def test_example_configs_load(name):
    write((Path(__file__).parent.parent / "examples" / f"{name}.yaml").read_text("utf-8"))
    config = load_config()
    assert [t.provider for t in config.groups["light"].targets][0] in config.providers
    assert not set(config.providers) - set(CATALOG)


def test_the_first_config_format_still_loads():
    write("""
providers:
  openrouter:
    base_url: https://openrouter.ai/api
    auth: bearer
    models: {claude-opus-5-5: "big:free", claude-haiku-5-5: "small:free"}
default_provider: openrouter
""")
    groups = load_config().groups
    assert groups["heavy"].models == ["openrouter/big:free"]
    assert groups["light"].models == ["openrouter/small:free"]


def test_saving_keeps_the_hand_written_file_and_loads_the_same():
    write("# my notes\nrouting: {subagents: heavy}\n")
    config = load_config()
    config.groups["maths"] = Group(models=["anthropic/claude-sonnet-5-5"], use="turns")
    save_config(config)
    save_config(config)
    assert load_config() == config
    assert "# my notes" in (home() / "config.yaml.bak").read_text()


@pytest.mark.parametrize(
    ("groups", "hint"),
    [
        ("{heavy: {models: [anthropic/*]}}", "light"),
        ("{heavy: {models: [nobody/x]}, light: {models: [anthropic/m]}}", "nobody"),
        ("{heavy: {models: [anthropic]}, light: {models: [anthropic/m]}}", "provider/model"),
        ("{heavy: {models: []}, light: {models: [anthropic/m]}}", "models"),
        ("{heavy: {models: [anthropic/*]}, light: {models: [anthropic/*]}}", "real model"),
    ],
)
def test_bad_groups_name_the_problem(groups, hint):
    write("providers: {anthropic: {base_url: 'https://a.example'}}\ngroups: " + groups)
    with pytest.raises(ConfigError, match=hint):
        load_config()


def test_every_known_provider_is_valid():
    for item in CATALOG.values():
        assert item.provider().base_url == item.base_url


@pytest.mark.parametrize("build", [None, "something-else", fingerprint()])
def test_the_page_opens_only_when_the_running_copy_is_current(build, run, monkeypatch):
    """An old copy would serve the new page and leave it empty."""
    opened = []
    monkeypatch.setattr(cli, "running", lambda _: {"version": "1", "build": build})
    monkeypatch.setattr(cli.webbrowser, "open", opened.append)
    result = run("ui")
    if build == fingerprint():
        assert result.exit_code == 0 and len(opened) == 1
    else:
        assert result.exit_code == 1 and not opened and "Ctrl+C" in result.output
