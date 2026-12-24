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
import queue
import re
import shutil
import signal
import sqlite3
import subprocess
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator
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
    has_effort: bool = False  # can be told how long to think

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
    has_effort=True,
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


# Without this, Codex has given up on a whole task over one blocked command, and over the minutes
# its own sandbox needs the first time it may write in a folder on Windows.
CODEX_NOTE = (
    "About this run: you are working unattended, so nobody can approve anything or answer "
    "questions. Stay inside the sandbox. If a command is blocked, do the step another way, and "
    "change files with your file-editing tool. Do the whole task before you answer: reading files "
    "is not progress by itself. The first command can take up to 10 minutes to return while the "
    "sandbox is being set up: keep waiting for it."
)
# How Codex must answer, so it is known whether the work is finished.
CODEX_REPORT = Path(__file__).with_name("codex_report.json")
CODEX_ANSWER = (
    "In `answer`, write the full report for the whole task, not only for this step. List in "
    "`remaining` every part that is still not done, and in `blocked` what cannot be done here."
)
CODEX_CONTINUE = (
    "The task is not finished. You said this is left:\n{left}\n\nDo it now, all of it, before you "
    "answer. " + CODEX_ANSWER
)
CODEX_CHECK = (
    "Before this counts as finished, check it. Go through the original task from the start, item "
    "by item, and compare each one with what is really in the files: every file, function, route, "
    "name and value it asks for, spelled as the task spells it. Fix what is missing or different "
    "now. If all of it is right, change nothing. " + CODEX_ANSWER
)
SIGN_IN_WORDS = ("auth", "sign in", "login", "logged in", "access token", "refresh token")
TURNS = 15  # the most times Codex is asked to go on with one task
STUCK = 3  # stop after this many turns in a row that got nothing done
WRONG_MODEL = re.compile(r"\bmodel\b.*(not supported|not allowed|not available|not exist)", re.I)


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
    status: str  # done, unfinished, failed, timeout or cancelled
    text: str
    seconds: float = 0.0
    tokens: int | None = None
    notices: list[str] = field(default_factory=list)
    record: str = ""  # step by step, what it did


@dataclass
class Report:
    """What Codex says about its work so far."""

    answer: str
    remaining: list[str]
    blocked: list[str]


def read_report(text: str) -> Report | None:
    try:
        data = json.loads(text)
    except ValueError:
        return None
    if not isinstance(data, dict) or not isinstance(data.get("answer"), str):
        return None

    def items(name: str) -> list[str]:
        found = data.get(name)
        return [str(i).strip()[:400] for i in found if str(i).strip()] if found else []

    return Report(data["answer"].strip(), items("remaining"), items("blocked"))


def bullets(items: list[str]) -> str:
    return "\n".join(f"- {item}" for item in items)


@dataclass
class Turn:
    """One start of the helper's program: what it reported, printed and ended with."""

    result: dict | None
    said: list[str]
    errors: list[str]
    code: int


