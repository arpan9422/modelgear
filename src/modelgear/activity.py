"""A step-by-step record of what a helper did, for Claude Code to show and read.

Antigravity reports its text, each tool it uses with its inputs, and each tool's result. For an
edit it names only the file, and it often changes the file before its message arrives here. So
in a git project the whole folder is recorded before the run, in a temporary git index that
leaves the user's own staging area and files alone, and compared with the folder afterwards.
Outside git, a file is copied as soon as an edit to it is announced, which can come too late.

Antigravity does not report its thinking, only how many tokens it took. Nothing here is saved:
the record goes back to Claude Code with the answer.
"""

from __future__ import annotations

import difflib
import os
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

LARGEST_FILE = 1_000_000  # bytes; bigger files are not compared outside git
DIFF_LINES = 150  # per file
OUTPUT_LINES = 40  # of a command's output, from the end
OUTPUT_CHARS = 4_000
LOG_CHARS = 40_000  # the whole record; Claude Code keeps longer results in a file
GIT_SECONDS = 60

# Antigravity's sandbox cannot load a PowerShell profile, and every command's output then begins
# with the same error. It says nothing about the command, so it is left out.
PROFILE_ERROR = re.compile(
    r"Access is denied\n(?:At line:1 char:1\n)?\+ \. '[^'\n]*profile\.ps1'\n(?:.*\n){0,6}?"
    r".*FullyQualifiedErrorId : [^\n]*UnauthorizedAccessException\n(?:[ \t]*\n)?"
)

READING = ("read", "view", "open", "cat")
EDITING = ("edit", "replace", "write", "create", "delete", "remove", "move", "rename", "patch")
SEARCHING = ("search", "grep", "find", "list", "glob", "codesearch")


def kind(tool: str) -> str:
    name = tool.lower()
    if "command" in name or name in ("bash", "shell", "terminal"):
        return "command"
    for label, words in (("edit", EDITING), ("read", READING), ("search", SEARCHING)):
        if any(word in name for word in words):
            return label
    return "other"


@dataclass
class Step:
    tool: str
    params: dict
    target: str | None
    output: str = ""
    error: str = ""
    seconds: float | None = None
    before: bytes | None = None  # outside git only
    existed: bool = False


@dataclass
class Change:
    path: str
    state: str = "changed"  # changed, new, deleted, binary or unknown
    added: int = 0
    removed: int = 0
    diff: list[str] = field(default_factory=list)

    def counts(self) -> str:
        if self.state == "new":
            return f"(new, {self.added} line{'s' if self.added != 1 else ''})"
        if self.state == "deleted":
            return "(deleted)"
        if self.state == "binary":
            return "(changed, not text)"
        if self.state == "unknown":
            return "(changed; the change could not be worked out)"
        return f"(+{self.added} -{self.removed})"


