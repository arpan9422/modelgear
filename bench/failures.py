"""Breaks providers on purpose and counts how many requests still get a complete answer.

    uv run python -m bench.failures

Compares an agent calling its provider directly, trying 3 times in all as the official SDKs do, with
the same agent going through modelgear with one backup provider. The agent is identical in both, so
the only difference is modelgear. Providers are stand-ins on this computer: no keys, no internet.
"""

from __future__ import annotations

import json
import os
import random
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
from tests.mock_provider import MockProvider, Recorded, Reply, message_events

from bench.servers import TOKEN, serve

RESULT = Path(__file__).with_name("results") / "failures.json"
REQUESTS = 200
AT_ONCE = 8
TRIES = 3
TEXT = [{"type": "text", "text": "A complete answer."}]


def good() -> Reply:
    return Reply.stream(message_events(TEXT))


def error(status: int, kind: str, **headers: str) -> Reply:
    body = {"type": "error", "error": {"type": kind, "message": kind}}
    return Reply.json(body, status, {k.replace("_", "-"): v for k, v in headers.items()})


class Script:
    """Decides each reply. Counts under a lock, because requests come from several threads."""

    def __init__(self, act: Callable[[int, random.Random], Reply]) -> None:
        self.act, self.n, self.lock, self.random = act, 0, threading.Lock(), random.Random(7)

    def __call__(self, request: Recorded) -> Reply:
        with self.lock:
            self.n += 1
            return self.act(self.n, self.random)


def cut() -> Reply:
    return Reply.stream(message_events(TEXT)[:3], drop=True)


SCENARIOS = {
    "nothing wrong": lambda n, r: good(),
    "busy: 3 in 10 requests refused": lambda n, r: (
        error(429, "rate_limit_error") if r.random() < 0.3 else good()
    ),
    "fails for a while: requests 50 to 150": lambda n, r: (
        error(529, "overloaded_error") if 50 <= n <= 150 else good()
    ),
    "down the whole time": lambda n, r: error(503, "api_error"),
    "free allowance ends after 100": lambda n, r: (
        good() if n <= 100 else error(429, "rate_limit_error", retry_after="3600")
    ),
    "key stops working": lambda n, r: error(401, "authentication_error"),
    "1 in 10 replies cut off halfway": lambda n, r: cut() if r.random() < 0.1 else good(),
}


def ask(client: httpx.Client, url: str, n: int) -> tuple[bool, int]:
    """(got a complete answer, tries)"""
    body = {
        "model": "claude-opus-5-5",
        "max_tokens": 100,
        "stream": True,
        "messages": [{"role": "user", "content": f"question {n}"}],
    }
    headers = {
        "x-api-key": TOKEN,
        "x-modelgear-kind": "main",
        "x-modelgear-session": str(n),
        "x-modelgear-task": "1",
    }
    for attempt in range(1, TRIES + 1):
        began = False
        try:
            with client.stream("POST", f"{url}/v1/messages", json=body, headers=headers) as reply:
                began = reply.status_code == 200
                text = reply.read().decode()
                if began:
                    return "event: message_stop" in text, attempt
                if reply.status_code not in (408, 409, 429) and reply.status_code < 500:
                    break
        except httpx.HTTPError:
            if began:  # the SDKs do not retry these: the agent has already seen a part
                break
        if attempt < TRIES:
            time.sleep(0.5 * 2 ** (attempt - 1))
    return False, attempt


def run(url: str) -> dict:
    with httpx.Client(timeout=30) as client, ThreadPoolExecutor(AT_ONCE) as pool:
        client.get(f"{url}/v1/models", headers={"x-api-key": TOKEN})  # let it finish starting
        got = list(pool.map(lambda n: ask(client, url, n), range(REQUESTS)))
    return {
        "answered": sum(ok for ok, _ in got),
        "tries": sum(t for _, t in got),
    }


def scenario(name: str) -> dict:
    from modelgear.app import create_app
    from modelgear.config import Config

    os.environ["MODELGEAR_HOME"] = tempfile.mkdtemp(prefix="mg-bench-home-")
    out = {"name": name}
    for way in ("direct", "modelgear"):
        main, backup = MockProvider(Script(SCENARIOS[name])), MockProvider(lambda r: good())
        with serve(main) as first, serve(backup) as second:
            if way == "direct":
                out[way] = run(first)
            else:
                config = Config.model_validate(
                    {
                        "providers": {
                            "main": {"base_url": first, "auth": "none"},
                            "backup": {"base_url": second, "auth": "none"},
                        },
                        "groups": {
                            "heavy": {"models": ["main/claude-opus-5-5", "backup/claude-opus-5-5"]},
                            "light": {"models": ["main/claude-haiku-5-5"]},
                        },
                    }
                )
                with serve(create_app(config, token=TOKEN, keys={})) as url:
                    out[way] = run(url)
            out[way]["sent_to_main"] = sum(r.method == "POST" for r in main.requests)
            out[way]["backup_requests"] = len(backup.requests)
    return out


def main() -> None:
    # Each in a process of its own, so that no history or load is shared.
    def apart(name: str) -> dict:
        command = [sys.executable, "-m", "bench.failures", name]
        return json.loads(subprocess.check_output(command, stderr=subprocess.DEVNULL))

    with ThreadPoolExecutor(3) as pool:
        rows = list(pool.map(apart, SCENARIOS))
    RESULT.parent.mkdir(exist_ok=True)
    RESULT.write_text(json.dumps({"requests": REQUESTS, "rows": rows}, indent=1), encoding="utf-8")
    for row in rows:
        print(f"{row['name']:40} direct {row['direct']}\n{'':40} modelgear {row['modelgear']}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        print(json.dumps(scenario(sys.argv[1])))
    else:
        main()
