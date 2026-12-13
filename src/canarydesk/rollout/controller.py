"""Canary rollout: deploy at 0%, smoke test, shift a slice of traffic, watch it, then promote
or roll back. The controller only talks to a Platform, so Cloud Run and the local platform run
exactly the same steps."""

from __future__ import annotations

import contextlib
import json
import math
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx

from canarydesk.evals.dataset import EvalCase
from canarydesk.rollout.platform import Platform, Revision
from canarydesk.rollout.smoke import smoke_test


@dataclass(frozen=True)
class RolloutPolicy:
    canary_percent: int = 10
    bake_seconds: float = 300.0  # minimum time at canary_percent before promoting
    max_bake_seconds: float = 900.0  # give up (and roll back) if traffic stays too thin
    poll_seconds: float = 15.0
    min_canary_requests: int = 50
    max_error_rate: float = 0.02  # candidate 5xx share
    max_handoff_increase: float = 0.10  # candidate hand-off rate minus stable's, absolute
    # ...and the increase has to be statistically real, not noise from a small canary sample
    # (one-sided two-proportion z-test; 2.33 is about 99% confidence).
    min_z: float = 2.33
    max_p95_ms: float = 3000.0


@dataclass
class Event:
    t: float  # seconds since the rollout started
    step: str
    ok: bool
    detail: str


@dataclass
class RolloutResult:
    outcome: str  # "promoted" | "rolled_back" | "failed"
    reason: str
    candidate: str
    stable: str
    final_traffic: dict[str, int]
    events: list[Event] = field(default_factory=list)

    @property
    def promoted(self) -> bool:
        return self.outcome == "promoted"

    def to_json(self) -> str:
        return json.dumps(asdict(self), indent=2)

    def to_markdown(self, title: str = "Rollout") -> str:
        traffic = ", ".join(f"{k} {v}%" for k, v in self.final_traffic.items())
        lines = [
            f"### {title}: {self.outcome.replace('_', ' ')}",
            "",
            f"Candidate `{self.candidate}`, stable `{self.stable or 'none'}`. {self.reason}",
            f"Final traffic: {traffic}.",
            "",
            "| t (s) | step | result | detail |",
            "|---:|---|---|---|",
        ]
        for e in self.events:
            detail = e.detail.replace("|", "\\|")
            lines.append(f"| {e.t:.1f} | {e.step} | {'ok' if e.ok else 'FAIL'} | {detail} |")
        return "\n".join(lines) + "\n"


@dataclass
class _Window:
    requests: int
    errors: int
    handoffs: int
    p95: float

    @property
    def error_rate(self) -> float:
        return self.errors / self.requests if self.requests else 0.0

    @property
    def handoff_rate(self) -> float:
        return self.handoffs / self.requests if self.requests else 0.0


def _z_score(canary: _Window, stable: _Window) -> float:
    """How many standard errors the canary's hand-off rate sits above stable's."""
    n1, n2 = canary.requests, stable.requests
    if n1 == 0 or n2 == 0:
        return 0.0
    pooled = (canary.handoffs + stable.handoffs) / (n1 + n2)
    se = math.sqrt(pooled * (1 - pooled) * (1 / n1 + 1 / n2))
    if se == 0:
        return math.inf if canary.handoff_rate > stable.handoff_rate else 0.0
    return (canary.handoff_rate - stable.handoff_rate) / se


