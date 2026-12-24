from __future__ import annotations

import json

import pytest

from modelgear.config import ConfigError
from modelgear.integrations import claude_code as cc

URL, TOKEN = "http://127.0.0.1:8787", "mg-secret-token"


def settings(raw: bytes | None = None):
    path = cc.settings_path()
    if raw is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(raw)
    return path


@pytest.mark.parametrize(
    "raw",
    [
        b'{"a":1}',
        b'{\n    "model": "opus",\n    "env": {"X": "1"}\n}\n',
        b'{\r\n\t"hooks": {}\r\n}',
        b'\xef\xbb\xbf{ "caf\xc3\xa9" : [ 1,2 ] }\n\n',
        b'{"env": {"ANTHROPIC_BASE_URL": "https://other.example", "ANTHROPIC_AUTH_TOKEN": "old"}}',
        b"",
    ],
)
def test_detach_restores_the_exact_bytes(raw):
    path = settings(raw)
    cc.attach(URL, TOKEN)
    env = json.loads(path.read_text("utf-8"))["env"]
    assert env["ANTHROPIC_BASE_URL"] == URL and env["ANTHROPIC_AUTH_TOKEN"] == TOKEN
    cc.detach()
    assert path.read_bytes() == raw
    assert not cc.state_path().exists()


def test_detach_removes_a_file_attach_created():
    path = settings()
    cc.attach(URL, TOKEN)
    assert path.exists()
    cc.detach()
    assert not path.exists()


def test_attach_keeps_everything_else_and_the_file_style():
    path = settings(b'{\n    "hooks": {"Stop": []},\n    "env": {"X": "1"}\n}\n')
    cc.attach(URL, TOKEN)
    text = path.read_text("utf-8")
    assert text.startswith('{\n    "hooks"') and text.endswith("}\n")
    data = json.loads(text)
    assert data["hooks"] == {"Stop": []} and data["env"]["X"] == "1"


def test_later_edits_by_the_user_survive_detach():
    path = settings(b'{"env": {"ANTHROPIC_BASE_URL": "https://other.example"}}')
    cc.attach(URL, TOKEN)
    data = json.loads(path.read_text("utf-8"))
    data["model"] = "opus"
    data["env"]["ANTHROPIC_AUTH_TOKEN"] = "mine"
    path.write_text(json.dumps(data), "utf-8")
    _, kept = cc.detach()
    assert kept == ["ANTHROPIC_AUTH_TOKEN"]
    assert json.loads(path.read_text("utf-8")) == {
        "env": {"ANTHROPIC_BASE_URL": "https://other.example", "ANTHROPIC_AUTH_TOKEN": "mine"},
        "model": "opus",
    }


@pytest.mark.parametrize("edited", [False, True])
def test_attaching_twice_still_restores_the_first_original(edited):
    raw = b'{"env":{"ANTHROPIC_BASE_URL":"https://other.example"}}'
    path = settings(raw)
    cc.attach(URL, TOKEN)
    if edited:
        data = json.loads(path.read_text("utf-8"))
        path.write_text(json.dumps({**data, "model": "opus"}), "utf-8")
    cc.attach("http://127.0.0.1:9000", TOKEN)
    cc.detach()
    if edited:
        assert json.loads(path.read_text("utf-8")) == {**json.loads(raw), "model": "opus"}
    else:
        assert path.read_bytes() == raw


@pytest.mark.parametrize("raw", [b"{ // comment\n}", b"[]", b'{"env": "x"}'])
def test_unreadable_settings_are_left_alone(raw):
    path = settings(raw)
    with pytest.raises(ConfigError):
        cc.attach(URL, TOKEN)
    assert path.read_bytes() == raw
    assert not cc.state_path().exists()


def test_shown_changes_hide_secrets():
    settings(b'{"env": {"ANTHROPIC_AUTH_TOKEN": "old-secret"}}')
    shown = "\n".join(cc.changes(URL, TOKEN))
    assert URL in shown and "HINT_HEADERS = 1" in shown
    assert TOKEN not in shown and "old-secret" not in shown
    cc.attach(URL, TOKEN)
    assert cc.changes(URL, TOKEN) == []


def test_without_the_claude_command_it_still_connects(monkeypatch):
    settings(b"{}")
    monkeypatch.setattr(cc, "has_claude", lambda: False)
    monkeypatch.setattr(cc, "claude", lambda *args: None)
    assert not any("tool server" in line for line in cc.changes(URL, TOKEN))
    assert any("not found" in note for note in cc.attach(URL, TOKEN))
    assert cc.changes(URL, TOKEN) == []


def test_detach_without_attach_explains_itself():
    with pytest.raises(ConfigError, match="not attached"):
        cc.detach()


def test_commands_come_and_go_with_attach():
    settings(b"{}")
    cc.attach(URL, TOKEN)
    for name in ("heavy", "light", "auto"):
        text = cc.command_path(name).read_text("utf-8")
        assert f"\n[modelgear:{name}]\n" in text and "$ARGUMENTS" in text
        assert "disable-model-invocation: true" in text
    cc.detach()
    assert not cc.command_path("heavy").parent.exists()


def test_the_users_own_commands_are_never_touched():
    settings(b"{}")
    mine = cc.command_path("heavy")
    mine.parent.mkdir(parents=True)
    mine.write_text("my own command")
    assert any("/heavy" in line for line in cc.warnings())
    cc.attach(URL, TOKEN)
    cc.command_path("light").write_text("edited by me")
    _, kept = cc.detach()
    assert kept == ["/light"]
    assert mine.read_text() == "my own command"
    assert cc.command_path("light").read_text() == "edited by me"
    assert not cc.command_path("auto").exists()


def test_attach_again_adds_commands_missing_from_an_older_version():
    raw = b'{"a":1}'
    path = settings(raw)
    cc.attach(URL, TOKEN)
    state = json.loads(cc.state_path().read_text())
    del state["commands"]
    cc.state_path().write_text(json.dumps(state))
    for name in cc.COMMANDS:
        cc.command_path(name).unlink()
    assert any("/heavy" in line for line in cc.changes(URL, TOKEN))
    cc.attach(URL, TOKEN)
    cc.detach()
    assert path.read_bytes() == raw and not cc.command_path("heavy").exists()
