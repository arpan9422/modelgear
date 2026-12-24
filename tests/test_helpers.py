"""Handing tasks to helpers such as Antigravity, with a stand-in for its command-line tool."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from modelgear import helpers, mcp
from modelgear.config import Config, HelperSettings, home, load_config, save_config
from modelgear.helpers import ANTIGRAVITY, Job
from modelgear.integrations import claude_code as cc
from modelgear.store import helper_runs

FAKE = Path(__file__).with_name("fake_agy.py")
TRICKY = 'say "hi" & del notes.txt\n--dangerously-skip-permissions $(touch pwned) `x` /model'


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Runs tests/fake_agy.py where agy would run, and logs what it was given."""
    log = tmp_path / "agy.json"
    monkeypatch.setenv("FAKE_AGY_LOG", str(log))
    monkeypatch.setenv("FAKE_AGY_CHILD", str(tmp_path / "child.pid"))
    monkeypatch.setenv("HOME", str(tmp_path / "user"))
    monkeypatch.setenv("USERPROFILE", str(tmp_path / "user"))
    real = Job.command
    monkeypatch.setattr(Job, "command", lambda self: [sys.executable, str(FAKE), *real(self)[1:]])
    monkeypatch.setattr(helpers.Helper, "find", lambda self: "agy")
    (tmp_path / "project").mkdir()

    def given() -> dict:
        return json.loads(log.read_text("utf-8"))

    return given


def job(tmp_path, task="Look around", *, edits=False, minutes=1.0, progress=None) -> Job:
    return Job(
        ANTIGRAVITY,
        "agy",
        task,
        tmp_path / "project",
        edits=edits,
        minutes=minutes,
        progress=progress,
    )


def test_the_task_arrives_unchanged_and_runs_nothing(tmp_path, fake):
    outcome = job(tmp_path, TRICKY).run()
    assert outcome.status == "done" and outcome.text == f"Did: {TRICKY}"
    assert outcome.tokens == 1234
    seen = fake()
    assert json.loads(seen["stdin"]) == {"event": "user", "message": {"content": TRICKY}}
    assert not any(TRICKY in arg or "pwned" in arg for arg in seen["argv"])
    assert "--dangerously-skip-permissions" not in seen["argv"]
    assert "--disable-slash-commands" in seen["argv"]
    assert not (tmp_path / "project" / "pwned").exists()


def test_a_read_only_run_denies_changes_and_keeps_the_users_own_rules(tmp_path, fake):
    rules = tmp_path / "user" / ".gemini" / "antigravity-cli" / "settings.json"
    rules.parent.mkdir(parents=True)
    rules.write_text(
        json.dumps({"permissions": {"deny": ["read_file(~/.ssh)"], "allow": ["command(git)"]}})
    )
    job(tmp_path).run()
    argv = fake()["argv"]
    settings = json.loads(argv[argv.index("--settings") + 1])["permissions"]
    assert settings["deny"][0] == "read_file(~/.ssh)"
    assert set(helpers.READ_ONLY) <= set(settings["deny"])
    assert settings["allow"] == ["command(git)"]  # deny still wins over it
    assert argv[argv.index("--mode") + 1] == "accept-edits"


def test_an_editing_run_uses_the_users_rules_as_they_are(tmp_path, fake):
    job(tmp_path, edits=True).run()
    argv = fake()["argv"]
    assert "--settings" not in argv and argv[argv.index("--mode") + 1] == "accept-edits"


def test_claude_and_modelgear_secrets_are_not_passed_on(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "mg-local")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://127.0.0.1:8787")
    job(tmp_path).run()
    names = fake()["env"]
    assert not [n for n in names if n.startswith(("ANTHROPIC_", "MODELGEAR_"))]
    assert "PATH" in names or "Path" in names


def test_progress_names_what_it_is_doing(tmp_path, fake):
    said = []
    job(tmp_path, progress=said.append).run()
    assert said == ["Antigravity is reading view_file", "Antigravity is writing"]


