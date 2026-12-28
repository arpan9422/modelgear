from __future__ import annotations

import pytest
import yaml

from modelgear.config import ConfigError
from modelgear.integrations import hermes

URL, TOKEN, MODEL = "http://127.0.0.1:8787", "mg-secret-token", "claude-opus-5-5"

USERS = b"""\
model:
  default: upstage/solar-mini4:free
  provider: nous
  base_url: https://inference-api.nousresearch.com/v1
  api_mode: chat_completions
providers:
  combo:
    name: combo
    base_url: http://localhost:20128/v1
    model: auto/best-coding
    key_env: COMBO_KEY
mcp_servers:
  sarvam:
    command: uvx
    args:
      - sarvam-mcp
_config_version: 54
"""
ENV = b"OPENROUTER_API_KEY=sk-or-user\nCOMBO_KEY=abc\n"


def files(config: bytes | None = None, env: bytes | None = None):
    folder = hermes.hermes_home()
    folder.mkdir(parents=True, exist_ok=True)
    if config is not None:
        hermes.config_path().write_bytes(config)
    if env is not None:
        hermes.env_path().write_bytes(env)
    return hermes.config_path(), hermes.env_path()


def loaded() -> dict:
    return yaml.safe_load(hermes.config_path().read_text("utf-8"))


def test_attach_points_hermes_at_modelgear():
    files(USERS, ENV)
    hermes.attach(URL, TOKEN, MODEL)
    data = loaded()
    assert data["providers"]["modelgear"] == {
        "name": "modelgear",
        "base_url": URL,
        "transport": "anthropic_messages",
        "key_env": "MODELGEAR_API_KEY",
        "model": MODEL,
        "discover_models": False,
    }
    assert data["model"] == {
        "default": MODEL,
        "provider": "custom:modelgear",
        "api_mode": "anthropic_messages",
    }
    assert data["mcp_servers"]["modelgear"]["args"] == ["-m", "modelgear", "mcp"]
    # The user's own entries are kept.
    assert data["providers"]["combo"]["key_env"] == "COMBO_KEY"
    assert data["mcp_servers"]["sarvam"]["args"] == ["sarvam-mcp"]
    assert data["_config_version"] == 54
    env = hermes.env_path().read_text("utf-8")
    assert "OPENROUTER_API_KEY=sk-or-user" in env and f"MODELGEAR_API_KEY={TOKEN}" in env
    assert hermes.changes(URL, TOKEN, MODEL) == []


def test_the_token_stays_out_of_the_settings_file_and_the_plan():
    files(USERS, ENV)
    assert not any(TOKEN in line for line in hermes.changes(URL, TOKEN, MODEL))
    hermes.attach(URL, TOKEN, MODEL)
    assert TOKEN not in hermes.config_path().read_text("utf-8")


@pytest.mark.parametrize(
    ("config", "env"),
    [(USERS, ENV), (USERS.replace(b"\n", b"\r\n"), ENV.replace(b"\n", b"\r\n")), (b"", b"")],
)
def test_detach_restores_the_exact_bytes(config, env):
    config_file, env_file = files(config, env)
    hermes.attach(URL, TOKEN, MODEL)
    hermes.detach()
    assert config_file.read_bytes() == config
    assert env_file.read_bytes() == env
    assert not hermes.state_path().exists()


def test_detach_removes_files_attach_created():
    config_file, env_file = files()
    hermes.attach(URL, TOKEN, MODEL)
    assert config_file.exists() and env_file.exists()
    hermes.detach()
    assert not config_file.exists() and not env_file.exists()


def test_detach_after_hermes_rewrote_its_settings():
    files(USERS, ENV)
    hermes.attach(URL, TOKEN, MODEL)
    data = loaded()
    # Hermes records the last model chosen on the provider and bumps its own version.
    data["providers"]["modelgear"]["default_model"] = "claude-sonnet-5-6"
    data["model"]["default"] = "claude-sonnet-5-6"
    data["_config_version"] = 55
    hermes.config_path().write_text(yaml.safe_dump(data, sort_keys=False), "utf-8")
    hermes.env_path().write_text(hermes.env_path().read_text("utf-8") + "NEW_KEY=1\n", "utf-8")

    _, kept = hermes.detach()
    after = loaded()
    assert kept == []
    assert "modelgear" not in after["providers"] and "modelgear" not in after["mcp_servers"]
    assert after["model"]["provider"] == "nous"
    assert after["_config_version"] == 55
    env = hermes.env_path().read_text("utf-8")
    assert "MODELGEAR_API_KEY" not in env and "NEW_KEY=1" in env and "COMBO_KEY=abc" in env


def test_a_model_chosen_after_attaching_is_kept():
    files(USERS, ENV)
    hermes.attach(URL, TOKEN, MODEL)
    data = loaded()
    data["model"] = {"default": "gpt-5", "provider": "openrouter"}
    hermes.config_path().write_text(yaml.safe_dump(data, sort_keys=False), "utf-8")
    _, kept = hermes.detach()
    assert loaded()["model"] == {"default": "gpt-5", "provider": "openrouter"}
    assert kept == ["the main model you chose after attaching"]


def test_a_users_own_modelgear_tool_server_is_left_alone():
    files(USERS.replace(b"mcp_servers:\n", b"mcp_servers:\n  modelgear:\n    command: mine\n"), ENV)
    notes = hermes.attach(URL, TOKEN, MODEL)
    assert notes and "left alone" in notes[0]
    assert loaded()["mcp_servers"]["modelgear"] == {"command": "mine"}
    hermes.detach()
    assert loaded()["mcp_servers"]["modelgear"] == {"command": "mine"}


def test_a_repeat_attach_keeps_the_users_original():
    config_file, env_file = files(USERS, ENV)
    hermes.attach(URL, TOKEN, MODEL)
    hermes.attach("http://127.0.0.1:9999", TOKEN, MODEL)
    assert loaded()["providers"]["modelgear"]["base_url"] == "http://127.0.0.1:9999"
    hermes.detach()
    assert config_file.read_bytes() == USERS and env_file.read_bytes() == ENV


def test_broken_settings_are_left_alone():
    config_file, _ = files(b"model: [unclosed\n", ENV)
    with pytest.raises(ConfigError, match="not valid YAML"):
        hermes.attach(URL, TOKEN, MODEL)
    assert config_file.read_bytes() == b"model: [unclosed\n"
    assert not hermes.state_path().exists()


def test_detach_without_attach():
    with pytest.raises(ConfigError, match="not attached"):
        hermes.detach()
