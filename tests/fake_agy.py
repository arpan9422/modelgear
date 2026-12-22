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
if mode == "work":
    here = os.getcwd()

    def step(index, state, tool, params, **info):
        say(
            {
                "event": "step_update",
                "step_update": {
                    "step_index": index,
                    "state": state,
                    "step_type": "tool",
                    "tool_name": tool,
                    "tool_info": {"name": tool, "parameters": params, **info},
                },
            }
        )

    def text(words, state="ACTIVE"):
        say(
            {
                "event": "step_update",
                "step_update": {"state": state, "step_type": "agent_response", "text_delta": words},
            }
        )

    text("I will fix the list ")
    text("and add a note.\n", "DONE")
    listing = os.path.join(here, "list.txt")
    step(1, "ACTIVE", "read_file", {"Path": listing})
    step(1, "DONE", "read_file", {"Path": listing}, output="3 lines, 17 bytes")
    step(2, "ACTIVE", "edit_file", {"Path": listing})
    with open(listing, "w", encoding="utf-8") as file:
        file.write("alpha\nBETA\ngamma\n")
    step(2, "DONE", "edit_file", {"Path": listing})
    note = os.path.join(here, "sub", "note.txt")
    step(3, "ACTIVE", "write_file", {"Path": note})
    os.makedirs(os.path.dirname(note), exist_ok=True)
    with open(note, "w", encoding="utf-8") as file:
        file.write("hi\n")
    step(3, "DONE", "write_file", {"Path": note})
    step(4, "ACTIVE", "run_command", {"CommandLine": "npm test"})
    output = "Command exited with code 1.\n" + "\n".join(f"line {n}" for n in range(60))
    step(4, "DONE", "run_command", {"CommandLine": "npm test"}, output=output)
    step(5, "ACTIVE", "run_command", {"CommandLine": "rm -rf /"})
    step(
        5,
        "ERROR",
        "run_command",
        {"CommandLine": "rm -rf /"},
        error={"type": "TOOL_ERROR", "message": "permission check failed: denied"},
    )
    say(
        {
            "event": "result",
            "result": {
                "status": "SUCCESS",
                "response": "I will fix the list and add a note.\n",
                "usage": {"total_tokens": 500, "thinking_tokens": 321},
                "denied_actions": [{"action": "command", "display_name": "Bash"}],
            },
        }
    )
    sys.exit(0)
if mode == "gave-up":
    sys.stderr.write(
        'jetski: no output produced \u2014 a tool required the "command" permission that '
        "headless mode cannot prompt for, so it was auto-denied.\n"
    )
    say(
        {
            "event": "result",
            "result": {"status": "SUCCESS", "response": "", "usage": {"total_tokens": 9}},
        }
    )
    sys.exit(0)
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