@pytest.mark.parametrize(
    ("mode", "status", "words"),
    [
        ("noauth", "failed", "not signed in"),
        ("error", "failed", "quota exhausted"),
        ("denied", "done", "Did: "),
    ],
)
def test_problems_are_explained(tmp_path, fake, monkeypatch, mode, status, words):
    monkeypatch.setenv("FAKE_AGY_MODE", mode)
    outcome = job(tmp_path).run()
    assert outcome.status == status and words in outcome.text
    if mode == "denied":
        assert outcome.notices and "write_to_file" in outcome.notices[0]


def alive(pid: int) -> bool:
    if os.name == "nt":
        found = subprocess.run(  # noqa: S603 - fixed program
            ["tasklist", "/FI", f"PID eq {pid}", "/NH"],  # noqa: S607
            capture_output=True,
            text=True,
            check=False,
        )
        return str(pid) in found.stdout
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    return True


def wait_for_child(tmp_path) -> int:
    path = tmp_path / "child.pid"
    deadline = time.monotonic() + 20
    while not path.exists() or not path.read_text():
        assert time.monotonic() < deadline, "the stand-in never started its child"
        time.sleep(0.05)
    return int(path.read_text())


def test_a_slow_helper_is_stopped_with_everything_it_started(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "slow")
    started = time.monotonic()
    outcome = job(tmp_path, minutes=0.05).run()
    assert outcome.status == "timeout"
    assert time.monotonic() - started < 30
    child = wait_for_child(tmp_path)
    time.sleep(0.5)
    assert not alive(child)


def test_cancel_stops_it(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "slow")
    running = job(tmp_path)
    threading.Thread(
        target=lambda: (wait_for_child(tmp_path), running.cancel()), daemon=True
    ).start()
    outcome = running.run()
    assert outcome.status == "cancelled"
    time.sleep(0.5)
    assert not alive(wait_for_child(tmp_path))


class Out(io.BytesIO):
    def messages(self) -> list[dict]:
        return [json.loads(line) for line in self.getvalue().splitlines()]


def server(tmp_path) -> tuple[mcp.Server, Out]:
    out = Out()
    return mcp.Server(out, folder=tmp_path / "project"), out


def finish(srv: mcp.Server) -> None:
    for thread in srv._threads:
        thread.join(30)


def call(id, task="Look around", **more) -> dict:
    arguments = {"task": task, **more}
    return {
        "jsonrpc": "2.0",
        "id": id,
        "method": "tools/call",
        "params": {
            "name": "antigravity",
            "arguments": arguments,
            "_meta": {"progressToken": f"p{id}"},
        },
    }


def test_claude_code_can_list_and_call_the_helper(tmp_path, fake):
    srv, out = server(tmp_path)
    srv.handle(
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {"protocolVersion": "2025-06-18", "capabilities": {}},
        }
    )
    srv.handle({"jsonrpc": "2.0", "method": "notifications/initialized"})
    srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    srv.handle(call(3, TRICKY))
    finish(srv)
    hello, listed, *rest = out.messages()
    assert hello["result"]["protocolVersion"] == "2025-06-18"
    tool = listed["result"]["tools"][0]
    assert tool["name"] == "antigravity" and "only read" in tool["description"]
    progress = [m for m in rest if m.get("method") == "notifications/progress"]
    assert progress and all(m["params"]["progressToken"] == "p3" for m in progress)
    result = next(m for m in rest if m.get("id") == 3)["result"]
    assert not result["isError"]
    text = result["content"][0]["text"]
    assert text.startswith(f"Did: {TRICKY}") and "1,234 tokens" in text
    runs = helper_runs(home() / "modelgear.db")
    assert [(r["helper"], r["status"], r["tokens"]) for r in runs] == [
        ("antigravity", "done", 1234)
    ]
    stored = (home() / "modelgear.db").read_bytes()
    assert b"pwned" not in stored  # the task itself is never saved


