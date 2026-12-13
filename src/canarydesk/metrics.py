"""In-process request metrics, exposed at /metrics for the canary analysis.

Counters are per process. On Cloud Run each instance keeps its own, so the rollout controller
reads them through the revision's tag URL as a sample, alongside Cloud Run's own request metrics.
"""

from __future__ import annotations

import threading
import time
from collections import deque


class Metrics:
    def __init__(self, window: int = 1000) -> None:
        self._lock = threading.Lock()
        self._latencies: deque[float] = deque(maxlen=window)
        self.started_at = time.time()
        self.requests = 0
        self.errors = 0
        self.handoffs = 0

    def record(self, status: int, handoff: bool, latency_ms: float) -> None:
        with self._lock:
            self.requests += 1
            self.errors += status >= 500
            self.handoffs += handoff
            self._latencies.append(latency_ms)

    def snapshot(self) -> dict[str, float]:
        with self._lock:
            lat = sorted(self._latencies)
            n = self.requests

            def pct(p: float) -> float:
                return round(lat[min(len(lat) - 1, int(p * len(lat)))], 2) if lat else 0.0

            return {
                "requests": n,
                "errors": self.errors,
                "handoffs": self.handoffs,
                "error_rate": round(self.errors / n, 4) if n else 0.0,
                "handoff_rate": round(self.handoffs / n, 4) if n else 0.0,
                "latency_p50_ms": pct(0.5),
                "latency_p95_ms": pct(0.95),
                "uptime_s": round(time.time() - self.started_at, 1),
            }