class Job:
    """One task for a helper. `run` blocks; `cancel` may be called from any thread."""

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
        effort: str = "own",
        progress: Callable[[str], None] | None = None,
    ) -> None:
        self.helper, self.program, self.task, self.folder = helper, program, task, folder
        self.effort = effort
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

    def command(self, thread: str | None = None) -> list[str]:
        """How to start the helper. With `thread`, Codex goes on with that session."""
        start = launch(self.program)
        if self.helper is CODEX:
            sandbox = "workspace-write" if self.edits else "read-only"
            # Never ask for approval: nobody is there to give it, so asking to leave the sandbox
            # only ends the work. The sandbox stays; what it blocks is reported back to Codex.
            options = ["--json", "--skip-git-repo-check", "-c", 'approval_policy="never"']
            # Set as a setting, and on every turn: a session that goes on forgets its sandbox.
            options += ["-c", f'sandbox_mode="{sandbox}"']
            if self.effort != "own":
                options += ["-c", f'model_reasoning_effort="{self.effort}"']
            options += ["--output-schema", str(CODEX_REPORT)]
            # "-": the task is read from standard input.
            if thread:
                return [*start, "exec", "resume", *options, thread, "-"]
            return [*start, "exec", *options, "-"]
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
            return f"{self.task}\n\n{CODEX_NOTE} {CODEX_ANSWER}".encode()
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
        timer = threading.Timer(self.minutes * 60, self._stop, ("timeout",))
        timer.daemon = True
        timer.start()
        try:
            if self.helper is CODEX:
                outcome, result = self.codex(activity)
            else:
                turn = self.turn(self.command, self.given(), activity)
                outcome, result = self.judged(turn), getattr(turn, "result", None)
        finally:
            timer.cancel()
            with self._lock:
                self._ended = self._ended or "ended"
        if self._process is None:  # it never started, so there is nothing to show
            activity.discard()
            return outcome
        activity.finish()
        outcome.seconds = round(time.monotonic() - started, 1)
        usage = (result or {}).get("usage")
        thinking = usage.get("thinking_tokens") if isinstance(usage, dict) else None
        replied = str((result or {}).get("response") or "").strip() or outcome.text
        outcome.record = activity.report(
            label, replied, thinking if isinstance(thinking, int) else None
        )
        return outcome

    def judged(self, turn: Turn | Outcome) -> Outcome:
        if isinstance(turn, Outcome):
            return turn
        judge = self.judge if self.helper is AGY else self.judge_plain
        return judge(self._ended, turn.result, turn.said, turn.errors, turn.code)

    def codex(self, activity: Activity) -> tuple[Outcome, dict | None]:
        """Codex often ends its turn with work left, and sometimes says it is done when it is
        not. So it goes on, in the same session, until nothing is left and, for changes to
        files, until a check of its own work against the task changes nothing more."""
        label = self.helper.label
        report: Report | None = None
        result: dict | None = None
        thread, given, idle, checking = None, self.given(), 0, False
        for number in range(1, TURNS + 1):
            turn = self.turn(lambda t=thread: self.command(t), given, activity)
            outcome = self.judged(turn)
            if isinstance(turn, Turn) and turn.result:
                # Codex counts a whole session, so the last count is the total.
                usage = turn.result["usage"] or (result or {}).get("usage") or {}
                result = {**turn.result, "usage": usage}
            tokens = ((result or {}).get("usage") or {}).get("total_tokens")
            if outcome.status != "done":
                if report:  # it got somewhere before this
                    outcome.text += f"\n\nBefore that, it reported:\n{report.answer}"
                    if report.remaining:
                        outcome.text += f"\n\nStill to do then:\n{bullets(report.remaining)}"
                outcome.tokens = tokens
                return outcome, result
            latest = read_report(outcome.text)
            if latest is None:  # not in the form asked for: take it as it is
                outcome.tokens = tokens
                return outcome, result
            before = report.remaining if report else None
            report, thread = latest, result.get("thread") or thread
            worked = result["edited"] if self.edits else result["steps"]
            # It may also write files with commands, which shows only in what it says is left.
            idle = 0 if worked or report.remaining != before else idle + 1
            if not thread or number == TURNS or (report.remaining and idle >= STUCK):
                break
            if report.remaining:
                left = len(report.remaining)
                self.progress(f"{label} is going on: {left} part{'s' if left != 1 else ''} left")
                given, checking = CODEX_CONTINUE.format(left=bullets(report.remaining)), False
            elif self.edits and (worked or not checking) and not self.untouched(result, number):
                self.progress(f"{label} is checking its work against the task")
                given, checking = CODEX_CHECK, True
            else:
                break
            activity.feed(
                {"step_type": "agent_response", "text_delta": report.answer, "state": "DONE"}
            )
            given = given.encode()
        return self.finished(report, outcome, tokens), result

    @staticmethod
    def untouched(result: dict, number: int) -> bool:
        """A first turn that needed no tools at all, such as answering a question."""
        return number == 1 and not result["steps"]

    def finished(self, report: Report, outcome: Outcome, tokens: int | None) -> Outcome:
        text = report.answer or f"{self.helper.label} gave no report."
        if report.blocked:
            text = f"Could not be done here:\n{bullets(report.blocked)}\n\n{text}"
        if report.remaining:
            text = f"Not finished. Still to do:\n{bullets(report.remaining)}\n\n{text}"
        status = "unfinished" if report.remaining or report.blocked else "done"
        return Outcome(status, text, tokens=tokens, notices=outcome.notices)

    def turn(
        self, command: Callable[[], list[str]], given: bytes, activity: Activity
    ) -> Turn | Outcome:
        """Start the program once and follow it to its end. An Outcome if it did not start."""
        label = self.helper.label
        try:
            arguments = command()
        except Unsafe as error:
            return Outcome("failed", f"{label} was not started: {error}.")
        with self._lock:
            if self._ended:
                if self._process:  # stopped between two turns
                    return self.stopped(self._ended)
                return Outcome(self._ended, f"{label} was not started.")
            try:
                process = subprocess.Popen(  # noqa: S603 - the user's own program, no shell
                    arguments,
                    cwd=self.folder,
                    env=clean_env(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    **detached(),
                )
            except OSError as error:
                return Outcome("failed", f"{label} could not be started: {error}")
            self._process = process
        errors: deque[str] = deque(maxlen=60)
        reader = threading.Thread(target=read_lines, args=(process.stderr, errors), daemon=True)
        reader.start()

        try:
            assert process.stdin is not None  # noqa: S101 - set by Popen above
            process.stdin.write(given)
            process.stdin.close()
        except OSError:
            pass

        result, said = None, []
        for raw in output(process):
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
        reader.join(1)
        activity.open.clear()  # step numbers start again in the next turn
        return Turn(result, said, list(errors), process.returncode)

    def stopped(self, why: str) -> Outcome:
        label = self.helper.label
        if why == "timeout":
            minutes = f"{self.minutes:g} minute{'s' if self.minutes != 1 else ''}"
            return Outcome(
                "timeout", f"{label} did not finish within {minutes}, so it was stopped."
            )
        return Outcome("cancelled", f"{label} was stopped because the task was cancelled.")

    def codex_event(self, event: dict, result: dict | None, activity: Activity) -> dict:
        """Follow one of Codex's events. Returns what is known of its result so far."""
        result = result or {
            "said": [],
            "usage": {},
            "problem": None,
            "thread": None,
            "steps": 0,  # tools used
            "edited": 0,  # files changed with its editing tool
        }
        steps, doing = codex_steps(event)
        for step in steps:
            if step.get("step_type") == "agent_response":
                result["said"].append(step["text_delta"])
                if read_report(step["text_delta"]):
                    continue  # its answer, shown as one
            elif step.get("state") == "DONE":
                result["steps"] += 1
                result["edited"] += step["tool_name"] in CODEX_CHANGE.values()
            if now := activity.feed(step):
                self.progress(f"{self.helper.label} is {now}")
        if doing and not steps:
            self.progress(f"{self.helper.label} is {doing}")
        kind = event.get("type")
        if kind == "thread.started" and isinstance(event.get("thread_id"), str):
            result["thread"] = event["thread_id"]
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
        if ended in ("timeout", "cancelled"):
            return self.stopped(ended)
        result = result or {}
        usage = result.get("usage") if isinstance(result.get("usage"), dict) else {}
        tokens = usage.get("total_tokens") if isinstance(usage.get("total_tokens"), int) else None
        messages = result.get("said") or []
        text = (messages[-1] if messages else "".join(said)).replace("\r\n", "\n").strip()
        last = " ".join(line.strip() for line in errors[-6:] if line.strip())
        if result.get("problem") or (code != 0 and not text):
            why = result.get("problem") or last
            if any(w in why.lower() for w in SIGN_IN_WORDS):
                return Outcome(
                    "failed",
                    f"{label} is not signed in. Open a terminal, {self.helper.sign_in}, then ask "
                    "again.",
                )
            said_why = f": {why[:600]}" if why else f" (exit code {code})"
            if self.helper is CODEX and WRONG_MODEL.search(why):
                said_why += (
                    "\nThat model is set by the `model` line in ~/.codex/config.toml. Delete the "
                    "line and Codex uses the current default for this plan, also when models "
                    "change. Or run `codex` and type /model to choose one."
                )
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
        if ended in ("timeout", "cancelled"):
            return self.stopped(ended)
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


def output(process: subprocess.Popen) -> Iterator[bytes]:
    """The lines a helper prints, until it exits. Not until its output closes: Codex leaves a
    setup program behind on Windows that holds the output open for minutes after Codex is done,
    and that survives stopping Codex."""
    lines: queue.Queue[bytes | None] = queue.Queue()

    def read() -> None:
        try:
            for raw in process.stdout or ():
                lines.put(raw)
        finally:
            lines.put(None)

    threading.Thread(target=read, daemon=True).start()
    while True:
        exited = process.poll() is not None  # checked first, so its last lines are still read
        try:
            raw = lines.get(timeout=1)
        except queue.Empty:
            if exited:
                return
            continue
        if raw is None:
            return
        yield raw


def read_lines(stream, into: deque[str]) -> None:
    for raw in stream:
        into.append(decode(raw).rstrip())


def decode(raw: bytes) -> str:
    """Messages are UTF-8, but on Windows some arrive in the system's own encoding."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        own = locale.getpreferredencoding(False)
        if own.lower().replace("-", "") == "utf8":
            own = "cp1252"  # what such text most likely is when the system's own is UTF-8
        return raw.decode(own, "replace")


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