def test_editing_needs_the_users_say_so(tmp_path, fake):
    srv, out = server(tmp_path)
    srv.handle(call(1, can_edit=True))
    finish(srv)
    result = out.messages()[-1]["result"]
    assert result["isError"] and "turned off" in result["content"][0]["text"]
    save_config(Config(helpers={"antigravity": HelperSettings(edits=True)}))
    assert load_config().helpers["antigravity"].edits
    srv.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
    srv.handle(call(3, can_edit=True))
    finish(srv)
    listed = next(m for m in out.messages() if m.get("id") == 2)
    assert "With can_edit" in listed["result"]["tools"][0]["description"]
    assert not next(m for m in out.messages() if m.get("id") == 3)["result"]["isError"]
    assert fake()["argv"].count("--settings") == 0


def test_one_task_at_a_time_and_cancel_sends_no_answer(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "slow")
    srv, out = server(tmp_path)
    srv.handle(call(1))
    wait_for_child(tmp_path)
    srv.handle(call(2))
    srv.handle({"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {"requestId": 1}})
    finish(srv)
    replies = {m["id"]: m for m in out.messages() if "id" in m}
    assert 1 not in replies
    assert "already working" in replies[2]["result"]["content"][0]["text"]
    assert [r["status"] for r in helper_runs(home() / "modelgear.db")] == ["cancelled"]


def test_unknown_requests_get_an_error(tmp_path, fake):
    srv, out = server(tmp_path)
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "resources/list"})
    srv.handle({"jsonrpc": "2.0", "id": 2, "method": "ping"})
    srv.serve([b"not json\n"])
    first, second, third = out.messages()
    assert first["error"]["code"] == -32601 and second["result"] == {}
    assert third["error"]["code"] == -32700


def test_only_project_notes_when_no_helper_is_installed(tmp_path, monkeypatch):
    monkeypatch.setattr(helpers.Helper, "find", lambda self: None)
    srv, out = server(tmp_path)
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    names = [t["name"] for t in out.messages()[0]["result"]["tools"]]
    assert names == ["recall", "remember", "forget"]


class FakeClaude:
    """Records `claude mcp` commands instead of changing anything."""

    def __init__(self, existing: bool = False) -> None:
        self.calls: list[tuple] = []
        self.existing = existing

    def __call__(self, *args):
        self.calls.append(args)
        code = 0 if args[:2] != ("mcp", "get") or self.existing else 1
        return subprocess.CompletedProcess(args, code, "", "")


def test_attach_adds_the_tool_server_and_command_and_detach_removes_them(monkeypatch):
    fake_claude = FakeClaude()
    monkeypatch.setattr(cc, "found_helpers", lambda: [ANTIGRAVITY])
    monkeypatch.setattr(cc, "claude", fake_claude)
    assert any("tool server" in line for line in cc.changes("http://x", "mg-t"))
    assert cc.attach("http://x", "mg-t") == []
    command = cc.command_path("antigravity").read_text("utf-8")
    assert "allowed-tools: mcp__modelgear__antigravity" in command and "$ARGUMENTS" in command
    added = fake_claude.calls[-1]
    assert added[:5] == ("mcp", "add-json", "--scope", "user", "modelgear")
    assert json.loads(added[5]) == cc.server_spec()
    assert cc.server_spec()["args"] == ["-m", "modelgear", "mcp"]
    assert not any("tool server" in line for line in cc.changes("http://x", "mg-t"))
    cc.attach("http://x", "mg-t")  # again: nothing is added twice
    assert sum(c[1] == "add-json" for c in fake_claude.calls) == 1
    _, kept = cc.detach()
    assert kept == [] and fake_claude.calls[-1] == ("mcp", "remove", "--scope", "user", "modelgear")
    assert not cc.command_path("antigravity").exists()


