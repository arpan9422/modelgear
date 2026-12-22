"""The tool server Claude Code starts by itself, so it can hand a whole task to a helper.

It speaks MCP over standard input and output, one JSON message per line, and covers only what
Claude Code needs: listing tools, calling one, cancelling a call, and ping. Nothing here ever
answers Claude Code's own model requests: helpers are tools, never models.
"""

from __future__ import annotations

import json
import logging
import os
import sys
import threading
import time
from pathlib import Path
from typing import BinaryIO

from modelgear import __version__
from modelgear.config import ConfigError, HelperSettings, load_config
from modelgear.helpers import HELPERS, Helper, Job, Outcome, record

log = logging.getLogger("modelgear")

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
PROGRESS_EVERY = 1.0  # seconds between progress messages
STILL_WORKING = 60.0  # a sign of life when the helper is quiet, so the call is not dropped


class Server:
    def __init__(self, out: BinaryIO, folder: Path | None = None) -> None:
        self.out = out
        self.folder = folder or Path(os.environ.get("CLAUDE_PROJECT_DIR") or os.getcwd())
        self.jobs: dict[object, Job] = {}
        self.busy: set[str] = set()
        self._lock = threading.Lock()
        self._threads: list[threading.Thread] = []

    def send(self, message: dict) -> None:
        data = json.dumps({"jsonrpc": "2.0", **message}, ensure_ascii=False).encode() + b"\n"
        with self._lock:
            self.out.write(data)
            self.out.flush()

    def reply(self, id: object, result: dict) -> None:
        self.send({"id": id, "result": result})

    def fail(self, id: object, code: int, message: str) -> None:
        self.send({"id": id, "error": {"code": code, "message": message}})

    def serve(self, lines) -> None:
        for raw in lines:
            if not raw.strip():
                continue
            try:
                message = json.loads(raw)
            except ValueError:
                self.fail(None, -32700, "Not valid JSON.")
                continue
            if isinstance(message, dict):
                self.handle(message)
        # Claude Code closed the connection: nothing will read the answers any more.
        for job in list(self.jobs.values()):
            job.cancel()
        for thread in self._threads:
            thread.join(30)

    def handle(self, message: dict) -> None:
        method, id = message.get("method"), message.get("id")
        params = message.get("params") if isinstance(message.get("params"), dict) else {}
        if method == "initialize":
            asked = params.get("protocolVersion")
            self.reply(
                id,
                {
                    "protocolVersion": asked if asked in VERSIONS else VERSIONS[0],
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "modelgear", "version": __version__},
                },
            )
        elif method == "tools/list":
            self.reply(id, {"tools": self.tools()})
        elif method == "tools/call":
            thread = threading.Thread(target=self.call, args=(id, params), daemon=True)
            self._threads = [t for t in self._threads if t.is_alive()] + [thread]
            thread.start()
        elif method == "notifications/cancelled":
            job = self.jobs.get(params.get("requestId"))
            if job:
                job.cancel()
        elif method == "ping":
            self.reply(id, {})
        elif id is not None and isinstance(method, str):
            self.fail(id, -32601, f"modelgear does not offer {method}.")

    def settings(self, name: str) -> HelperSettings:
        try:
            return load_config().helpers.get(name) or HelperSettings()
        except ConfigError:
            return HelperSettings()

    def tools(self) -> list[dict]:
        return [
            tool(helper, self.settings(name)) for name, helper in HELPERS.items() if helper.find()
        ]

    def call(self, id: object, params: dict) -> None:
        name = params.get("name")
        arguments = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        helper = HELPERS.get(name) if isinstance(name, str) else None
        if helper is None:
            self.fail(id, -32602, f"There is no tool called {name}.")
            return
        outcome = self.run(id, helper, arguments, params.get("_meta"))
        if outcome.status == "cancelled":
            return  # Claude Code no longer waits for this answer
        self.reply(
            id,
            {
                "content": [{"type": "text", "text": answer(helper, outcome)}],
                "isError": outcome.status != "done",
            },
        )

    def run(self, id: object, helper: Helper, arguments: dict, meta: object) -> Outcome:
        task = arguments.get("task")
        if not isinstance(task, str) or not task.strip():
            return Outcome("refused", "Write the task for the helper in `task`.")
        edits = arguments.get("can_edit") is True
        settings = self.settings(helper.name)
        if edits and not settings.edits:
            return Outcome(
                "refused",
                f"Changing files is turned off for {helper.label}. The user can turn it on in "
                "modelgear's control page, under Providers. Ask again without can_edit to have "
                f"{helper.label} only read the project.",
            )
        program = helper.find()
        if not program:
            return Outcome(
                "refused",
                f"{helper.label}'s command-line tool ({helper.program}) is not installed. "
                f"Install it from {helper.install}, then sign in by running {helper.program} once.",
            )
        with self._lock:
            if helper.name in self.busy:
                return Outcome(
                    "refused",
                    f"{helper.label} is already working on a task from this session. "
                    "Wait for it to finish, then ask again.",
                )
            self.busy.add(helper.name)
        token = meta.get("progressToken") if isinstance(meta, dict) else None
        report = Progress(self, token)
        job = Job(
            helper,
            program,
            task,
            self.folder,
            edits=edits,
            commands=settings.commands,
            minutes=settings.minutes,
            progress=report,
        )
        self.jobs[id] = job
        report.start(helper.label)
        try:
            outcome = job.run()
        finally:
            report.stop()
            self.jobs.pop(id, None)
            with self._lock:
                self.busy.discard(helper.name)
        record(helper, edits, outcome)
        return outcome


