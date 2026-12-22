"""Stands in for Antigravity's `agy` in tests. FAKE_AGY_MODE picks how it behaves."""

import json
import os
import subprocess
import sys
import time


def say(event: dict) -> None:
    sys.stdout.write(json.dumps(event) + "\n")
    sys.stdout.flush()


mode = os.environ.get("FAKE_AGY_MODE", "ok")
line = sys.stdin.readline()
log = os.environ.get("FAKE_AGY_LOG")
if log:
    with open(log, "w", encoding="utf-8") as file:
        json.dump({"argv": sys.argv[1:], "stdin": line, "env": sorted(os.environ)}, file)

if mode == "noauth":
    sys.stderr.write("Error: authentication required. Run agy to sign in.\n")
    sys.exit(1)

say({"event": "init", "conversation_id": "c1", "init": {"cwd": os.getcwd()}})
if mode == "slow":
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])  # noqa: S603
    with open(os.environ["FAKE_AGY_CHILD"], "w") as file:
        file.write(str(child.pid))
    say(
        {
            "event": "step_update",
            "step_update": {"state": "ACTIVE", "step_type": "tool", "tool_name": "run_command"},
        }
    )
    time.sleep(120)

task = json.loads(line)["message"]["content"]
say(
    {
        "event": "step_update",
        "step_update": {"state": "ACTIVE", "step_type": "tool", "tool_name": "view_file"},
    }
)
say(
    {
        "event": "step_update",
        "step_update": {"state": "ACTIVE", "step_type": "agent_response", "text_delta": "Partial"},
    }
)
if mode == "denied":
    sys.stderr.write("permission denied: write_to_file(notes.txt). Allow it in settings.json\n")
    sys.stderr.flush()
if mode == "error":
    say(
        {
            "event": "result",
            "result": {"status": "ERROR", "error": "quota exhausted", "usage": {"total_tokens": 0}},
        }
    )
    sys.exit(1)
say(
    {
        "event": "result",
        "result": {
            "status": "SUCCESS",
            "response": f"Did: {task}",
            "usage": {"total_tokens": 1234},
        },
    }
)
