"""Measures the time modelgear adds, against a provider on this computer that answers at once.

    uv run python -m bench.overhead

Each request is sent twice, straight to the provider and through modelgear, in turn, so whatever
else the computer is doing affects both. Provider, modelgear and client are separate processes.
"""

from __future__ import annotations

import json
import os
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx

RESULT = Path(__file__).with_name("results") / "overhead.json"
TOKEN = "mg-bench-token"
WORDS = "The parser reads each line, checks its indent and adds a node to the tree. "


def serve_one(what: str, port: int, upstream: str) -> None:
    import uvicorn

    if what == "provider":
        from tests.mock_provider import MockProvider

        app = MockProvider()
    else:
        from modelgear.app import create_app
        from modelgear.classifier import Classifier
        from modelgear.config import Config

        judge = Classifier()
        judge.load()  # from the usual folder, before moving to an empty one
        os.environ["MODELGEAR_HOME"] = tempfile.mkdtemp(prefix="mg-bench-home-")
        config = Config.model_validate(
            {"providers": {"anthropic": {"base_url": upstream, "auth": "none"}}}
        )
        app = create_app(config, token=TOKEN, keys={}, classify=judge)
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="error")


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def body(tokens: int, n: int) -> bytes:
    """A conversation of about this many tokens, in turns of about 1,000."""
    messages = []
    for i in range(max(tokens // 1000, 1)):
        messages.append({"role": "user", "content": f"{i} " + WORDS * 28})
        messages.append({"role": "assistant", "content": WORDS * 28})
    messages.append({"role": "user", "content": f"rename variable number {n} in the parser"})
    return json.dumps(
        {"model": "claude-opus-5-5", "max_tokens": 100, "stream": True, "messages": messages}
    ).encode()


def once(client: httpx.Client, url: str, data: bytes, n: int, task: int) -> float:
    headers = {
        "x-api-key": TOKEN,
        "content-type": "application/json",
        "x-modelgear-kind": "main",
        "x-modelgear-session": f"s{n}",
        "x-modelgear-task": str(task),
    }
    start = time.perf_counter()
    with client.stream("POST", f"{url}/v1/messages", content=data, headers=headers) as reply:
        assert reply.status_code == 200, reply.read()
        chunks = reply.iter_raw()
        next(chunks)
        first = time.perf_counter() - start
        for _ in chunks:
            pass
    return first * 1000


def main() -> None:
    provider, router = free_port(), free_port()
    addresses = [f"http://127.0.0.1:{p}" for p in (provider, router)]
    start = [sys.executable, "-m", "bench.overhead"]
    servers = [
        subprocess.Popen([*start, "provider", str(provider), "-"]),
        subprocess.Popen([*start, "modelgear", str(router), addresses[0]]),
    ]
    rows = []
    try:
        with httpx.Client(timeout=30) as client:
            for url, path in ((addresses[0], "/v1/models"), (addresses[1], "/healthz")):
                for _ in range(300):
                    try:
                        client.get(url + path)
                        break
                    except httpx.HTTPError:
                        time.sleep(0.1)
            for size in (1_000, 10_000, 50_000, 200_000):
                for kind in ("new task", "same task"):
                    added, direct = [], []
                    for n in range(66):
                        data = body(size, n)
                        if kind == "same task":
                            once(client, addresses[1], data, n + size, 1)
                        a = once(client, addresses[0], data, n + size, 1)
                        b = once(client, addresses[1], data, n + size, 1)
                        if n >= 6:  # the first few warm things up
                            direct.append(a)
                            added.append(b - a)
                    added.sort()
                    rows.append(
                        {
                            "tokens": size,
                            "kind": kind,
                            "direct_ms": round(statistics.median(direct), 1),
                            "added_ms": round(statistics.median(added), 1),
                            "added_p95_ms": round(added[int(len(added) * 0.95)], 1),
                        }
                    )
                    print(rows[-1], flush=True)
            for name, url in zip(("direct", "modelgear"), addresses, strict=True):
                data = [body(10_000, n) for n in range(200)]
                start_at = time.perf_counter()
                with ThreadPoolExecutor(8) as pool:
                    ms = sorted(
                        pool.map(
                            lambda n, u=url, d=data: once(client, u, d[n], n + 9e6, 1), range(200)
                        )
                    )
                rows.append(
                    {
                        "at_once": 8,
                        "way": name,
                        "typical_ms": round(ms[100], 1),
                        "p95_ms": round(ms[190], 1),
                        "a_second": round(200 / (time.perf_counter() - start_at)),
                    }
                )
                print(rows[-1], flush=True)
    finally:
        for server in servers:
            server.terminate()
            server.wait(10)
    RESULT.parent.mkdir(exist_ok=True)
    RESULT.write_text(json.dumps(rows, indent=1), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        serve_one(sys.argv[1], int(sys.argv[2]), sys.argv[3])
    else:
        main()
