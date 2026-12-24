"""Marks an answer. Code written by a model runs only inside a sealed container: no network, no
access to this computer's files, a time limit, and no more than 256 MB."""

from __future__ import annotations

import json
import re
import secrets
import subprocess
import sys
import tempfile
from pathlib import Path

from bench.hard_tasks_a import A
from bench.hard_tasks_b import B
from bench.small_tasks import SMALL

IMAGE = "python:3.12-slim"
SECONDS = 40
# Written and asked like the rest, then left out: both models gave the same answer, and it holds up
# as well as ours, so the question had two right answers.
LEFT_OUT = {"log-detective"}
TASKS = [{**t, "size": "small"} for t in SMALL] + [{**t, "size": "hard"} for t in [*A, *B]]
TASKS = [t for t in TASKS if t["id"] not in LEFT_OUT]
SYSTEM = (
    "You are a coding agent working on a small Python 3.12 project. Only the standard library is "
    "available. The project's files are given below what the person typed.\n"
    "If the task asks for a change, reply with the complete new content of each file you change, "
    "each in its own fenced code block with a line `FILE: name` right before it.\n"
    "If the task is a question, end with one line `ANSWER: ` followed by only the answer, on that "
    "line."
)
FENCE = re.compile(r"^```([^\n]*)\n(.*?)^```", re.DOTALL | re.MULTILINE)
MARK = re.compile(r"FILE:[ \t]*[`*]*([\w-]+\.\w+)[`*]*[ \t]*\n")
START = re.compile(r"\s*```[^\n]*\n")
NAME = re.compile(r"([\w-]+\.py)\b")


def files_in(reply: str, task: dict) -> dict[str, str]:
    """The files in a reply. How it is laid out is not what we measure, so every layout the models
    used counts, as long as a person could tell which file is meant."""
    found = {}
    for mark in MARK.finditer(reply + "\n"):
        rest = reply[mark.end() :]
        if begin := START.match(rest):  # the block starts here, or the name had one of its own
            rest = rest[begin.end() :]
        text = re.split(r"^```", rest, maxsplit=1, flags=re.MULTILINE)[0]
        if text.strip():
            found[mark.group(1)] = text
    if found:
        return found
    python = [n for n in task["files"] if n.endswith(".py")]
    at = 0
    for block in FENCE.finditer(reply):
        before = reply[at : block.start()].strip().splitlines()[-1:] or [""]
        at = block.end()
        name = NAME.search(block.group(1)) or NAME.search(before[0])
        name = name.group(1) if name else python[0] if len(python) == 1 else ""
        if name and len(block.group(2)) > len(found.get(name, "")):
            found[name] = block.group(2)  # a short example must not replace the file
    return found


def message(task: dict) -> list[dict]:
    """The files travel the way Claude Code sends them: beside what was typed, not in it."""
    files = "\n\n".join(f"FILE: {n}\n```\n{text}\n```" for n, text in task["files"].items())
    return [
        {"type": "text", "text": f"<system-reminder>\n{files}\n</system-reminder>"},
        {"type": "text", "text": task["typed"]},
    ]


def solution(task: dict) -> str:
    """The reference answer, written as a model would send it."""
    right = task["solution"]
    if "answer" in task:
        return f"ANSWER: {right}"
    files = right(task["files"]) if callable(right) else right
    return "\n\n".join(f"FILE: {n}\n```python\n{text}\n```" for n, text in files.items())