class Progress:
    """Tells Claude Code what the helper is doing, and that it is still alive."""

    def __init__(self, server: Server, token: object) -> None:
        self.server, self.token = server, token
        self.count, self.last, self.said = 0, 0.0, ""
        self.done = threading.Event()
        self.started = time.monotonic()

    def __call__(self, message: str, *, force: bool = False) -> None:
        if self.token is None or self.done.is_set():
            return
        now = time.monotonic()
        if not force and message == self.said and now - self.last < PROGRESS_EVERY:
            return  # each new step is shown; the same message is not repeated too often
        self.said = message
        self.count += 1
        self.last = now
        self.server.send(
            {
                "method": "notifications/progress",
                "params": {"progressToken": self.token, "progress": self.count, "message": message},
            }
        )

    def start(self, label: str) -> None:
        self(f"{label} has started", force=True)
        if self.token is not None:
            threading.Thread(target=self._beat, args=(label,), daemon=True).start()

    def _beat(self, label: str) -> None:
        while not self.done.wait(STILL_WORKING):
            if time.monotonic() - self.last >= STILL_WORKING:
                minutes = int((time.monotonic() - self.started) // 60)
                self(f"{label} is still working ({minutes} min)", force=True)

    def stop(self) -> None:
        self.done.set()


def tool(helper: Helper, settings: HelperSettings) -> dict:
    label = helper.label
    if settings.edits and settings.commands:
        edits = (
            "With can_edit it may change files inside the project and run commands, such as "
            f"builds and tests. Commands run in {label}'s sandbox (the project, no internet); its "
            "own checks refuse risky ones."
        )
    elif settings.edits:
        edits = (
            "With can_edit it may change files inside the project, but running commands is "
            "turned off: a task that needs a command stops without an answer. For those, have it "
            "only edit files and run builds or tests here afterwards."
        )
    else:
        edits = "Changing files is turned off in modelgear's settings, so it can only read."
    return {
        "name": helper.name,
        "title": f"Ask {label}",
        "description": (
            f"Hands a whole task to {helper.company} {label}, which works on it in this project "
            f"folder with its own models and tools, then returns its answer. It uses the user's "
            f"own {label} plan, not this conversation's model. It cannot see this conversation, "
            "so write a complete task: the goal, the files involved and what to report back. "
            f"It can read the project. {edits} A task can take several minutes. Use it when the "
            f"user asks for {label}, or for a self-contained investigation or second opinion."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": f"The complete task for {label}."},
                "can_edit": {
                    "type": "boolean",
                    "default": False,
                    "description": "Let it change files in the project. Only when the user "
                    "asked for changes.",
                },
            },
            "required": ["task"],
            "additionalProperties": False,
        },
        "annotations": {
            "title": f"Ask {label}",
            "readOnlyHint": False,
            "destructiveHint": False,
            "openWorldHint": True,
        },
    }


def answer(helper: Helper, outcome: Outcome) -> str:
    text = outcome.text
    if outcome.notices:
        text += "\n\nRefused during this run:\n" + "\n".join(f"- {n}" for n in outcome.notices)
    if outcome.record:
        text += "\n\n" + outcome.record
    if outcome.status in ("done", "failed", "timeout") and outcome.seconds:
        used = f" and used {outcome.tokens:,} tokens" if outcome.tokens else ""
        text += (
            f"\n\n({helper.label} took {outcome.seconds:g} s{used}, "
            f"on the user's {helper.label} plan.)"
        )
    return text


def main() -> None:
    logging.basicConfig(stream=sys.stderr, level=logging.WARNING)
    Server(sys.stdout.buffer).serve(sys.stdin.buffer)
