"""Hands a whole task to another company's own agent, which the user has signed in to.

modelgear never reads, copies or stores that agent's login. It starts the unmodified official
program in the project folder, gives it the task on standard input, and reads its answer.
That is the use Google's Antigravity terms allow: "calling it as a tool or subagent from
another harness". Using its login or its models for anything else is not allowed.
"""

from __future__ import annotations

import json
import locale
import os
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from modelgear.activity import Activity
from modelgear.config import home
from modelgear.store import connect

# Read-only runs deny everything that can change the computer or reach out. Deny beats any
# allow rule, including the user's own.
READ_ONLY = [
    "write_file(*)",
    "command(*)",
    "unsandboxed(*)",
    "mcp(*)",
    "download_url(*)",
    "execute_url(*)",
]
# Never handed to another company's program: these reach Claude or modelgear.
PRIVATE = ("ANTHROPIC_", "MODELGEAR_")
NOTICE_WORDS = ("denied", "permission", "not allowed")


@dataclass(frozen=True)
class Helper:
    name: str
    label: str
    company: str
    program: str
    install: str
    rules: str
    sign_in: str = ""  # how to sign in, when it says it is not
    # Runs commands inside its own sandbox whatever it is told, read-only unless it may edit.
    always_sandboxed: bool = False

    def find(self) -> str | None:
        return shutil.which(self.program)


ANTIGRAVITY = Helper(
    name="antigravity",
    label="Antigravity",
    company="Google",
    program="agy",
    install="https://antigravity.google/docs/cli/",
    rules="https://antigravity.google/terms",
    sign_in="run `agy` once and sign in",
)
CODEX = Helper(
    name="codex",
    label="Codex",
    company="OpenAI",
    program="codex",
    install="https://developers.openai.com/codex/cli",
    rules="https://openai.com/policies/terms-of-use/",
    sign_in="run `codex login`",
    always_sandboxed=True,
)
COPILOT = Helper(
    name="copilot",
    label="Copilot",
    company="GitHub",
    program="copilot",
    install="https://docs.github.com/en/copilot/how-tos/copilot-cli",
    rules="https://docs.github.com/en/site-policy/github-terms/github-terms-for-additional-products-and-features",
    sign_in="run `copilot` once and type /login",
)
HELPERS = {helper.name: helper for helper in (ANTIGRAVITY, CODEX, COPILOT)}
AGY = ANTIGRAVITY
# Windows limits a command line to about 32,000 characters; Copilot takes its task on it.
LONGEST_ARGUMENT = 24_000
NPM_SHIM = re.compile(r'"%(?:dp0|~dp0)%\\?([^"%]+\.(?:js|cjs|mjs|exe))"', re.IGNORECASE)


class Unsafe(Exception):
    """The program cannot be started without going through a shell."""


def launch(program: str) -> list[str]:
    """The command that starts a program directly. npm installs Windows programs as .cmd files,
    which run through cmd.exe, where a task's text could be read as commands. So the script the
    .cmd file names is started with node instead."""
    if not program.lower().endswith((".cmd", ".bat")):
        return [program]
    shim = Path(program)
    try:
        named = NPM_SHIM.findall(shim.read_text("utf-8", "replace"))
    except OSError:
        named = []
    scripts = [name for name in named if not name.lower().endswith("node.exe")]
    if not scripts:
        raise Unsafe(f"{shim.name} is a Windows batch file that modelgear cannot read")
    target = shim.parent / scripts[0].replace("\\", "/")
    if target.suffix.lower() == ".exe":
        return [str(target)]
    node = shim.parent / "node.exe"
    node_path = str(node) if node.exists() else shutil.which("node")
    if not node_path or not target.exists():
        raise Unsafe(f"the program that {shim.name} starts was not found")
    return [node_path, str(target)]


def found() -> list[Helper]:
    return [helper for helper in HELPERS.values() if helper.find()]