def test_a_tool_server_the_user_already_has_is_left_alone(monkeypatch):
    fake_claude = FakeClaude(existing=True)
    monkeypatch.setattr(cc, "found_helpers", lambda: [ANTIGRAVITY])
    monkeypatch.setattr(cc, "claude", fake_claude)
    notes = cc.attach("http://x", "mg-t")
    assert notes and "already has" in notes[0]
    cc.detach()
    assert not any(c[1] in ("add-json", "remove") for c in fake_claude.calls)


def test_messages_in_the_systems_own_encoding_are_read():
    assert helpers.decode("tool \u2014 denied".encode()) == "tool \u2014 denied"
    assert "\ufffd" not in helpers.decode("caf\u00e9".encode("cp1252"))


def test_commands_need_both_settings_and_use_antigravitys_auto_mode(tmp_path, fake):
    def mode() -> str:
        argv = fake()["argv"]
        return argv[argv.index("--mode") + 1]

    job(tmp_path, edits=True).run()
    assert mode() == "accept-edits"
    Job(ANTIGRAVITY, "agy", "x", tmp_path / "project", edits=False, minutes=1, commands=True).run()
    assert mode() == "accept-edits" and "--settings" in fake()["argv"]
    Job(ANTIGRAVITY, "agy", "x", tmp_path / "project", edits=True, minutes=1, commands=True).run()
    assert mode() == "auto" and "--dangerously-skip-permissions" not in fake()["argv"]


@pytest.mark.parametrize(
    ("edits", "commands", "words"),
    [(False, False, "can_edit"), (True, False, "Can run commands"), (True, True, "own checks")],
)
def test_a_refused_command_is_explained(tmp_path, fake, monkeypatch, edits, commands, words):
    monkeypatch.setenv("FAKE_AGY_MODE", "gave-up")
    outcome = Job(
        ANTIGRAVITY, "agy", "x", tmp_path / "project", edits=edits, minutes=1, commands=commands
    ).run()
    assert outcome.status == "failed" and words in outcome.text
    assert "needed to run a command" in outcome.text


def test_the_tool_says_whether_it_can_run_commands(tmp_path, fake):
    srv, out = server(tmp_path)
    save_config(Config(helpers={"antigravity": HelperSettings(edits=True, commands=True)}))
    srv.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
    assert "run commands" in out.messages()[0]["result"]["tools"][0]["description"]
    srv.handle(call(2, can_edit=True))
    finish(srv)
    argv = fake()["argv"]
    assert argv[argv.index("--mode") + 1] == "auto"


def git(folder, *args) -> str:
    done = subprocess.run(  # noqa: S603
        ["git", "-C", str(folder), *args],
        capture_output=True,
        text=True,
        check=True,  # noqa: S607
    )
    return done.stdout


def project_in_git(tmp_path) -> Path:
    folder = tmp_path / "project"
    git(folder, "init", "-q")
    git(folder, "config", "user.email", "t@example.com")
    git(folder, "config", "user.name", "t")
    (folder / "list.txt").write_text("alpha\nbeta\ngamma\n")
    (folder / "staged.txt").write_text("mine\n")
    git(folder, "add", "list.txt")
    git(folder, "commit", "-qm", "start")
    git(folder, "add", "staged.txt")  # the user's own staged work
    (folder / "loose.txt").write_text("not staged\n")
    return folder


def run_work(tmp_path, said=None):
    return Job(
        ANTIGRAVITY,
        "agy",
        "x",
        tmp_path / "project",
        edits=True,
        minutes=1,
        commands=True,
        progress=(said.append if said is not None else None),
    ).run()


