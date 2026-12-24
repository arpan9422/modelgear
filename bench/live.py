"""Asks real models to do every task, through a real modelgear, and marks the answers.

    uv run python -m bench.live --cap 60

Each task goes to the heavy and to the light model, so every way of routing can be compared
afterwards on the same answers. Results are added to results/live.jsonl as they come; run it again
to carry on. It never sends more than --cap requests to a model, counting earlier runs.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import tempfile
import threading
import time
from pathlib import Path

import httpx

RESULTS = Path(__file__).with_name("results") / "live.jsonl"
MODELS = {"heavy": "groq/openai/gpt-oss-120b", "light": "groq/openai/gpt-oss-20b"}
MAX_TOKENS = 6500  # with the prompt, just under Groq's free 8,000 tokens a minute
TOKENS_A_SECOND = 8000 / 60
APART = 7  # seconds between requests: Groq also allows only 10 a minute


def rows() -> list[dict]:
    if not RESULTS.exists():
        return []
    return [json.loads(line) for line in RESULTS.read_text(encoding="utf-8").splitlines()]


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--cap", type=int, default=60, help="most requests to send to each model")
    parser.add_argument("--tries", type=int, default=2)
    parser.add_argument("--only", type=int, help="stop after this many new answers per model")
    args = parser.parse_args()
    sys.stdout.reconfigure(errors="replace")  # models use characters some terminals lack

    from modelgear.app import create_app
    from modelgear.config import Config
    from modelgear.keys import load_keys

    from bench.grade import SYSTEM, TASKS, message, settle
    from bench.servers import TOKEN, serve

    config = Config.model_validate(
        {
            "providers": {
                "groq": {
                    "base_url": "https://api.groq.com/openai/v1",
                    "format": "openai",
                    "key_env": "GROQ_API_KEY",
                }
            },
            "groups": {k: {"models": [v]} for k, v in MODELS.items()},
        }
    )
    keys = load_keys(config)
    if "groq" not in keys:
        raise SystemExit("No Groq key. Add one with `modelgear keys set groq`.")
    os.environ["MODELGEAR_HOME"] = tempfile.mkdtemp(prefix="mg-bench-home-")
    RESULTS.parent.mkdir(exist_ok=True)
    lock = threading.Lock()

    def save(row: dict) -> None:
        with lock, RESULTS.open("a", encoding="utf-8") as file:
            file.write(json.dumps(row) + "\n")

    def ask(url: str, role: str) -> None:
        past = [r for r in rows() if r["role"] == role]
        sent = len(past)
        have = {(r["task"], r["try"]) for r in past if r["status"] == 200}
        todo = [(n, t) for n in range(args.tries) for t in TASKS if (t["id"], n) not in have]
        for n, task in todo[: args.only]:
            while True:
                if sent >= args.cap:
                    print(f"{role}: stopped at the cap of {args.cap} requests", flush=True)
                    return
                body = {
                    "model": "claude-opus-5-5",
                    "max_tokens": MAX_TOKENS,
                    "system": SYSTEM,
                    "messages": [{"role": "user", "content": message(task)}],
                }
                headers = {"x-api-key": TOKEN, "x-modelgear-target": MODELS[role]}
                start = time.monotonic()
                try:
                    r = httpx.post(f"{url}/v1/messages", json=body, headers=headers, timeout=300)
                    status, data = r.status_code, r.json()
                    wait = float(r.headers.get("retry-after") or 60)
                except (httpx.HTTPError, ValueError) as error:
                    status, data, wait = 0, {"error": type(error).__name__}, 60
                sent += 1
                row = {
                    "role": role,
                    "model": MODELS[role],
                    "task": task["id"],
                    "size": task["size"],
                    "try": n,
                    "status": status,
                    "at": round(time.time()),
                    "seconds": round(time.monotonic() - start, 2),
                }
                if status == 200:
                    break
                why = re.sub(r"org_\w+", "(account)", json.dumps(data))[:300]
                save({**row, "error": why})
                print(role, task["id"], status, why, flush=True)
                if wait > 300:
                    print(f"{role}: the allowance is used up, stopping", flush=True)
                    return
                time.sleep(wait + 1)
            text = "".join(b.get("text", "") for b in data["content"])
            right, why = settle(task, text)
            usage = data["usage"]
            save(
                {
                    **row,
                    "right": right,
                    "why": why,
                    "input": usage["input_tokens"] + (usage.get("cache_read_input_tokens") or 0),
                    "output": usage["output_tokens"],
                    "stop": data.get("stop_reason"),
                    "reply": text,
                }
            )
            print(f"{role} {task['id']} {'right' if right else 'WRONG ' + why}", flush=True)
            used = usage["input_tokens"] + usage["output_tokens"]
            time.sleep(max(max(used / TOKENS_A_SECOND, APART) - (time.monotonic() - start), 0) + 1)

    with serve(create_app(config, token=TOKEN, keys=keys)) as url:
        threads = [threading.Thread(target=ask, args=(url, role)) for role in MODELS]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()


if __name__ == "__main__":
    main()