def allowed(helper: Helper, edits: bool, commands: bool) -> str:
    """What it may do with these settings, in words for both the user and Claude."""
    label = helper.label
    commands = edits and commands
    if helper.always_sandboxed:
        if not edits:
            return (
                f"It can only read the project: {label}'s sandbox is read-only, though it may run "
                "commands that only read."
            )
        return (
            f"It may edit files inside the project and run commands such as builds and tests, "
            f"always inside {label}'s sandbox: the project folder, with no internet."
        )
    if not edits:
        return "It can only read the project: changing files and running commands are refused."
    if not commands:
        return (
            "It may edit files inside the project, but not run commands. A task that needs a "
            "build or test stops without an answer."
        )
    if helper is ANTIGRAVITY:
        return (
            "It may edit files inside the project and run commands such as builds and tests. "
            f"Commands run in {label}'s sandbox, with no internet, and its own checks refuse "
            "risky ones."
        )
    return (
        "It may edit files inside the project and run commands such as builds and tests. "
        f"{label} has no sandbox: commands run on this computer as you."
    )


def copilot_rules(edits: bool, commands: bool) -> list[str]:
    """Copilot's permission options. In a run like this, anything not allowed is refused, and deny
    rules win over any allow rule. It never reaches the internet or GitHub through its tools."""
    allow = ["read", *(["write"] if edits else []), *(["shell"] if edits and commands else [])]
    deny = [
        "url",
        "github",
        *([] if edits else ["write"]),
        *([] if edits and commands else ["shell"]),
    ]
    return [f"--allow-tool={', '.join(allow)}", f"--deny-tool={', '.join(deny)}"]


CODEX_CHANGE = {"add": "create_file", "delete": "delete_file", "update": "edit_file"}


def codex_steps(event: dict) -> tuple[list[dict], str | None]:
    """One of Codex's events as the steps the activity record reads, and what it is doing now."""
    kind = event.get("type")
    item = event.get("item") if isinstance(event.get("item"), dict) else {}
    if kind not in ("item.started", "item.updated", "item.completed"):
        return [], None
    done = kind == "item.completed"
    state = "DONE" if done else "ACTIVE"
    what = item.get("type")
    key = str(item.get("id") or "")
    if what == "agent_message":
        text = str(item.get("text") or "")
        step = {"step_type": "agent_response", "text_delta": text, "state": "DONE"}
        return ([step] if done and text else []), "writing"
    if what == "reasoning":
        return [], "thinking"
    if what == "command_execution":
        info: dict = {"parameters": {"CommandLine": str(item.get("command") or "")}}
        if done:
            info["output"] = str(item.get("aggregated_output") or "")
            code = item.get("exit_code")
            if (isinstance(code, int) and code != 0) or item.get("status") in (
                "failed",
                "declined",
            ):
                info["error"] = (
                    f"exit code {code}" if isinstance(code, int) else str(item["status"])
                )
        return [
            {
                "step_type": "tool",
                "tool_name": "run_command",
                "state": state,
                "step_index": key,
                "tool_info": info,
            }
        ], None
    if what == "file_change":
        changes = item.get("changes") if isinstance(item.get("changes"), list) else []
        steps = [
            {
                "step_type": "tool",
                "tool_name": CODEX_CHANGE.get(change.get("kind"), "edit_file"),
                "state": state,
                "step_index": f"{key}:{i}",
                "tool_info": {"parameters": {"Path": str(change.get("path") or "")}},
            }
            for i, change in enumerate(changes)
            if isinstance(change, dict)
        ]
        return steps, None
    if what == "mcp_tool_call":
        name = f"{item.get('server') or 'mcp'}.{item.get('tool') or 'tool'}"
        return [
            {
                "step_type": "tool",
                "tool_name": name,
                "state": state,
                "step_index": key,
                "tool_info": {"parameters": {}},
            }
        ], None
    if what == "web_search":
        query = str(item.get("query") or "")
        return [
            {
                "step_type": "tool",
                "tool_name": "web_search",
                "state": state,
                "step_index": key,
                "tool_info": {"parameters": {"query": query}},
            }
        ], None
    return [], None


def agy_rules(edits: bool, commands: bool = False) -> list[str]:
    """Antigravity's options for one run.

    `--mode accept-edits` lets it change files inside the project only, and still makes it ask
    before running commands. Nobody can answer in a run like this, so anything it would ask
    about is refused, and Antigravity then gives up on the whole task. `--mode auto` also runs
    commands, inside its sandbox (the project and temporary folders, no network), and lets
    Antigravity's own checks pass only safe, reversible ones outside it; the rest are still
    refused. Its `plan` mode is only an instruction to the model, so it is not used to keep a
    run read-only: deny rules are.
    """
    mode = "auto" if edits and commands else "accept-edits"
    args = ["--mode", mode, "--disable-slash-commands"]
    if not edits:
        rules = own_rules()
        deny = rules.get("deny", [])
        rules["deny"] = deny + [rule for rule in READ_ONLY if rule not in deny]
        args += ["--settings", json.dumps({"permissions": rules})]
    return args