def test_the_record_shows_its_words_steps_diffs_and_command_output(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "work")
    folder = project_in_git(tmp_path)
    index = (folder / ".git" / "index").read_bytes()
    status = git(folder, "status", "--porcelain")
    said = []
    outcome = run_work(tmp_path, said)
    steps = [line for line in said if not line.endswith("writing")]
    assert steps[:2] == ["Antigravity is reading `list.txt`", "Antigravity is editing `list.txt`"]
    assert "Antigravity is running `npm test`" in said
    # It stopped at a refused command, so this is not a finished answer.
    assert outcome.status == "failed" and "own checks" in outcome.text
    assert "What it wrote before it stopped:\nI will fix the list and add a note." in outcome.text
    record = outcome.record
    assert "5 tool steps" in record
    assert "thought for 321 tokens" in record and "does not share its thinking" in record
    assert "- `list.txt` (+1 -1)" in record and "- `sub/note.txt` (new, 1 line)" in record
    assert "staged.txt" not in record and "loose.txt" not in record  # not changed in the run
    assert "-beta" in record and "+BETA" in record and "+hi" in record
    assert "Ran `npm test`" in record and "line 59" in record and "line 5\n" not in record
    assert "21 earlier lines" in record
    assert "Refused or failed: permission check failed: denied" in record
    assert "> I will fix" not in record  # its answer is not repeated in the record
    # The user's own staging area and files are as they were, apart from the helper's work.
    assert (folder / ".git" / "index").read_bytes() == index
    after = git(folder, "status", "--porcelain").splitlines()
    assert set(status.splitlines()) <= set(after)
    assert sorted(set(after) - set(status.splitlines())) == [" M list.txt", "?? sub/"]
    assert git(folder, "diff", "--cached", "--name-only").split() == ["staged.txt"]


def test_outside_git_edited_files_are_still_named(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "work")
    (tmp_path / "project" / "list.txt").write_text("alpha\nbeta\ngamma\n")
    record = run_work(tmp_path).record
    assert "- `list.txt` (" in record and "- `sub/note.txt` (" in record


def test_the_record_reaches_claude_code(tmp_path, fake, monkeypatch):
    monkeypatch.setenv("FAKE_AGY_MODE", "work")
    project_in_git(tmp_path)
    save_config(Config(helpers={"antigravity": HelperSettings(edits=True, commands=True)}))
    srv, out = server(tmp_path)
    srv.handle(call(1, can_edit=True))
    finish(srv)
    progress = [m["params"]["message"] for m in out.messages() if "method" in m]
    assert "Antigravity is reading `list.txt`" in progress
    text = out.messages()[-1]["result"]["content"][0]["text"]
    assert "## How Antigravity worked" in text and "+BETA" in text
    assert b"BETA" not in (home() / "modelgear.db").read_bytes()


def test_a_real_antigravity_stream_is_understood(tmp_path):
    from modelgear.activity import Activity

    activity = Activity(tmp_path, use_git=False)
    steps = [
        {"state": "DONE", "step_type": "user_input"},
        {"state": "ACTIVE", "step_type": "agent_response", "text_delta": "Checking."},
        {"state": "DONE", "step_type": "agent_response", "usage": {}},
        {
            "step_index": 3,
            "state": "ACTIVE",
            "step_type": "tool",
            "tool_name": "run_command",
            "tool_info": {"name": "run_command", "parameters": {"CommandLine": "npm test"}},
        },
        {
            "step_index": 3,
            "state": "DONE",
            "step_type": "tool",
            "tool_name": "run_command",
            "duration_seconds": 14.2,
            "tool_info": {
                "name": "run_command",
                "parameters": {"CommandLine": "npm test"},
                "output": "Command exited with code 0.\n42",
            },
        },
        {"state": "DONE", "step_type": "checkpoint"},
    ]
    said = [activity.feed(step) for step in steps]
    assert said == [None, None, None, "running `npm test`", None, None]
    record = activity.report("Antigravity", "42", None)
    assert "> Checking." in record and "1. Ran `npm test` (14 s)" in record and "\n42\n" in record