def grade(task: dict, reply: str) -> tuple[bool, str]:
    """(right, why not)"""
    if "answer" in task:
        found = re.findall(r"ANSWER:[*\s]*(.+)", reply)
        if not found:
            return False, "no answer line"
        said = re.sub(r"[\s`*\"']", "", found[-1]).rstrip(".")
        return bool(re.fullmatch(task["answer"], said, re.IGNORECASE)), f"said {found[-1][:80]!r}"
    files = files_in(reply, task)
    if not files:
        return False, "no file in the reply"
    done = secrets.token_hex(8)  # so that code which exits early cannot pass
    with tempfile.TemporaryDirectory(prefix="mg-bench-") as folder:
        for name, text in {**task["files"], **files}.items():
            Path(folder, name).write_text(text + "\n", encoding="utf-8", newline="\n")
        for name in ("SPEC.md", "schema.sql", "people.csv"):  # inputs of the tests
            if name in task["files"]:
                Path(folder, name).write_text(task["files"][name], encoding="utf-8", newline="\n")
        test = f"{task['tests']}\nprint({done!r})\n"
        name = f"mg-bench-{done}"
        command = (
            f"docker run --rm -i --name {name} --network none --read-only --cap-drop ALL "
            "--security-opt no-new-privileges --memory 256m --memory-swap 256m --cpus 1 "
            "--pids-limit 64 --user 65534:65534 --tmpfs /work:rw,size=16m,mode=1777 "
            f"-w /work -v {folder}:/given:ro {IMAGE} "
        ).split()
        command += ["sh", "-c", "cp /given/* /work/ && cat > /work/_test.py && python _test.py"]
        try:
            run = subprocess.run(command, input=test.encode(), capture_output=True, timeout=SECONDS)
        except subprocess.TimeoutExpired:
            subprocess.run(["docker", "kill", name], capture_output=True)
            return False, "ran out of time"
    out = run.stdout.decode("utf-8", "replace").strip().splitlines()
    if run.returncode == 0 and out and out[-1] == done:
        return True, ""
    problem = run.stderr.decode("utf-8", "replace").strip().splitlines()
    return False, (problem[-1] if problem else f"exit code {run.returncode}")[:200]


# These watch a clock, so a busy computer can fail a right answer. Best of three decides.
TIMED = {"wrong-profile", "worker-pool", "slow-report", "expiring-cache"}


def settle(task: dict, reply: str) -> tuple[bool, str]:
    marks = [grade(task, reply)]
    if task["id"] in TIMED:
        marks += [grade(task, reply) for _ in range(2)]
    right = sum(m[0] for m in marks) * 2 > len(marks)
    return right, "" if right else next(why for good, why in marks if not good)


def regrade() -> None:
    """Marks the stored answers again, after a change to the marking."""
    from concurrent.futures import ThreadPoolExecutor

    from bench.live import RESULTS, rows

    tasks, all_rows = {t["id"]: t for t in TASKS}, rows()

    def again(row: dict) -> dict:
        if row["status"] != 200 or row["task"] in LEFT_OUT or "reply" not in row:
            return row
        right, why = settle(tasks[row["task"]], row["reply"])
        if right != row["right"]:
            print(row["role"], row["task"], row["why"], "->", "right" if right else why)
        return {**row, "right": right, "why": "" if right else why}

    with ThreadPoolExecutor(3) as pool:
        marked = list(pool.map(again, all_rows))
    marked += rows()[len(marked) :]  # answers that came in meanwhile
    RESULTS.write_text("".join(json.dumps(r) + "\n" for r in marked), encoding="utf-8")


def main() -> None:
    """Checks the tasks themselves: the reference must pass and the untouched files must not."""
    from concurrent.futures import ThreadPoolExecutor

    def check(task: dict) -> str:
        good, why = grade(task, solution(task))
        same = "\n".join(f"FILE: {n}\n```\n{text}\n```" for n, text in task["files"].items())
        lazy = False if "answer" in task else grade(task, same)[0]
        verdict = "ok" if good and not lazy else "BROKEN"
        return f"{verdict:7}{task['size']:6}{task['id']:22}{why if not good else ''}" + (
            " passes without any change" if lazy else ""
        )

    with ThreadPoolExecutor(4) as pool:
        print(*pool.map(check, TASKS), sep="\n")


if __name__ == "__main__":
    regrade() if "--stored" in sys.argv else main()