def own_rules() -> dict[str, list]:
    """The user's own Antigravity permission rules, kept in a read-only run's settings."""
    path = Path.home() / ".gemini" / "antigravity-cli" / "settings.json"
    try:
        found = json.loads(path.read_text("utf-8-sig")).get("permissions")
    except (OSError, ValueError, AttributeError):
        return {}
    if not isinstance(found, dict):
        return {}
    return {
        name: [rule for rule in value if isinstance(rule, str)]
        for name, value in found.items()
        if name in ("allow", "ask", "deny") and isinstance(value, list)
    }


def clean_env() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith(PRIVATE)}


@dataclass
class Outcome:
    status: str  # done, failed, timeout or cancelled
    text: str
    seconds: float = 0.0
    tokens: int | None = None
    notices: list[str] = field(default_factory=list)
    record: str = ""  # step by step, what it did


class Job:
    """One task for Antigravity. `run` blocks; `cancel` may be called from any thread."""

    def __init__(
        self,
        helper: Helper,
        program: str,
        task: str,
        folder: Path,
        *,
        edits: bool,
        minutes: float,
        commands: bool = False,
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self.helper, self.program, self.task, self.folder = helper, program, task, folder
        self.edits, self.minutes = edits, minutes
        self.commands = edits and commands
        self.progress = progress or (lambda message: None)
        self._process: subprocess.Popen | None = None
        self._ended: str | None = None
        self._lock = threading.Lock()

    def cancel(self) -> None:
        self._stop("cancelled")

    def _stop(self, why: str) -> None:
        with self._lock:
            if self._ended:
                return
            self._ended = why
            process = self._process
        if process:
            kill_tree(process)

    def command(self) -> list[str]:
        start = launch(self.program)
        if self.helper is CODEX:
            sandbox = "workspace-write" if self.edits else "read-only"
            # "-": the task is read from standard input.
            return [*start, "exec", "--json", "--skip-git-repo-check", "--sandbox", sandbox, "-"]
        if self.helper is COPILOT:
            return [
                *start,
                "-p",
                self.task,
                "-s",
                "--no-ask-user",
                "--no-auto-update",
                *copilot_rules(self.edits, self.commands),
            ]
        return [
            *start,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            *agy_rules(self.edits, self.commands),
        ]

    def given(self) -> bytes:
        """What goes in on standard input: the task, as data, so no part of it is an option."""
        if self.helper is CODEX:
            return self.task.encode()
        if self.helper is COPILOT:
            return b""  # it takes the task as the value of -p
        return (json.dumps({"event": "user", "message": {"content": self.task}}) + "\n").encode()

    def run(self) -> Outcome:
        started = time.monotonic()
        label = self.helper.label
        # Recorded before the helper starts, so every change it makes can be shown.
        activity = Activity(self.folder)
        if self.helper is COPILOT and len(self.task) > LONGEST_ARGUMENT:
            activity.discard()
            return Outcome("failed", f"The task is too long for {label}. Shorten it.")
        try:
            command = self.command()
        except Unsafe as error:
            activity.discard()
            return Outcome("failed", f"{label} was not started: {error}.")
        with self._lock:
            if self._ended:
                activity.discard()
                return Outcome(self._ended, f"{label} was not started.")
            try:
                process = subprocess.Popen(  # noqa: S603 - the user's own program, no shell
                    command,
                    cwd=self.folder,
                    env=clean_env(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    **detached(),
                )
            except OSError as error:
                activity.discard()
                return Outcome("failed", f"{label} could not be started: {error}")
            self._process = process
        timer = threading.Timer(self.minutes * 60, self._stop, ("timeout",))
        timer.daemon = True
        timer.start()
        errors: deque[str] = deque(maxlen=60)
        reader = threading.Thread(target=read_lines, args=(process.stderr, errors), daemon=True)
        reader.start()

        try:
            assert process.stdin is not None  # noqa: S101 - set by Popen above
            process.stdin.write(self.given())
            process.stdin.close()
        except OSError:
            pass

        result, said = None, []
        assert process.stdout is not None  # noqa: S101 - set by Popen above
        for raw in process.stdout:
            if self.helper is COPILOT:
                if not said:
                    self.progress(f"{label} is writing")
                said.append(decode(raw))
                continue
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
                continue
            if self.helper is CODEX:
                result = self.codex_event(event, result, activity)
                continue
            if event.get("event") == "result" and isinstance(event.get("result"), dict):
                result = event["result"]
            elif event.get("event") == "step_update" and isinstance(event.get("step_update"), dict):
                step = event["step_update"]
                if step.get("step_type") == "agent_response" and step.get("text_delta"):
                    said.append(str(step["text_delta"]))
                if doing := activity.feed(step):
                    self.progress(f"{label} is {doing}")
                elif step.get("state") == "ACTIVE" and step.get("step_type") == "agent_response":
                    self.progress(f"{label} is writing")
        process.wait()
        timer.cancel()
        reader.join(5)
        activity.finish()
        with self._lock:
            ended = self._ended
            self._ended = self._ended or "ended"
        if self.helper is AGY:
            outcome = self.judge(ended, result, said, list(errors), process.returncode)
        else:
            outcome = self.judge_plain(ended, result, said, list(errors), process.returncode)
        outcome.seconds = round(time.monotonic() - started, 1)
        usage = (result or {}).get("usage")
        thinking = usage.get("thinking_tokens") if isinstance(usage, dict) else None
        replied = str((result or {}).get("response") or "").strip() or outcome.text
        outcome.record = activity.report(
            label, replied, thinking if isinstance(thinking, int) else None
        )
        return outcome

    def codex_event(self, event: dict, result: dict | None, activity: Activity) -> dict:
        """Follow one of Codex's events. Returns what is known of its result so far."""
        result = result or {"said": [], "usage": {}, "problem": None}
        steps, doing = codex_steps(event)
        for step in steps:
            if step.get("step_type") == "agent_response":
                result["said"].append(step["text_delta"])
            if now := activity.feed(step):
                self.progress(f"{self.helper.label} is {now}")
        if doing and not steps:
            self.progress(f"{self.helper.label} is {doing}")
        kind = event.get("type")
        if kind == "turn.completed" and isinstance(event.get("usage"), dict):
            usage = event["usage"]
            numbers = [usage.get(k) for k in ("input_tokens", "output_tokens")]
            result["usage"] = {
                "total_tokens": sum(n for n in numbers if isinstance(n, int)) or None,
                "thinking_tokens": usage.get("reasoning_output_tokens"),
            }
        elif kind in ("turn.failed", "error"):
            problem = event.get("error") if isinstance(event.get("error"), dict) else event
            result["problem"] = str(problem.get("message") or "it reported an error")[:600]
        return result

    def judge_plain(
        self, ended: str | None, result: dict | None, said: list[str], errors: list[str], code: int
    ) -> Outcome:
        """Codex and Copilot: an answer, or why there is none."""
        label = self.helper.label
        notices = [line[:300] for line in errors if any(w in line.lower() for w in NOTICE_WORDS)]
        if ended == "timeout":
            minutes = f"{self.minutes:g} minute{'s' if self.minutes != 1 else ''}"
            return Outcome(
                "timeout", f"{label} did not finish within {minutes}, so it was stopped."
            )
        if ended == "cancelled":
            return Outcome("cancelled", f"{label} was stopped because the task was cancelled.")
        result = result or {}
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        tokens = usage.get("total_tokens") if isinstance(usage.get("total_tokens"), int) else None
        messages = result.get("said") or []
        text = (messages[-1] if messages else "".join(said)).replace("\r\n", "\n").strip()
        last = " ".join(line.strip() for line in errors[-6:] if line.strip())
        if result.get("problem") or (code != 0 and not text):
            why = result.get("problem") or last
            if any(w in why.lower() for w in ("auth", "sign in", "login", "logged in", "token")):
                return Outcome(
                    "failed",
                    f"{label} is not signed in. Open a terminal, {self.helper.sign_in}, then ask "
                    "again.",
                )
            said_why = f": {why[:600]}" if why else f" (exit code {code})"
            return Outcome(
                "failed", f"{label} stopped{said_why}", tokens=tokens, notices=notices[:5]
            )
        if not text:
            return Outcome("failed", f"{label} finished without writing an answer.", tokens=tokens)
        return Outcome("done", text, tokens=tokens, notices=notices[:5])

    def judge(
        self, ended: str | None, result: dict | None, said: list[str], errors: list[str], code: int
    ) -> Outcome:
        label = self.helper.label
        notices = [line[:300] for line in errors if any(w in line.lower() for w in NOTICE_WORDS)]
        notices = notices[:5]
        if ended == "timeout":
            minutes = f"{self.minutes:g} minute{'s' if self.minutes != 1 else ''}"
            return Outcome(
                "timeout", f"{label} did not finish within {minutes}, so it was stopped."
            )
        if ended == "cancelled":
            return Outcome("cancelled", f"{label} was stopped because the task was cancelled.")
        if result is not None:
            usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
            tokens = usage.get("total_tokens")
            tokens = tokens if isinstance(tokens, int) else None
            refused = result.get("denied_actions")
            refused = [
                str(item.get("action") or item.get("display_name"))
                for item in (refused if isinstance(refused, list) else [])
                if isinstance(item, dict)
            ]
            if result.get("status") == "SUCCESS":
                text = str(result.get("response") or "".join(said)).strip()
                if text and not refused:
                    return Outcome("done", text, tokens=tokens, notices=notices)
                # A refused action ends Antigravity's whole run, before it has finished.
                stopped = self.gave_up(notices, refused)
                if text:
                    stopped += f"\n\nWhat it wrote before it stopped:\n{text}"
                return Outcome("failed", stopped, tokens=tokens, notices=notices)
            problem = result.get("error") or f"it ended with status {result.get('status')}"
            return Outcome("failed", f"{label} stopped: {problem}", tokens=tokens, notices=notices)
        last = " ".join(line.strip() for line in errors[-6:] if line.strip())
        if "auth" in last.lower() or "sign in" in last.lower() or "login" in last.lower():
            return Outcome(
                "failed",
                f"{label} is not signed in. Open a terminal, run `{self.helper.program}` once and "
                "sign in, then ask again.",
            )
        why = f" Its last message: {last[:600]}" if last else ""
        return Outcome("failed", f"{label} ended without an answer (exit code {code}).{why}")

    def gave_up(self, notices: list[str], refused: list[str] = ()) -> str:
        label = self.helper.label
        said = [*notices, *refused]
        if not any("command" in line.lower() for line in said):
            if refused:
                return f"{label} stopped early: it was refused {', '.join(refused)}."
            return f"{label} finished without writing an answer."
        if not self.edits:
            how = "Ask again with can_edit, if the user wants it to make changes."
        elif not self.commands:
            how = (
                "Running commands is turned off for it. The user can turn on Can run commands "
                f"for {label} in modelgear's control page, under Providers. Otherwise split the "
                "task so it only edits files, and run the commands here afterwards."
            )
        else:
            how = (
                f"{label}'s own checks refused that command. Run it here, or the user can allow "
                f"it with a rule in {label}'s own settings."
            )
        return (
            f"{label} stopped without an answer: it needed to run a command it may not run. {how}"
        )


def read_lines(stream, into: deque[str]) -> None:
    for raw in stream:
        into.append(decode(raw).rstrip())


def decode(raw: bytes) -> str:
    """Messages are UTF-8, but on Windows some arrive in the system's own encoding."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode(locale.getpreferredencoding(False), "replace")


def detached() -> dict:
    """Start the helper in its own process group, so stopping it also stops what it started."""
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        return {"creationflags": flags}
    return {"start_new_session": True}


def kill_tree(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    if os.name == "nt":
        taskkill = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "taskkill.exe"
        try:
            subprocess.run(  # noqa: S603 - fixed program and arguments
                [str(taskkill), "/F", "/T", "/PID", str(process.pid)],
                capture_output=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            pass
        if process.poll() is None:
            process.kill()
        return
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except OSError:
        process.kill()


def record(helper: Helper, edits: bool, outcome: Outcome) -> None:
    """Keep when it ran and how it went. What was asked and answered is never saved."""
    try:
        db = connect(home() / "modelgear.db")
        try:
            with db:
                db.execute(
                    "INSERT INTO helper_runs (at, helper, edits, status, seconds, tokens)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (
                        time.time(),
                        helper.name,
                        int(edits),
                        outcome.status,
                        outcome.seconds,
                        outcome.tokens,
                    ),
                )
        finally:
            db.close()
    except (sqlite3.Error, OSError):
        pass