def test_the_sandboxs_powershell_profile_error_is_left_out():
    from modelgear.activity import tail

    output = (
        "Command exited with code 0.\r\n\r\nCommand output:\r\nAccess is denied\r\n"
        "At line:1 char:1\r\n+ . 'C:\\Users\\me\\Documents\\WindowsPowerShell\\profile.ps1'\r\n"
        "+ ~~~~~~~~~~~~~~~~\r\n    + CategoryInfo          : OperationStopped: (:) [], "
        "UnauthorizedAccessException\r\n    + FullyQualifiedErrorId : "
        "System.UnauthorizedAccessException\r\n \r\nok\r\n"
    )
    assert tail(output) == "Command exited with code 0.\n\nCommand output:\nok"
    assert "Access is denied" in tail("Access is denied\nsomething else")


# --- Codex and Copilot ---

FAKE_HELPER = Path(__file__).with_name("fake_helper.py")


@pytest.fixture
def other(tmp_path, monkeypatch):
    """Runs tests/fake_helper.py where codex or copilot would run."""
    log = tmp_path / "helper.json"
    monkeypatch.setenv("FAKE_HELPER_LOG", str(log))
    real = Job.command
    monkeypatch.setattr(
        Job,
        "command",
        lambda self, *thread: [sys.executable, str(FAKE_HELPER), *real(self, *thread)[1:]],
    )
    (tmp_path / "project").mkdir()
    return lambda: json.loads(log.read_text("utf-8"))


def run_other(tmp_path, helper, task=TRICKY, *, edits=False, commands=False, progress=None):
    return Job(
        helper,
        helper.program,
        task,
        tmp_path / "project",
        edits=edits,
        commands=commands,
        minutes=1,
        progress=progress,
    ).run()


def test_codex_gets_the_task_on_standard_input_in_a_read_only_sandbox(tmp_path, other):
    outcome = run_other(tmp_path, helpers.CODEX)
    assert outcome.status == "done" and outcome.text.startswith(f"Codex did: {TRICKY}")
    assert outcome.tokens == 1050
    argv = other()["argv"]
    assert argv[0] == "exec" and argv[-1] == "-" and 'sandbox_mode="read-only"' in argv
    assert not any(TRICKY in arg or "bypass" in arg for arg in argv)
    assert other()["stdin"] == f"{TRICKY}\n\n{helpers.CODEX_NOTE} {helpers.CODEX_ANSWER}"


def test_codex_is_never_left_asking_for_approval(tmp_path, other):
    run_other(tmp_path, helpers.CODEX, "x", edits=True)
    argv = other()["argv"]
    assert argv[argv.index("-c") + 1] == 'approval_policy="never"'
    assert 'sandbox_mode="workspace-write"' in argv  # still in its sandbox


def test_codex_may_write_only_inside_its_sandbox(tmp_path, other):
    run_other(tmp_path, helpers.CODEX, "x", edits=True)
    assert 'sandbox_mode="workspace-write"' in other()["argv"]


def test_codex_work_is_recorded(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "work")
    seen = []
    outcome = run_other(tmp_path, helpers.CODEX, "fix it", edits=True, progress=seen.append)
    assert "Codex is running `pytest -q`" in seen
    assert "pytest -q" in outcome.record and "1 failed" in outcome.record
    assert "app.py" in outcome.record
    assert "20 thinking" in outcome.record or "thinking" in outcome.record


def test_codex_failures_and_sign_in_are_explained(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "fail")
    failed = run_other(tmp_path, helpers.CODEX, "x")
    assert failed.status == "failed" and "the model is overloaded" in failed.text
    monkeypatch.setenv("FAKE_HELPER_MODE", "noauth")
    out = run_other(tmp_path, helpers.CODEX, "x")
    assert out.status == "failed" and "codex login" in out.text


