from __future__ import annotations

import os
import socket
import threading
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
# The settings, CLI and local platform resolve help-center and prompt paths from the repo root.
os.chdir(ROOT)

from canarydesk.bot import SupportBot  # noqa: E402
from canarydesk.config import Settings  # noqa: E402
from canarydesk.evals.dataset import EvalCase, load_cases  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("CANARYDESK_") or key == "K_REVISION":
            monkeypatch.delenv(key, raising=False)


@pytest.fixture
def settings() -> Settings:
    return Settings(revision="test-rev", image="test-image")


@pytest.fixture(scope="session")
def bot() -> SupportBot:
    return SupportBot.from_settings(Settings())


@pytest.fixture(scope="session")
def eval_cases() -> list[EvalCase]:
    return load_cases(ROOT / "evals" / "support-50.jsonl")


@pytest.fixture(scope="session")
def smoke_cases() -> list[EvalCase]:
    return load_cases(ROOT / "evals" / "smoke.jsonl")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


@pytest.fixture
def live_server() -> Iterator[str]:
    """The real API on a local port, for code that speaks HTTP (smoke test, controller)."""
    import uvicorn

    from canarydesk.api import create_app

    port = _free_port()
    server = uvicorn.Server(
        uvicorn.Config(create_app(Settings(revision="live")), port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)
