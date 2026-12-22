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

    def find(self) -> str | None:
        return shutil.which(self.program)


ANTIGRAVITY = Helper(
    name="antigravity",
    label="Antigravity",
    company="Google",
    program="agy",
    install="https://antigravity.google/docs/cli/",
    rules="https://antigravity.google/terms",
)
HELPERS = {helper.name: helper for helper in (ANTIGRAVITY,)}


def found() -> list[Helper]:
    return [helper for helper in HELPERS.values() if helper.find()]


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
        return [
            self.program,
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            *agy_rules(self.edits, self.commands),
        ]

    def run(self) -> Outcome:
        started = time.monotonic()
        label = self.helper.label
        # Recorded before the helper starts, so every change it makes can be shown.
        activity = Activity(self.folder)
        with self._lock:
            if self._ended:
                activity.discard()
                return Outcome(self._ended, f"{label} was not started.")
            try:
                process = subprocess.Popen(  # noqa: S603 - the user's own agy, no shell
                    self.command(),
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

        # The task goes in as data on standard input, so no part of it is read as an option.
        line = json.dumps({"event": "user", "message": {"content": self.task}}) + "\n"
        try:
            assert process.stdin is not None  # noqa: S101 - set by Popen above
            process.stdin.write(line.encode())
            process.stdin.close()
        except OSError:
            pass

        result, said = None, []
        assert process.stdout is not None  # noqa: S101 - set by Popen above
        for raw in process.stdout:
            try:
                event = json.loads(raw)
            except ValueError:
                continue
            if not isinstance(event, dict):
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
        outcome = self.judge(ended, result, said, list(errors), process.returncode)
        outcome.seconds = round(time.monotonic() - started, 1)
        usage = (result or {}).get("usage")
        thinking = usage.get("thinking_tokens") if isinstance(usage, dict) else None
        replied = str((result or {}).get("response") or "").strip() or outcome.text
        outcome.record = activity.report(
            label, replied, thinking if isinstance(thinking, int) else None
        )
        return outcome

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
