"""Stands in for OpenAI's `codex` and GitHub's `copilot` in tests. FAKE_HELPER_MODE picks how.

The events follow the shapes in Codex's own documentation; Copilot prints only its answer.
"""

import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
codex = args[:1] == ["exec"]
given = sys.stdin.read()
mode = os.environ.get("FAKE_HELPER_MODE", "ok")
if log := os.environ.get("FAKE_HELPER_LOG"):
    Path(log).write_text(json.dumps({"argv": args, "stdin": given}), encoding="utf-8")


def say(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


if mode == "noauth":
    sys.stderr.write("Error: not logged in. Please run the login command.\n")
    sys.exit(1)

if not codex:
    task = args[args.index("-p") + 1]
    if mode == "work":
        Path("notes.txt").write_text("written by copilot\n", encoding="utf-8")
    sys.stdout.write(f"Copilot did: {task}\n")
    sys.exit(0)

say({"type": "thread.started", "thread_id": "t1"})
say({"type": "turn.started"})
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