def test_copilot_is_refused_what_it_may_not_do(tmp_path, other):
    outcome = run_other(tmp_path, helpers.COPILOT)
    assert outcome.status == "done" and outcome.text == f"Copilot did: {TRICKY}"
    argv = other()["argv"]
    assert argv[:2] == ["-p", TRICKY]
    assert "--allow-tool=read" in argv
    assert "--deny-tool=url, github, write, shell" in argv
    assert not any("allow-all" in arg for arg in argv)


def test_copilot_rules_follow_the_settings():
    assert helpers.copilot_rules(True, False) == [
        "--allow-tool=read, write",
        "--deny-tool=url, github, shell",
    ]
    assert helpers.copilot_rules(True, True) == [
        "--allow-tool=read, write, shell",
        "--deny-tool=url, github",
    ]


def test_copilot_changes_are_found_by_comparing(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "work")
    subprocess.run(["git", "init", "-q", str(tmp_path / "project")], check=True)  # noqa: S607
    outcome = run_other(tmp_path, helpers.COPILOT, "write notes", edits=True)
    assert outcome.status == "done" and "notes.txt" in outcome.record


def test_a_task_too_long_for_a_command_line_is_refused(tmp_path, other):
    outcome = run_other(tmp_path, helpers.COPILOT, "x" * 30_000)
    assert outcome.status == "failed" and "too long" in outcome.text


def test_npm_launchers_are_started_without_a_shell(tmp_path):
    folder = tmp_path / "npm"
    script = folder / "node_modules" / "@github" / "copilot" / "index.js"
    script.parent.mkdir(parents=True)
    script.write_text("")
    (folder / "node.exe").write_text("")
    shim = folder / "copilot.cmd"
    shim.write_text(
        '@ECHO off\r\nIF EXIST "%dp0%\\node.exe" (\r\n  SET "_prog=%dp0%\\node.exe"\r\n)\r\n'
        '"%_prog%"  "%dp0%\\node_modules\\@github\\copilot\\index.js" %*\r\n'
    )
    assert helpers.launch(str(shim)) == [str(folder / "node.exe"), str(script)]
    odd = folder / "odd.bat"
    odd.write_text("@echo off\r\nsomething %*\r\n")
    with pytest.raises(helpers.Unsafe):
        helpers.launch(str(odd))
    assert helpers.launch("C:/tools/codex.exe") == ["C:/tools/codex.exe"]


def test_each_helper_says_what_it_may_do():
    assert "read-only" in helpers.allowed(helpers.CODEX, False, False)
    assert "sandbox" in helpers.allowed(helpers.CODEX, True, False)
    assert "no sandbox" in helpers.allowed(helpers.COPILOT, True, True)
    assert "not run commands" in helpers.allowed(helpers.COPILOT, True, False)


@pytest.mark.parametrize("helper", [helpers.CODEX, helpers.COPILOT], ids=lambda h: h.name)
def test_a_program_left_behind_does_not_keep_the_task_waiting(tmp_path, other, monkeypatch, helper):
    monkeypatch.setenv("FAKE_HELPER_MODE", "linger")
    started = time.monotonic()
    outcome = run_other(tmp_path, helper, "x")
    assert outcome.status == "done" and "did: x" in outcome.text
    assert time.monotonic() - started < 15


def test_a_model_the_plan_does_not_allow_is_explained(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "badmodel")
    outcome = run_other(tmp_path, helpers.CODEX, "x")
    assert outcome.status == "failed" and "'gpt-old' model is not supported" in outcome.text
    assert "config.toml" in outcome.text


# --- keeping Codex going until the work is finished ---


def starts(tmp_path) -> list[dict]:
    log = tmp_path / "helper.jsonl"
    return [json.loads(line) for line in log.read_text("utf-8").splitlines()]


