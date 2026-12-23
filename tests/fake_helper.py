"""Stands in for OpenAI's `codex` and GitHub's `copilot` in tests. FAKE_HELPER_MODE picks how.

The events follow the shapes in Codex's own documentation; Copilot prints only its answer.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
codex = args[:1] == ["exec"]
given = sys.stdin.read()
mode = os.environ.get("FAKE_HELPER_MODE", "ok")
if log := os.environ.get("FAKE_HELPER_LOG"):
    Path(log).write_text(json.dumps({"argv": args, "stdin": given}), encoding="utf-8")
    with Path(log + "l").open("a", encoding="utf-8") as every:  # one line for each start
        every.write(json.dumps({"argv": args, "stdin": given}) + "\n")
    turn = len(Path(log + "l").read_text("utf-8").splitlines())


def say(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


if mode == "linger":  # leave something behind that keeps our output open, as Codex's setup does
    nap = [sys.executable, "-c", "import time; time.sleep(25)"]
    subprocess.Popen(nap, stdout=sys.stdout, stderr=sys.stderr)  # noqa: S603

if mode == "badmodel":
    message = "The 'gpt-old' model is not supported when using Codex with a ChatGPT account."
    say({"type": "turn.failed", "error": {"message": message}})
    sys.exit(1)

if mode == "noauth":
    sys.stderr.write("Error: not logged in. Please run the login command.\n")
    sys.exit(1)

if not codex:
    task = args[args.index("-p") + 1]
    if mode == "work":
        Path("notes.txt").write_text("written by copilot\n", encoding="utf-8")
    sys.stdout.write(f"Copilot did: {task}\n")
    sys.exit(0)


def report(answer: str, remaining=(), blocked=()) -> None:
    text = json.dumps({"answer": answer, "remaining": [*remaining], "blocked": [*blocked]})
    say({"type": "item.completed", "item": {"id": "last", "type": "agent_message", "text": text}})
    usage = {"input_tokens": 100 * turn, "cached_input_tokens": 0, "output_tokens": turn}
    say({"type": "turn.completed", "usage": usage})  # Codex counts the whole session
    sys.exit(0)


def write(name: str) -> None:
    Path(name).write_text(name, encoding="utf-8")
    change = {"type": "file_change", "changes": [{"path": name, "kind": "add"}]}
    say({"type": "item.completed", "item": {"id": "item_1", **change}})


say({"type": "thread.started", "thread_id": "t1"})
say({"type": "turn.started"})
checking = "Before this counts as finished" in given
if mode == "early":  # does one part a turn, and says what is left
    if turn <= 3:
        write(f"part{turn}.txt")
        report(f"Wrote part {turn}.", [f"part {n}" for n in range(turn + 1, 4)])
    report("All three parts are written.")
if mode == "claims":  # says it is done with one file of three, until it checks
    if turn <= 3:
        write(f"part{turn}.txt")
    report(f"Created everything, turn {turn}.")
if mode == "shell":  # writes with commands, not with its editing tool
    Path(f"part{turn}.txt").write_text("x", encoding="utf-8")
    report(f"Wrote part {turn}.", [f"part {n}" for n in range(turn + 1, 7)])
if mode == "stuck":
    report("I only read the files.", ["write the code"])
if mode == "blocked":
    if turn == 1:
        write("part1.txt")
    report("Wrote part 1.", blocked=["push to the server: no internet"])
if mode == "breaks" and turn == 2:
    say({"type": "turn.failed", "error": {"message": "usage limit reached"}})
    sys.exit(1)
if mode == "breaks":
    write("part1.txt")
    report("Wrote part 1.", ["part 2"])
if mode == "question":
    report("It is a CRM.")
if mode == "fail":
    say({"type": "turn.failed", "error": {"message": "the model is overloaded"}})
    sys.exit(1)
if mode == "work":
    started = {"id": "item_1", "type": "command_execution", "command": "pytest -q"}
    say({"type": "item.started", "item": {**started, "status": "in_progress"}})
    done = {"aggregated_output": "1 failed", "exit_code": 1, "status": "completed"}
    say({"type": "item.completed", "item": {**started, **done}})
    Path("app.py").write_text("print('fixed')\n", encoding="utf-8")
    change = {
        "id": "item_2",
        "type": "file_change",
        "changes": [{"path": "app.py", "kind": "update"}],
    }
    say({"type": "item.completed", "item": change})
say({"type": "item.completed", "item": {"id": "item_3", "type": "reasoning", "text": "hmm"}})
say(
    {
        "type": "item.completed",
        "item": {"id": "item_4", "type": "agent_message", "text": "Working."},
    }
)
answer = {"id": "item_5", "type": "agent_message", "text": f"Codex did: {given}"}
say({"type": "item.completed", "item": answer})
usage = {"input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 50}
say({"type": "turn.completed", "usage": {**usage, "reasoning_output_tokens": 20}})