class Baseline:
    """The project folder as it was before the run, kept in a temporary git index."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self.git = shutil.which("git")
        self.top: Path | None = None
        self.index: Path | None = None
        self.start: str | None = None
        if not self.git:
            return
        top = self.run("rev-parse", "--show-toplevel", where=folder)
        real = self.run("rev-parse", "--git-path", "index", where=folder)
        if not top or not real:
            return
        self.top = Path(top).resolve()
        handle, name = tempfile.mkstemp(prefix="modelgear-index-")
        os.close(handle)
        self.index = Path(name)
        real_index = Path(real) if Path(real).is_absolute() else folder / real
        try:
            # A copy of the real index lets git skip files that have not changed.
            shutil.copyfile(real_index, self.index)
        except OSError:
            self.index.unlink(missing_ok=True)
        self.start = self.tree()

    def run(self, *args: str, where: Path | None = None, index: bool = False) -> str | None:
        env = {**os.environ, "GIT_INDEX_FILE": str(self.index)} if index else None
        try:
            done = subprocess.run(  # noqa: S603 - the user's own git, fixed arguments
                [str(self.git), "-C", str(where or self.top), *args],
                capture_output=True,
                timeout=GIT_SECONDS,
                env=env,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return None
        return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else None

    def scope(self) -> str:
        assert self.top is not None  # noqa: S101 - only called when git was found
        try:
            inside = self.folder.resolve().relative_to(self.top).as_posix()
        except ValueError:
            return "."
        return inside or "."

    def tree(self) -> str | None:
        if self.top is None or self.index is None:
            return None
        if self.run("add", "-A", "--", self.scope(), index=True) is None:
            return None
        return self.run("write-tree", index=True)

    def discard(self) -> None:
        if self.index:
            self.index.unlink(missing_ok=True)

    def changes(self) -> list[Change] | None:
        """What changed in the folder since the start. None when git could not tell."""
        try:
            end = self.tree() if self.start else None
            if not end or not self.start:
                return None
            if end == self.start:
                return []
            diff = self.run(
                "-c",
                "core.quotepath=false",
                "diff",
                "--no-color",
                "--no-ext-diff",
                "--no-renames",
                "-U2",
                self.start,
                end,
                "--",
                self.scope(),
            )
            return None if diff is None else self.parse(diff)
        finally:
            if self.index:
                self.index.unlink(missing_ok=True)

    def parse(self, diff: str) -> list[Change]:
        found: list[Change] = []
        for chunk in diff.split("\ndiff --git ")[0:]:
            lines = chunk.removeprefix("diff --git ").splitlines()
            if not lines:
                continue
            path = lines[0].split(" b/", 1)[-1]
            change = Change(self.shown(path))
            body = []
            for line in lines[1:]:
                if line.startswith("new file mode"):
                    change.state = "new"
                elif line.startswith("deleted file mode"):
                    change.state = "deleted"
                elif line.startswith("Binary files"):
                    change.state = "binary"
                elif line.startswith(
                    ("---", "+++", "index ", "similarity", "old mode", "new mode")
                ):
                    continue
                else:
                    body.append(line)
            change.added = sum(1 for line in body if line.startswith("+"))
            change.removed = sum(1 for line in body if line.startswith("-"))
            change.diff = trim(body)
            found.append(change)
        return found

    def shown(self, path: str) -> str:
        assert self.top is not None  # noqa: S101 - only called when git was found
        try:
            return (self.top / path).resolve().relative_to(self.folder.resolve()).as_posix()
        except ValueError:
            return path


class Activity:
    def __init__(self, folder: Path, *, use_git: bool = True) -> None:
        self.folder = folder.resolve()
        self.baseline = Baseline(self.folder) if use_git else None
        self.entries: list[Step | str] = []  # steps, and what it said between them
        self.open: dict[object, Step] = {}
        self.text: list[str] = []
        self.found: list[Change] | None = None

    @property
    def git(self) -> bool:
        return bool(self.baseline and self.baseline.start)

    # -- reading the stream ------------------------------------------------------------------

    def feed(self, step: dict) -> str | None:
        """Take one step_update. Returns a short line saying what it is doing now, if new."""
        kind_of = step.get("step_type")
        state = step.get("state")
        if kind_of == "agent_response":
            if step.get("text_delta"):
                self.text.append(str(step["text_delta"]))
            if state == "DONE":
                self.flush()
            return None
        if kind_of != "tool":
            return None
        self.flush()
        info = step.get("tool_info") if isinstance(step.get("tool_info"), dict) else {}
        tool = str(step.get("tool_name") or info.get("name") or "tool")
        params = info.get("parameters") if isinstance(info.get("parameters"), dict) else {}
        key = step.get("step_index", len(self.entries))
        if state == "ACTIVE":
            if key in self.open:
                return None
            entry = Step(tool, params, self.target(params))
            if kind(tool) == "edit" and entry.target and not self.git:
                entry.existed, entry.before = self.snapshot(entry.target)
            self.open[key] = entry
            self.entries.append(entry)
            return self.doing(entry)
        entry = self.open.pop(key, None)
        if entry is None:
            entry = Step(tool, params, self.target(params))
            self.entries.append(entry)
        if isinstance(step.get("duration_seconds"), int | float):
            entry.seconds = float(step["duration_seconds"])
        if isinstance(info.get("output"), str):
            entry.output = info["output"]
        problem = info.get("error")
        if state == "ERROR" or problem:
            message = problem.get("message") if isinstance(problem, dict) else problem
            entry.error = str(message or "failed").strip()
        return None

    def flush(self) -> None:
        said = "".join(self.text).strip()
        self.text = []
        if said:
            self.entries.append(said)

    def discard(self) -> None:
        """The run never started."""
        if self.baseline:
            self.baseline.discard()

    def finish(self) -> None:
        """After the run: work out what changed."""
        self.flush()
        if self.baseline and self.baseline.start:
            self.found = self.baseline.changes()
        if self.found is None:
            self.found = self.compare_copies()

    # -- files -------------------------------------------------------------------------------

    def target(self, params: dict) -> str | None:
        for name, value in params.items():
            if (
                isinstance(value, str)
                and value
                and any(word in name.lower() for word in ("path", "file", "target", "directory"))
            ):
                return value
        return None

    def where(self, target: str) -> Path:
        path = Path(target)
        return path if path.is_absolute() else self.folder / path

    def shown(self, target: str) -> str:
        try:
            return self.where(target).resolve().relative_to(self.folder).as_posix()
        except (ValueError, OSError):
            return target

    def snapshot(self, target: str) -> tuple[bool, bytes | None]:
        path = self.where(target)
        try:
            if not path.is_file():
                return path.exists(), None
            if path.stat().st_size > LARGEST_FILE:
                return True, None
            return True, path.read_bytes()
        except OSError:
            return False, None

    def compare_copies(self) -> list[Change]:
        """Outside git: compare each edited file with the copy taken when the edit began."""
        changes: dict[str, Change] = {}
        for entry in self.entries:
            if not isinstance(entry, Step) or kind(entry.tool) != "edit" or entry.error:
                continue
            if not entry.target:
                continue
            name = self.shown(entry.target)
            first = changes.get(name)
            if first is not None and first.state != "unknown":
                continue
            exists, after = self.snapshot(entry.target)
            old = text(entry.before or b"") if not entry.existed or entry.before else None
            new = text(after or b"") if not exists or after is not None else None
            change = Change(name)
            if old is None or new is None:
                change.state = "unknown"
            else:
                lines = list(
                    difflib.unified_diff(old.splitlines(), new.splitlines(), lineterm="", n=2)
                )[2:]
                if not lines:
                    change.state = "unknown"  # changed before the copy was taken
                else:
                    change.state = "new" if not entry.existed else "changed"
                    change.state = "deleted" if not exists else change.state
                    change.added = sum(1 for line in lines if line.startswith("+"))
                    change.removed = sum(1 for line in lines if line.startswith("-"))
                    change.diff = trim(lines)
            changes[name] = change
        return list(changes.values())

    # -- describing it -----------------------------------------------------------------------

    def doing(self, entry: Step) -> str:
        what = self.name(entry)
        verbs = {"read": "reading", "edit": "editing", "search": "searching", "command": "running"}
        verb = verbs.get(kind(entry.tool))
        return f"{verb} {what}" if verb else f"using {what}"

    def name(self, entry: Step) -> str:
        command = entry.params.get("CommandLine") or entry.params.get("command")
        if kind(entry.tool) == "command" and isinstance(command, str):
            return f"`{one_line(command, 160)}`"
        if entry.target:
            return f"`{self.shown(entry.target)}`"
        details = ", ".join(
            f"{k}={one_line(str(v), 60)}" for k, v in entry.params.items() if v not in ("", None)
        )
        return f"{entry.tool} ({details})" if details else entry.tool

    def report(self, label: str, answer: str, thinking: int | None) -> str:
        if not self.entries and not self.found:
            return ""
        steps = [e for e in self.entries if isinstance(e, Step)]
        parts = [f"## How {label} worked"]
        summary = f"{len(steps)} tool step{'s' if len(steps) != 1 else ''}"
        if thinking:
            summary += f". It thought for {thinking:,} tokens; {label} does not share its thinking"
        parts.append(summary + ".")
        changes = self.found or []
        if changes:
            parts.append(
                "Files changed during the run:\n"
                + "\n".join(f"- `{change.path}` {change.counts()}" for change in changes)
            )
        if steps or len(self.entries) > 1:
            parts.append("Steps:")
            number, last = 0, answer.strip()
            for entry in self.entries:
                if isinstance(entry, str):
                    if entry != last:
                        parts.append("> " + entry.replace("\n", "\n> "))
                    continue
                number += 1
                parts.append(self.describe(number, entry))
        shown = [change for change in changes if change.diff]
        if shown:
            parts.append("## The changes")
            parts += [
                f"`{change.path}`\n" + fenced("diff", "\n".join(change.diff)) for change in shown
            ]
        record = "\n\n".join(parts)
        if len(record) > LOG_CHARS:
            cut = record[:LOG_CHARS]
            record = cut[: cut.rfind("\n\n")] + "\n\n... the rest of the record was left out."
        return record

    def describe(self, number: int, entry: Step) -> str:
        verbs = {"read": "Read", "edit": "Changed", "search": "Searched", "command": "Ran"}
        verb = verbs.get(kind(entry.tool), "Used")
        line = f"{number}. {verb} {self.name(entry)}"
        if verb != "Used" and kind(entry.tool) != "command":
            line += f" with {entry.tool}"
        if entry.seconds is not None and entry.seconds >= 1:
            line += f" ({entry.seconds:.0f} s)"
        if entry.error:
            line += f"\n   Refused or failed: {one_line(entry.error, 500)}"
            if kind(entry.tool) == "command" and entry.output:
                line += "\n" + fenced("text", tail(entry.output))  # why it failed
            return line
        if kind(entry.tool) == "command" and entry.output:
            return f"{line}\n" + fenced("text", tail(entry.output))
        if entry.output and kind(entry.tool) != "edit":
            return f"{line}: {one_line(entry.output, 200)}"
        return line


def trim(lines: list[str]) -> list[str]:
    if len(lines) <= DIFF_LINES:
        return lines
    return [*lines[:DIFF_LINES], f"... {len(lines) - DIFF_LINES} more diff lines"]


def text(data: bytes) -> str | None:
    if b"\0" in data:
        return None
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return None


def one_line(value: str, limit: int) -> str:
    flat = " ".join(value.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def tail(output: str) -> str:
    lines = PROFILE_ERROR.sub("", output.replace("\r\n", "\n")).rstrip().splitlines()
    kept = "\n".join(lines[-OUTPUT_LINES:])[-OUTPUT_CHARS:]
    left = len(lines) - OUTPUT_LINES
    return (f"... {left} earlier lines\n" if left > 0 else "") + kept


def fenced(language: str, body: str) -> str:
    fence = "```"
    while fence in body:
        fence += "`"
    return f"{fence}{language}\n{body}\n{fence}"
