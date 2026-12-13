"""A local stand-in for Cloud Run: real revisions behind a weighted router.

Each revision is a separate server, either a `uvicorn` process or a Docker container built from
the same image CI pushes. The router splits requests between revisions with smooth weighted
round-robin (the algorithm nginx uses), so a 90/10 split sends exactly 1 request in 10 to the
canary instead of "about" 10% at random. Each revision is also reachable on its own port, which
plays the part of a Cloud Run tag URL.
"""

from __future__ import annotations

import contextlib
import itertools
import os
import random
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import httpx

from canarydesk.rollout.platform import Revision, check_weights


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class WeightedRouter:
    """Smooth weighted round-robin over named upstreams."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._weights: dict[str, int] = {}
        self._current: dict[str, int] = {}
        self.upstreams: dict[str, str] = {}
        self.served: dict[str, int] = {}

    def set(self, weights: dict[str, int]) -> None:
        with self._lock:
            self._weights = {k: v for k, v in weights.items() if v > 0}
            self._current = dict.fromkeys(self._weights, 0)

    @property
    def weights(self) -> dict[str, int]:
        with self._lock:
            return dict(self._weights)

    def pick(self) -> str:
        with self._lock:
            if not self._weights:
                raise LookupError("no revision is receiving traffic")
            total = sum(self._weights.values())
            for name, w in self._weights.items():
                self._current[name] += w
            chosen = max(self._current, key=lambda n: self._current[n])
            self._current[chosen] -= total
            self.served[chosen] = self.served.get(chosen, 0) + 1
            return chosen


def _make_handler(router: WeightedRouter) -> type[BaseHTTPRequestHandler]:
    client = httpx.Client(timeout=30)

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args: object) -> None:  # keep demo output readable
            pass

        def _proxy(self) -> None:
            try:
                name = router.pick()
            except LookupError as e:
                self.send_error(503, str(e))
                return
            length = int(self.headers.get("content-length") or 0)
            body = self.rfile.read(length) if length else None
            try:
                r = client.request(
                    self.command,
                    router.upstreams[name] + self.path,
                    content=body,
                    headers={"content-type": self.headers.get("content-type", "application/json")},
                )
            except httpx.HTTPError:
                self.send_error(502, f"revision {name} unreachable")
                return
            self.send_response(r.status_code)
            for k, v in r.headers.items():
                if k.lower() not in (
                    "content-length",
                    "transfer-encoding",
                    "connection",
                    "date",
                    "server",
                ):
                    self.send_header(k, v)
            self.send_header("X-Served-By", name)
            self.send_header("Content-Length", str(len(r.content)))
            self.end_headers()
            self.wfile.write(r.content)

        do_GET = _proxy
        do_POST = _proxy

    return Handler


class LocalPlatform:
    name = "local"

    def __init__(
        self, runner: str = "process", image: str = "canarydesk:local", workdir: Path | None = None
    ) -> None:
        if runner not in ("process", "docker"):
            raise ValueError("runner must be 'process' or 'docker'")
        self.runner = runner
        self.default_image = image
        self.workdir = Path(workdir or Path.cwd())
        self.router = WeightedRouter()
        self.revisions: dict[str, Revision] = {}
        self._procs: dict[str, subprocess.Popen[bytes]] = {}
        self._containers: dict[str, str] = {}
        self._seq = itertools.count(1)
        port = free_port()
        self._server = ThreadingHTTPServer(("127.0.0.1", port), _make_handler(self.router))
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self._public = f"http://127.0.0.1:{port}"

    # -- Platform ------------------------------------------------------------------------
    def public_url(self) -> str:
        return self._public

    def auth_headers(self) -> dict[str, str]:
        return {}

    def traffic(self) -> dict[str, int]:
        return self.router.weights

    def stable(self) -> Revision | None:
        weights = self.router.weights
        if not weights:
            return None
        return self.revisions[max(weights, key=lambda n: weights[n])]

    def set_traffic(self, weights: dict[str, int]) -> None:
        check_weights(weights)
        unknown = set(weights) - set(self.revisions)
        if unknown:
            raise KeyError(f"unknown revisions: {sorted(unknown)}")
        self.router.set(weights)

    def deploy(self, image: str, env: dict[str, str], tag: str) -> Revision:
        name = f"canarydesk-{next(self._seq):05d}-{tag}"
        port = free_port()
        env = {**env, "CANARYDESK_REVISION": name, "CANARYDESK_IMAGE": image or self.default_image}
        if self.runner == "process":
            proc_env = {**os.environ, **env}
            self._procs[name] = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "canarydesk.api:create_app",
                    "--factory",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--log-level",
                    "warning",
                ],
                cwd=self.workdir,
                env=proc_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
            )
        else:
            args = ["docker", "run", "-d", "--rm", "-p", f"127.0.0.1:{port}:8080"]
            for k, v in env.items():
                args += ["-e", f"{k}={v}"]
            out = subprocess.run(
                [*args, image or self.default_image], check=True, capture_output=True, text=True
            )
            self._containers[name] = out.stdout.strip()
        url = f"http://127.0.0.1:{port}"
        self._wait_ready(name, url)
        rev = Revision(name, url, image or self.default_image, env)
        self.revisions[name] = rev
        self.router.upstreams[name] = url
        return rev

    # -- lifecycle -------------------------------------------------------------------------
    def _wait_ready(self, name: str, url: str, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            proc = self._procs.get(name)
            if proc is not None and proc.poll() is not None:
                err = proc.stderr.read().decode()[-500:] if proc.stderr else ""
                raise RuntimeError(f"revision {name} exited: {err}")
            with contextlib.suppress(httpx.HTTPError):
                # Liveness only: whether the revision is *good* is the smoke test's call.
                if httpx.get(f"{url}/healthz", timeout=1).status_code == 200:
                    return
            time.sleep(0.2)
        raise TimeoutError(f"revision {name} did not start within {timeout:.0f}s")

    def close(self) -> None:
        self._server.shutdown()
        for proc in self._procs.values():
            proc.terminate()
        for proc in self._procs.values():
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=5)
        for cid in self._containers.values():
            subprocess.run(["docker", "rm", "-f", cid], capture_output=True)

    def __enter__(self) -> LocalPlatform:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()


@contextlib.contextmanager
def load_generator(
    url: str, questions: list[str], rps: float = 40.0, workers: int = 4, seed: int = 7
) -> Iterator[None]:
    """Send a steady stream of customer questions through the router while the canary bakes.

    Questions are drawn at random (seeded). Cycling through them in order would line up with the
    router's round-robin, and the canary would see the same few questions over and over.
    """
    stop = threading.Event()
    interval = workers / rps

    def worker(n: int) -> None:
        rng = random.Random(seed + n)
        with httpx.Client(base_url=url, timeout=10) as client:
            while not stop.is_set():
                with contextlib.suppress(httpx.HTTPError):
                    client.post("/v1/ask", json={"question": rng.choice(questions)})
                time.sleep(interval)

    threads = [threading.Thread(target=worker, args=(n,), daemon=True) for n in range(workers)]
    for t in threads:
        t.start()
    try:
        yield
    finally:
        stop.set()
        for t in threads:
            t.join(timeout=5)