def test_codex_goes_on_in_the_same_session_until_nothing_is_left(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "early")
    seen = []
    outcome = run_other(tmp_path, helpers.CODEX, "write 3", edits=True, progress=seen.append)
    assert outcome.status == "done" and outcome.text == "All three parts are written."
    assert all((tmp_path / "project" / f"part{n}.txt").exists() for n in (1, 2, 3))
    first, *later = starts(tmp_path)
    assert "resume" not in first["argv"]
    for start in later:
        assert start["argv"][:2] == ["exec", "resume"] and start["argv"][-2:] == ["t1", "-"]
        # A session that goes on forgets these, so they are given again.
        assert 'sandbox_mode="workspace-write"' in start["argv"]
        assert 'approval_policy="never"' in start["argv"]
    assert "- part 2\n- part 3" in later[0]["stdin"]
    assert "Codex is going on: 2 parts left" in seen
    assert outcome.tokens == 100 * len(starts(tmp_path)) + len(starts(tmp_path))  # not added up
    assert "> Wrote part 1." in outcome.record and '"remaining"' not in outcome.record


def test_a_claim_to_be_done_is_checked_until_nothing_changes(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "claims")
    outcome = run_other(tmp_path, helpers.CODEX, "write 3", edits=True)
    assert outcome.status == "done"
    assert (tmp_path / "project" / "part3.txt").exists()
    given = [start["stdin"] for start in starts(tmp_path)]
    assert len(given) == 4 and all(helpers.CODEX_CHECK == g for g in given[1:])


def test_codex_that_gets_nowhere_is_stopped_and_called_unfinished(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "stuck")
    outcome = run_other(tmp_path, helpers.CODEX, "x", edits=True)
    assert outcome.status == "unfinished" and len(starts(tmp_path)) == helpers.STUCK + 1
    assert outcome.text.startswith("Not finished. Still to do:\n- write the code")


def test_what_the_sandbox_blocks_is_not_called_done(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "blocked")
    outcome = run_other(tmp_path, helpers.CODEX, "x", edits=True)
    assert outcome.status == "unfinished"
    assert "Could not be done here:\n- push to the server: no internet" in outcome.text


def test_a_failure_later_on_keeps_what_was_reported(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "breaks")
    outcome = run_other(tmp_path, helpers.CODEX, "x", edits=True)
    assert outcome.status == "failed" and "usage limit reached" in outcome.text
    assert "Wrote part 1." in outcome.text and "- part 2" in outcome.text


@pytest.mark.parametrize(("mode", "edits"), [("question", True), ("claims", False)])
def test_answers_and_reading_tasks_are_not_checked_again(tmp_path, other, monkeypatch, mode, edits):
    monkeypatch.setenv("FAKE_HELPER_MODE", mode)
    outcome = run_other(tmp_path, helpers.CODEX, "what is this?", edits=edits)
    assert outcome.status == "done" and len(starts(tmp_path)) == 1


def test_cancelling_between_turns_starts_nothing_more(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "early")
    job = Job(helpers.CODEX, "codex", "x", tmp_path / "project", edits=True, minutes=1)
    job.progress = lambda text: job.cancel() if "going on" in text else None
    outcome = job.run()
    assert outcome.status == "cancelled" and len(starts(tmp_path)) == 1
    assert "Wrote part 1." in outcome.text


def test_codex_thinks_as_long_as_the_setting_says(tmp_path, other):
    run_other(tmp_path, helpers.CODEX, "x")
    assert not any("effort" in arg for arg in other()["argv"])
    folder = tmp_path / "project"
    Job(helpers.CODEX, "codex", "x", folder, edits=False, minutes=1, effort="high").run()
    assert 'model_reasoning_effort="high"' in other()["argv"]


def test_files_written_with_commands_count_as_getting_on(tmp_path, other, monkeypatch):
    monkeypatch.setenv("FAKE_HELPER_MODE", "shell")
    outcome = run_other(tmp_path, helpers.CODEX, "write 6", edits=True)
    assert outcome.status == "done" and (tmp_path / "project" / "part6.txt").exists()