class RolloutController:
    def __init__(
        self,
        platform: Platform,
        policy: RolloutPolicy,
        smoke_cases: list[EvalCase],
        traffic_source: Callable[[], contextlib.AbstractContextManager[Any]] | None = None,
        log: Callable[[str], None] = print,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.platform = platform
        self.policy = policy
        self.smoke_cases = smoke_cases
        self.traffic_source = traffic_source or contextlib.nullcontext
        self.log = log
        self.sleep = sleep
        self.clock = clock
        self._t0 = 0.0
        self._events: list[Event] = []

    # -- helpers ---------------------------------------------------------------------------
    def _event(self, step: str, ok: bool, detail: str) -> None:
        e = Event(round(self.clock() - self._t0, 1), step, ok, detail)
        self._events.append(e)
        self.log(f"[{e.t:7.1f}s] {'ok  ' if ok else 'FAIL'} {step}: {detail}")

    def _result(
        self, outcome: str, reason: str, cand: Revision | None, stable: Revision | None
    ) -> RolloutResult:
        try:
            traffic = self.platform.traffic()
        except Exception:  # reporting must not hide the real outcome
            traffic = {}
        return RolloutResult(
            outcome,
            reason,
            cand.name if cand else "",
            stable.name if stable else "",
            traffic,
            list(self._events),
        )

    def _rollback(self, reason: str, cand: Revision, stable: Revision | None) -> RolloutResult:
        if stable is None:
            self._event("rollback", False, "no stable revision to return to; candidate keeps 0%")
            return self._result("failed", reason, cand, stable)
        self.platform.set_traffic({stable.name: 100})
        self._event("rollback", True, f"{stable.name} back to 100%")
        return self._result("rolled_back", reason, cand, stable)

    def _metrics(self, rev: Revision) -> dict[str, Any]:
        r = httpx.get(f"{rev.url}/metrics", headers=self.platform.auth_headers(), timeout=10)
        r.raise_for_status()
        data: dict[str, Any] = r.json()
        return data

    # -- the rollout -----------------------------------------------------------------------
    def run(
        self,
        image: str,
        env: dict[str, str],
        tag: str,
        expected_prompt_version: str | None = None,
    ) -> RolloutResult:
        self._t0, self._events = self.clock(), []
        stable = self.platform.stable()
        self._event("start", True, f"stable is {stable.name if stable else 'none (first deploy)'}")

        try:
            cand = self.platform.deploy(image, env, tag)
        except Exception as e:
            self._event("deploy", False, f"{type(e).__name__}: {e}")
            return self._result("failed", "candidate did not deploy", None, stable)
        self._event("deploy", True, f"{cand.name} at 0% ({image})")

        smoke = smoke_test(
            cand.url, self.smoke_cases, expected_prompt_version, self.platform.auth_headers()
        )
        self._event("smoke test (candidate, 0% traffic)", smoke.passed, smoke.summary())
        if not smoke.passed:
            return self._rollback("Smoke test failed before any customer traffic.", cand, stable)

        if stable is None:
            self.platform.set_traffic({cand.name: 100})
            self._event("promote", True, f"{cand.name} to 100% (first deploy, nothing to compare)")
            return self._result("promoted", "First deploy.", cand, stable)

        p = self.policy.canary_percent
        self.platform.set_traffic({stable.name: 100 - p, cand.name: p})
        self._event("shift traffic", True, f"{stable.name} {100 - p}% / {cand.name} {p}%")

        with self.traffic_source():
            ok, reason = self._bake(stable, cand)
        if not ok:
            return self._rollback(reason, cand, stable)

        self.platform.set_traffic({cand.name: 100})
        self._event("promote", True, f"{cand.name} to 100%")
        final = smoke_test(
            self.platform.public_url(),
            self.smoke_cases,
            expected_prompt_version,
            self.platform.auth_headers(),
        )
        self._event("smoke test (public URL, 100%)", final.passed, final.summary())
        if not final.passed:
            return self._rollback("Smoke test failed after promotion.", cand, stable)
        return self._result("promoted", "Canary met every threshold.", cand, stable)

    def _bake(self, stable: Revision, cand: Revision) -> tuple[bool, str]:
        pol = self.policy
        try:
            base_s, base_c = self._metrics(stable), self._metrics(cand)
        except httpx.HTTPError as e:
            self._event("canary analysis", False, f"metrics unavailable: {type(e).__name__}")
            return False, "Could not read revision metrics."
        started = self.clock()
        misses = 0
        while True:
            self.sleep(pol.poll_seconds)
            elapsed = self.clock() - started
            try:
                s = self._window(base_s, self._metrics(stable))
                c = self._window(base_c, self._metrics(cand))
                misses = 0
            except httpx.HTTPError as e:
                misses += 1
                self._event("canary analysis", False, f"metrics read failed ({type(e).__name__})")
                if misses >= 3:
                    return False, "Lost contact with the canary."
                continue

            detail = (
                f"canary {c.requests} req, {c.error_rate:.1%} errors, "
                f"{c.handoff_rate:.0%} hand-offs, p95 {c.p95:.0f} ms | "
                f"stable {s.requests} req, {s.error_rate:.1%} errors, "
                f"{s.handoff_rate:.0%} hand-offs"
            )
            enough = c.requests >= pol.min_canary_requests
            done = enough and elapsed >= pol.bake_seconds
            problems = []
            # Errors are checked on every poll once there is a meaningful sample: they are the
            # signal we least want customers to keep seeing for the full bake.
            if (
                c.requests >= max(10, pol.min_canary_requests // 2)
                and c.error_rate > pol.max_error_rate
            ):
                problems.append(f"error rate {c.error_rate:.1%} > {pol.max_error_rate:.1%}")
            # Hand-off rate and latency are judged once, on the whole bake window. Testing them
            # on every poll would mean many looks at a small, noisy sample, and sooner or later
            # a healthy canary would fail by chance.
            if (
                done
                and c.handoff_rate - s.handoff_rate > pol.max_handoff_increase
                and _z_score(c, s) > pol.min_z
            ):
                problems.append(
                    f"hand-off rate {c.handoff_rate:.0%} vs stable {s.handoff_rate:.0%}"
                )
            if done and c.p95 > pol.max_p95_ms:
                problems.append(f"p95 {c.p95:.0f} ms > {pol.max_p95_ms:.0f} ms")
            if problems:
                self._event("canary analysis", False, f"{detail}; " + ", ".join(problems))
                return False, "Canary analysis failed: " + ", ".join(problems) + "."
            self._event("canary analysis", True, detail)
            if done:
                return True, ""
            if elapsed >= pol.max_bake_seconds:
                return False, f"Only {c.requests} canary requests after {elapsed:.0f}s."

    @staticmethod
    def _window(before: dict[str, Any], now: dict[str, Any]) -> _Window:
        # Counters reset if an instance restarts; treat a drop as a fresh window.
        def delta(key: str) -> int:
            b, n = int(before.get(key, 0)), int(now.get(key, 0))
            return n - b if n >= b else n

        return _Window(
            delta("requests"),
            delta("errors"),
            delta("handoffs"),
            float(now.get("latency_p95_ms", 0)),
        )
