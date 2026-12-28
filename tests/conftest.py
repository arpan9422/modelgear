from __future__ import annotations

import socket
import subprocess
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
import uvicorn

from modelgear.app import create_app
from modelgear.config import Config
from tests.mock_provider import MockProvider

TOKEN = "mg-test-token"
KEY = "sk-ant-api03-test-upstream-key"


@contextmanager
def serve(app) -> Iterator[str]:
    """Run an ASGI app on a real socket: streaming bugs hide behind in-process clients."""
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen(64)
        port = sock.getsockname()[1]
        config = uvicorn.Config(
            app, log_level="error", server_header=False, timeout_graceful_shutdown=1
        )
        server = uvicorn.Server(config)
        thread = threading.Thread(target=server.run, args=([sock],), daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started:
            assert thread.is_alive() and time.monotonic() < deadline, "server failed to start"
            time.sleep(0.01)
        try:
            yield f"http://127.0.0.1:{port}"
        finally:
            server.should_exit = True
            thread.join(10)


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch):
    """No test may read or write the developer's real settings, keys or keychain."""
    monkeypatch.setenv("MODELGEAR_HOME", str(tmp_path / "modelgear"))
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.setenv("HERMES_HOME", str(tmp_path / "hermes"))
    monkeypatch.setenv("PYTHON_KEYRING_BACKEND", "keyring.backends.null.Keyring")
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    # Helpers installed on the developer's computer must not change what attach does.
    monkeypatch.setattr("modelgear.integrations.claude_code.found_helpers", lambda: [])
    # Nor may their Claude Code. This stands in for one that has no tool server yet.
    monkeypatch.setattr("modelgear.integrations.claude_code.has_claude", lambda: True)
    monkeypatch.setattr(
        "modelgear.integrations.claude_code.claude",
        lambda *args: subprocess.CompletedProcess(args, int(args[:2] == ("mcp", "get")), "", ""),
    )
    # Nor a git folder that the temporary folder happens to be in.
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    return tmp_path


@pytest.fixture
def stack():
    """Mock provider <- proxy <- client, all over real sockets."""
    provider = MockProvider()
    with serve(provider) as upstream:
        config = Config.model_validate({"providers": {"anthropic": {"base_url": upstream}}})
        app = create_app(config, token=TOKEN, keys={"anthropic": KEY})
        with serve(app) as url:
            headers = {"authorization": f"Bearer {TOKEN}", "anthropic-version": "2023-06-01"}
            with httpx.Client(base_url=url, headers=headers, timeout=15, verify=False) as client:
                yield SimpleNamespace(provider=provider, client=client, app=app, url=url)
