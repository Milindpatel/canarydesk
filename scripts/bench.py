"""Load test a running canarydesk: latency percentiles and throughput for POST /v1/ask.

python scripts/bench.py --base-url http://127.0.0.1:8080 --requests 2000 --concurrency 8
"""

from __future__ import annotations

import argparse
import json
import statistics
import threading
import time
from pathlib import Path

import httpx


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default="http://127.0.0.1:8080")
    parser.add_argument("--requests", type=int, default=2000)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--dataset", default="evals/support-50.jsonl")
    args = parser.parse_args()

    lines = Path(args.dataset).read_text(encoding="utf-8").splitlines()
    questions = [json.loads(line)["question"] for line in lines if line.strip()]
    latencies: list[float] = []
    errors = 0
    lock = threading.Lock()
    counter = iter(range(args.requests))

    def worker() -> None:
        nonlocal errors
        with httpx.Client(base_url=args.base_url, timeout=30) as client:
            client.get("/healthz")  # open the connection before timing
            for i in counter:
                started = time.perf_counter()
                r = client.post("/v1/ask", json={"question": questions[i % len(questions)]})
                elapsed = (time.perf_counter() - started) * 1000
                with lock:
                    latencies.append(elapsed)
                    errors += r.status_code != 200

    threads = [threading.Thread(target=worker) for _ in range(args.concurrency)]
    started = time.perf_counter()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    wall = time.perf_counter() - started

    latencies.sort()
    q = statistics.quantiles(latencies, n=100)
    print(
        json.dumps(
            {
                "requests": len(latencies),
                "concurrency": args.concurrency,
                "errors": errors,
                "throughput_rps": round(len(latencies) / wall, 1),
                "p50_ms": round(q[49], 2),
                "p95_ms": round(q[94], 2),
                "p99_ms": round(q[98], 2),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
